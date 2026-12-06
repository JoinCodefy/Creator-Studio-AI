from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil

from ..config import DEFAULT_STORAGE_ROOT, get_ffmpeg_exe, get_ffprobe_exe

_HW_CACHE_LOCK = threading.Lock()
_HW_CACHE: Optional[Dict[str, Any]] = None


def _run_quiet(cmd: List[str], timeout: float = 5.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode, (proc.stdout or "") + "\n" + (proc.stderr or "")
    except Exception as exc:
        return 1, str(exc)


def _detect_windows_gpus() -> List[Dict[str, Any]]:
    gpus: List[Dict[str, Any]] = []
    if os.name != "nt":
        return gpus

    ps_script = (
        "Get-CimInstance Win32_VideoController | ForEach-Object { "
        "$_.Name + '|' + $_.AdapterRAM + '|' + $_.Status }; "
        "Write-Output '---PNP---'; "
        "Get-PnpDevice -Class Display -ErrorAction SilentlyContinue | ForEach-Object { "
        "$_.FriendlyName + '|' + $_.Status }"
    )
    rc, out = _run_quiet(["powershell", "-NoProfile", "-Command", ps_script], timeout=6.0)
    if rc == 0:
        in_pnp = False
        seen_names: set[str] = set()
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            if line == "---PNP---":
                in_pnp = True
                continue
            parts = line.split("|")
            if not in_pnp and len(parts) >= 2:
                name = parts[0].strip()
                if "Virtual" in name or "LuminonCore" in name or "DeskIn" in name:
                    continue
                try:
                    vram_mb = round(int(parts[1] or 0) / (1024 * 1024), 1)
                except ValueError:
                    vram_mb = 0.0
                status = parts[2].strip() if len(parts) > 2 else "OK"
                seen_names.add(name)
                gpus.append({"name": name, "vram_mb": vram_mb, "status": status, "active": status == "OK"})
            elif in_pnp and len(parts) >= 2:
                name, status = parts[0].strip(), parts[1].strip()
                if "Virtual" in name or "LuminonCore" in name or "DeskIn" in name:
                    continue
                if name not in seen_names:
                    seen_names.add(name)
                    gpus.append(
                        {
                            "name": name,
                            "vram_mb": 0.0,
                            "status": status,
                            "active": status == "OK",
                            "note": "Detected in hardware PnP (currently sleeping/Eco mode or disabled)"
                            if status != "OK"
                            else "",
                        }
                    )

    # Probe nvidia-smi only if NVIDIA device exists; ignore permission/sleep failures safely
    if shutil.which("nvidia-smi"):
        rc_nv, out_nv = _run_quiet(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            timeout=3.0,
        )
        if rc_nv == 0 and out_nv.strip():
            for line in out_nv.strip().splitlines():
                cols = [c.strip() for c in line.split(",")]
                if len(cols) >= 2:
                    for g in gpus:
                        if cols[0].lower() in g["name"].lower():
                            try:
                                g["vram_mb"] = float(cols[1])
                            except ValueError:
                                pass
                            g["active"] = True
                            g["status"] = "OK"
    return gpus


def _detect_ffmpeg_support() -> Dict[str, Any]:
    ffmpeg_exe = get_ffmpeg_exe()
    ffprobe_exe = get_ffprobe_exe()
    rc, out = _run_quiet([ffmpeg_exe, "-hide_banner", "-encoders"], timeout=5.0)
    encoders_available: List[str] = []
    if rc == 0:
        for enc in ["libx264", "libx265", "h264_nvenc", "hevc_nvenc", "h264_qsv", "hevc_qsv", "h264_amf", "hevc_amf"]:
            if re.search(rf"\b{enc}\b", out):
                encoders_available.append(enc)

    # Probe actual hardware usability (so dormant NVENC doesn't break exports)
    working_hw: List[str] = []
    for hw_enc in ["h264_nvenc", "h264_qsv", "h264_amf"]:
        if hw_enc in encoders_available:
            rc_test, _ = _run_quiet(
                [
                    ffmpeg_exe,
                    "-hide_banner",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=256x256:d=0.1",
                    "-c:v",
                    hw_enc,
                    "-f",
                    "null",
                    "-",
                ],
                timeout=4.0,
            )
            if rc_test == 0:
                working_hw.append(hw_enc)

    rc_v, out_v = _run_quiet([ffmpeg_exe, "-version"], timeout=3.0)
    version_line = out_v.splitlines()[0].strip() if rc_v == 0 and out_v.strip() else "Not found"

    return {
        "ffmpeg_path": ffmpeg_exe,
        "ffprobe_path": ffprobe_exe,
        "available": rc_v == 0,
        "version": version_line,
        "compiled_encoders": encoders_available,
        "working_hardware_encoders": working_hw,
        "recommended_h264_encoder": working_hw[0] if working_hw else "libx264",
    }


def _detect_cpu_name() -> str:
    if os.name == "nt":
        rc, out = _run_quiet(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"], timeout=4.0)
        if rc == 0 and out.strip():
            return out.strip().splitlines()[0]
    return platform.processor() or platform.machine()


def detect_hardware(storage_root: Path = DEFAULT_STORAGE_ROOT, force_refresh: bool = False) -> Dict[str, Any]:
    global _HW_CACHE
    with _HW_CACHE_LOCK:
        if _HW_CACHE is not None and not force_refresh:
            return _HW_CACHE
    mem = psutil.virtual_memory()
    ram_total_gb = round(mem.total / (1024**3), 2)
    ram_avail_gb = round(mem.available / (1024**3), 2)
    disk = psutil.disk_usage(str(storage_root if storage_root.exists() else Path.cwd()))
    disk_free_gb = round(disk.free / (1024**3), 2)
    disk_total_gb = round(disk.total / (1024**3), 2)

    gpus = _detect_windows_gpus()
    active_vram_mb = max((g.get("vram_mb", 0.0) for g in gpus if g.get("active")), default=0.0)
    has_active_nvidia = any("nvidia" in g["name"].lower() and g.get("active") for g in gpus)
    has_dormant_nvidia = any("nvidia" in g["name"].lower() and not g.get("active") for g in gpus)
    cuda_available = False
    try:
        import ctranslate2

        cuda_available = int(ctranslate2.get_cuda_device_count() or 0) > 0
    except Exception:
        cuda_available = False
    if not cuda_available and has_active_nvidia and shutil.which("nvidia-smi"):
        rc_cu, _ = _run_quiet(["nvidia-smi", "-L"], timeout=2.0)
        cuda_available = rc_cu == 0

    ffmpeg_info = _detect_ffmpeg_support()
    phys_cores = psutil.cpu_count(logical=False) or 2

    # Hardware-aware free local model, proxy, concurrency, and render recommendations (never downloaded automatically)
    if (has_active_nvidia and active_vram_mb >= 7500) or cuda_available:
        whisper_rec = "large-v3-turbo"
        ollama_recs = [
            {"model": "qwen2.5:7b", "size_gb": 4.7, "license": "Apache-2.0", "reason": "Best structured JSON reasoning for 8GB VRAM"},
            {"model": "gemma3:4b", "size_gb": 3.3, "license": "Gemma Terms", "reason": "Fast multimodal/text fallback"},
        ]
        compute_mode = "gpu"
        proxy_rec = "720p"
        rec_concurrency = min(4, max(2, phys_cores // 2))
    elif ram_total_gb >= 15.0:
        whisper_rec = "small"
        ollama_recs = [
            {"model": "qwen2.5:3b", "size_gb": 1.9, "license": "Apache-2.0", "reason": "Fast CPU-friendly JSON editing planner for 16GB RAM"},
            {"model": "gemma3:4b", "size_gb": 3.3, "license": "Gemma Terms", "reason": "Balanced quality for titles, SEO & summarization"},
            {"model": "qwen2.5:7b", "size_gb": 4.7, "license": "Apache-2.0", "reason": "Higher accuracy if no heavy background apps are open"},
        ]
        compute_mode = "cpu"
        proxy_rec = "480p"
        rec_concurrency = min(3, max(2, phys_cores // 2))
    else:
        whisper_rec = "base"
        ollama_recs = [
            {"model": "qwen2.5:1.5b", "size_gb": 1.0, "license": "Apache-2.0", "reason": "Lightweight model for constrained memory"},
            {"model": "gemma3:1b", "size_gb": 0.8, "license": "Gemma Terms", "reason": "Ultra-light offline fallback"},
        ]
        compute_mode = "cpu"
        proxy_rec = "360p"
        rec_concurrency = 1

    result = {
        "os": f"{platform.system()} {platform.release()}",
        "cpu": {
            "name": _detect_cpu_name(),
            "physical_cores": psutil.cpu_count(logical=False) or 1,
            "logical_threads": psutil.cpu_count(logical=True) or 1,
        },
        "ram": {
            "total_gb": ram_total_gb,
            "available_gb": ram_avail_gb,
        },
        "gpus": gpus,
        "cuda_available": cuda_available,
        "has_active_nvidia": has_active_nvidia,
        "has_dormant_nvidia": has_dormant_nvidia,
        "recommended_compute_mode": compute_mode,
        "disk": {
            "storage_root": str(storage_root),
            "free_gb": disk_free_gb,
            "total_gb": disk_total_gb,
            "low_disk_warning": bool(disk_free_gb < 5.0),
        },
        "ffmpeg": ffmpeg_info,
        "recommendations": {
            "whisper_model": whisper_rec,
            "proxy_resolution": proxy_rec,
            "max_concurrent_agents": rec_concurrency,
            "render_settings": {
                "encoder": ffmpeg_info["recommended_h264_encoder"],
                "use_hardware_accel": bool(ffmpeg_info["working_hardware_encoders"]),
                "resolution": "1080p",
                "bitrate_kbps": 8000,
            },
            "ollama_models": ollama_recs,
            "local_image_gen": {
                "supported": has_active_nvidia and active_vram_mb >= 7500,
                "note": "Using local FFmpeg frame extraction + Pillow/Canvas compositor by default (no paid image API required).",
            },
        },
    }
    with _HW_CACHE_LOCK:
        _HW_CACHE = result
    return result
