from __future__ import annotations

import math
import mimetypes
import re
import shutil
import tempfile
import uuid
import wave
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field

from ..config import (
    DEFAULT_STORAGE_ROOT,
    DIRECTOR_SUPPORTED_EXTS,
    SUPPORTED_AUDIO_EXTS,
    SUPPORTED_IMAGE_EXTS,
    SUPPORTED_VECTOR_EXTS,
    SUPPORTED_VIDEO_EXTS,
    ensure_storage_layout,
    safe_resolve_under,
)
from ..db.database import Database, get_db, utc_now_iso
from .ffmpeg_engine import create_contact_sheet, extract_audio_wav
from .gemini_service import GeminiService
from .ollama_service import OllamaService
from .storage import probe_media

CATEGORY_VALID_KINDS: Dict[str, set[str]] = {
    "sound_effect": {"audio"},
    "bgm": {"audio"},
    "broll_video": {"video"},
    "pip_media": {"image", "video", "vector"},
    "overlay_sticker": {"image", "video", "vector"},
    "logo_brand": {"image", "vector"},
    "reference_visual": {"image", "video", "vector"},
}

FORBIDDEN_SVG_TAGS = {"script", "foreignobject", "iframe", "object", "embed"}


class AssetSemanticTagResponse(BaseModel):
    description: str = Field(..., max_length=320)
    tags: List[str] = Field(default_factory=list)
    visual_subject: str = ""
    mood: str = ""


def _clean_tokens(text: str) -> List[str]:
    parts = re.split(r"[^a-zA-Z0-9]+", (text or "").lower())
    stop = {"final", "copy", "asset", "file", "new", "edit", "trimmed", "v1", "v2", "temp", "tmp"}
    seen: List[str] = []
    for p in parts:
        if len(p) >= 2 and not p.isdigit() and p not in stop and p not in seen:
            seen.append(p)
    return seen[:12]


def classify_extension_kind(ext: str) -> str:
    e = ext.lower()
    if e in SUPPORTED_AUDIO_EXTS:
        return "audio"
    if e in SUPPORTED_VIDEO_EXTS:
        return "video"
    if e in SUPPORTED_IMAGE_EXTS:
        return "image"
    if e in SUPPORTED_VECTOR_EXTS:
        return "vector"
    raise ValueError(f"Unsupported file format '{ext}'. Supported: {', '.join(sorted(DIRECTOR_SUPPORTED_EXTS))}")


def validate_asset_for_category(ext: str, category: str) -> str:
    kind = classify_extension_kind(ext)
    allowed = CATEGORY_VALID_KINDS.get(category)
    if not allowed or kind not in allowed:
        raise ValueError(
            f"Format '{ext}' ({kind}) is not valid for category '{category}'. Allowed kinds: {', '.join(sorted(allowed or []))}"
        )
    return kind


def validate_safe_svg(svg_path: Path) -> Tuple[int, int]:
    """Parse and sanitize an SVG file; reject scripts/external references before rasterization."""
    raw = svg_path.read_text(encoding="utf-8", errors="replace")
    lower = raw.lower()
    if "<!doctype" in lower or "<!entity" in lower:
        raise ValueError("SVG DOCTYPE/ENTITY declarations are blocked for security.")
    if "javascript:" in lower:
        raise ValueError("Unsafe javascript: URI detected inside SVG.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid SVG XML: {exc}") from exc

    local_root = root.tag.split("}")[-1].lower()
    if local_root != "svg":
        raise ValueError("SVG root element must be <svg>.")

    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag in FORBIDDEN_SVG_TAGS:
            raise ValueError(f"Forbidden SVG element <{tag}> blocked for safety.")
        for attr_k, attr_v in elem.attrib.items():
            ak = attr_k.split("}")[-1].lower()
            av = str(attr_v or "").strip().lower()
            if ak.startswith("on"):
                raise ValueError(f"Inline SVG event handler '{ak}' is blocked.")
            if ak in ("href", "xlink:href", "src") and (av.startswith("http://") or av.startswith("https://") or av.startswith("file:")):
                raise ValueError(f"External SVG resource '{attr_k}={av[:40]}' is blocked.")

    def _parse_len(val: Optional[str], fallback: int = 512) -> int:
        if not val:
            return fallback
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)", val)
        return max(32, min(4096, int(round(float(m.group(1)))))) if m else fallback

    w = _parse_len(root.attrib.get("width"), 0)
    h = _parse_len(root.attrib.get("height"), 0)
    if (w == 0 or h == 0) and "viewBox" in root.attrib:
        vb = [p for p in re.split(r"[\s,]+", root.attrib["viewBox"].strip()) if p]
        if len(vb) == 4:
            try:
                w = max(64, int(round(float(vb[2]))))
                h = max(64, int(round(float(vb[3]))))
            except ValueError:
                pass
    return (w or 512, h or 512)


