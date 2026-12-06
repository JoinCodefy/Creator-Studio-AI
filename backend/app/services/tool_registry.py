from __future__ import annotations

import contextvars
import importlib
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx

from ..config import DEFAULT_STORAGE_ROOT, PROJECT_ROOT, YUNET_MODEL_PATH, ensure_storage_layout, get_ffmpeg_exe, get_ffprobe_exe
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import ToolSelectRequest
from .gemini_service import GeminiService
from .hardware import detect_hardware
from .ollama_service import OllamaService, _find_ollama_exe

_TOOL_CACHE_LOCK = threading.Lock()
_TOOL_CACHE_DATA: Dict[str, Any] = {}
_TOOL_CACHE_TS: float = 0.0
_TOOL_CACHE_TTL_SEC = 15.0

_CODEC_CACHE_LOCK = threading.Lock()
_CODEC_CACHE_DATA: Dict[str, Any] = {}

_GEMINI_MODELS_CACHE_TS: float = 0.0
_GEMINI_MODELS_CACHE: List[Dict[str, Any]] = []

_INSTALL_TASKS_LOCK = threading.Lock()
_INSTALL_TASKS: Dict[str, Dict[str, Any]] = {}
_INSTALL_CANCEL_EVENTS: Dict[str, threading.Event] = {}
_INSTALL_ACTIVE_PROCS: Dict[str, subprocess.Popen] = {}


def _get_tool_runtime_dirs() -> tuple[Path, Path]:
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    models_root = paths["Models"]
    py_dir = models_root / "tools_py"
    bin_dir = models_root / "tools_bin"
    npm_dir = models_root / "tools_npm"
    py_dir.mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)
    npm_dir.mkdir(parents=True, exist_ok=True)
    pkg_json = npm_dir / "package.json"
    if not pkg_json.exists():
        try:
            pkg_json.write_text('{"name":"creator-studio-npm-tools","private":true}\n', encoding="utf-8")
        except Exception:
            pass
    return py_dir, bin_dir


def _get_npm_tool_dir() -> Path:
    _, _ = _get_tool_runtime_dirs()
    return ensure_storage_layout(DEFAULT_STORAGE_ROOT)["Models"] / "tools_npm"


def _ensure_tool_runtime_paths() -> tuple[Path, Path]:
    py_dir, bin_dir = _get_tool_runtime_dirs()
    npm_dir = _get_npm_tool_dir()
    py_str = str(py_dir)
    if py_str not in sys.path:
        sys.path.insert(0, py_str)
    extra_bins = [
        str(bin_dir),
        str(py_dir / "bin"),
        str(py_dir / "Scripts"),
        str(npm_dir / "node_modules" / ".bin"),
        str(Path(sys.executable).resolve().parent),
        str(PROJECT_ROOT / ".venv" / ("Scripts" if os.name == "nt" else "bin")),
    ]
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        app_data = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        prog_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        for extra_p in (
            local_app / "Microsoft" / "WinGet" / "Links",
            app_data / "npm",
            prog_files / "nodejs",
        ):
            if extra_p.exists():
                extra_bins.append(str(extra_p))
    cur_path = os.environ.get("PATH", "")
    for b_str in reversed(extra_bins):
        if Path(b_str).exists() and b_str.lower() not in cur_path.lower():
            cur_path = f"{b_str}{os.pathsep}{cur_path}" if cur_path else b_str
    os.environ["PATH"] = cur_path
    importlib.invalidate_caches()
    return py_dir, bin_dir


def _find_cli_binary(cli_name: str) -> Optional[str]:
    if not cli_name:
        return None
    py_dir, bin_dir = _ensure_tool_runtime_paths()
    npm_bin = _get_npm_tool_dir() / "node_modules" / ".bin"
    found = shutil.which(cli_name)
    if found:
        return found
    names = [f"{cli_name}.exe", f"{cli_name}.cmd", cli_name] if os.name == "nt" else [cli_name]
    search_dirs = [
        bin_dir,
        py_dir / "bin",
        py_dir / "Scripts",
        npm_bin,
        Path(sys.executable).resolve().parent,
        PROJECT_ROOT / ".venv" / ("Scripts" if os.name == "nt" else "bin"),
    ]
    for d in search_dirs:
        if not d.exists():
            continue
        for nm in names:
            cand = d / nm
            if cand.exists() and cand.is_file():
                return str(cand)
    return None


_ensure_tool_runtime_paths()


