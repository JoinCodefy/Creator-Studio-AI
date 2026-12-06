from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np
from scenedetect import ContentDetector, SceneManager, open_video

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout, get_ffmpeg_exe
from .storage import probe_media

_PTS_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")


def _build_even_segments(duration: float, min_chunk: float = 12.0, target_chunks: int = 8) -> List[Dict[str, Any]]:
    dur = max(0.5, duration)
    count = max(1, min(target_chunks, int(dur // min_chunk) or 1))
    step = dur / count
    scenes: List[Dict[str, Any]] = []
    for i in range(count):
        s = round(i * step, 3)
        e = round(min(dur, (i + 1) * step), 3)
        if e - s >= 0.5:
            scenes.append({"scene_id": f"scene_{i + 1:02d}", "start": s, "end": e, "duration": round(e - s, 3)})
    return scenes or [{"scene_id": "scene_01", "start": 0.0, "end": round(dur, 3), "duration": round(dur, 3)}]


def _detect_scenes_ffmpeg_fast(
    video_path: Path,
    duration: float,
    min_scene_len_sec: float = 1.0,
    scene_threshold: float = 0.25,
) -> List[Dict[str, Any]]:
    """Ultra-fast keyframe-accelerated FFmpeg scene cut detection (runs ~1s on 16-min 2K HEVC)."""
    ffmpeg_exe = get_ffmpeg_exe()
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-hwaccel",
        "auto",
        "-skip_frame",
        "nokey",
        "-i",
        str(video_path),
        "-an",
        "-vf",
        f"scale=320:-2,select=gt(scene\\,{scene_threshold:.2f}),showinfo",
        "-fps_mode",
        "vfr",
        "-f",
        "null",
        "-",
    ]
    cuts: List[float] = [0.0]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            for line in (proc.stderr or "").splitlines():
                if "pts_time:" not in line:
                    continue
                m = _PTS_RE.search(line)
                if m:
                    ts = float(m.group(1))
                    if ts - cuts[-1] >= max(0.5, min_scene_len_sec) and ts < duration - 0.5:
                        cuts.append(round(ts, 3))
    except Exception:
        pass

    cuts.append(round(max(0.5, duration), 3))
    scenes: List[Dict[str, Any]] = []
    # Subdivide long static runs (> 35s, e.g. talking-head/screencast) so downstream highlight/AI planners stay granular
    idx = 1
    for a, b in zip(cuts, cuts[1:]):
        if b - a <= 0.4:
            continue
        if b - a > 35.0 and duration > 60.0:
            sub_n = min(12, max(2, int((b - a) // 20)))
            step = (b - a) / sub_n
            for j in range(sub_n):
                s = round(a + j * step, 3)
                e = round(min(b, a + (j + 1) * step), 3)
                if e - s >= 0.5:
                    scenes.append({"scene_id": f"scene_{idx:02d}", "start": s, "end": e, "duration": round(e - s, 3)})
                    idx += 1
        else:
            scenes.append({"scene_id": f"scene_{idx:02d}", "start": a, "end": b, "duration": round(b - a, 3)})
            idx += 1

    if len(scenes) < 2 and duration > 25.0:
        return _build_even_segments(duration)
    return scenes or _build_even_segments(duration)


def detect_scenes(
    video_path: Path,
    threshold: float = 27.0,
    min_scene_len_sec: float = 1.0,
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> List[Dict[str, Any]]:
    """Detect real scene boundaries quickly without stalling on long 2K/4K HEVC videos."""
    probe = probe_media(video_path)
    dur = max(0.5, float(probe.get("duration") or 1.0))
    width = int(probe.get("width") or 0)

    if progress_cb:
        progress_cb(15.0, "Scanning scene boundaries")

    # Use fast keyframe/hardware FFmpeg scene scan for long (>60s) or 2K/4K sources (1.1s vs 4-6 min PySceneDetect CPU stall)
    if dur > 60.0 or width >= 1920:
        scenes = _detect_scenes_ffmpeg_fast(video_path, dur, min_scene_len_sec=min_scene_len_sec)
        if progress_cb:
            progress_cb(100.0, f"Detected {len(scenes)} scene interval(s)")
        return scenes

    try:
        video = open_video(str(video_path))
        fps = video.frame_rate or 30.0
        scene_manager = SceneManager()
        scene_manager.add_detector(ContentDetector(threshold=threshold, min_scene_len=int(fps * min_scene_len_sec)))
        scene_manager.detect_scenes(video, frame_skip=1, show_progress=False)
        scene_list = scene_manager.get_scene_list()
    except Exception:
        scene_list = []

    if not scene_list:
        return _detect_scenes_ffmpeg_fast(video_path, dur, min_scene_len_sec=min_scene_len_sec)

    scenes: List[Dict[str, Any]] = []
    for idx, (start_tc, end_tc) in enumerate(scene_list, start=1):
        s = round(start_tc.get_seconds(), 3)
        e = round(end_tc.get_seconds(), 3)
        if e > s:
            scenes.append(
                {
                    "scene_id": f"scene_{idx:02d}",
                    "start": s,
                    "end": e,
                    "duration": round(e - s, 3),
                }
            )
    if progress_cb:
        progress_cb(100.0, f"Detected {len(scenes)} scene(s)")
    return scenes or _build_even_segments(dur)


def detect_active_segments_auto_editor(video_path: Path, threshold: float = 0.04, margin_sec: float = 0.25) -> Dict[str, Any]:
    """Use Auto-Editor JSON export to identify active (non-silent) segments without modifying the source."""
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    out_json = paths["Projects"] / f"{video_path.stem}_autoeditor_timeline.json"

    models_dir = ensure_storage_layout(DEFAULT_STORAGE_ROOT)["Models"]
    exe_cands = [
        Path(sys.executable).with_name("auto-editor.exe"),
        Path(sys.executable).with_name("auto-editor"),
        models_dir / "tools_bin" / "auto-editor.exe",
        models_dir / "tools_py" / "bin" / "auto-editor.exe",
        models_dir / "tools_py" / "Scripts" / "auto-editor.exe",
    ]
    found_ae = next((str(p) for p in exe_cands if p.exists() and p.is_file()), None) or shutil.which("auto-editor")
    cmd = [found_ae] if found_ae else None

    if cmd is not None:
        cmd.extend(
            [
                str(video_path),
                "--edit",
                f"audio:threshold={threshold}",
                "--margin",
                f"{margin_sec}s",
                "--export",
                "json",
                "--output",
                str(out_json),
            ]
        )

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=35,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and out_json.exists():
                data = json.loads(out_json.read_text(encoding="utf-8"))
                clips_raw = []
                for chunk in data.get("v", [[]])[0] if isinstance(data.get("v"), list) and data.get("v") else []:
                    if isinstance(chunk, dict) and "offset" in chunk and "dur" in chunk:
                        tb = float(chunk.get("tb", 30.0)) or 30.0
                        s = float(chunk["offset"]) / tb
                        d = float(chunk["dur"]) / tb
                        clips_raw.append({"start": round(s, 3), "end": round(s + d, 3)})
                if not clips_raw and isinstance(data.get("timeline"), dict):
                    tb = float(data["timeline"].get("timebase", 30.0) or 30.0)
                    for chunk in data["timeline"].get("v", [[]])[0]:
                        if isinstance(chunk, dict):
                            s = float(chunk.get("offset", 0)) / tb
                            d = float(chunk.get("dur", 0)) / tb
                            if d > 0.1:
                                clips_raw.append({"start": round(s, 3), "end": round(s + d, 3)})
                if clips_raw:
                    energy_info = analyze_audio_energy_timeline(video_path)
                    return {
                        "used_auto_editor": True,
                        "active_segments": clips_raw,
                        "energy_curve": energy_info.get("energy_curve", []),
                        "raw_json_path": str(out_json),
                    }
        except Exception:
            pass

    energy_info = analyze_audio_energy_timeline(video_path)
    return {
        "used_auto_editor": False,
        "active_segments": energy_info.get("active_segments", []),
        "energy_curve": energy_info.get("energy_curve", []),
        "raw_json_path": None,
    }


def analyze_audio_energy_timeline(
    video_path: Path,
    step_sec: float = 0.5,
    max_duration_sec: float = 1800.0,
) -> Dict[str, Any]:
    """Single-pass fast 4kHz PCM RMS energy curve & active speech/action detector across the entire video."""
    probe = probe_media(video_path)
    if not probe.get("has_audio", False):
        return {"has_audio": False, "energy_curve": [], "active_segments": []}

    sample_rate = 4000
    cmd = [
        get_ffmpeg_exe(),
        "-hide_banner",
        "-nostdin",
        "-vn",
        "-t",
        f"{min(max_duration_sec, max(1.0, float(probe.get('duration') or max_duration_sec))):.1f}",
        "-i",
        str(video_path),
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "s16le",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout:
            return {"has_audio": False, "energy_curve": [], "active_segments": []}
        samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size < 200:
            return {"has_audio": False, "energy_curve": [], "active_segments": []}

        win_samples = max(200, int(round(step_sec * sample_rate)))
        n_windows = max(1, samples.size // win_samples)
        trimmed = samples[: n_windows * win_samples].reshape(n_windows, win_samples)
        rms = np.sqrt(np.mean(trimmed * trimmed, axis=1) + 1e-12)
        rms_db = 20.0 * np.log10(np.maximum(rms, 1e-6))

        p80 = float(np.percentile(rms_db, 80))
        active_thr = max(-42.0, p80 - 16.0)

        energy_curve: List[Dict[str, float]] = []
        raw_active: List[Dict[str, float]] = []
        for idx in range(n_windows):
            t0 = round(idx * step_sec, 3)
            t1 = round((idx + 1) * step_sec, 3)
            db_v = round(float(rms_db[idx]), 2)
            energy_curve.append({"start": t0, "end": t1, "rms_db": db_v})
            if db_v >= active_thr:
                pad_s = max(0.0, round(t0 - 0.15, 3))
                pad_e = round(t1 + 0.15, 3)
                if raw_active and pad_s - raw_active[-1]["end"] <= 0.75:
                    raw_active[-1]["end"] = max(raw_active[-1]["end"], pad_e)
                else:
                    raw_active.append({"start": pad_s, "end": pad_e})

        active_segments = [seg for seg in raw_active if seg["end"] - seg["start"] >= 0.45]
        return {
            "has_audio": True,
            "p80_db": round(p80, 2),
            "threshold_db": round(active_thr, 2),
            "energy_curve": energy_curve,
            "active_segments": active_segments,
        }
    except Exception:
        return {"has_audio": False, "energy_curve": [], "active_segments": []}
