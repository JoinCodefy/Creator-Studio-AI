from __future__ import annotations

import math
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PIL import Image, ImageDraw

from ..config import DEFAULT_STORAGE_ROOT, SUPPORTED_IMAGE_EXTS, ensure_storage_layout, get_ffmpeg_exe, get_ffprobe_exe
from ..db.models import RenderRequest, TimelineClip, TimelineState
from .hardware import detect_hardware
from .storage import probe_media


RESOLUTION_MAP = {
    "1080p": (1920, 1080),
    "2k": (2560, 1440),
    "shorts_1080p": (1080, 1920),
    "shorts_2k": (1440, 2560),
}

LUT_FILTERS = {
    "none": "",
    "cinematic_warm": "colorbalance=rs=0.06:gs=0.02:bs=-0.05:rm=0.04:bm=-0.03,eq=contrast=1.08:saturation=1.12",
    "teal_orange": "colorbalance=rs=0.08:gs=-0.02:bs=-0.08:hs=-0.06:hb=0.08,eq=contrast=1.12:saturation=1.18",
    "vibrant_creator": "eq=contrast=1.07:saturation=1.24:brightness=0.02",
    "bw_dramatic": "hue=s=0,eq=contrast=1.25:brightness=-0.02",
}

XFADE_TRANSITION_MAP: Dict[str, str] = {
    "crossfade": "fade",
    "fade": "fadeblack",
    "zoom": "zoomin",
    "whip_left": "smoothleft",
    "whip_right": "smoothright",
    "slide_up": "slideup",
    "flash_white": "fadewhite",
    "radial": "radial",
    "motion_blur": "hblur",
    "pixelize": "pixelize",
    "dissolve": "dissolve",
}


def escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a Windows path for FFmpeg libass/subtitles/drawtext filter arguments."""
    s = str(path.resolve()).replace("\\", "/")
    s = s.replace(":", r"\:")
    s = s.replace("'", r"\'")
    return s


def get_default_fontfile_escaped(prefer_indic: bool = False) -> str:
    cands = (
        [Path("C:/Windows/Fonts/Nirmala.ttc"), Path("C:/Windows/Fonts/segoeuib.ttf")]
        if prefer_indic
        else [
            Path("C:/Windows/Fonts/segoeuib.ttf"),
            Path("C:/Windows/Fonts/Nirmala.ttc"),
            Path("C:/Windows/Fonts/arialbd.ttf"),
            Path("C:/Windows/Fonts/arial.ttf"),
        ]
    )
    for cand in cands:
        if cand.exists():
            return escape_ffmpeg_filter_path(cand)
    return ""


def get_default_fontsdir_escaped() -> str:
    fonts_dir = Path("C:/Windows/Fonts")
    return escape_ffmpeg_filter_path(fonts_dir) if fonts_dir.exists() else ""


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "/")
        .replace("'", "\u2019")
        .replace(":", r"\:")
        .replace("%", r"\%")
        .replace(";", ",")
        .replace("[", "(")
        .replace("]", ")")
        .replace("\n", " ")
        .strip()
    )


def extract_audio_wav(
    video_path: Path,
    wav_out: Path,
    sample_rate: int = 16000,
    start_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
) -> Path:
    """Extract mono WAV audio (full or trimmed [start_sec, end_sec] window) for Faster-Whisper / analysis."""
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    seek_args: List[str] = []
    if start_sec is not None and end_sec is not None and end_sec > start_sec:
        seek_args = ["-ss", f"{max(0.0, float(start_sec)):.3f}", "-t", f"{max(0.5, float(end_sec) - max(0.0, float(start_sec))):.3f}"]
    cmd = (
        [get_ffmpeg_exe(), "-y"]
        + seek_args
        + [
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-c:a",
            "pcm_s16le",
            str(wav_out),
        ]
    )
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Audio extraction failed: {proc.stderr[-500:]}")
    return wav_out


def create_contact_sheet(
    video_path: Path,
    out_image: Path,
    cols: int = 3,
    rows: int = 3,
    tile_width: int = 426,
    tile_height: int = 240,
) -> Path:
    """Sample frames evenly across a video into one compact JPEG contact sheet."""
    out_image.parent.mkdir(parents=True, exist_ok=True)
    probe = probe_media(video_path)
    duration = max(probe.get("duration", 1.0), 0.5)
    total = cols * rows
    tmp_dir = out_image.parent / f"_sheet_{uuid.uuid4().hex[:8]}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = get_ffmpeg_exe()

    tiles: List[tuple[float, Image.Image]] = []
    try:
        for i in range(total):
            ts = duration * (i + 0.5) / total
            frame_file = tmp_dir / f"f_{i:02d}.jpg"
            cmd = [
                ffmpeg_exe,
                "-y",
                "-ss",
                f"{ts:.2f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                f"scale={tile_width}:{tile_height}:force_original_aspect_ratio=decrease,pad={tile_width}:{tile_height}:(ow-iw)/2:(oh-ih)/2:black",
                str(frame_file),
            ]
            subprocess.run(
                cmd,
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if frame_file.exists():
                img = Image.open(frame_file).convert("RGB")
            else:
                img = Image.new("RGB", (tile_width, tile_height), (20, 20, 24))
            draw = ImageDraw.Draw(img)
            label = f"{ts:.1f}s"
            draw.rectangle([6, 6, 70, 26], fill=(0, 0, 0))
            draw.text((10, 9), label, fill=(255, 255, 255))
            tiles.append((ts, img))

        sheet = Image.new("RGB", (cols * tile_width, rows * tile_height), (12, 12, 16))
        for idx, (_, tile) in enumerate(tiles):
            r = idx // cols
            c = idx % cols
            sheet.paste(tile, (c * tile_width, r * tile_height))
        sheet.save(out_image, format="JPEG", quality=85)
    finally:
        for f in tmp_dir.glob("*"):
            f.unlink(missing_ok=True)
        tmp_dir.rmdir()
    return out_image


def build_voice_fx_filters(voice_fx: Optional[Dict[str, Any]], include_loudnorm: bool = True) -> List[str]:
    """Compile studio vocal polish chain (HPF, noise reduction, echo control, warmth/clarity EQ, de-ess, compression, limiting, loudnorm)."""
    if not voice_fx or not voice_fx.get("enabled", True):
        return []
    filters: List[str] = []
    hp = int(voice_fx.get("highpass_hz", 85) or 0)
    if hp >= 40:
        filters.append(f"highpass=f={min(220, hp)}")

    nr = float(voice_fx.get("noise_reduction", 0.0) or 0.0)
    if nr > 0.05:
        nf = int(round(-16 - nr * 22))
        filters.append(f"afftdn=nf={nf}")

    echo_red = float(voice_fx.get("echo_reduction", 0.0) or 0.0)
    breath = float(voice_fx.get("breath_gate", 0.0) or 0.0)
    gate_strength = max(echo_red * 0.5, breath)
    if gate_strength > 0.15:
        thr = round(0.004 + gate_strength * 0.018, 4)
        filters.append(f"agate=threshold={thr}:ratio=2.2:attack=15:release=180")

    warmth = float(voice_fx.get("eq_warmth_db", 0.0) or 0.0)
    if abs(warmth) > 0.2:
        filters.append(f"equalizer=f=180:width_type=q:w=1.2:g={warmth:.1f}")

    presence = float(voice_fx.get("eq_presence_db", 0.0) or 0.0)
    if abs(presence) > 0.2:
        filters.append(f"equalizer=f=3200:width_type=q:w=1.3:g={presence:.1f}")

    deess = float(voice_fx.get("de_ess_strength", 0.0) or 0.0)
    if deess > 0.08:
        cut_db = -min(7.5, deess * 6.5)
        filters.append(f"equalizer=f=6800:width_type=q:w=2.2:g={cut_db:.1f}")

    ratio = float(voice_fx.get("compression_ratio", 1.0) or 1.0)
    if ratio > 1.15:
        filters.append(f"acompressor=threshold=-20dB:ratio={min(8.0, ratio):.1f}:attack=12:release=140:makeup=2")

    lim_db = float(voice_fx.get("limiter_db", -1.2) or -1.2)
    lim_amp = round(min(0.98, max(0.45, 10.0 ** (lim_db / 20.0))), 3)
    filters.append(f"alimiter=limit={lim_amp}")

    if include_loudnorm:
        lufs = max(-24.0, min(-10.0, float(voice_fx.get("loudness_lufs", -14.0) or -14.0)))
        filters.append(f"loudnorm=I={lufs:.1f}:TP=-1.5:LRA=9")
    return filters


def detect_audio_clipping_and_silence(video_path: Path, duration: float) -> Dict[str, Any]:
    """Use single-pass audio-only (-vn) FFmpeg volumedetect & silencedetect for real QC audio metrics."""
    ffmpeg_exe = get_ffmpeg_exe()
    probe = probe_media(video_path)
    if not probe.get("has_audio", False):
        return {"has_audio": False, "max_volume_db": None, "mean_volume_db": None, "clipping_detected": False, "silent_intervals": []}

    rc_aud = subprocess.run(
        [ffmpeg_exe, "-hide_banner", "-vn", "-i", str(video_path), "-af", "volumedetect,silencedetect=noise=-42dB:d=1.5", "-f", "null", "-"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    max_db = None
    mean_db = None
    silences: List[Dict[str, float]] = []
    cur_start: Optional[float] = None
    for line in (rc_aud.stderr or "").splitlines():
        if "max_volume:" in line:
            try:
                max_db = float(line.split("max_volume:")[1].split("dB")[0].strip())
            except ValueError:
                pass
        elif "mean_volume:" in line:
            try:
                mean_db = float(line.split("mean_volume:")[1].split("dB")[0].strip())
            except ValueError:
                pass
        elif "silence_start:" in line:
            try:
                cur_start = float(line.split("silence_start:")[1].strip().split()[0])
            except ValueError:
                cur_start = None
        elif "silence_end:" in line and cur_start is not None:
            try:
                end_v = float(line.split("silence_end:")[1].split("|")[0].strip())
                silences.append({"start": round(cur_start, 2), "end": round(end_v, 2), "duration": round(end_v - cur_start, 2)})
            except ValueError:
                pass
            cur_start = None

    return {
        "has_audio": True,
        "max_volume_db": max_db,
        "mean_volume_db": mean_db,
        "clipping_detected": bool(max_db is not None and max_db >= -0.1),
        "silent_intervals": silences,
        "total_silence_sec": round(sum(s["duration"] for s in silences), 2),
        "silence_ratio": round(sum(s["duration"] for s in silences) / max(duration, 0.1), 3),
    }


def _select_video_encoder(codec: str, use_hw: bool) -> List[str]:
    hw = detect_hardware()
    working_hw = hw.get("ffmpeg", {}).get("working_hardware_encoders", [])
    if codec == "h265":
        if use_hw and "hevc_nvenc" in working_hw:
            return ["-c:v", "hevc_nvenc", "-preset", "p4"]
        if use_hw and "hevc_qsv" in working_hw:
            return ["-c:v", "hevc_qsv"]
        return ["-c:v", "libx265", "-preset", "medium"]

    if use_hw and "h264_nvenc" in working_hw:
        return ["-c:v", "h264_nvenc", "-preset", "p4"]
    if use_hw and "h264_qsv" in working_hw:
        return ["-c:v", "h264_qsv"]
    if use_hw and "h264_amf" in working_hw:
        return ["-c:v", "h264_amf"]
    return ["-c:v", "libx264", "-preset", "medium"]


def _run_ffmpeg_with_progress(
    cmd: List[str],
    expected_duration: float,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    eta_cb: Optional[Callable[[Optional[float]], None]] = None,
    base_pct: float = 0.0,
    span_pct: float = 99.0,
) -> None:
    full_cmd = [cmd[0], "-y", "-progress", "pipe:1", "-nostats"] + cmd[1:]
    t0 = time.monotonic()
    proc = subprocess.Popen(
        full_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    stderr_lines: List[str] = []

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            stderr_lines.append(line)

    t_err = threading.Thread(target=_drain_stderr, daemon=True)
    t_err.start()

    try:
        assert proc.stdout is not None
        last_sent_pct = -1.0
        for line in proc.stdout:
            if cancel_event and cancel_event.is_set():
                proc.terminate()
                raise InterruptedError("Render cancelled by user")
            line = line.strip()
            if line.startswith("out_time_us=") and expected_duration > 0:
                try:
                    us = int(line.split("=", 1)[1])
                    out_sec = max(0.0, us / 1_000_000.0)
                    ratio = min(1.0, max(0.0, out_sec / expected_duration))
                    cap = min(99.0, base_pct + span_pct)
                    pct = round(min(cap, max(base_pct + 0.5, base_pct + ratio * span_pct)), 1)
                    elapsed = max(0.1, time.monotonic() - t0)
                    eta_sec = None
                    if out_sec > 0.12:
                        speed = out_sec / elapsed
                        eta_sec = max(0.0, round((expected_duration - out_sec) / max(speed, 0.05), 1))
                    if eta_cb:
                        eta_cb(eta_sec)
                    if progress_cb and (pct - last_sent_pct >= 0.4 or pct >= cap):
                        last_sent_pct = pct
                        eta_txt = f" (~{int(eta_sec)}s left)" if eta_sec is not None else ""
                        progress_cb(pct, f"Encoding {pct:.0f}%{eta_txt}")
                except ValueError:
                    pass
        rc = proc.wait()
        t_err.join(timeout=2.0)
        if rc != 0:
            raise RuntimeError(f"FFmpeg exited with code {rc}: {''.join(stderr_lines[-20:])}")
    except Exception:
        if proc.poll() is None:
            proc.terminate()
        raise


def emit_progress(
    progress_cb: Optional[Callable[..., None]],
    pct: float,
    stage: str,
    eta: Optional[float] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """Invoke a progress callback regardless of whether it accepts extra, eta, or only (pct, stage)."""
    if not progress_cb:
        return
    if extra is not None:
        try:
            progress_cb(pct, stage, eta, extra=extra)
            return
        except TypeError:
            pass
    try:
        progress_cb(pct, stage, eta)
    except TypeError:
        progress_cb(pct, stage)


def publish_live_frame_file(src_img: Path, dst_jpg: Path) -> bool:
    """Atomically publish an existing preview/contact image to live_frame_path without read tearing."""
    if not src_img.exists() or not src_img.is_file():
        return False
    try:
        dst_jpg.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dst_jpg.with_name(f".{dst_jpg.stem}_{uuid.uuid4().hex[:6]}.tmp.jpg")
        shutil.copyfile(src_img, tmp_path)
        os.replace(tmp_path, dst_jpg)
        return True
    except Exception:
        return False


def extract_preview_frame(
    video_path: Path,
    out_jpg: Path,
    at_sec: float = 0.5,
    target_w: int = 1920,
    target_h: int = 1080,
    color: Optional[Dict[str, Any]] = None,
    lut_preset: str = "none",
) -> bool:
    """Extract a single frame with timeline aspect crop, LUT, and color grading applied."""
    if not video_path.exists():
        return False
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    tmp_jpg = out_jpg.with_name(f".{out_jpg.stem}_{uuid.uuid4().hex[:6]}.tmp.jpg")

    prev_w = min(640, target_w) if target_w >= target_h else max(240, int(round(640 * target_w / max(target_h, 1))))
    prev_h = min(640, target_h) if target_h > target_w else max(240, int(round(640 * target_h / max(target_w, 1))))
    prev_w -= prev_w % 2
    prev_h -= prev_h % 2

    vf_chain: List[str] = []
    if target_h > target_w:
        # Center-crop landscape into target portrait/vertical preview frame
        vf_chain.append(f"crop='min(iw,ih*{target_w}/{target_h})':'min(ih,iw*{target_h}/{target_w})'")
    vf_chain.append(f"scale={prev_w}:{prev_h}:force_original_aspect_ratio=decrease,pad={prev_w}:{prev_h}:(ow-iw)/2:(oh-ih)/2:black")

    if color:
        b = float(color.get("brightness", 0.0) or 0.0)
        ct = float(color.get("contrast", 1.0) or 1.0)
        sat = float(color.get("saturation", 1.0) or 1.0)
        gm = float(color.get("gamma", 1.0) or 1.0)
        if abs(b) > 0.01 or abs(ct - 1.0) > 0.01 or abs(sat - 1.0) > 0.01 or abs(gm - 1.0) > 0.01:
            vf_chain.append(f"eq=brightness={b:.3f}:contrast={ct:.3f}:saturation={sat:.3f}:gamma={gm:.3f}")
    lut_expr = LUT_FILTERS.get(lut_preset or "none", "")
    if lut_expr:
        vf_chain.append(lut_expr)

    cmd = [
        get_ffmpeg_exe(),
        "-y",
        "-ss",
        f"{max(0.0, at_sec):.3f}",
        "-i",
        str(video_path),
        "-vf",
        ",".join(vf_chain),
        "-frames:v",
        "1",
        "-q:v",
        "5",
        str(tmp_jpg),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and tmp_jpg.exists() and tmp_jpg.stat().st_size > 100:
            os.replace(tmp_jpg, out_jpg)
            return True
    except Exception:
        pass
    try:
        tmp_jpg.unlink(missing_ok=True)
    except Exception:
        pass
    return False


def render_timeline(
    timeline: TimelineState,
    req: RenderRequest,
    out_path: Path,
    subtitle_ass_path: Optional[Path] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    eta_cb: Optional[Callable[[Optional[float]], None]] = None,
    live_frame_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compile and render a multi-track non-destructive timeline with FFmpeg."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    target_w, target_h = RESOLUTION_MAP.get(req.resolution, (1920, 1080))
    fps = float(req.fps)

    muted_track_ids = {t.id for t in timeline.tracks if t.muted}

    main_clips = sorted(
        [c for c in timeline.clips if c.clip_type == "video" and c.track_id == "v1" and c.track_id not in muted_track_ids],
        key=lambda c: c.timeline_start,
    )
    if not main_clips:
        main_clips = sorted([c for c in timeline.clips if c.clip_type == "video" and c.track_id not in muted_track_ids], key=lambda c: c.timeline_start)
    if not main_clips:
        raise ValueError("Timeline has no active video clips to render.")

    cap_sec = float(req.max_duration_sec) if getattr(req, "max_duration_sec", None) else None
    if cap_sec and cap_sec > 0.5:
        capped_main: List[TimelineClip] = []
        acc_dur = 0.0
        for c in main_clips:
            if acc_dur >= cap_sec - 0.05:
                break
            spd = max(0.25, float(c.speed or 1.0))
            cdur = max(0.2, (c.source_end - c.source_start) / spd)
            rem = cap_sec - acc_dur
            if cdur > rem + 0.05:
                c_copy = c.model_copy(deep=True)
                c_copy.source_end = round(min(c.source_end, c.source_start + rem * spd), 3)
                if c_copy.source_end - c_copy.source_start >= 0.2:
                    capped_main.append(c_copy)
                    acc_dur += rem
                break
            capped_main.append(c)
            acc_dur += cdur
        if capped_main:
            main_clips = capped_main

    track_order_map = {t.id: idx for idx, t in enumerate(timeline.tracks)}
    _track_z = {
        "v2": 10,
        "v3_pip_img": 20,
        "v3_pip_vid": 25,
        "v4_gfx": 30,
        "v5_stickers": 40,
    }
    overlay_clips = sorted(
        [
            c
            for c in timeline.clips
            if c.track_id not in muted_track_ids
            and (cap_sec is None or c.timeline_start < cap_sec)
            and (
                c.clip_type in ("broll", "pip", "overlay", "sticker", "logo", "motion_gfx")
                or (c.clip_type == "video" and c.track_id != "v1")
            )
        ],
        key=lambda c: (track_order_map.get(c.track_id, _track_z.get(c.track_id, 15)), c.timeline_start),
    )
    audio_clips = sorted(
        [
            c
            for c in timeline.clips
            if c.clip_type in ("audio", "voiceover")
            and c.track_id not in muted_track_ids
            and (cap_sec is None or c.timeline_start < cap_sec)
        ],
        key=lambda c: c.timeline_start,
    )
    text_clips = [
        c
        for c in timeline.clips
        if c.clip_type == "text"
        and c.text_overlay
        and c.track_id not in muted_track_ids
        and (cap_sec is None or c.timeline_start < cap_sec)
    ]

    ffmpeg_exe = get_ffmpeg_exe()
    input_args: List[str] = []
    filter_parts: List[str] = []

    # Check source dimensions to warn honestly about upscaling (never claim detail restoration)
    source_max_w = 0
    source_max_h = 0
    source_probes: Dict[str, Dict[str, Any]] = {}
    for c in main_clips + overlay_clips + audio_clips:
        if c.source_path and c.source_path not in source_probes:
            source_probes[c.source_path] = probe_media(Path(c.source_path))
        sp = source_probes.get(c.source_path, {})
        source_max_w = max(source_max_w, sp.get("width", 0))
        source_max_h = max(source_max_h, sp.get("height", 0))

    upscaled_warning = bool(source_max_w > 0 and (target_w > source_max_w or target_h > source_max_h))

    # Build main video + primary audio chain (use clean chunked concatenation when >8 main_clips so long raw edits never hit RAM/decoder limits!)
    input_args: List[str] = []
    filter_parts: List[str] = []
    input_idx = 0
    v_labels: List[str] = []
    a_labels: List[str] = []
    clip_durations: List[float] = []

    batch_temp_dir: Optional[Path] = None
    try:
        if len(main_clips) > 8:
            batch_temp_dir = out_path.parent / f"_v1_batch_{uuid.uuid4().hex[:8]}"
            batch_temp_dir.mkdir(parents=True, exist_ok=True)
            batch_files: List[Path] = []
            batch_size = 6
            total_batches = math.ceil(len(main_clips) / batch_size)
            batched_dur_sum = 0.0
            for bi in range(total_batches):
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Render cancelled by user")
                chunk = main_clips[bi * batch_size : (bi + 1) * batch_size]
                chunk_tl = timeline.model_copy(
                    update={
                        "clips": [
                            c.model_copy(update={"transition_in": "none", "transition_duration": 0.0} if ci == 0 else {})
                            for ci, c in enumerate(chunk)
                        ],
                        "noise_reduction": False,
                        "normalize_audio": False,
                        "voice_fx": None,
                        "background_blur": 0.0,
                    }
                )
                chunk_out = batch_temp_dir / f"chunk_{bi:03d}.mkv"
                chunk_req = RenderRequest(
                    project_id=req.project_id,
                    resolution=req.resolution,
                    fps=req.fps,
                    codec="h264",
                    quality="balanced",
                    video_bitrate_kbps=max(req.video_bitrate_kbps, 12000),
                    audio_bitrate_kbps=256,
                    use_hardware_accel=False,
                    burn_subtitles=False,
                )

                def _chunk_prog(cpct: float, st: str) -> None:
                    if progress_cb:
                        overall = round(min(44.0, ((bi + cpct / 100.0) / total_batches) * 44.0), 1)
                        progress_cb(overall, f"Compiling edit batch {bi + 1}/{total_batches}: {st}")

                sub_res = render_timeline(chunk_tl, chunk_req, chunk_out, subtitle_ass_path=None, progress_cb=_chunk_prog, cancel_event=cancel_event)
                batched_dur_sum += float(sub_res.get("duration_seconds") or 0.0)
                batch_files.append(chunk_out)

            concat_list = batch_temp_dir / "concat.txt"
            concat_list.write_text("\n".join(f"file '{str(bf).replace(chr(39), '')}'" for bf in batch_files), encoding="utf-8")
            master_v1 = batch_temp_dir / "master_v1.mkv"
            proc_cat = subprocess.run(
                [ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(master_v1)],
                capture_output=True,
                text=True,
                timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc_cat.returncode != 0 or not master_v1.exists():
                raise RuntimeError(f"Batch concat failed: {(proc_cat.stderr or '')[-300:]}")
            input_args.extend(["-i", str(master_v1)])
            input_idx = 1
            filter_parts.append(f"[0:v]setsar=1,fps={int(fps)},settb=AVTB,format=yuv420p[vseg0]")
            filter_parts.append("[0:a]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo[aseg0]")
            v_labels = ["vseg0"]
            a_labels = ["aseg0"]
            clip_durations = [max(0.5, float(probe_media(master_v1).get("duration") or batched_dur_sum or 1.0))]
    except Exception:
        if batch_temp_dir and batch_temp_dir.exists():
            shutil.rmtree(batch_temp_dir, ignore_errors=True)
        raise

    if not batch_temp_dir:
        for i, clip in enumerate(main_clips):
            src_p = Path(clip.source_path)
            if not src_p.exists():
                raise FileNotFoundError(f"Missing clip source file: {src_p}")
            seg_len = max(0.1, clip.source_end - clip.source_start)
            input_args.extend(["-ss", f"{clip.source_start:.3f}", "-t", f"{seg_len:.3f}", "-i", str(src_p)])
            idx = input_idx
            input_idx += 1

            out_dur = seg_len / max(clip.speed, 0.25)
            clip_durations.append(out_dur)

            vf_chain: List[str] = [
                "setpts=PTS-STARTPTS",
            ]
            if abs(clip.speed - 1.0) > 0.01:
                vf_chain.append(f"setpts=PTS/{clip.speed:.3f}")

            if clip.crop:
                cw = max(16, int(clip.crop.get("w", target_w)))
                ch = max(16, int(clip.crop.get("h", target_h)))
                cx = max(0, int(clip.crop.get("x", 0)))
                cy = max(0, int(clip.crop.get("y", 0)))
                vf_chain.append(f"crop={cw}:{ch}:{cx}:{cy}")

            src_probe = source_probes.get(clip.source_path, {})
            src_w = int(src_probe.get("width") or 0)
            src_h = int(src_probe.get("height") or 0)
            if not clip.crop and src_w > src_h and (target_h > target_w or abs(target_w - target_h) < 40):
                # Vertical / square export from widescreen source: full-bleed center/upper crop (matches Canvas object-cover)
                vf_chain.append(
                    f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                    f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})*0.35,setsar=1,fps={int(fps)},format=yuv420p"
                )
            else:
                vf_chain.append(
                    f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                    f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={int(fps)},format=yuv420p"
                )

            # Kinetic Zoom-In / Zoom-Out motion effects without slow zoompan filter
            y_crop_bias = "0.35" if target_h > target_w else "0.42"
            z_expr = ""
            if clip.zoom_effect == "subtle":
                z_expr = f"1+0.10*min(1\\,t/{max(out_dur, 0.2):.3f})"
            elif clip.zoom_effect == "punch_in":
                z_expr = f"1+0.24*(1-pow(max(0\\,1-t/0.24)\\,2))+0.04*min(1\\,t/{max(out_dur, 0.2):.3f})"
            elif clip.zoom_effect == "zoom_out":
                z_expr = "1+0.26*pow(max(0\\,1-t/0.26)\\,2)"
            elif clip.zoom_effect == "slow_push":
                z_expr = f"1+0.18*min(1\\,t/{max(out_dur, 0.2):.3f})"
            if z_expr:
                vf_chain.append(
                    f"scale=w='trunc(({target_w}*({z_expr}))/2)*2':h='trunc(({target_h}*({z_expr}))/2)*2':eval=frame:flags=bilinear,"
                    f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})*{y_crop_bias}"
                )

            # Color grading + LUT + blur + glow + cinema vignette / sharpen / grain / shake
            col = clip.color or {}
            b = float(col.get("brightness", 0.0))
            ct = float(col.get("contrast", 1.0))
            sat = float(col.get("saturation", 1.0))
            gam = float(col.get("gamma", 1.0))
            if any(abs(x - d) > 0.01 for x, d in [(b, 0.0), (ct, 1.0), (sat, 1.0), (gam, 1.0)]):
                vf_chain.append(f"eq=brightness={b:.2f}:contrast={ct:.2f}:saturation={sat:.2f}:gamma={gam:.2f}")
            lut_expr = LUT_FILTERS.get(clip.lut_preset, "")
            if lut_expr:
                vf_chain.append(lut_expr)
            blur_val = float(col.get("blur", 0.0))
            if blur_val > 0.1:
                vf_chain.append(f"gblur=sigma={min(blur_val, 20.0):.1f}")
            sharpen_val = max(float(col.get("sharpen", 0.0)), float(col.get("glow", 0.0)))
            if sharpen_val > 0.08:
                vf_chain.append(f"unsharp=5:5:{min(sharpen_val, 1.6):.2f}:5:5:0.0")
            vig_val = float(col.get("vignette", 0.0))
            if vig_val > 0.05:
                # Angle PI/5 gives gentle cinema edge falloff; scale slightly with strength
                ang = 0.35 + min(1.0, vig_val) * 0.35
                vf_chain.append(f"vignette=angle={ang:.2f}")
            grain_val = float(col.get("grain", 0.0))
            if grain_val > 0.5:
                vf_chain.append(f"noise=alls={min(grain_val, 20.0):.1f}:allf=t")
            shake_val = float(col.get("shake", 0.0))
            if shake_val > 0.08:
                amp = max(2, min(14, int(round(shake_val * 10))))
                vf_chain.append(
                    f"crop=w='iw*0.94':h='ih*0.94':x='(iw-ow)/2+{amp}*sin(n*0.65)':y='(ih-oh)/2+{max(2, amp - 2)}*cos(n*0.85)',scale={target_w}:{target_h}:flags=fast_bilinear"
                )

            # zoompan / crop-scale can override SAR or timebase; lock exact segment duration before concat/xfade
            vf_chain.append(f"setsar=1,fps={int(fps)},trim=duration={out_dur:.3f},setpts=PTS-STARTPTS,settb=AVTB,format=yuv420p")

            v_lbl = f"vseg{i}"
            filter_parts.append(f"[{idx}:v]{','.join(vf_chain)}[{v_lbl}]")
            v_labels.append(v_lbl)

            # Audio chain locked to exact out_dur via apad+atrim so xfade & acrossfade never drift
            has_aud = source_probes.get(clip.source_path, {}).get("has_audio", False)
            a_lbl = f"aseg{i}"
            if has_aud:
                af_chain = [
                    "asetpts=PTS-STARTPTS",
                    "aformat=sample_rates=48000:channel_layouts=stereo",
                ]
                # atempo supports 0.5..2.0 per stage
                sp = clip.speed
                while sp > 2.0:
                    af_chain.append("atempo=2.0")
                    sp /= 2.0
                while sp < 0.5:
                    af_chain.append("atempo=0.5")
                    sp /= 0.5
                if abs(sp - 1.0) > 0.01:
                    af_chain.append(f"atempo={sp:.3f}")
                if abs(clip.volume - 1.0) > 0.01:
                    af_chain.append(f"volume={clip.volume:.2f}")
                af_chain.extend([f"apad=whole_dur={out_dur:.3f}", f"atrim=duration={out_dur:.3f}", "asetpts=PTS-STARTPTS"])
                filter_parts.append(f"[{idx}:a]{','.join(af_chain)}[{a_lbl}]")
            else:
                filter_parts.append(f"anullsrc=r=48000:cl=stereo:d={out_dur:.3f}[{a_lbl}]")
            a_labels.append(a_lbl)

    # Concatenate or xfade main clips
    if len(v_labels) == 1:
        cur_v = v_labels[0]
        cur_a = a_labels[0]
        total_duration = clip_durations[0]
    else:
        cur_v = v_labels[0]
        cur_a = a_labels[0]
        acc_dur = clip_durations[0]
        for idx in range(1, len(v_labels)):
            next_v = v_labels[idx]
            next_a = a_labels[idx]
            clip_obj = main_clips[idx]
            trans = clip_obj.transition_in
            td = min(clip_obj.transition_duration, max(0.1, min(acc_dur, clip_durations[idx]) * 0.4))
            out_v = f"vx{idx}"
            out_a = f"ax{idx}"
            if trans != "none" and td >= 0.1:
                xf_name = XFADE_TRANSITION_MAP.get(trans, "fade")
                offset = max(0.05, acc_dur - td)
                filter_parts.append(f"[{cur_v}][{next_v}]xfade=transition={xf_name}:duration={td:.2f}:offset={offset:.2f}[{out_v}]")
                filter_parts.append(f"[{cur_a}][{next_a}]acrossfade=d={td:.2f}[{out_a}]")
                acc_dur = acc_dur + clip_durations[idx] - td
            else:
                filter_parts.append(f"[{cur_v}][{next_v}]concat=n=2:v=1:a=0[{out_v}]")
                filter_parts.append(f"[{cur_a}][{next_a}]concat=n=2:v=0:a=1[{out_a}]")
                acc_dur += clip_durations[idx]
            cur_v = out_v
            cur_a = out_a
        total_duration = acc_dur

    # B-Roll / PIP Images & Videos / Stickers / Logos / Motion Graphics (v2..v5)
    for b_idx, bclip in enumerate(overlay_clips):
        bp = Path(bclip.source_path)
        if not bp.exists():
            continue
        dur_b = max(0.25, (bclip.source_end - bclip.source_start) / max(bclip.speed, 0.25))
        t0 = max(0.0, bclip.timeline_start)
        t1 = t0 + dur_b
        is_img = bp.suffix.lower() in SUPPORTED_IMAGE_EXTS
        input_args.extend(["-i", str(bp)])
        in_i = input_idx
        input_idx += 1
        b_lbl = f"broll{b_idx}"
        out_v = f"vov{b_idx}"

        ov_style = bclip.overlay_style or {}
        ov_legacy = bclip.text_overlay or {}
        has_rich_pip = bool(ov_style) or float(ov_legacy.get("overlay_w_ratio") or 0.0) > 0.0
        pip_layout = str(ov_style.get("pip_layout") or ("pip" if has_rich_pip else "fullscreen"))

        if is_img or (has_rich_pip and pip_layout != "fullscreen"):
            w_ratio = float(ov_style.get("scale") or ov_legacy.get("overlay_w_ratio") or (1.0 if pip_layout == "fullscreen" else 0.28))
            if pip_layout == "split_screen" or pip_layout == "before_after":
                sw = max(120, int(round(target_w * 0.46)) // 2 * 2)
                scale_expr = f"scale={sw}:-2"
                base_x = int(round(target_w * (0.52 if pip_layout == "before_after" else 0.03)))
                base_y = int(round(target_h * 0.24))
                ox = str(base_x)
                oy = str(base_y)
            elif pip_layout == "fullscreen" and not has_rich_pip:
                scale_expr = f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease"
                ox = str(ov_legacy.get("overlay_x") or "(W-w)/2")
                oy = str(ov_legacy.get("overlay_y") or "(H-h)/2")
            else:
                sw = max(72, int(round(target_w * min(0.92, max(0.08, w_ratio)))) // 2 * 2)
                scale_expr = f"scale={sw}:-2"
                if "overlay_x" in ov_legacy:
                    ox = str(ov_legacy["overlay_x"])
                    oy = str(ov_legacy["overlay_y"])
                else:
                    nx = float(ov_style.get("x", 0.7))
                    ny = float(ov_style.get("y", 0.1))
                    px = int(round(target_w * nx))
                    py = int(round(target_h * ny))
                    anim_in = str(ov_style.get("animation_in") or "fade")
                    anim_dur = max(0.15, min(0.8, float(ov_style.get("fade_in") or 0.25)))
                    if anim_in == "slide_left":
                        ox = f"min(W-w-8,max(8,{px}+(W-{px})*max(0,1-(t-{t0:.2f})/{anim_dur:.2f})))"
                        oy = f"min(H-h-8,max(8,{py}))"
                    elif anim_in == "slide_right":
                        ox = f"min(W-w-8,max(8,{px}-({px}+w)*max(0,1-(t-{t0:.2f})/{anim_dur:.2f})))"
                        oy = f"min(H-h-8,max(8,{py}))"
                    elif anim_in in ("slide_up", "pop"):
                        ox = f"min(W-w-8,max(8,{px}))"
                        oy = f"min(H-h-8,max(8,{py}+28*max(0,1-(t-{t0:.2f})/{anim_dur:.2f})))"
                    else:
                        ox = f"min(W-w-8,max(8,{px}))"
                        oy = f"min(H-h-8,max(8,{py}))"

            fade_in_d = max(0.05, min(1.5, float(ov_style.get("fade_in") or 0.18)))
            fade_out_d = max(0.05, min(1.5, float(ov_style.get("fade_out") or 0.18)))
            fade_out_st = max(0.0, dur_b - fade_out_d)
            opacity_val = max(0.05, min(1.0, float(ov_style.get("opacity", 1.0))))
            rot_deg = float(ov_style.get("rotation", 0.0) or 0.0)

            ov_filters: List[str] = []
            if is_img:
                ov_filters.extend([
                    scale_expr,
                    "format=rgba",
                    f"loop=loop=-1:size=1:start=0,setpts=N/({int(fps)}*TB),trim=duration={dur_b:.3f}",
                ])
            else:
                ov_filters.extend([
                    f"trim=start={bclip.source_start:.3f}:end={bclip.source_end:.3f}",
                    "setpts=PTS-STARTPTS",
                    f"fps={int(fps)}",
                    scale_expr,
                    "format=rgba",
                ])

            if abs(rot_deg) > 1.0:
                rad = rot_deg * math.pi / 180.0
                ov_filters.append(f"rotate={rad:.4f}:c=none:ow='rotw({rad:.4f})':oh='roth({rad:.4f})'")
            if opacity_val < 0.99:
                ov_filters.append(f"colorchannelmixer=aa={opacity_val:.2f}")
            ov_filters.extend([
                f"fade=t=in:st=0:d={fade_in_d:.2f}:alpha=1",
                f"fade=t=out:st={fade_out_st:.2f}:d={fade_out_d:.2f}:alpha=1",
                f"setpts=PTS-STARTPTS+{t0:.3f}/TB",
            ])
            filter_parts.append(f"[{in_i}:v]{','.join(ov_filters)}[{b_lbl}]")
            filter_parts.append(
                f"[{cur_v}][{b_lbl}]overlay=x='{ox}':y='{oy}':enable='between(t,{t0:.2f},{t1:.2f})':shortest=1[{out_v}]"
            )
        else:
            # Full-screen B-Roll cutaway with aspect-safe pad + optional fade-in/out
            fade_d = min(0.45, dur_b * 0.2)
            filter_parts.append(
                f"[{in_i}:v]trim=start={bclip.source_start:.3f}:end={bclip.source_end:.3f},setpts=PTS-STARTPTS,"
                f"fps={int(fps)},scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,format=yuva420p,"
                f"fade=t=in:st=0:d={fade_d:.2f}:alpha=1,fade=t=out:st={max(0.0, dur_b - fade_d):.2f}:d={fade_d:.2f}:alpha=1,"
                f"setpts=PTS-STARTPTS+{t0:.3f}/TB[{b_lbl}]"
            )
            filter_parts.append(f"[{cur_v}][{b_lbl}]overlay=0:0:enable='between(t,{t0:.2f},{t1:.2f})':shortest=1[{out_v}]")
        cur_v = out_v

    # Animated Kinetic Text / Motion Titles (smooth slide-up + fade-in/out + bold shadow)
    fontfile_esc = get_default_fontfile_escaped()
    fontfile_opt = f"fontfile='{fontfile_esc}':" if fontfile_esc else ""
    for t_idx, tclip in enumerate(text_clips):
        ov = tclip.text_overlay or {}
        txt = _escape_drawtext(str(ov.get("text", tclip.label)))
        if not txt:
            continue
        t0 = max(0.0, tclip.timeline_start)
        t1 = t0 + max(0.5, tclip.source_end - tclip.source_start)
        fontsize = int(ov.get("font_size", max(38, int(target_h * 0.048))))
        color = str(ov.get("color", "#FFFFFF"))
        y_base = str(ov.get("y", "h*0.14"))
        out_v = f"vtxt{t_idx}"
        y_anim = f"({y_base})+22*max(0,1-(t-{t0:.2f})/0.22)"
        alpha_anim = f"if(lt(t,{t0:.2f}),0,if(lt(t,{t0 + 0.20:.2f}),(t-{t0:.2f})/0.20,if(gt(t,{max(t0, t1 - 0.18):.2f}),max(0,({t1:.2f}-t)/0.18),1)))"
        filter_parts.append(
            f"[{cur_v}]drawtext={fontfile_opt}text='{txt}':fontsize={fontsize}:fontcolor={color}:"
            f"shadowcolor=black@0.85:shadowx=3:shadowy=3:box=1:boxcolor=black@0.68:boxborderw=16:"
            f"x=(w-text_w)/2:y='{y_anim}':alpha='{alpha_anim}':enable='between(t,{t0:.2f},{t1:.2f})'[{out_v}]"
        )
        cur_v = out_v

    # Optional channel watermark from Brand Kit
    try:
        from ..db.database import get_db
        brand = get_db().get_setting("brand_kit", {}) or {}
        wm_handle = str(brand.get("channel_handle") or "").strip()
        if brand.get("watermark_enabled") and wm_handle:
            clean_wm = _escape_drawtext(wm_handle)
            out_wm = "vwm"
            filter_parts.append(
                f"[{cur_v}]drawtext={fontfile_opt}text='{clean_wm}':fontsize={max(20, int(target_h * 0.022))}:"
                f"fontcolor=#FFFFFF@0.80:box=1:boxcolor=#000000@0.42:boxborderw=8:"
                f"x='round(w*0.03)':y='round(h*0.03)':enable='gte(t,0.4)'[{out_wm}]"
            )
            cur_v = out_wm
    except Exception:
        pass

    # Burned-in ASS subtitles
    if req.burn_subtitles and subtitle_ass_path and subtitle_ass_path.exists():
        esc = escape_ffmpeg_filter_path(subtitle_ass_path)
        fdir = get_default_fontsdir_escaped()
        fdir_opt = f":fontsdir='{fdir}'" if fdir else ""
        out_v = "vsub"
        filter_parts.append(f"[{cur_v}]ass='{esc}'{fdir_opt}[{out_v}]")
        cur_v = out_v

    # Subtle optional portrait depth-of-field edge blur or vignette
    if float(getattr(timeline, "background_blur", 0.0) or 0.0) > 0.08:
        blur_sig = round(1.5 + min(1.0, float(timeline.background_blur)) * 4.5, 1)
        out_pblur = "vpblur"
        filter_parts.append(
            f"[{cur_v}]split=2[vsharp][vbg_src];"
            f"[vbg_src]boxblur={blur_sig}:2[vblurred];"
            f"[vblurred][vsharp]overlay=x=0:y=0:enable='0'[{out_pblur}_noop];"
            f"[vsharp]vignette=angle=0.45[{out_pblur}]"
        )
        # Keep faces crisp using gentle center-focused radial vignette framing without fake cutout artifacts
        filter_parts.pop()
        filter_parts.pop()
        out_pblur = "vpblur"
        filter_parts.append(f"[{cur_v}]vignette=angle={0.32 + min(0.45, float(timeline.background_blur) * 0.45):.2f}[{out_pblur}]")
        cur_v = out_pblur

    # Apply studio Voice FX to main dialogue track (cur_a) BEFORE mixing with ducked BGM / SFX
    if getattr(timeline, "voice_fx", None):
        vfx_chain = build_voice_fx_filters(timeline.voice_fx, include_loudnorm=False)
        if vfx_chain:
            out_va = "avoice_fx"
            filter_parts.append(f"[{cur_a}]aformat=sample_rates=48000:channel_layouts=stereo,{','.join(vfx_chain)}[{out_va}]")
            cur_a = out_va

    # Background music (auto-ducked under voice via sidechaincompress) & transition SFX (a2, a3_bgm, a4_vo)
    sfx_labels: List[str] = []
    bgm_duck_labels: List[str] = []
    bgm_noduck_labels: List[str] = []
    for m_idx, aclip in enumerate(audio_clips):
        ap = Path(aclip.source_path)
        if not ap.exists():
            continue
        afx = aclip.audio_fx or {}
        src_aud_dur = float(source_probes.get(aclip.source_path, {}).get("duration") or 0.0)
        is_bgm = (
            afx.get("category") == "bgm"
            or aclip.track_id.startswith("a3")
            or (aclip.source_end - aclip.source_start) >= 6.0
            or any(k in (aclip.label or "").lower() for k in ("bgm", "music", "ambient", "pad", "bed"))
        )
        is_looped_bgm = is_bgm and (
            aclip.duration < total_duration * 0.92
            or any(k in (aclip.label or "").lower() for k in ("bgm", "ambient", "pad", "loop"))
        )
        if is_looped_bgm:
            input_args.extend(["-stream_loop", "-1", "-i", str(ap)])
        else:
            input_args.extend(["-i", str(ap)])
        in_i = input_idx
        input_idx += 1
        m_lbl = f"mus{m_idx}"
        delay_ms = int(max(0.0, aclip.timeline_start) * 1000)

        raw_req_d = max(0.08, aclip.source_end - aclip.source_start)
        eff_sfx_d = min(raw_req_d, max(0.08, src_aud_dur - aclip.source_start)) if (src_aud_dur > 0.05 and not is_bgm) else raw_req_d
        default_fi = 0.8 if is_bgm else (min(0.008, eff_sfx_d * 0.08) if eff_sfx_d < 1.2 else 0.02)
        default_fo = 1.2 if is_bgm else (min(0.06, eff_sfx_d * 0.25) if eff_sfx_d < 1.2 else 0.12)
        fade_in_a = max(0.0, min(4.0, float(afx["fade_in"]) if afx.get("fade_in") is not None else default_fi))
        fade_out_a = max(0.0, min(4.0, float(afx["fade_out"]) if afx.get("fade_out") is not None else default_fo))
        if not is_bgm and fade_in_a + fade_out_a > eff_sfx_d * 0.85:
            scale_f = (eff_sfx_d * 0.85) / max(0.01, fade_in_a + fade_out_a)
            fade_in_a *= scale_f
            fade_out_a *= scale_f

        pan_val = max(-1.0, min(1.0, float(afx.get("pan") or 0.0)))
        pitch_st = max(-6.0, min(6.0, float(afx.get("pitch_semitones") or 0.0)))

        extra_af: List[str] = []
        if abs(pitch_st) > 0.15:
            ratio = 2.0 ** (pitch_st / 12.0)
            extra_af.append(f"asetrate=48000*{ratio:.4f},aresample=48000,atempo={1.0 / ratio:.4f}")
        if abs(pan_val) > 0.05:
            left_g = round(min(1.0, 1.0 - max(0.0, pan_val)), 2)
            right_g = round(min(1.0, 1.0 + min(0.0, pan_val)), 2)
            extra_af.append(f"pan=stereo|c0={left_g}*c0|c1={right_g}*c1")

        if is_bgm:
            max_span = max(0.5, total_duration - max(0.0, aclip.timeline_start))
            bgm_dur = max_span if is_looped_bgm else min(max_span, aclip.duration if aclip.duration > 1.0 else max_span)
            eff_fo = min(fade_out_a, max(0.1, bgm_dur * 0.25))
            fo_st = max(0.05, bgm_dur - eff_fo)
            chain = [
                "asetpts=PTS-STARTPTS",
                f"atrim=0:{bgm_dur:.3f}",
                "aformat=sample_rates=48000:channel_layouts=stereo",
                *extra_af,
                f"volume={min(aclip.volume, 0.60):.2f}",
                f"afade=t=in:st=0:d={min(fade_in_a, bgm_dur * 0.25):.2f}",
                f"afade=t=out:st={fo_st:.2f}:d={eff_fo:.2f}",
                f"adelay={delay_ms}:all=1",
            ]
            filter_parts.append(f"[{in_i}:a]{','.join(chain)}[{m_lbl}]")
            if afx.get("duck_dialogue", True):
                bgm_duck_labels.append(m_lbl)
            else:
                bgm_noduck_labels.append(m_lbl)
        else:
            clip_d = eff_sfx_d
            end_trim = round(aclip.source_start + clip_d, 3)
            fo_st = max(fade_in_a + 0.01, clip_d - fade_out_a)
            chain = [
                f"atrim=start={aclip.source_start:.3f}:end={end_trim:.3f}",
                "asetpts=PTS-STARTPTS",
                "aformat=sample_rates=48000:channel_layouts=stereo",
                *extra_af,
                f"volume={min(max(aclip.volume, 0.05), 1.45):.2f}",
                f"afade=t=in:st=0:d={fade_in_a:.3f}",
                f"afade=t=out:st={fo_st:.3f}:d={fade_out_a:.3f}",
                f"adelay={delay_ms}:all=1",
            ]
            filter_parts.append(f"[{in_i}:a]{','.join(chain)}[{m_lbl}]")
            sfx_labels.append(m_lbl)

    if bgm_duck_labels or bgm_noduck_labels or sfx_labels:
        mix_chain: List[str] = []
        if bgm_duck_labels:
            filter_parts.append(f"[{cur_a}]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[avoice][asc_key]")
            mix_chain.append("avoice")
            if len(bgm_duck_labels) == 1:
                bgm_sum = bgm_duck_labels[0]
            else:
                bjoined = "".join(f"[{b}]" for b in bgm_duck_labels)
                filter_parts.append(f"{bjoined}amix=inputs={len(bgm_duck_labels)}:duration=first:normalize=0[abgmsum]")
                bgm_sum = "abgmsum"
            filter_parts.append(
                f"[{bgm_sum}][asc_key]sidechaincompress=threshold=0.04:ratio=6:attack=20:release=260[abgmduck]"
            )
            mix_chain.append("abgmduck")
        else:
            mix_chain.append(cur_a)
        mix_chain.extend(bgm_noduck_labels)
        mix_chain.extend(sfx_labels)
        joined = "".join(f"[{m}]" for m in mix_chain)
        filter_parts.append(f"{joined}amix=inputs={len(mix_chain)}:duration=first:dropout_transition=0:normalize=0[amixed]")
        cur_a = "amixed"

    # Audio cleanup & loudness normalization (loudnorm upsamples internally to 192kHz; lock back to 48kHz stereo!)
    audio_post: List[str] = []
    if timeline.noise_reduction:
        audio_post.append("afftdn=nf=-25")
    if timeline.normalize_audio:
        audio_post.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    audio_post.append("aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo")
    filter_parts.append(f"[{cur_a}]{','.join(audio_post)}[afinal]")
    cur_a = "afinal"

    live_v_label: Optional[str] = None
    if live_frame_path is not None:
        live_frame_path.parent.mkdir(parents=True, exist_ok=True)
        scale_prev = (
            f"scale={min(640, target_w)}:-2:flags=fast_bilinear"
            if target_w >= target_h
            else f"scale=-2:{min(640, target_h)}:flags=fast_bilinear"
        )
        filter_parts.append(f"[{cur_v}]split=2[vout_enc][vout_prev_src]")
        filter_parts.append(f"[vout_prev_src]fps=12,{scale_prev}[vout_prev]")
        cur_v = "vout_enc"
        live_v_label = "vout_prev"

    filter_complex = ";".join(filter_parts)

    def _build_cmd(use_hw: bool) -> List[str]:
        enc_args = _select_video_encoder(req.codec, use_hw=use_hw)
        live_args: List[str] = []
        if live_frame_path is not None and live_v_label:
            live_args = [
                "-map",
                f"[{live_v_label}]",
                "-an",
                "-c:v",
                "mjpeg",
                "-q:v",
                "8",
                "-f",
                "image2",
                "-update",
                "1",
                str(live_frame_path),
            ]
        return (
            [ffmpeg_exe]
            + input_args
            + [
                "-filter_complex",
                filter_complex,
                "-map",
                f"[{cur_v}]",
                "-map",
                f"[{cur_a}]",
            ]
            + enc_args
            + [
                "-b:v",
                f"{req.video_bitrate_kbps}k",
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-b:a",
                f"{req.audio_bitrate_kbps}k",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            + live_args
        )

    t_start = time.monotonic()
    used_hw = False
    base_pct_run = 45.0 if batch_temp_dir else 0.0
    span_pct_run = 54.0 if batch_temp_dir else 99.0
    try:
        cmd = _build_cmd(req.use_hardware_accel)
        used_hw = "libx264" not in cmd and "libx265" not in cmd
        _run_ffmpeg_with_progress(
            cmd, total_duration, progress_cb=progress_cb, cancel_event=cancel_event, eta_cb=eta_cb,
            base_pct=base_pct_run, span_pct=span_pct_run,
        )
    except Exception as exc:
        if req.use_hardware_accel and not isinstance(exc, InterruptedError):
            if progress_cb:
                progress_cb(max(5.0, base_pct_run), "Hardware encoder unavailable, falling back to CPU encoding...")
            cmd = _build_cmd(False)
            used_hw = False
            _run_ffmpeg_with_progress(
                cmd, total_duration, progress_cb=progress_cb, cancel_event=cancel_event, eta_cb=eta_cb,
                base_pct=base_pct_run, span_pct=span_pct_run,
            )
        else:
            raise
    finally:
        if batch_temp_dir and batch_temp_dir.exists():
            shutil.rmtree(batch_temp_dir, ignore_errors=True)

    elapsed = round(time.monotonic() - t_start, 2)
    return {
        "output_path": str(out_path),
        "width": target_w,
        "height": target_h,
        "fps": fps,
        "codec": req.codec,
        "hardware_accelerated": used_hw,
        "elapsed_seconds": elapsed,
        "duration_seconds": round(total_duration, 2),
        "upscaled_source_warning": (
            f"Target ({target_w}x{target_h}) exceeds source ({source_max_w}x{source_max_h}); "
            "scaling fits target frame size and does not restore missing source detail."
            if upscaled_warning
            else None
        ),
    }


def render_quick_webm_preview(
    timeline: TimelineState,
    out_path: Path,
    subtitle_ass_path: Optional[Path] = None,
    max_duration_sec: float = 20.0,
) -> Dict[str, Any]:
    """Render a fast 480p WebM preview of the edited timeline (for instant NLE playback of LUTs/titles/cuts)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Trim timeline clips into a temporary RenderRequest-like fast pass capped at max_duration_sec
    clipped: List[TimelineClip] = []
    acc = 0.0
    for c in sorted([x for x in timeline.clips if x.clip_type == "video"], key=lambda x: x.timeline_start):
        if acc >= max_duration_sec:
            break
        dur = min(c.duration, max_duration_sec - acc)
        clipped.append(
            c.model_copy(
                update={
                    "source_end": round(c.source_start + dur * max(c.speed, 0.25), 3),
                    "timeline_start": round(acc, 3),
                }
            )
        )
        acc += dur
    if not clipped:
        raise ValueError("Timeline has no video clips to preview.")
    other = [x for x in timeline.clips if x.clip_type != "video" and x.timeline_start < max_duration_sec]
    preview_tl = timeline.model_copy(update={"clips": clipped + other})
    tmp_mp4 = out_path.with_suffix(".tmp.mp4")
    is_vert = timeline.height > timeline.width
    req = RenderRequest(
        project_id="preview",
        resolution="shorts_1080p" if is_vert else "1080p",
        fps=30,
        codec="h264",
        video_bitrate_kbps=2500,
        audio_bitrate_kbps=128,
        use_hardware_accel=True,
        burn_subtitles=True,
    )
    t0 = time.monotonic()
    render_timeline(preview_tl, req, tmp_mp4, subtitle_ass_path=subtitle_ass_path)
    # Transcode fast WebM VP8 so PySide6 QtWebEngine AND all browsers play it smoothly
    scale_arg = "scale=-2:640" if is_vert else "scale=640:-2"
    cmd = [
        get_ffmpeg_exe(),
        "-y",
        "-i",
        str(tmp_mp4),
        "-vf",
        scale_arg,
        "-c:v",
        "libvpx",
        "-deadline",
        "realtime",
        "-cpu-used",
        "12",
        "-threads",
        "8",
        "-b:v",
        "800k",
        "-c:a",
        "libopus",
        "-b:a",
        "64k",
        str(out_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    tmp_mp4.unlink(missing_ok=True)
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"Preview transcode failed: {(proc.stderr or '')[-300:]}")
    return {"preview_path": str(out_path), "duration_seconds": round(acc, 2), "elapsed_seconds": round(time.monotonic() - t0, 2)}
