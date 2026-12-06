from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import List


APP_NAME = "Creator Studio AI"
APP_VERSION = "1.0.0"
HOST = "127.0.0.1"
PORT = int(os.environ.get("CREATOR_STUDIO_PORT", "3000"))


def is_cloud_runtime() -> bool:
    return bool(
        os.environ.get("VERCEL")
        or os.environ.get("RAILWAY_ENVIRONMENT")
        or os.environ.get("RENDER")
        or os.environ.get("FLY_APP_NAME")
        or os.environ.get("CREATOR_STUDIO_CLOUD_MODE")
    )

_IS_FROZEN = getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
_BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", "")) if _IS_FROZEN else Path(__file__).resolve().parent.parent.parent

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = Path(sys.executable).resolve().parent if _IS_FROZEN else BACKEND_DIR.parent
FRONTEND_DIST_DIR = _BUNDLE_ROOT / "frontend" / "dist"
ASSETS_DIR = _BUNDLE_ROOT / "backend" / "assets" if _IS_FROZEN else BACKEND_DIR / "assets"
YUNET_MODEL_PATH = ASSETS_DIR / "face_detection_yunet_2023mar.onnx"

def _resolve_persistent_config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    p = (base / "CreatorStudioAI").resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


PERSISTENT_CONFIG_DIR = _resolve_persistent_config_dir()


def get_workspace_config_file() -> Path:
    return PERSISTENT_CONFIG_DIR / "workspace.json"


def _resolve_default_storage_root() -> Path:
    env_dir = os.environ.get("CREATOR_STUDIO_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    cfg_file = get_workspace_config_file()
    if cfg_file.exists():
        try:
            import json

            raw = json.loads(cfg_file.read_text(encoding="utf-8"))
            custom = str(raw.get("workspace_dir") or "").strip()
            if custom:
                return Path(custom).expanduser().resolve()
        except Exception:
            pass
    # Keep existing local developer workspace untouched if already initialized
    legacy_dev = BACKEND_DIR.parent / "Creator-Studio-AI"
    if not _IS_FROZEN and legacy_dev.exists():
        return legacy_dev.resolve()
    # Production desktop default: writable per-user Documents\AI Video Editor folder
    return (Path.home() / "Documents" / "AI Video Editor").resolve()


DEFAULT_STORAGE_ROOT = _resolve_default_storage_root()

STORAGE_SUBDIRS: List[str] = [
    "Videos/Raw",
    "Videos/Edited",
    "Videos/Final-1080p",
    "Videos/Final-2K",
    "Videos/Shorts",
    "Reference-Videos",
    "Style-Profiles",
    "Thumbnails",
    "Subtitles",
    "Audio",
    "Projects",
    "Projects/DirectorAssets",
    "Projects/DirectorAssets/temp",
    "PermanentAssets",
    "Exports",
    "Database",
    "Models",
    "Logs",
]

CATEGORY_TO_SUBDIR = {
    "raw": "Videos/Raw",
    "edited": "Videos/Edited",
    "final_1080p": "Videos/Final-1080p",
    "final_2k": "Videos/Final-2K",
    "shorts": "Videos/Shorts",
    "reference": "Reference-Videos",
}

SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
SUPPORTED_AUDIO_EXTS = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg"}
SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
SUPPORTED_VECTOR_EXTS = {".svg"}
DIRECTOR_SUPPORTED_EXTS = SUPPORTED_VIDEO_EXTS | SUPPORTED_AUDIO_EXTS | SUPPORTED_IMAGE_EXTS | SUPPORTED_VECTOR_EXTS


def ensure_storage_layout(root: Path = DEFAULT_STORAGE_ROOT) -> dict[str, Path]:
    """Create all local Creator-Studio-AI directories if missing."""
    root.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {"root": root}
    for rel in STORAGE_SUBDIRS:
        target = root / rel
        target.mkdir(parents=True, exist_ok=True)
        paths[rel] = target
    return paths


def find_winget_ffmpeg(binary_name: str) -> str | None:
    """Locate FFmpeg/FFprobe installed via winget Gyan.FFmpeg even before shell restart."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(local_app) / "Microsoft" / "WinGet" / "Links" / f"{binary_name}.exe",
    ]
    winget_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
    if winget_pkgs.exists():
        for exe in winget_pkgs.glob(f"Gyan.FFmpeg*/**/bin/{binary_name}.exe"):
            candidates.append(exe)
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return str(cand)
    return None


def _find_bundled_binary(binary_name: str) -> str | None:
    suffix = ".exe" if os.name == "nt" else ""
    for base in (_BUNDLE_ROOT / "backend" / "assets" / "bin", ASSETS_DIR / "bin", PROJECT_ROOT / "bin"):
        cand = base / f"{binary_name}{suffix}"
        if cand.exists() and cand.is_file():
            return str(cand)
    return None


def get_ffmpeg_exe() -> str:
    found = _find_bundled_binary("ffmpeg") or shutil.which("ffmpeg") or find_winget_ffmpeg("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def get_ffprobe_exe() -> str:
    found = _find_bundled_binary("ffprobe") or shutil.which("ffprobe") or find_winget_ffmpeg("ffprobe")
    if found:
        return found
    ffmpeg_path = Path(get_ffmpeg_exe())
    sibling = ffmpeg_path.with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if sibling.exists():
        return str(sibling)
    return "ffprobe"


def safe_resolve_under(base_dir: Path, target_path: str | Path) -> Path:
    """Resolve a path and enforce it resides under an allowed base directory."""
    base = base_dir.resolve()
    candidate = Path(target_path)
    if not candidate.is_absolute():
        candidate = (base / candidate).resolve()
    else:
        candidate = candidate.resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise ValueError(f"Path '{candidate}' is outside allowed storage root '{base}'") from exc
    return candidate


def validate_existing_media_path(path_str: str, allowed_roots: list[Path] | None = None) -> Path:
    """Validate an input file path safely without permitting system/arbitrary traversal."""
    p = Path(path_str).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    if allowed_roots:
        for root in allowed_roots:
            try:
                p.relative_to(root.resolve())
                return p
            except ValueError:
                continue
        raise ValueError(f"Access denied: '{p}' is outside allowed media roots")
    return p