def rasterize_svg_to_png(svg_path: Path, png_out: Path, target_size: Tuple[int, int] = (512, 512)) -> Path:
    """Rasterize a validated safe SVG into a transparent RGBA PNG for preview and FFmpeg compositing."""
    w, h = validate_safe_svg(svg_path)
    out_w = max(128, min(1024, target_size[0] or w))
    out_h = max(128, min(1024, max(128, int(round(out_w * (h / max(w, 1)))))))
    png_out.parent.mkdir(parents=True, exist_ok=True)

    # Prefer QtSvg if installed in the desktop runtime
    try:
        from PySide6.QtCore import QByteArray, QSize, Qt
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(QByteArray(svg_path.read_bytes()))
        if renderer.isValid():
            img = QImage(QSize(out_w, out_h), QImage.Format.Format_RGBA8888)
            img.fill(Qt.GlobalColor.transparent)
            painter = QPainter(img)
            renderer.render(painter)
            painter.end()
            if img.save(str(png_out), "PNG"):
                return png_out
    except Exception:
        pass

    # Pure Pillow vector fallback (transparent background + parsed basic shapes)
    root = ET.fromstring(svg_path.read_text(encoding="utf-8", errors="replace"))
    vb = [0.0, 0.0, float(w), float(h)]
    if "viewBox" in root.attrib:
        parts = [p for p in re.split(r"[\s,]+", root.attrib["viewBox"].strip()) if p]
        if len(parts) == 4:
            try:
                vb = [float(x) for x in parts]
            except ValueError:
                pass
    vx, vy, vw, vh = vb[0], vb[1], max(1.0, vb[2]), max(1.0, vb[3])
    sx = out_w / vw
    sy = out_h / vh

    canvas = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    def _parse_color(raw: Optional[str], default: Optional[Tuple[int, int, int, int]]) -> Optional[Tuple[int, int, int, int]]:
        if not raw:
            return default
        s = raw.strip().lower()
        if s == "none":
            return None
        if s.startswith("#"):
            hx = s[1:]
            if len(hx) == 3:
                hx = "".join(ch * 2 for ch in hx)
            if len(hx) == 6:
                return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), 255)
            if len(hx) == 8:
                return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), int(hx[6:8], 16))
        named = {
            "white": (255, 255, 255, 255),
            "black": (15, 23, 42, 255),
            "red": (239, 68, 68, 255),
            "yellow": (245, 158, 11, 255),
            "amber": (245, 158, 11, 255),
            "green": (34, 197, 94, 255),
            "blue": (59, 130, 246, 255),
            "cyan": (6, 182, 212, 255),
        }
        return named.get(s, default)

    drawn = 0
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        fill = _parse_color(elem.attrib.get("fill"), (245, 158, 11, 240))
        stroke = _parse_color(elem.attrib.get("stroke"), None)
        sw = max(1, int(round(float(elem.attrib.get("stroke-width", "2") or 2) * min(sx, sy))))
        try:
            if tag == "rect":
                rx = (float(elem.attrib.get("x", 0)) - vx) * sx
                ry = (float(elem.attrib.get("y", 0)) - vy) * sy
                rw = float(elem.attrib.get("width", vw)) * sx
                rh = float(elem.attrib.get("height", vh)) * sy
                draw.rounded_rectangle([rx, ry, rx + rw, ry + rh], radius=max(2, int(float(elem.attrib.get("rx", 8)) * min(sx, sy))), fill=fill, outline=stroke, width=sw)
                drawn += 1
            elif tag == "circle":
                cx = (float(elem.attrib.get("cx", vw / 2)) - vx) * sx
                cy = (float(elem.attrib.get("cy", vh / 2)) - vy) * sy
                r = float(elem.attrib.get("r", min(vw, vh) / 3)) * min(sx, sy)
                draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill, outline=stroke, width=sw)
                drawn += 1
            elif tag == "ellipse":
                cx = (float(elem.attrib.get("cx", vw / 2)) - vx) * sx
                cy = (float(elem.attrib.get("cy", vh / 2)) - vy) * sy
                rx = float(elem.attrib.get("rx", vw / 3)) * sx
                ry = float(elem.attrib.get("ry", vh / 3)) * sy
                draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=fill, outline=stroke, width=sw)
                drawn += 1
            elif tag in ("polygon", "polyline"):
                nums = [float(n) for n in re.findall(r"-?[0-9]+(?:\.[0-9]+)?", elem.attrib.get("points", ""))]
                pts = [((nums[i] - vx) * sx, (nums[i + 1] - vy) * sy) for i in range(0, len(nums) - 1, 2)]
                if len(pts) >= 2:
                    if tag == "polygon" and len(pts) >= 3:
                        draw.polygon(pts, fill=fill, outline=stroke)
                    else:
                        draw.line(pts, fill=stroke or fill or (245, 158, 11, 255), width=max(3, sw))
                    drawn += 1
            elif tag == "line":
                x1 = (float(elem.attrib.get("x1", 0)) - vx) * sx
                y1 = (float(elem.attrib.get("y1", 0)) - vy) * sy
                x2 = (float(elem.attrib.get("x2", vw)) - vx) * sx
                y2 = (float(elem.attrib.get("y2", vh)) - vy) * sy
                draw.line([(x1, y1), (x2, y2)], fill=stroke or fill or (245, 158, 11, 255), width=max(4, sw))
                drawn += 1
            elif tag == "path" and elem.attrib.get("d"):
                # Parse M/L numeric coordinate pairs cleanly as polygonal silhouette
                nums = [float(n) for n in re.findall(r"-?[0-9]+(?:\.[0-9]+)?", elem.attrib["d"])]
                pts = [((nums[i] - vx) * sx, (nums[i + 1] - vy) * sy) for i in range(0, len(nums) - 1, 2)]
                if len(pts) >= 3:
                    draw.polygon(pts, fill=fill, outline=stroke)
                    drawn += 1
        except Exception:
            continue

    if drawn == 0:
        # Crisp minimal vector badge fallback when custom SVG path syntax has relative arcs
        draw.rounded_rectangle([out_w * 0.12, out_h * 0.12, out_w * 0.88, out_h * 0.88], radius=28, fill=(245, 158, 11, 210), outline=(255, 255, 255, 235), width=6)

    canvas.save(png_out, format="PNG")
    return png_out