def _resolve_pip_runner() -> tuple[Optional[List[str]], bool]:
    """Return (command_prefix, needs_target_dir) working even inside frozen PyInstaller EXEs."""
    is_frozen = bool(getattr(sys, "frozen", False))
    if not is_frozen:
        if importlib.util.find_spec("pip") is not None:
            return [sys.executable, "-m", "pip"], False
        ok, _ = _run_version_probe([sys.executable, "-m", "pip", "--version"], timeout=4.0)
        if ok:
            return [sys.executable, "-m", "pip"], False

    candidates: List[str] = []
    venv_py = PROJECT_ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if venv_py.exists():
        candidates.append(str(venv_py))
    for exe_name in ("python", "python3"):
        found = shutil.which(exe_name)
        if found and "windowsapps" not in found.lower() and found not in candidates:
            candidates.append(found)
    py_launcher = shutil.which("py")
    if py_launcher:
        try:
            proc = subprocess.run(
                [py_launcher, "-3", "-c", "import sys; print(sys.executable)"],
                capture_output=True,
                text=True,
                timeout=3.0,
                shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            resolved = (proc.stdout or "").strip()
            if resolved and Path(resolved).exists() and resolved not in candidates:
                candidates.append(resolved)
        except Exception:
            pass
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        prog_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        for search_glob in (
            local_app / "Programs" / "Python",
            local_app / "Python",
            prog_files,
        ):
            if search_glob.exists():
                for pattern in ("Python3*/python.exe", "pythoncore-*/python.exe"):
                    for exe in sorted(search_glob.glob(pattern), reverse=True):
                        if str(exe) not in candidates:
                            candidates.append(str(exe))

    for py_exe in candidates:
        if Path(py_exe).name.lower().startswith("creatorstudioai"):
            continue
        ok, _ = _run_version_probe([py_exe, "-m", "pip", "--version"], timeout=4.0)
        if ok:
            return [py_exe, "-m", "pip"], True

    for pip_name in ("pip", "pip3"):
        pip_exe = shutil.which(pip_name)
        if pip_exe:
            return [pip_exe], True

    uv_exe = shutil.which("uv")
    if uv_exe:
        return [uv_exe, "pip"], True

    return None, True


def _find_rife_exe() -> Optional[str]:
    _, bin_dir = _get_tool_runtime_dirs()
    for cand in (bin_dir / "rife-ncnn-vulkan.exe", bin_dir / "rife-ncnn-vulkan"):
        if cand.exists():
            return str(cand)
    for exe in bin_dir.glob("*/rife-ncnn-vulkan*.exe"):
        if exe.exists():
            return str(exe)
    return shutil.which("rife-ncnn-vulkan")


def _find_blender_exe() -> Optional[str]:
    found = shutil.which("blender")
    if found:
        return found
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    base = Path(pf) / "Blender Foundation"
    if base.exists():
        for exe in sorted(base.glob("Blender */blender.exe"), reverse=True):
            if exe.exists():
                return str(exe)
    return None


def _find_handbrake_exe() -> Optional[str]:
    found = shutil.which("HandBrakeCLI") or shutil.which("handbrakecli")
    if found:
        return found
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    cand = Path(pf) / "HandBrake" / "HandBrakeCLI.exe"
    if cand.exists():
        return str(cand)
    return None


def _run_version_probe(cmd: List[str], timeout: float = 2.5) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        first_line = out.splitlines()[0].strip() if out else ""
        return proc.returncode == 0, first_line[:160]
    except Exception:
        return False, ""


def _dist_version(dist_names: List[str]) -> str:
    for dist in dist_names:
        try:
            return importlib.metadata.version(dist)
        except Exception:
            continue
    return ""


# Strict allowlisted catalog of supported tools, metadata, licenses, and safe installers.
# Never executes arbitrary commands; installers only run exact entries from this map.
TOOL_SPECS: List[Dict[str, Any]] = [
    # --- Video Processing ---
    {
        "id": "ffmpeg",
        "name": "FFmpeg",
        "category": "video_processing",
        "kind": "cli",
        "version_args": ["-version"],
        "finder": get_ffmpeg_exe,
        "install_method": "winget",
        "winget_id": "Gyan.FFmpeg",
        "core_protected": True,
        "license_spdx": "LGPL-2.1 / GPL-2.0+",
        "docs_url": "https://ffmpeg.org/documentation.html",
        "description": "Primary frame-accurate cutting, compositing, audio mixing, and hardware/software encoding engine.",
    },
    {
        "id": "ffprobe",
        "name": "FFprobe",
        "category": "video_processing",
        "kind": "cli",
        "version_args": ["-version"],
        "finder": get_ffprobe_exe,
        "install_method": "winget",
        "winget_id": "Gyan.FFmpeg",
        "core_protected": True,
        "license_spdx": "LGPL-2.1 / GPL-2.0+",
        "docs_url": "https://ffmpeg.org/ffprobe.html",
        "description": "Stream metadata, codec, GOP, audio loudness, and integrity analyzer.",
    },
    {
        "id": "opencv",
        "name": "OpenCV",
        "category": "video_processing",
        "kind": "python",
        "import_name": "cv2",
        "dist_names": ["opencv-python-headless", "opencv-python", "opencv-contrib-python"],
        "pip_package": "opencv-python-headless>=4.10.0",
        "install_method": "pip",
        "core_protected": True,
        "license_spdx": "Apache-2.0",
        "docs_url": "https://docs.opencv.org/",
        "description": "Computer vision frame analysis, blur/exposure inspection, color histogram matching, and face detection.",
    },
    {
        "id": "scenedetect",
        "name": "PySceneDetect",
        "category": "video_processing",
        "kind": "python",
        "import_name": "scenedetect",
        "dist_names": ["scenedetect"],
        "pip_package": "scenedetect>=0.6.5",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "BSD-3-Clause",
        "docs_url": "https://www.scenedetect.com/docs/latest/",
        "description": "Content-aware shot boundary detection and timestamp segmentation.",
    },
    {
        "id": "auto_editor",
        "name": "Auto-Editor",
        "category": "video_processing",
        "kind": "python_or_cli",
        "import_name": "auto_editor",
        "cli_name": "auto-editor",
        "version_args": ["--version"],
        "dist_names": ["auto-editor"],
        "pip_package": "auto-editor",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "Unlicense",
        "docs_url": "https://auto-editor.com/docs",
        "description": "Fast automatic dead-air, silence, and static-motion trimming.",
    },
    {
        "id": "moviepy",
        "name": "MoviePy",
        "category": "video_processing",
        "kind": "python",
        "import_name": "moviepy",
        "dist_names": ["moviepy"],
        "pip_package": "moviepy>=2.0.0",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "MIT",
        "docs_url": "https://zulko.github.io/moviepy/",
        "description": "Programmatic Python video clip assembly and scripted transitions.",
    },
    {
        "id": "opentimelineio",
        "name": "OpenTimelineIO",
        "category": "video_processing",
        "kind": "python",
        "import_name": "opentimelineio",
        "dist_names": ["OpenTimelineIO", "opentimelineio"],
        "pip_package": "opentimelineio",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "Apache-2.0",
        "docs_url": "https://opentimelineio.readthedocs.io/",
        "description": "Industry-standard OTIO/EDL/FCPXML timeline interchange.",
    },
    {
        "id": "video2x",
        "name": "Video2X",
        "category": "video_processing",
        "kind": "cli",
        "cli_name": "video2x",
        "version_args": ["--version"],
        "install_method": "manual_download",
        "core_protected": False,
        "license_spdx": "GPL-3.0",
        "docs_url": "https://github.com/k4yt3x/video2x",
        "description": "Optional AI super-resolution upscaler (FFmpeg lanczos/sharpen used when absent).",
    },
    {
        "id": "rife",
        "name": "RIFE (ncnn-vulkan)",
        "category": "video_processing",
        "kind": "cli",
        "cli_name": "rife-ncnn-vulkan",
        "finder": _find_rife_exe,
        "version_args": ["-h"],
        "install_method": "direct_binary",
        "core_protected": False,
        "license_spdx": "MIT",
        "docs_url": "https://github.com/nihui/rife-ncnn-vulkan",
        "description": "Optional optical-flow frame interpolation for smooth slow motion.",
    },
    {
        "id": "handbrake",
        "name": "HandBrakeCLI",
        "category": "video_processing",
        "kind": "cli",
        "finder": _find_handbrake_exe,
        "version_args": ["--version"],
        "install_method": "winget",
        "winget_id": "HandBrake.HandBrake.CLI",
        "core_protected": False,
        "license_spdx": "GPL-2.0",
        "docs_url": "https://handbrake.fr/docs/en/latest/",
        "description": "Optional batch archival transcoding and VFR normalization CLI.",
    },
    # --- Audio & Speech ---
    {
        "id": "faster_whisper",
        "name": "Faster-Whisper",
        "category": "audio_speech",
        "kind": "python",
        "import_name": "faster_whisper",
        "dist_names": ["faster-whisper"],
        "pip_package": "faster-whisper>=1.1.0",
        "install_method": "pip",
        "core_protected": True,
        "license_spdx": "MIT",
        "docs_url": "https://github.com/SYSTRAN/faster-whisper",
        "description": "CTranslate2 local speech-to-text with word-level timestamps.",
    },
    {
        "id": "openai_whisper",
        "name": "OpenAI Whisper",
        "category": "audio_speech",
        "kind": "python",
        "import_name": "whisper",
        "dist_names": ["openai-whisper"],
        "pip_package": "openai-whisper",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "MIT",
        "docs_url": "https://github.com/openai/whisper",
        "description": "Reference PyTorch Whisper speech recognition runtime.",
    },
    {
        "id": "whisperx",
        "name": "WhisperX",
        "category": "audio_speech",
        "kind": "python",
        "import_name": "whisperx",
        "dist_names": ["whisperx"],
        "pip_package": "whisperx",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "BSD-4-Clause",
        "docs_url": "https://github.com/m-bain/whisperX",
        "description": "Forced-alignment word timestamps and optional multi-speaker diarization.",
    },
    {
        "id": "librosa",
        "name": "Librosa",
        "category": "audio_speech",
        "kind": "python",
        "import_name": "librosa",
        "dist_names": ["librosa"],
        "pip_package": "librosa>=0.10.2",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "ISC",
        "docs_url": "https://librosa.org/doc/latest/",
        "description": "Beat tracking, BPM detection, onset analysis, and spectral audio features.",
    },
    {
        "id": "demucs",
        "name": "Demucs",
        "category": "audio_speech",
        "kind": "python",
        "import_name": "demucs",
        "dist_names": ["demucs"],
        "pip_package": "demucs",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "MIT",
        "docs_url": "https://github.com/facebookresearch/demucs",
        "description": "Music/vocals stem separation for clean speech isolation.",
    },
    # --- Motion Graphics & Animation ---
    {
        "id": "html_css_compositor",
        "name": "HTML/CSS & Pillow Compositor",
        "category": "motion_graphics",
        "kind": "builtin",
        "import_name": "PIL",
        "dist_names": ["Pillow"],
        "core_protected": True,
        "install_method": "builtin",
        "license_spdx": "HPND / BSD",
        "docs_url": "https://pillow.readthedocs.io/",
        "description": "Built-in lower thirds, title cards, KPI badges, progress bars, and glowing ASS captions.",
    },
    {
        "id": "svg_rasterizer",
        "name": "SVG Vector Compositor",
        "category": "motion_graphics",
        "kind": "builtin",
        "import_name": "PySide6.QtSvg",
        "dist_names": ["PySide6"],
        "core_protected": True,
        "install_method": "builtin",
        "license_spdx": "LGPL-3.0",
        "docs_url": "https://doc.qt.io/qtforpython-6/",
        "description": "Crisp resolution-independent SVG callout, arrow, and UI badge overlay rasterization.",
    },
    {
        "id": "hyperframes",
        "name": "HyperFrames",
        "category": "motion_graphics",
        "kind": "cli",
        "cli_name": "hyperframes",
        "version_args": ["--version"],
        "install_method": "npm",
        "npm_package": "hyperframes",
        "core_protected": False,
        "license_spdx": "MIT",
        "docs_url": "https://www.npmjs.com/search?q=hyperframes",
        "description": "Optional HTML/React frame-exact motion graphics renderer.",
    },
    {
        "id": "motion_canvas",
        "name": "Motion Canvas",
        "category": "motion_graphics",
        "kind": "npm_package",
        "cli_name": "@motion-canvas/core",
        "version_args": [],
        "install_method": "npm",
        "npm_package": "@motion-canvas/core",
        "npm_packages": ["@motion-canvas/core", "@motion-canvas/2d", "@motion-canvas/vite-plugin"],
        "core_protected": False,
        "license_spdx": "MIT",
        "docs_url": "https://motioncanvas.io/docs/",
        "description": "Optional TypeScript generator-driven vector animation studio (@motion-canvas/core + 2d + vite-plugin).",
    },
    {
        "id": "blender",
        "name": "Blender",
        "category": "motion_graphics",
        "kind": "cli",
        "finder": _find_blender_exe,
        "version_args": ["--version"],
        "install_method": "winget",
        "winget_id": "BlenderFoundation.Blender",
        "core_protected": False,
        "license_spdx": "GPL-3.0",
        "docs_url": "https://docs.blender.org/",
        "description": "Optional 3D title intros, camera tracking, and motion composites.",
    },
    # --- Vision & Subject Tracking ---
    {
        "id": "mediapipe",
        "name": "MediaPipe",
        "category": "vision_tracking",
        "kind": "python",
        "import_name": "mediapipe",
        "dist_names": ["mediapipe"],
        "pip_package": "mediapipe",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "Apache-2.0",
        "docs_url": "https://ai.google.dev/edge/mediapipe/solutions/guide",
        "description": "Optional face mesh, pose, and hand landmark tracking for dynamic reframing.",
    },
    {
        "id": "yolo",
        "name": "Ultralytics YOLO",
        "category": "vision_tracking",
        "kind": "python",
        "import_name": "ultralytics",
        "dist_names": ["ultralytics"],
        "pip_package": "ultralytics",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "AGPL-3.0",
        "docs_url": "https://docs.ultralytics.com/",
        "description": "Optional object/speaker detection and subject auto-framing (OpenCV YuNet built in).",
    },
    # --- AI Engines ---
    {
        "id": "gemini_api",
        "name": "Google Gemini API (Free Tier)",
        "category": "ai_engine",
        "kind": "api_service",
        "import_name": "google.genai",
        "dist_names": ["google-genai"],
        "pip_package": "google-genai",
        "install_method": "pip",
        "core_protected": True,
        "license_spdx": "Apache-2.0 (SDK)",
        "docs_url": "https://ai.google.dev/gemini-api/docs",
        "description": "Free-tier multimodal creative planning with automatic local Ollama fallback on quota exhaustion.",
    },
    {
        "id": "ollama",
        "name": "Ollama (Local LLM)",
        "category": "ai_engine",
        "kind": "local_service",
        "finder": _find_ollama_exe,
        "version_args": ["--version"],
        "install_method": "winget",
        "winget_id": "Ollama.Ollama",
        "core_protected": False,
        "license_spdx": "MIT",
        "docs_url": "https://ollama.com/library",
        "description": "100% offline local LLM inference (qwen2.5, gemma3) on localhost:11434.",
    },
    # --- Publishing & Media ---
    {
        "id": "yt_dlp",
        "name": "yt-dlp",
        "category": "publishing",
        "kind": "python_or_cli",
        "import_name": "yt_dlp",
        "cli_name": "yt-dlp",
        "version_args": ["--version"],
        "dist_names": ["yt-dlp"],
        "pip_package": "yt-dlp",
        "install_method": "pip",
        "core_protected": False,
        "license_spdx": "Unlicense",
        "docs_url": "https://github.com/yt-dlp/yt-dlp",
        "description": "Reference/stock video metadata and CC media acquisition helper.",
    },
    {
        "id": "youtube_data_api",
        "name": "YouTube Data API v3 Client",
        "category": "publishing",
        "kind": "python",
        "import_name": "googleapiclient",
        "dist_names": ["google-api-python-client"],
        "pip_package": "google-api-python-client",
        "install_method": "pip",
        "core_protected": True,
        "license_spdx": "Apache-2.0",
        "docs_url": "https://developers.google.com/youtube/v3",
        "description": "Resumable private-first YouTube video upload, thumbnail, and playlist attachment.",
    },
]

TOOL_SPEC_BY_ID: Dict[str, Dict[str, Any]] = {spec["id"]: spec for spec in TOOL_SPECS}


class ToolRegistryService:
    """Real environment tool probing, intelligent task selection, AI Model Manager, and consent-gated installer."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def _probe_single_tool(self, spec: Dict[str, Any], gemini_cfg: Dict[str, Any], ollama_status: Dict[str, Any]) -> Dict[str, Any]:
        kind = spec["kind"]
        installed = False
        functional = False
        version = ""
        location = ""
        notes = spec["description"]
        compatibility = "compatible"

        if kind == "cli":
            finder: Optional[Callable[[], Optional[str]]] = spec.get("finder")
            exe = finder() if finder else _find_cli_binary(spec["cli_name"])
            if exe:
                p = Path(exe)
                if p.exists() or shutil.which(exe):
                    installed = True
                    location = str(exe)
                    ok, ver_line = _run_version_probe([str(exe), *spec.get("version_args", ["--version"])])
                    functional = ok or p.exists()
                    version = ver_line.split(",")[0][:80] if ver_line else "detected"
        elif kind == "npm_package":
            pkg_name = str(spec.get("npm_package") or spec.get("cli_name") or "")
            npm_dir = _get_npm_tool_dir()
            pkg_parts = pkg_name.split("/")
            pkg_json = npm_dir / "node_modules" / Path(*pkg_parts) / "package.json"
            if pkg_json.exists():
                try:
                    pkg_meta = json.loads(pkg_json.read_text(encoding="utf-8"))
                    installed = True
                    version = str(pkg_meta.get("version") or "installed")
                    location = str(pkg_json.parent)
                    functional = bool(_find_cli_binary("node") or shutil.which("node"))
                except Exception:
                    installed = False
        elif kind == "python":
            mod_name = spec["import_name"]
            installed = importlib.util.find_spec(mod_name) is not None
            if installed:
                version = _dist_version(spec.get("dist_names", [mod_name])) or "installed"
                functional = True
        elif kind == "python_or_cli":
            mod_name = spec["import_name"]
            py_ok = importlib.util.find_spec(mod_name) is not None
            cli_exe = _find_cli_binary(spec["cli_name"])
            installed = py_ok or bool(cli_exe)
            if installed:
                version = _dist_version(spec.get("dist_names", [mod_name]))
                if not version and cli_exe:
                    _, version = _run_version_probe([cli_exe, *spec.get("version_args", ["--version"])])
                version = version or "installed"
                location = str(cli_exe or "python_env")
                functional = True
        elif kind == "builtin":
            mod_name = spec["import_name"]
            mod_ok = importlib.util.find_spec(mod_name) is not None
            ffmpeg_ok = bool(get_ffmpeg_exe())
            installed = mod_ok and ffmpeg_ok
            functional = installed
            version = _dist_version(spec.get("dist_names", [])) or "built-in"
            location = "built-in"
        elif kind == "api_service":
            sdk_ok = importlib.util.find_spec(spec["import_name"]) is not None
            installed = sdk_ok
            version = _dist_version(spec.get("dist_names", [])) or ("sdk-ready" if sdk_ok else "")
            has_key = bool(gemini_cfg.get("has_api_key"))
            enabled = bool(gemini_cfg.get("enabled"))
            quota_hit = bool(gemini_cfg.get("quota_exhausted"))
            functional = bool(sdk_ok and has_key and enabled and not quota_hit)
            if not has_key:
                notes = "SDK installed; enter your free Gemini API key in Settings -> AI Engines."
            elif quota_hit:
                notes = f"Quota exhausted ({gemini_cfg.get('quota_exhausted_reason') or 'free-tier limit'}); automatic Ollama fallback active."
            elif not enabled:
                notes = "API key saved but Gemini toggle is disabled."
        elif kind == "local_service":
            cli_path = ollama_status.get("cli_path") or ""
            running = bool(ollama_status.get("running"))
            models = ollama_status.get("installed_models") or []
            installed = bool(cli_path or running)
            functional = running and len(models) > 0
            location = cli_path or ollama_status.get("base_url", "")
            if cli_path:
                _, ver = _run_version_probe([cli_path, "--version"])
                version = ver.replace("ollama version is ", "").strip() or "installed"
            elif running:
                version = "service running"
            if installed and not running:
                notes = "Ollama CLI installed, start `ollama serve` to enable local reasoning."
            elif running and not models:
                notes = "Ollama running on 127.0.0.1:11434, pull a recommended free model (e.g. qwen2.5:3b) when ready."

        if not installed:
            health = "not_installed"
            compatibility = "optional_missing" if not spec.get("core_protected") else "missing_core"
        elif functional:
            health = "healthy"
        else:
            health = "needs_setup"

        return {
            "id": spec["id"],
            "name": spec["name"],
            "category": spec["category"],
            "installed": installed,
            "functional": functional,
            "version": version or None,
            "location": location or None,
            "health": health,
            "compatibility": compatibility,
            "install_method": spec["install_method"],
            "pip_package": spec.get("pip_package"),
            "winget_id": spec.get("winget_id"),
            "core_protected": bool(spec.get("core_protected")),
            "license_spdx": spec["license_spdx"],
            "docs_url": spec["docs_url"],
            "description": spec["description"],
            "notes": notes,
        }

    def probe_all_tools(self, refresh: bool = False) -> Dict[str, Any]:
        global _TOOL_CACHE_TS, _TOOL_CACHE_DATA
        now = time.monotonic()
        with _TOOL_CACHE_LOCK:
            if not refresh and _TOOL_CACHE_DATA and (now - _TOOL_CACHE_TS) < _TOOL_CACHE_TTL_SEC:
                return _TOOL_CACHE_DATA

        gemini_cfg = GeminiService(self.db).get_settings()
        ollama_status = OllamaService(self.db).get_status()
        tools = [self._probe_single_tool(spec, gemini_cfg, ollama_status) for spec in TOOL_SPECS]
        by_id = {t["id"]: t for t in tools}

        summary = {
            "total": len(tools),
            "installed_count": sum(1 for t in tools if t["installed"]),
            "functional_count": sum(1 for t in tools if t["functional"]),
            "missing_optional_count": sum(1 for t in tools if not t["installed"] and not t["core_protected"]),
            "checked_at": utc_now_iso(),
            "tools": tools,
            "by_id": by_id,
        }
        with _TOOL_CACHE_LOCK:
            _TOOL_CACHE_DATA = summary
            _TOOL_CACHE_TS = time.monotonic()
        return summary

    def select_tools_for_requirements(
        self,
        req: ToolSelectRequest,
        hardware: Optional[Dict[str, Any]] = None,
        tools_snapshot: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        hw = hardware or detect_hardware()
        snap = tools_snapshot or self.probe_all_tools()
        by_id = snap["by_id"]
        overrides = req.manual_overrides or {}

        def _usable(tid: str) -> bool:
            t = by_id.get(tid)
            return bool(t and t.get("installed") and t.get("functional"))

        def _installed(tid: str) -> bool:
            t = by_id.get(tid)
            return bool(t and t.get("installed"))

        selected: Dict[str, Dict[str, Any]] = {}
        warnings: List[str] = []

        def _pick(slot: str, candidates: List[str], fallback_label: str) -> None:
            manual = overrides.get(slot)
            if manual:
                if manual in by_id or manual in ("deterministic_rules", "ffmpeg_builtin"):
                    if manual in by_id and not _installed(manual):
                        warnings.append(f"Manual override '{manual}' for {slot} is not installed; fallback may apply.")
                    selected[slot] = {
                        "tool_id": manual,
                        "reason": "Selected via manual override",
                        "installed": _installed(manual) if manual in by_id else True,
                    }
                    return
                warnings.append(f"Unknown manual override '{manual}' for {slot}; falling back to auto selection.")

            for cand in candidates:
                if _usable(cand) or _installed(cand):
                    selected[slot] = {
                        "tool_id": cand,
                        "reason": f"Best available installed tool ({candidates[0]} priority list)",
                        "installed": True,
                    }
                    return
            selected[slot] = {
                "tool_id": fallback_label,
                "reason": "Optional specialized binary absent; using reliable built-in fallback",
                "installed": _installed(fallback_label) if fallback_label in by_id else True,
            }

        if req.require_cutting_render:
            _pick("cutting_render", ["ffmpeg"], "ffmpeg")
            if _installed("auto_editor"):
                _pick("silence_trim", ["auto_editor", "ffmpeg"], "ffmpeg")
        if req.require_subtitles:
            _pick("transcription", ["faster_whisper", "whisperx", "openai_whisper"], "faster_whisper")
        if req.require_scene_detect:
            _pick("scene_detection", ["scenedetect", "opencv", "ffmpeg"], "ffmpeg")
        if req.require_motion_graphics:
            _pick("motion_graphics", ["motion_canvas", "hyperframes", "svg_rasterizer", "html_css_compositor"], "html_css_compositor")
        if req.require_3d_graphics:
            _pick("graphics_3d", ["blender", "html_css_compositor"], "html_css_compositor")
        if req.require_enhancement:
            _pick("upscale_enhance", ["video2x", "ffmpeg"], "ffmpeg")
        if req.require_slow_motion:
            _pick("slow_motion", ["rife", "ffmpeg"], "ffmpeg")
        if req.require_audio_separation:
            _pick("audio_separation", ["demucs", "librosa", "ffmpeg"], "ffmpeg")
        if req.require_object_tracking:
            _pick("object_tracking", ["yolo", "mediapipe", "opencv"], "opencv")
        if req.require_ai_reasoning:
            if _usable("gemini_api"):
                _pick("ai_reasoning", ["gemini_api"], "deterministic_rules")
            elif _usable("ollama"):
                _pick("ai_reasoning", ["ollama"], "deterministic_rules")
            else:
                _pick("ai_reasoning", ["ollama", "gemini_api"], "deterministic_rules")

        return {
            "selected": selected,
            "warnings": warnings,
            "compute_mode": hw.get("recommended_compute_mode", "cpu"),
            "recommended_encoder": hw["recommendations"]["render_settings"]["encoder"],
            "recommended_whisper_model": hw["recommendations"]["whisper_model"],
        }

    @staticmethod
    def _whisper_disk_info(model_id: str) -> tuple[bool, float]:
        paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
        whisper_root = paths["Models"] / "whisper"
        if not whisper_root.exists():
            return False, 0.0
        candidates = [
            whisper_root / f"models--Systran--faster-whisper-{model_id}",
            whisper_root / f"models--mobiuslabsgmbh--faster-whisper-{model_id}",
            whisper_root / model_id,
        ]
        # HuggingFace Hub sometimes stores faster-whisper-large-v3-turbo under Systran/faster-whisper-large-v3-turbo or Mobius
        for cand in list(whisper_root.glob(f"*faster-whisper*{model_id}*")):
            if cand not in candidates:
                candidates.append(cand)
        total_bytes = 0
        has_bin = False
        for d in candidates:
            if not d.exists():
                continue
            for fp in d.rglob("*"):
                if fp.is_file():
                    sz = fp.stat().st_size
                    total_bytes += sz
                    if fp.name == "model.bin" and sz > 1_000_000:
                        has_bin = True
        return has_bin, round(total_bytes / (1024 * 1024), 1)

    def get_codecs_catalog(self, refresh: bool = False) -> Dict[str, Any]:
        global _CODEC_CACHE_DATA
        with _CODEC_CACHE_LOCK:
            if not refresh and _CODEC_CACHE_DATA:
                return _CODEC_CACHE_DATA

        ffmpeg_exe = get_ffmpeg_exe()
        encoders_raw = ""
        if ffmpeg_exe:
            try:
                proc = subprocess.run(
                    [ffmpeg_exe, "-hide_banner", "-encoders"],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    shell=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                encoders_raw = (proc.stdout or "") + "\n" + (proc.stderr or "")
            except Exception:
                encoders_raw = ""

        def _has_enc(name: str) -> bool:
            return bool(encoders_raw and re.search(rf"\b{re.escape(name)}\b", encoders_raw))

        specs = [
            ("h264", "H.264 / AVC", "video", ["libx264"], ["h264_nvenc", "h264_qsv", "h264_amf"], "Universal YouTube, Shorts & web playback"),
            ("hevc", "H.265 / HEVC", "video", ["libx265"], ["hevc_nvenc", "hevc_qsv", "hevc_amf"], "High-efficiency 2K/4K compression"),
            ("av1", "AV1 Next-Gen", "video", ["libsvtav1", "libaom-av1"], ["av1_nvenc", "av1_qsv", "av1_amf"], "Royalty-free ultra compression for YouTube"),
            ("vp9", "VP9 / WebM", "video", ["libvpx-vp9"], ["vp9_qsv"], "Transparent alpha overlays & fast web previews"),
            ("prores", "Apple ProRes", "video", ["prores_ks", "prores"], [], "Lossless editing & studio intermediate mastering"),
            ("audio_master", "AAC / Opus / FLAC Audio", "audio", ["aac", "libopus", "flac"], [], "Crystal-clear broadcast & YouTube loudness audio"),
        ]
        codecs: List[Dict[str, Any]] = []
        for cid, name, kind, sw_list, hw_list, usage in specs:
            sw_avail = [e for e in sw_list if _has_enc(e)]
            hw_avail = [e for e in hw_list if _has_enc(e)]
            ready = bool(ffmpeg_exe and (sw_avail or hw_avail))
            codecs.append(
                {
                    "id": cid,
                    "name": name,
                    "category": kind,
                    "encoders": sw_avail + hw_avail,
                    "hw_encoders": hw_avail,
                    "hardware_accelerated": bool(hw_avail),
                    "ready": ready,
                    "recommended_usage": usage,
                }
            )
        payload = {
            "ffmpeg_ready": bool(ffmpeg_exe),
            "ready_count": sum(1 for c in codecs if c["ready"]),
            "total": len(codecs),
            "codecs": codecs,
        }
        with _CODEC_CACHE_LOCK:
            _CODEC_CACHE_DATA = payload
        return payload

    def get_ai_models_catalog(self, refresh_cloud: bool = False) -> Dict[str, Any]:
        global _GEMINI_MODELS_CACHE, _GEMINI_MODELS_CACHE_TS
        hw = detect_hardware()
        gemini_svc = GeminiService(self.db)
        gemini_cfg = gemini_svc.get_settings()
        ollama_svc = OllamaService(self.db)
        ollama_status = ollama_svc.get_status()

        gemini_models: List[Dict[str, Any]] = []
        gemini_discovery_error = ""
        if gemini_cfg.get("has_api_key"):
            now = time.monotonic()
            if not refresh_cloud and _GEMINI_MODELS_CACHE and (now - _GEMINI_MODELS_CACHE_TS) < 120.0:
                gemini_models = _GEMINI_MODELS_CACHE
            else:
                try:
                    gemini_models = gemini_svc.list_available_models()[:12]
                    _GEMINI_MODELS_CACHE = gemini_models
                    _GEMINI_MODELS_CACHE_TS = now
                except Exception as exc:
                    gemini_discovery_error = str(exc)[:180]

        if not gemini_models:
            gemini_models = [
                {
                    "id": "gemini-3.5-flash-lite",
                    "display_name": "Gemini 3.5 Flash-Lite (Free Tier Default)",
                    "tier": "free_tier",
                    "recommended": True,
                },
                {
                    "id": "gemini-3.5-flash",
                    "display_name": "Gemini 3.5 Flash (Free Tier Vision + Planning)",
                    "tier": "free_tier",
                    "recommended": False,
                },
            ]

        whisper_rec = hw["recommendations"]["whisper_model"]
        whisper_specs = [
            ("tiny", 75, "Fastest CPU draft subtitles"),
            ("base", 145, "Lightweight general speech"),
            ("small", 465, "Balanced accuracy for 16GB RAM / CPU"),
            ("medium", 1500, "High accuracy multi-accent Hindi/English"),
            ("large-v3-turbo", 1600, "Best accuracy for NVIDIA GPU/CUDA"),
        ]
        whisper_models = []
        for wid, sz_mb, note in whisper_specs:
            is_inst, disk_mb = self._whisper_disk_info(wid)
            whisper_models.append(
                {
                    "id": wid,
                    "size_mb": sz_mb,
                    "disk_mb": disk_mb,
                    "installed": is_inst,
                    "recommended": whisper_rec == wid,
                    "note": note,
                }
            )

        vision_models = [
            {
                "id": "opencv_yunet_2023mar",
                "name": "OpenCV YuNet Face Detector (ONNX)",
                "installed": YUNET_MODEL_PATH.exists(),
                "recommended": True,
                "mode": "local_cpu",
            },
            {
                "id": "opencv_optical_flow",
                "name": "OpenCV Optical Flow & Color Histogram",
                "installed": importlib.util.find_spec("cv2") is not None,
                "recommended": True,
                "mode": "local_cpu",
            },
        ]

        gemini_ready = bool(
            gemini_cfg.get("has_api_key") and gemini_cfg.get("enabled") and not gemini_cfg.get("quota_exhausted")
        )
        ollama_ready = bool(ollama_status.get("running") and ollama_status.get("installed_models"))
        active_engine = "gemini_free_tier" if gemini_ready else ("ollama_local" if ollama_ready else "local_deterministic_rules")

        return {
            "never_paid": True,
            "active_reasoning_engine": active_engine,
            "auto_fallback_chain": ["gemini_free_tier", "ollama_local", "local_deterministic_rules"],
            "gemini": {
                "ready": gemini_ready,
                "has_api_key": bool(gemini_cfg.get("has_api_key")),
                "enabled": bool(gemini_cfg.get("enabled")),
                "quota_exhausted": bool(gemini_cfg.get("quota_exhausted")),
                "quota_exhausted_reason": gemini_cfg.get("quota_exhausted_reason", ""),
                "selected_model": gemini_cfg.get("selected_model") or (gemini_models[0]["id"] if gemini_models else ""),
                "discovery_error": gemini_discovery_error,
                "models": gemini_models,
            },
            "ollama": {
                "ready": ollama_ready,
                "cli_installed": bool(ollama_status.get("cli_installed")),
                "running": bool(ollama_status.get("running")),
                "selected_model": ollama_status.get("selected_model") or "",
                "installed_models": ollama_status.get("installed_models", []),
                "recommended_models": ollama_status.get("recommended_models", []),
            },
            "whisper": {
                "recommended": whisper_rec,
                "compute_mode": hw.get("recommended_compute_mode", "cpu"),
                "models": whisper_models,
            },
            "vision": vision_models,
        }

    def _update_task(self, task_id: str, **fields: Any) -> Dict[str, Any]:
        with _INSTALL_TASKS_LOCK:
            t = _INSTALL_TASKS.get(task_id)
            if not t:
                return {}
            for k, v in fields.items():
                if k == "append_log" and v:
                    logs = list(t.get("logs") or [])
                    logs.append(str(v)[:200])
                    t["logs"] = logs[-14:]
                else:
                    t[k] = v
            t["updated_at"] = utc_now_iso()
            return dict(t)

    def list_install_tasks(self) -> List[Dict[str, Any]]:
        with _INSTALL_TASKS_LOCK:
            tasks = [dict(v) for v in _INSTALL_TASKS.values()]
        tasks.sort(key=lambda x: x.get("started_at", ""), reverse=True)
        return tasks[:30]

    def get_install_task(self, task_id: str) -> Dict[str, Any]:
        with _INSTALL_TASKS_LOCK:
            t = _INSTALL_TASKS.get(task_id)
            if not t:
                raise FileNotFoundError(f"Unknown install task: {task_id}")
            return dict(t)

    def cancel_install_task(self, task_id: str) -> Dict[str, Any]:
        with _INSTALL_TASKS_LOCK:
            t = _INSTALL_TASKS.get(task_id)
            if not t:
                raise FileNotFoundError(f"Unknown install task: {task_id}")
            ev = _INSTALL_CANCEL_EVENTS.get(task_id)
            proc = _INSTALL_ACTIVE_PROCS.get(task_id)
        if ev:
            ev.set()
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        return self._update_task(task_id, status="cancelled", stage="Cancelled by user")

    def _run_streaming_subprocess(
        self,
        cmd: List[str],
        task_id: Optional[str],
        cancel_ev: Optional[threading.Event],
        phase_start: float,
        phase_ceiling: float,
        line_handler: Callable[[str, float], tuple[float, Optional[str], Optional[float], Optional[float]]],
    ) -> tuple[int, str]:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if task_id:
            with _INSTALL_TASKS_LOCK:
                _INSTALL_ACTIVE_PROCS[task_id] = proc

        cur_pct = phase_start
        tail_lines: List[str] = []
        stop_hb = threading.Event()
        hb_lock = threading.Lock()
        t0 = time.monotonic()

        def _hb() -> None:
            nonlocal cur_pct
            while not stop_hb.wait(0.65):
                if cancel_ev and cancel_ev.is_set():
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                    return
                if not task_id:
                    continue
                with hb_lock:
                    if cur_pct < phase_ceiling:
                        cur_pct = round(min(phase_ceiling, cur_pct + 0.45), 1)
                    pct_snapshot = cur_pct
                self._update_task(task_id, progress=pct_snapshot, elapsed_sec=round(time.monotonic() - t0, 1))

        t_hb = threading.Thread(target=_hb, daemon=True)
        t_hb.start()
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if cancel_ev and cancel_ev.is_set():
                    if proc.poll() is None:
                        proc.terminate()
                    raise InterruptedError("Cancelled by user.")
                clean = raw_line.strip()
                if not clean:
                    continue
                tail_lines.append(clean)
                tail_lines = tail_lines[-20:]
                with hb_lock:
                    next_pct, stage, dl_mb, tot_mb = line_handler(clean, cur_pct)
                    cur_pct = max(cur_pct, min(phase_ceiling, next_pct))
                    pct_snap = cur_pct
                if task_id:
                    upd: Dict[str, Any] = {
                        "progress": round(pct_snap, 1),
                        "elapsed_sec": round(time.monotonic() - t0, 1),
                        "append_log": clean,
                    }
                    if stage:
                        upd["stage"] = stage
                    if dl_mb is not None:
                        upd["downloaded_mb"] = round(dl_mb, 1)
                    if tot_mb is not None and tot_mb > 0:
                        upd["total_mb"] = round(tot_mb, 1)
                    self._update_task(task_id, **upd)
            rc = proc.wait(timeout=30)
            return rc, "\n".join(tail_lines)
        finally:
            stop_hb.set()
            t_hb.join(timeout=1.0)
            if task_id:
                with _INSTALL_TASKS_LOCK:
                    _INSTALL_ACTIVE_PROCS.pop(task_id, None)

    def _download_with_progress(
        self,
        url: str,
        dest_path: Path,
        task_id: Optional[str],
        cancel_ev: Optional[threading.Event],
        label: str,
        pct_start: float = 10.0,
        pct_end: float = 85.0,
    ) -> Path:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True) as client:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                tot_bytes = int(resp.headers.get("content-length") or 0)
                tot_mb = round(tot_bytes / (1024 * 1024), 1) if tot_bytes > 0 else 0.0
                got = 0
                last_emit = 0.0
                with open(dest_path, "wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=131072):
                        if cancel_ev and cancel_ev.is_set():
                            raise InterruptedError("Download cancelled by user.")
                        if not chunk:
                            continue
                        fh.write(chunk)
                        got += len(chunk)
                        now = time.monotonic()
                        if task_id and (now - last_emit >= 0.25 or (tot_bytes > 0 and got >= tot_bytes)):
                            last_emit = now
                            got_mb = round(got / (1024 * 1024), 1)
                            frac = (got / tot_bytes) if tot_bytes > 0 else min(0.85, got / (150 * 1024 * 1024))
                            pct = round(pct_start + frac * (pct_end - pct_start), 1)
                            stage_txt = (
                                f"Downloading {label} ({got_mb} / {tot_mb} MB)..."
                                if tot_mb > 0
                                else f"Downloading {label} ({got_mb} MB)..."
                            )
                            self._update_task(
                                task_id,
                                progress=pct,
                                stage=stage_txt,
                                downloaded_mb=got_mb,
                                total_mb=tot_mb,
                            )
        return dest_path

    def _execute_tool_internal(
        self,
        tool_id: str,
        action: str,
        explicit_confirm: bool = False,
        task_id: Optional[str] = None,
        cancel_ev: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        _ensure_tool_runtime_paths()
        spec = TOOL_SPEC_BY_ID.get(tool_id)
        if not spec:
            raise FileNotFoundError(f"Unknown tool '{tool_id}'")

        # Read-only health verification is always safe without confirmation
        if action == "verify":
            snap = self.probe_all_tools(refresh=True)
            tool = snap["by_id"][tool_id]
            return {
                "tool_id": tool_id,
                "action": "verify",
                "status": "ok" if tool["installed"] else "not_installed",
                "message": f"{tool['name']}: {tool['health']} ({tool.get('version') or 'not installed'})",
                "tool": tool,
            }

        # All state-changing package operations strictly require explicit user confirmation
        if not explicit_confirm:
            raise PermissionError(
                f"Explicit user confirmation (explicit_confirm=True) is required before running '{action}' on '{spec['name']}'."
            )

        if action == "uninstall" and spec.get("core_protected"):
            raise ValueError(f"Core runtime dependency '{spec['name']}' cannot be uninstalled cleanly from the UI.")

        method = spec.get("install_method", "manual_download")
        if method == "builtin":
            snap = self.probe_all_tools(refresh=True)
            if task_id:
                self._update_task(task_id, progress=100.0, stage="Built-in module verified")
            return {
                "tool_id": tool_id,
                "action": action,
                "status": "builtin",
                "message": f"{spec['name']} is built into Creator Studio AI.",
                "tool": snap["by_id"][tool_id],
            }

        if method == "pip" and spec.get("pip_package"):
            pkg = spec["pip_package"]
            pkg_base = re.split(r"[><=!~]", pkg)[0].strip()
            py_dir, _bin_dir = _get_tool_runtime_dirs()
            runner, needs_target = _resolve_pip_runner()

            # Standalone binary fallback for yt-dlp when running frozen EXE without host Python/pip
            if not runner and tool_id == "yt_dlp" and action in ("install", "update", "repair"):
                _, bin_dir = _get_tool_runtime_dirs()
                url = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe" if os.name == "nt" else "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"
                dest = bin_dir / ("yt-dlp.exe" if os.name == "nt" else "yt-dlp")
                if task_id:
                    self._update_task(task_id, progress=10.0, stage="Downloading official yt-dlp binary...")
                self._download_with_progress(url, dest, task_id, cancel_ev, "yt-dlp")
                if os.name != "nt":
                    dest.chmod(0o755)
                _ensure_tool_runtime_paths()
                snap = self.probe_all_tools(refresh=True)
                return {
                    "tool_id": tool_id,
                    "action": action,
                    "status": "ok" if snap["by_id"][tool_id]["installed"] else "failed",
                    "message": "Installed standalone yt-dlp binary cleanly.",
                    "tool": snap["by_id"][tool_id],
                }

            if not runner:
                raise RuntimeError(
                    "Host Python/pip runtime nahi mila (frozen desktop mode). Apne PC par Python 3.11+ install karein ya source workspace se chalayein."
                )

            target_args = ["--upgrade", "--target", str(py_dir)] if (needs_target and action != "uninstall") else []
            if action == "install":
                cmd = [*runner, "install", "--prefer-binary", "--no-input", "--progress-bar", "off", *target_args, pkg]
            elif action == "update":
                cmd = [*runner, "install", "--upgrade", "--prefer-binary", "--no-input", "--progress-bar", "off", *target_args, pkg_base]
            elif action == "repair":
                cmd = [*runner, "install", "--force-reinstall", "--prefer-binary", "--no-input", "--progress-bar", "off", *target_args, pkg]
            elif action == "uninstall":
                if needs_target and (py_dir / pkg_base.replace("-", "_")).exists():
                    shutil.rmtree(py_dir / pkg_base.replace("-", "_"), ignore_errors=True)
                cmd = [*runner, "uninstall", "-y", pkg_base]
            else:
                raise ValueError(f"Unsupported action: {action}")

            if task_id:
                self._update_task(task_id, progress=12.0, stage=f"Resolving {spec['name']} ({pkg_base})...")

            def _pip_line(line: str, cur_p: float) -> tuple[float, Optional[str], Optional[float], Optional[float]]:
                low = line.lower()
                if low.startswith("collecting "):
                    return max(cur_p, min(40.0, cur_p + 5.0)), f"Collecting {line[11:45]}...", None, None
                if "downloading " in low or "using cached " in low:
                    m = re.search(r"\((\d+(?:\.\d+)?)\s*(mb|kb|gb)\)", low)
                    dl_mb = None
                    if m:
                        val = float(m.group(1))
                        unit = m.group(2)
                        dl_mb = val if unit == "mb" else (val / 1024.0 if unit == "kb" else val * 1024.0)
                    return max(cur_p, min(74.0, cur_p + 7.0)), f"Downloading {pkg_base} packages...", dl_mb, None
                if "installing collected packages" in low:
                    return max(cur_p, 82.0), f"Installing {spec['name']}...", None, None
                if "successfully installed" in low or "successfully uninstalled" in low:
                    return 95.0, f"Verifying {spec['name']}...", None, None
                return cur_p, None, None, None

            rc, tail = self._run_streaming_subprocess(cmd, task_id, cancel_ev, 12.0, 92.0, _pip_line)
            _ensure_tool_runtime_paths()
            snap = self.probe_all_tools(refresh=True)
            ok = rc == 0
            return {
                "tool_id": tool_id,
                "action": action,
                "status": "ok" if ok else "failed",
                "message": f"pip {action} {'succeeded' if ok else 'failed'} for {pkg_base}",
                "output_tail": tail[-600:],
                "tool": snap["by_id"][tool_id],
            }

        if method == "direct_binary" and tool_id == "rife":
            _, bin_dir = _get_tool_runtime_dirs()
            if action == "uninstall":
                for p in list(bin_dir.glob("*rife*")):
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)
                snap = self.probe_all_tools(refresh=True)
                return {
                    "tool_id": tool_id,
                    "action": action,
                    "status": "ok",
                    "message": "Removed local RIFE binary.",
                    "tool": snap["by_id"][tool_id],
                }
            if task_id:
                self._update_task(task_id, progress=8.0, stage="Checking latest official RIFE release...")
            with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                rel = client.get("https://api.github.com/repos/nihui/rife-ncnn-vulkan/releases/latest").json()
            assets = rel.get("assets") or []
            win_asset = next((a for a in assets if "windows" in str(a.get("name", "")).lower() and str(a.get("name", "")).endswith(".zip")), None)
            if not win_asset or not win_asset.get("browser_download_url"):
                raise RuntimeError("Could not locate RIFE Windows release asset on GitHub.")
            zip_dest = bin_dir / "rife_download.zip"
            self._download_with_progress(win_asset["browser_download_url"], zip_dest, task_id, cancel_ev, "RIFE", 12.0, 84.0)
            if task_id:
                self._update_task(task_id, progress=88.0, stage="Extracting RIFE binary...")
            with zipfile.ZipFile(zip_dest, "r") as zf:
                zf.extractall(bin_dir)
            zip_dest.unlink(missing_ok=True)
            _ensure_tool_runtime_paths()
            snap = self.probe_all_tools(refresh=True)
            return {
                "tool_id": tool_id,
                "action": action,
                "status": "ok" if snap["by_id"][tool_id]["installed"] else "failed",
                "message": "RIFE (ncnn-vulkan) installed into local Studio binaries." if snap["by_id"][tool_id]["installed"] else "RIFE download extracted cleanly; click Verify.",
                "tool": snap["by_id"][tool_id],
            }

        if method == "winget" and spec.get("winget_id"):
            winget = shutil.which("winget")
            # Fallback direct installer for Ollama if winget is unavailable
            if not winget and tool_id == "ollama" and os.name == "nt" and action in ("install", "update", "repair"):
                _, bin_dir = _get_tool_runtime_dirs()
                setup_exe = bin_dir / "OllamaSetup.exe"
                self._download_with_progress("https://ollama.com/download/OllamaSetup.exe", setup_exe, task_id, cancel_ev, "Ollama Installer", 10.0, 82.0)
                if task_id:
                    self._update_task(task_id, progress=86.0, stage="Running silent Ollama installer...")
                proc = subprocess.run([str(setup_exe), "/VERYSILENT", "/NORESTART"], capture_output=True, text=True, timeout=300, shell=False)
                setup_exe.unlink(missing_ok=True)
                snap = self.probe_all_tools(refresh=True)
                return {
                    "tool_id": tool_id,
                    "action": action,
                    "status": "ok" if proc.returncode == 0 else "failed",
                    "message": "Ollama installer finished." if proc.returncode == 0 else f"Ollama installer exited with code {proc.returncode}",
                    "tool": snap["by_id"][tool_id],
                }

            if not winget:
                return {
                    "tool_id": tool_id,
                    "action": action,
                    "status": "manual_required",
                    "message": f"winget not found on PATH. Install {spec['name']} manually from official docs: {spec['docs_url']}",
                    "tool": self.probe_all_tools(refresh=True)["by_id"][tool_id],
                }
            wid = spec["winget_id"]
            if action in ("install", "repair"):
                cmd = [winget, "install", "--id", wid, "-e", "--accept-package-agreements", "--accept-source-agreements"]
            elif action == "update":
                cmd = [winget, "upgrade", "--id", wid, "-e", "--accept-package-agreements", "--accept-source-agreements"]
            elif action == "uninstall":
                cmd = [winget, "uninstall", "--id", wid, "-e"]
            else:
                raise ValueError(f"Unsupported action: {action}")

            if task_id:
                self._update_task(task_id, progress=12.0, stage=f"Starting winget {action} for {spec['name']}...")

            def _winget_line(line: str, cur_p: float) -> tuple[float, Optional[str], Optional[float], Optional[float]]:
                m_pct = re.search(r"(\d{1,3})\s*%", line)
                m_sz = re.search(r"(\d+(?:\.\d+)?)\s*(MB|KB|GB)\s*/\s*(\d+(?:\.\d+)?)\s*(MB|KB|GB)", line, re.I)
                dl_mb, tot_mb = None, None
                if m_sz:
                    def _to_mb(v: float, u: str) -> float:
                        ul = u.lower()
                        return v if ul == "mb" else (v / 1024.0 if ul == "kb" else v * 1024.0)
                    dl_mb = _to_mb(float(m_sz.group(1)), m_sz.group(2))
                    tot_mb = _to_mb(float(m_sz.group(3)), m_sz.group(4))
                pct = max(cur_p, min(90.0, 15.0 + float(m_pct.group(1)) * 0.72)) if m_pct else cur_p
                stage = None
                if "downloading" in line.lower() or m_sz:
                    stage = f"Downloading {spec['name']}..."
                elif "starting package install" in line.lower() or "installing" in line.lower():
                    stage = f"Installing {spec['name']} on Windows..."
                    pct = max(pct, 82.0)
                elif "successfully installed" in line.lower():
                    stage = f"Verifying {spec['name']}..."
                    pct = 95.0
                return pct, stage, dl_mb, tot_mb

            rc, tail = self._run_streaming_subprocess(cmd, task_id, cancel_ev, 12.0, 92.0, _winget_line)
            snap = self.probe_all_tools(refresh=True)
            ok = rc == 0
            return {
                "tool_id": tool_id,
                "action": action,
                "status": "ok" if ok else "failed",
                "message": f"winget {action} {'succeeded' if ok else 'completed with code ' + str(rc)} for {wid}",
                "output_tail": tail[-600:],
                "tool": snap["by_id"][tool_id],
            }

        if method == "npm" and (spec.get("npm_packages") or spec.get("npm_package")):
            npm_exe = _find_cli_binary("npm") or shutil.which("npm")
            if not npm_exe:
                return {
                    "tool_id": tool_id,
                    "action": action,
                    "status": "manual_required",
                    "message": f"Node.js / npm is required to install {spec['name']}. Install Node.js LTS or install manually via {spec['docs_url']}",
                    "tool": self.probe_all_tools(refresh=True)["by_id"][tool_id],
                }
            npkgs: List[str] = list(spec.get("npm_packages") or [spec["npm_package"]])
            pkg_disp = ", ".join(npkgs)
            npm_dir = _get_npm_tool_dir()
            npm_sub = "uninstall" if action == "uninstall" else "install"
            cmd = [npm_exe, npm_sub, "--no-audit", "--no-fund", "--prefix", str(npm_dir), *npkgs]
            rc, tail = self._run_streaming_subprocess(
                cmd,
                task_id,
                cancel_ev,
                15.0,
                92.0,
                lambda line, cp: (min(90.0, cp + 6.0), f"Running npm {action} for {pkg_disp}...", None, None),
            )
            _ensure_tool_runtime_paths()
            snap = self.probe_all_tools(refresh=True)
            ok = rc == 0 and (bool(snap["by_id"][tool_id]["installed"]) if action != "uninstall" else True)
            return {
                "tool_id": tool_id,
                "action": action,
                "status": "ok" if ok else "failed",
                "message": f"npm {action} {'succeeded' if ok else 'failed'} for {pkg_disp}",
                "output_tail": tail[-600:],
                "tool": snap["by_id"][tool_id],
            }

        return {
            "tool_id": tool_id,
            "action": action,
            "status": "manual_required",
            "message": f"{spec['name']} uses external manual installation. Visit {spec['docs_url']} to install and click Verify.",
            "tool": self.probe_all_tools(refresh=True)["by_id"][tool_id],
        }

    def execute_tool_action(
        self,
        tool_id: str,
        action: str,
        explicit_confirm: bool = False,
    ) -> Dict[str, Any]:
        return self._execute_tool_internal(tool_id, action, explicit_confirm=explicit_confirm)

    def start_install_task(
        self,
        kind: str,
        target_id: str,
        action: str = "install",
        explicit_confirm: bool = False,
    ) -> Dict[str, Any]:
        if not explicit_confirm:
            raise PermissionError(
                f"Explicit user confirmation (explicit_confirm=True) is required before running '{action}' on '{target_id}'."
            )
        if action == "uninstall" and kind == "tool":
            spec = TOOL_SPEC_BY_ID.get(target_id)
            if spec and spec.get("core_protected"):
                raise ValueError(f"Core runtime dependency '{spec['name']}' cannot be uninstalled cleanly from the UI.")

        if kind == "tool" and target_id not in TOOL_SPEC_BY_ID:
            raise FileNotFoundError(f"Unknown tool '{target_id}'")

        display_name = target_id
        expected_mb = 0.0
        if kind == "tool":
            display_name = TOOL_SPEC_BY_ID[target_id]["name"]
        elif kind == "whisper_model":
            display_name = f"Whisper {target_id} STT"
            size_map = {"tiny": 75.0, "base": 145.0, "small": 465.0, "medium": 1500.0, "large-v3-turbo": 1600.0}
            expected_mb = size_map.get(target_id, 465.0)
        elif kind == "ollama_model":
            display_name = f"Ollama {target_id}"
            expected_mb = 2000.0
        elif kind == "vision_model":
            display_name = "OpenCV YuNet Face Detector"
            expected_mb = 0.3

        task_id = f"inst_{uuid.uuid4().hex[:10]}"
        cancel_ev = threading.Event()
        rec: Dict[str, Any] = {
            "task_id": task_id,
            "kind": kind,
            "target_id": target_id,
            "name": display_name,
            "action": action,
            "status": "running",
            "progress": 4.0,
            "stage": f"Preparing {display_name}...",
            "downloaded_mb": 0.0,
            "total_mb": expected_mb,
            "elapsed_sec": 0.0,
            "logs": [f"Queued {action} for {display_name}"],
            "error_text": "",
            "result": {},
            "started_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
        }
        with _INSTALL_TASKS_LOCK:
            _INSTALL_TASKS[task_id] = rec
            _INSTALL_CANCEL_EVENTS[task_id] = cancel_ev

        def _worker() -> None:
            t0 = time.monotonic()
            try:
                if kind == "tool":
                    res = self._execute_tool_internal(
                        target_id,
                        action,
                        explicit_confirm=True,
                        task_id=task_id,
                        cancel_ev=cancel_ev,
                    )
                    if res.get("status") == "failed":
                        raise RuntimeError(res.get("output_tail") or res.get("message") or "Tool install failed")
                    if res.get("status") == "manual_required":
                        raise RuntimeError(res.get("message") or "Manual download required")
                    self._update_task(
                        task_id,
                        status="completed",
                        progress=100.0,
                        stage=res.get("message") or "Installed & verified",
                        elapsed_sec=round(time.monotonic() - t0, 1),
                        result=res,
                    )
                elif kind == "whisper_model":
                    from faster_whisper import WhisperModel

                    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
                    cache_dir = paths["Models"] / "whisper"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    if action == "uninstall":
                        for d in list(cache_dir.glob(f"*{target_id}*")):
                            shutil.rmtree(d, ignore_errors=True)
                        self._update_task(task_id, status="completed", progress=100.0, stage=f"Removed Whisper {target_id}")
                        return

                    stop_watch = threading.Event()
                    def _watch_disk() -> None:
                        while not stop_watch.wait(0.4):
                            if cancel_ev.is_set():
                                return
                            _, mb = self._whisper_disk_info(target_id)
                            pct = round(min(94.0, 8.0 + (mb / max(expected_mb, 50.0)) * 84.0), 1)
                            self._update_task(
                                task_id,
                                progress=max(pct, 8.0),
                                stage=f"Downloading Whisper {target_id} weights ({mb} / {expected_mb} MB)...",
                                downloaded_mb=mb,
                                total_mb=expected_mb,
                                elapsed_sec=round(time.monotonic() - t0, 1),
                            )
                    tw = threading.Thread(target=_watch_disk, daemon=True)
                    tw.start()
                    try:
                        WhisperModel(target_id, device="cpu", compute_type="int8", download_root=str(cache_dir))
                    finally:
                        stop_watch.set()
                        tw.join(timeout=1.0)
                    is_ok, final_mb = self._whisper_disk_info(target_id)
                    self._update_task(
                        task_id,
                        status="completed" if is_ok else "failed",
                        progress=100.0 if is_ok else 0.0,
                        stage=f"Whisper {target_id} ready ({final_mb} MB)" if is_ok else "Model weights did not complete cleanly",
                        downloaded_mb=final_mb,
                        total_mb=final_mb or expected_mb,
                        elapsed_sec=round(time.monotonic() - t0, 1),
                    )
                elif kind == "ollama_model":
                    ollama = OllamaService(self.db)
                    if action == "uninstall":
                        cfg = ollama.get_settings()
                        httpx.request("DELETE", f"{cfg['base_url']}/api/delete", json={"name": target_id}, timeout=20.0)
                        self._update_task(task_id, status="completed", progress=100.0, stage=f"Removed Ollama {target_id}")
                        return
                    self._update_task(task_id, progress=6.0, stage="Starting local Ollama runtime...")
                    ollama.start_runtime_if_installed()
                    for _ in range(8):
                        if ollama.get_status().get("running"):
                            break
                        time.sleep(0.5)
                    def _ollama_prog(pct: float, stage_txt: str) -> None:
                        if cancel_ev.is_set():
                            raise InterruptedError("Cancelled by user.")
                        self._update_task(
                            task_id,
                            progress=round(max(6.0, min(98.0, pct)), 1),
                            stage=stage_txt,
                            elapsed_sec=round(time.monotonic() - t0, 1),
                        )
                    res = ollama.pull_model(target_id, consent_confirmed=True, progress_cb=_ollama_prog)
                    self.probe_all_tools(refresh=True)
                    self._update_task(
                        task_id,
                        status="completed",
                        progress=100.0,
                        stage=f"Ollama model {target_id} installed cleanly",
                        elapsed_sec=round(time.monotonic() - t0, 1),
                        result=res,
                    )
                elif kind == "vision_model":
                    if not YUNET_MODEL_PATH.exists():
                        yunet_url = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
                        self._download_with_progress(yunet_url, YUNET_MODEL_PATH, task_id, cancel_ev, "YuNet ONNX", 10.0, 95.0)
                    self._update_task(
                        task_id,
                        status="completed",
                        progress=100.0,
                        stage="YuNet Face Detector ready",
                        elapsed_sec=round(time.monotonic() - t0, 1),
                    )
            except InterruptedError:
                self._update_task(task_id, status="cancelled", stage="Cancelled by user", elapsed_sec=round(time.monotonic() - t0, 1))
            except Exception as exc:
                self._update_task(
                    task_id,
                    status="failed",
                    stage=f"Failed: {str(exc)[:140]}",
                    error_text=str(exc)[:500],
                    elapsed_sec=round(time.monotonic() - t0, 1),
                )
            finally:
                with _INSTALL_TASKS_LOCK:
                    _INSTALL_CANCEL_EVENTS.pop(task_id, None)

        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(_worker,), daemon=True).start()
        return dict(rec)


_ORIG_TOOL_EXECUTE_ACTION = None