def _read_mono_pcm(media_path: Path, sample_rate: int = 16000) -> Tuple[np.ndarray, int, float]:
    """Decode audio stream to normalized float32 mono PCM array using FFmpeg."""
    with tempfile.TemporaryDirectory(prefix="dir_aud_") as tmp_dir:
        wav_path = Path(tmp_dir) / "pcm.wav"
        extract_audio_wav(media_path, wav_path, sample_rate=sample_rate)
        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
            sr = wf.getframerate()
        arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        dur = float(len(arr) / max(sr, 1))
        return arr, sr, dur


def _analyze_sfx_audio(file_path: Path, filename: str, probe: Dict[str, Any]) -> Dict[str, Any]:
    samples, sr, pcm_dur = _read_mono_pcm(file_path, sample_rate=16000)
    dur = float(probe.get("duration") or pcm_dur or 0.0)
    if len(samples) < 64:
        return {
            "kind": "audio",
            "sfx_purpose": "short_effect",
            "peak_db": -30.0,
            "rms_db": -40.0,
            "suggested_volume": 0.65,
            "recommended_fade_in": 0.02,
            "recommended_fade_out": 0.12,
            "tags": _clean_tokens(filename) + ["sfx"],
            "description": f"Custom sound effect ({dur:.2f}s)",
        }

    abs_s = np.abs(samples)
    peak = float(np.max(abs_s))
    rms = float(np.sqrt(np.mean(samples * samples)))
    peak_db = round(20.0 * math.log10(max(peak, 1e-6)), 2)
    rms_db = round(20.0 * math.log10(max(rms, 1e-6)), 2)
    crest = round(peak / max(rms, 1e-5), 2)

    # Envelope analysis in 20ms hops
    hop = max(1, int(sr * 0.02))
    trimmed = abs_s[: (len(abs_s) // hop) * hop]
    env = np.mean(trimmed.reshape(-1, hop), axis=1) if len(trimmed) >= hop else np.array([peak])
    peak_idx = int(np.argmax(env))
    peak_pos_ratio = peak_idx / max(len(env) - 1, 1)

    # Spectral centroid (bright click/typing vs deep sub/impact)
    fft_slice = samples[: min(len(samples), sr * 3)]
    spec = np.abs(np.fft.rfft(fft_slice))
    freqs = np.fft.rfftfreq(len(fft_slice), d=1.0 / sr)
    centroid_hz = float(np.sum(freqs * spec) / max(float(np.sum(spec)), 1e-6))

    # Multi-burst detection (typing/notification vs single hit)
    bursts = 0
    above = env > (float(np.max(env)) * 0.35)
    for i in range(len(above)):
        if above[i] and (i == 0 or not above[i - 1]):
            bursts += 1

    name_lower = filename.lower()
    if any(k in name_lower for k in ("whoosh", "swoosh", "swipe", "whip")):
        sfx_type = "whoosh"
    elif any(k in name_lower for k in ("riser", "build", "swell")):
        sfx_type = "riser"
    elif any(k in name_lower for k in ("impact", "boom", "hit", "slam", "thud", "bass")):
        sfx_type = "impact"
    elif any(k in name_lower for k in ("pop", "bubble")):
        sfx_type = "pop"
    elif any(k in name_lower for k in ("click", "tap", "button", "switch")):
        sfx_type = "click"
    elif any(k in name_lower for k in ("type", "typing", "keyboard")):
        sfx_type = "typing"
    elif any(k in name_lower for k in ("notify", "bell", "chime", "ding", "alert")):
        sfx_type = "notification"
    elif any(k in name_lower for k in ("ambient", "room", "wind", "rain", "pad")):
        sfx_type = "ambient"
    else:
        # Pure signal classification
        if dur >= 4.0 and crest < 4.5:
            sfx_type = "ambient"
        elif peak_pos_ratio >= 0.65 and dur >= 0.8:
            sfx_type = "riser"
        elif crest >= 6.5 and centroid_hz < 1200:
            sfx_type = "impact"
        elif dur <= 0.45 and centroid_hz > 1900 and bursts <= 2:
            sfx_type = "pop" if peak_pos_ratio < 0.35 else "click"
        elif bursts >= 4 and dur >= 0.6:
            sfx_type = "typing"
        elif 0.3 <= dur <= 1.8 and 0.25 <= peak_pos_ratio <= 0.72:
            sfx_type = "whoosh"
        else:
            sfx_type = "transition_sfx"

    fade_in = 0.01 if sfx_type in ("impact", "pop", "click") else (0.18 if sfx_type in ("riser", "ambient") else 0.06)
    fade_out = 0.28 if sfx_type in ("impact", "notification", "ambient") else 0.08
    # Auto-calibrate gain target around -14 dBFS peak so SFX adds punch without masking speech
    suggested_vol = round(max(0.28, min(0.85, 0.58 * (10 ** ((-6.0 - max(peak_db, -30.0)) / 40.0)))), 2)
    auto_tags = list(dict.fromkeys([sfx_type, "sfx", "sound_effect"] + _clean_tokens(filename)))

    return {
        "kind": "audio",
        "sfx_purpose": sfx_type,
        "duration": round(dur, 3),
        "peak_db": peak_db,
        "rms_db": rms_db,
        "crest_factor": crest,
        "spectral_centroid_hz": round(centroid_hz, 1),
        "burst_count": bursts,
        "peak_position_ratio": round(peak_pos_ratio, 2),
        "suggested_volume": suggested_vol,
        "recommended_fade_in": fade_in,
        "recommended_fade_out": fade_out,
        "tags": auto_tags,
        "description": f"{sfx_type.replace('_', ' ').title()} sound effect ({dur:.2f}s, {peak_db:.1f} dBFS peak)",
    }


def _analyze_bgm_audio(file_path: Path, filename: str, probe: Dict[str, Any]) -> Dict[str, Any]:
    samples, sr, pcm_dur = _read_mono_pcm(file_path, sample_rate=16000)
    dur = float(probe.get("duration") or pcm_dur or 0.0)
    if len(samples) < sr:
        return {
            "kind": "audio",
            "mood": "calm_ambient",
            "energy": 0.4,
            "bpm_estimate": 96.0,
            "rms_db": -20.0,
            "peak_db": -6.0,
            "suggested_volume": 0.16,
            "tags": _clean_tokens(filename) + ["bgm", "music"],
            "description": f"Background music track ({dur:.1f}s)",
        }

    abs_s = np.abs(samples)
    peak_db = round(20.0 * math.log10(max(float(np.max(abs_s)), 1e-6)), 2)
    rms = float(np.sqrt(np.mean(samples * samples)))
    rms_db = round(20.0 * math.log10(max(rms, 1e-6)), 2)

    # Energy envelope @ 20ms resolution on first 45s for tempo/energy estimation
    win = samples[: min(len(samples), sr * 45)]
    hop = int(sr * 0.02)
    n_frames = len(win) // hop
    env = np.sqrt(np.mean((win[: n_frames * hop].reshape(n_frames, hop)) ** 2, axis=1)) if n_frames > 10 else np.array([rms])
    flux = np.maximum(0.0, np.diff(env, prepend=env[0]))
    bpm = 100.0
    if len(flux) > 80:
        ac = np.correlate(flux - np.mean(flux), flux - np.mean(flux), mode="full")[len(flux) - 1 :]
        min_lag = max(1, int((60.0 / 165.0) / 0.02))
        max_lag = min(len(ac) - 1, int((60.0 / 68.0) / 0.02))
        if max_lag > min_lag:
            best_lag = int(np.argmax(ac[min_lag : max_lag + 1]) + min_lag)
            bpm = round(60.0 / max(best_lag * 0.02, 0.05), 1)

    energy_norm = round(min(1.0, max(0.1, (rms_db + 34.0) / 24.0)), 2)
    name_l = filename.lower()
    if any(k in name_l for k in ("epic", "cinematic", "trailer", "drama")):
        mood = "cinematic"
    elif any(k in name_l for k in ("chill", "lofi", "calm", "soft", "ambient")):
        mood = "calm_ambient"
    elif any(k in name_l for k in ("corp", "tech", "clean", "business", "finance")):
        mood = "focused_corporate"
    elif bpm >= 118 and energy_norm >= 0.55:
        mood = "energetic_drive"
    elif energy_norm <= 0.42:
        mood = "calm_ambient"
    else:
        mood = "uplifting"

    auto_tags = list(dict.fromkeys([mood, "bgm", "music", f"{int(bpm)}bpm"] + _clean_tokens(filename)))
    return {
        "kind": "audio",
        "mood": mood,
        "energy": energy_norm,
        "bpm_estimate": bpm,
        "rms_db": rms_db,
        "peak_db": peak_db,
        "suggested_volume": 0.16 if energy_norm >= 0.55 else 0.2,
        "tags": auto_tags,
        "description": f"{mood.replace('_', ' ').title()} music ({dur:.1f}s, ~{int(bpm)} BPM, {rms_db:.1f} dBFS)",
    }


def _gemini_visual_enrich(
    db: Database,
    image_or_sheet_path: Path,
    category: str,
    fallback_desc: str,
    fallback_tags: List[str],
    prefer_gemini: bool = True,
) -> Tuple[str, List[str], Dict[str, Any]]:
    """Enrich description & semantic tags via Gemini Vision (when enabled+consented) or local Ollama."""
    if prefer_gemini:
        try:
            gem = GeminiService(db=db)
            st = gem.get_settings()
            if st.get("enabled") and st.get("has_api_key") and st.get("allow_cloud_media_upload") and not st.get("quota_exhausted"):
                res = gem.generate_structured(
                    prompt=(
                        f"You are indexing a user-uploaded custom video editing asset (category={category}). "
                        "Inspect the image/contact-sheet accurately. Describe only visible subjects, text, mood, and best editing use case in <=18 words. "
                        "Return JSON matching schema."
                    ),
                    schema_model=AssetSemanticTagResponse,
                    media_paths=[image_or_sheet_path],
                    task_type="director_asset_tag",
                )
                merged_tags = list(dict.fromkeys([t.strip().lower() for t in res.tags if t.strip()] + fallback_tags))[:14]
                return res.description.strip() or fallback_desc, merged_tags, {"ai_tagger": "gemini_vision", "visual_subject": res.visual_subject, "mood": res.mood}
        except Exception:
            pass

    # Local Ollama text-reasoning fallback based on asset metrics & filename
    try:
        ol = OllamaService(db=db)
        st = ol.get_status()
        if st.get("running") and st.get("selected_model"):
            res = ol.generate_structured(
                prompt=(
                    f"Cleanly normalize video asset metadata for category '{category}'. "
                    f"Original summary: '{fallback_desc}'. Raw hints: {fallback_tags}. "
                    "Return JSON with concise factual description and 5-8 clean lowercase search tags."
                ),
                schema_model=AssetSemanticTagResponse,
            )
            merged_tags = list(dict.fromkeys([t.strip().lower() for t in res.tags if t.strip()] + fallback_tags))[:14]
            return res.description.strip() or fallback_desc, merged_tags, {"ai_tagger": "ollama", "visual_subject": res.visual_subject, "mood": res.mood}
    except Exception:
        pass
    return fallback_desc, fallback_tags, {"ai_tagger": "local_cv"}


def _analyze_video_asset(
    db: Database,
    file_path: Path,
    preview_dir: Path,
    asset_id: str,
    category: str,
    filename: str,
    probe: Dict[str, Any],
    prefer_gemini: bool = True,
) -> Tuple[Dict[str, Any], str]:
    dur = float(probe.get("duration") or 0.0)
    w = int(probe.get("width") or 0)
    h = int(probe.get("height") or 0)
    fps = float(probe.get("fps") or 30.0)
    aspect_str = "vertical" if h > w else ("square" if abs(w - h) <= 40 else "landscape")

    cap = cv2.VideoCapture(str(file_path))
    motion_scores: List[float] = []
    luma_vals: List[float] = []
    sharpness_vals: List[float] = []
    prev_gray = None
    best_ts = max(0.0, min(dur * 0.25, max(0.0, dur - 2.5)))

    try:
        samples = 8
        for i in range(samples):
            ts = dur * (i + 0.5) / max(samples, 1) if dur > 0 else 0.0
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            small = cv2.resize(frame, (320, 180))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            luma_vals.append(float(np.mean(gray)))
            sharpness_vals.append(float(cv2.Laplacian(gray, cv2.CV_64F).var()))
            if prev_gray is not None:
                motion_scores.append(float(np.mean(cv2.absdiff(gray, prev_gray))))
            prev_gray = gray
    finally:
        cap.release()

    avg_motion = round(float(np.mean(motion_scores)) if motion_scores else 4.0, 2)
    avg_luma = round(float(np.mean(luma_vals)) if luma_vals else 110.0, 1)
    avg_sharp = round(float(np.mean(sharpness_vals)) if sharpness_vals else 80.0, 1)

    if motion_scores:
        peak_step = int(np.argmax(motion_scores)) + 1
        peak_t = dur * (peak_step + 0.5) / 8.0
        best_ts = round(max(0.0, min(max(0.0, dur - 3.0), peak_t - 1.2)), 2)

    # Generate contact sheet for Gemini enrichment + fast thumbnail preview
    preview_jpg = preview_dir / f"{asset_id}_preview.jpg"
    sheet_jpg = preview_dir / f"{asset_id}_sheet.jpg"
    try:
        create_contact_sheet(file_path, sheet_jpg, cols=2, rows=2, tile_width=320, tile_height=180)
        cap2 = cv2.VideoCapture(str(file_path))
        cap2.set(cv2.CAP_PROP_POS_MSEC, min(dur * 0.3, 1.5) * 1000.0)
        ok2, frame2 = cap2.read()
        cap2.release()
        if ok2 and frame2 is not None:
            cv2.imwrite(str(preview_jpg), cv2.resize(frame2, (480, max(180, int(480 * (frame2.shape[0] / max(frame2.shape[1], 1)))))))
        elif sheet_jpg.exists():
            shutil.copy2(sheet_jpg, preview_jpg)
    except Exception:
        pass

    motion_label = "dynamic" if avg_motion >= 9.0 else ("moderate" if avg_motion >= 3.5 else "steady")
    fallback_tags = list(dict.fromkeys([aspect_str, motion_label, "video_clip"] + _clean_tokens(filename)))
    fallback_desc = f"{aspect_str.title()} {motion_label} video clip ({w}x{h}, {dur:.1f}s)"
    desc, tags, ai_meta = _gemini_visual_enrich(
        db,
        sheet_jpg if sheet_jpg.exists() else preview_jpg,
        category,
        fallback_desc,
        fallback_tags,
        prefer_gemini=prefer_gemini,
    )
    sheet_jpg.unlink(missing_ok=True)

    analysis = {
        "kind": "video",
        "width": w,
        "height": h,
        "fps": fps,
        "aspect_ratio": round(w / max(h, 1), 3),
        "orientation": aspect_str,
        "duration": round(dur, 3),
        "motion_score": avg_motion,
        "motion_label": motion_label,
        "brightness": avg_luma,
        "sharpness": avg_sharp,
        "best_trim_start": best_ts,
        "best_trim_end": round(min(dur, best_ts + min(4.5, dur)), 2),
        "has_audio": bool(probe.get("has_audio")),
        "tags": tags,
        "description": desc,
        **ai_meta,
    }
    return analysis, str(preview_jpg if preview_jpg.exists() else "")


def _analyze_image_or_vector_asset(
    db: Database,
    file_path: Path,
    preview_dir: Path,
    asset_id: str,
    category: str,
    filename: str,
    is_svg: bool,
    prefer_gemini: bool = True,
) -> Tuple[Dict[str, Any], str, int, int, bool]:
    preview_dir.mkdir(parents=True, exist_ok=True)
    if is_svg:
        png_cache = preview_dir / f"{asset_id}_svg.png"
        rasterize_svg_to_png(file_path, png_cache, target_size=(640, 640))
        inspect_path = png_cache
        preview_out = str(png_cache)
    else:
        inspect_path = file_path
        preview_out = str(file_path)

    with Image.open(inspect_path) as im:
        rgba = im.convert("RGBA")
        w, h = rgba.size
        arr = np.array(rgba)
        alpha = arr[:, :, 3]
        transparent_ratio = round(float(np.mean(alpha < 245)), 3)
        has_alpha = transparent_ratio > 0.02 or is_svg
        rgb = arr[:, :, :3]
        mean_rgb = [int(np.mean(rgb[:, :, c])) for c in range(3)]

    aspect_str = "vertical" if h > w * 1.1 else ("landscape" if w > h * 1.1 else "square")
    alpha_tag = "transparent" if has_alpha else "opaque"
    fallback_tags = list(dict.fromkeys([aspect_str, alpha_tag, category] + (["svg", "vector"] if is_svg else []) + _clean_tokens(filename)))
    fallback_desc = f"{'Transparent SVG' if is_svg else ('Transparent ' if has_alpha else '')}{category.replace('_', ' ')} ({w}x{h})"

    desc, tags, ai_meta = _gemini_visual_enrich(
        db,
        inspect_path,
        category,
        fallback_desc,
        fallback_tags,
        prefer_gemini=prefer_gemini,
    )

    analysis = {
        "kind": "vector" if is_svg else "image",
        "width": w,
        "height": h,
        "aspect_ratio": round(w / max(h, 1), 3),
        "orientation": aspect_str,
        "has_alpha": has_alpha,
        "transparent_ratio": transparent_ratio,
        "mean_rgb": mean_rgb,
        "rasterized_png_path": preview_out if is_svg else "",
        "tags": tags,
        "description": desc,
        **ai_meta,
    }
    return analysis, preview_out, w, h, has_alpha


class AssetIntelligenceService:
    """Validates, stores (temporary vs permanent), analyzes, and manages user custom media assets."""

    def __init__(self, db: Optional[Database] = None, storage_root: Optional[Path] = None) -> None:
        self.db = db or get_db()
        self.storage_root = (storage_root or Path(self.db.get_setting("storage", {}).get("root") or DEFAULT_STORAGE_ROOT)).resolve()
        ensure_storage_layout(self.storage_root)

    def _asset_target_dir(self, storage_mode: str, project_id: Optional[str], category: str) -> Path:
        if storage_mode == "permanent":
            base = self.storage_root / "PermanentAssets" / category
        else:
            pid = re.sub(r"[^a-zA-Z0-9_-]", "_", project_id or "default")
            base = self.storage_root / "Projects" / "DirectorAssets" / "temp" / pid / category
        base.mkdir(parents=True, exist_ok=True)
        return base

    def _preview_dir(self) -> Path:
        p = self.storage_root / "Projects" / "DirectorAssets" / "previews"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def ingest_uploaded_file(
        self,
        temp_upload_path: Path,
        original_filename: str,
        category: str,
        storage_mode: str = "temporary",
        project_id: Optional[str] = None,
        name: Optional[str] = None,
        description: Optional[str] = None,
        tags: Optional[List[str]] = None,
        prefer_gemini: bool = True,
        asset_id_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        if storage_mode not in ("temporary", "permanent"):
            raise ValueError("storage_mode must be 'temporary' or 'permanent'")
        if storage_mode == "temporary" and not project_id:
            raise ValueError("project_id is required when storage_mode is 'temporary'")

        ext = Path(original_filename).suffix.lower()
        kind = validate_asset_for_category(ext, category)
        if ext == ".svg":
            validate_safe_svg(temp_upload_path)

        asset_id = asset_id_override or f"asset_{uuid.uuid4().hex[:10]}"
        safe_stem = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(original_filename).stem)[:64] or asset_id
        dest_dir = self._asset_target_dir(storage_mode, project_id, category)
        dest_path = safe_resolve_under(self.storage_root, dest_dir / f"{asset_id}_{safe_stem}{ext}")
        shutil.copy2(temp_upload_path, dest_path)

        analysis, preview_path, meta = self._analyze_stored_file(
            dest_path=dest_path,
            original_filename=original_filename,
            asset_id=asset_id,
            category=category,
            kind=kind,
            prefer_gemini=prefer_gemini,
        )

        merged_tags = list(dict.fromkeys([t.strip().lower() for t in (tags or []) if t.strip()] + analysis.get("tags", [])))[:16]
        final_desc = (description or "").strip() or analysis.get("description", "")
        now = utc_now_iso()
        existing = self.db.get_custom_asset(asset_id) if asset_id_override else None

        record: Dict[str, Any] = {
            "id": asset_id,
            "project_id": project_id if storage_mode == "temporary" else (project_id or None),
            "category": category,
            "storage_mode": storage_mode,
            "name": (name or Path(original_filename).stem).strip()[:120] or original_filename,
            "original_filename": original_filename,
            "file_path": str(dest_path),
            "preview_path": preview_path,
            "mime_type": mimetypes.guess_type(original_filename)[0] or f"{kind}/{ext.lstrip('.')}",
            "asset_format": ext.lstrip(".").upper(),
            "file_size": int(dest_path.stat().st_size),
            "duration": float(meta.get("duration", 0.0)),
            "width": int(meta.get("width", 0)),
            "height": int(meta.get("height", 0)),
            "fps": float(meta.get("fps", 0.0)),
            "has_alpha": bool(meta.get("has_alpha", False)),
            "has_audio": bool(meta.get("has_audio", False)),
            "description": final_desc,
            "tags": merged_tags,
            "analysis": analysis,
            "created_at": existing["created_at"] if existing else now,
            "updated_at": now,
        }
        self.db.upsert_custom_asset(record)
        return record

    def _analyze_stored_file(
        self,
        dest_path: Path,
        original_filename: str,
        asset_id: str,
        category: str,
        kind: str,
        prefer_gemini: bool = True,
    ) -> Tuple[Dict[str, Any], str, Dict[str, Any]]:
        preview_dir = self._preview_dir()
        if kind == "audio":
            probe = probe_media(dest_path)
            if category == "bgm":
                analysis = _analyze_bgm_audio(dest_path, original_filename, probe)
            else:
                analysis = _analyze_sfx_audio(dest_path, original_filename, probe)
            return (
                analysis,
                "",
                {
                    "duration": analysis.get("duration") or probe.get("duration") or 0.0,
                    "width": 0,
                    "height": 0,
                    "fps": 0.0,
                    "has_alpha": False,
                    "has_audio": True,
                },
            )

        if kind == "video":
            probe = probe_media(dest_path)
            analysis, preview_path = _analyze_video_asset(
                self.db, dest_path, preview_dir, asset_id, category, original_filename, probe, prefer_gemini=prefer_gemini
            )
            return (
                analysis,
                preview_path,
                {
                    "duration": float(probe.get("duration") or analysis.get("duration") or 0.0),
                    "width": int(probe.get("width") or analysis.get("width") or 0),
                    "height": int(probe.get("height") or analysis.get("height") or 0),
                    "fps": float(probe.get("fps") or 30.0),
                    "has_alpha": False,
                    "has_audio": bool(probe.get("has_audio")),
                },
            )

        # image or safe SVG vector
        is_svg = dest_path.suffix.lower() == ".svg"
        analysis, preview_path, w, h, has_alpha = _analyze_image_or_vector_asset(
            self.db, dest_path, preview_dir, asset_id, category, original_filename, is_svg=is_svg, prefer_gemini=prefer_gemini
        )
        return (
            analysis,
            preview_path,
            {"duration": 0.0, "width": w, "height": h, "fps": 0.0, "has_alpha": has_alpha, "has_audio": False},
        )

    def change_storage_mode(self, asset_id: str, new_mode: str, project_id: Optional[str] = None) -> Dict[str, Any]:
        asset = self.db.get_custom_asset(asset_id)
        if not asset:
            raise FileNotFoundError(f"Asset '{asset_id}' not found")
        if new_mode not in ("temporary", "permanent"):
            raise ValueError("new_mode must be 'temporary' or 'permanent'")
        if asset["storage_mode"] == new_mode:
            return asset

        src_path = Path(asset["file_path"])
        if not src_path.exists():
            raise FileNotFoundError(f"Stored asset file missing: {src_path}")

        target_pid = project_id or asset.get("project_id") or "default"
        dest_dir = self._asset_target_dir(new_mode, target_pid if new_mode == "temporary" else None, asset["category"])
        dest_path = safe_resolve_under(self.storage_root, dest_dir / src_path.name)
        shutil.move(str(src_path), str(dest_path))

        asset["storage_mode"] = new_mode
        if new_mode == "temporary":
            asset["project_id"] = target_pid
        asset["file_path"] = str(dest_path)
        asset["updated_at"] = utc_now_iso()
        self.db.upsert_custom_asset(asset)
        return asset

    def delete_asset(self, asset_id: str) -> Dict[str, Any]:
        asset = self.db.get_custom_asset(asset_id)
        if not asset:
            raise FileNotFoundError(f"Asset '{asset_id}' not found")
        for p_key in ("file_path", "preview_path"):
            p_str = asset.get(p_key) or ""
            if p_str:
                try:
                    p = Path(p_str).resolve()
                    # Only remove files stored inside managed Creator Studio asset directories
                    p.relative_to(self.storage_root)
                    if p.exists() and p.is_file():
                        p.unlink(missing_ok=True)
                except ValueError:
                    pass
        self.db.delete_custom_asset(asset_id)
        return {"deleted": True, "asset_id": asset_id, "storage_mode": asset["storage_mode"]}

    def cleanup_temporary_project_assets(self, project_id: str) -> Dict[str, Any]:
        """Delete ONLY temporary project-scoped managed copies for this project. Never touches permanent assets."""
        temp_assets = self.db.list_temp_project_assets(project_id)
        removed_ids: List[str] = []
        freed_bytes = 0
        for asset in temp_assets:
            freed_bytes += int(asset.get("file_size") or 0)
            self.delete_asset(asset["id"])
            removed_ids.append(asset["id"])

        # Remove empty temp project subfolder if present
        pid = re.sub(r"[^a-zA-Z0-9_-]", "_", project_id)
        temp_proj_dir = (self.storage_root / "Projects" / "DirectorAssets" / "temp" / pid).resolve()
        if temp_proj_dir.exists():
            shutil.rmtree(temp_proj_dir, ignore_errors=True)

        permanent_count = len(self.db.list_custom_assets(storage_mode="permanent"))
        return {
            "project_id": project_id,
            "removed_count": len(removed_ids),
            "removed_ids": removed_ids,
            "freed_bytes": freed_bytes,
            "permanent_library_intact": permanent_count,
        }
