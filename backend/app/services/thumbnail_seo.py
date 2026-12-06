from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from pydantic import BaseModel, Field

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout
from ..db.database import Database, get_db
from ..db.models import SeoGenerateRequest, ThumbnailComposeRequest
from .gemini_service import GeminiQuotaExhaustedError, GeminiService
from .ollama_service import OllamaService
from .storage import probe_media


class SeoPackage(BaseModel):
    titles: List[str] = Field(default_factory=list)
    description: str = ""
    tags: List[str] = Field(default_factory=list)
    chapters: List[Dict[str, str]] = Field(default_factory=list)
    thumbnail_concepts: List[Dict[str, str]] = Field(default_factory=list)
    summary: str = ""


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "C:/Windows/Fonts/impact.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def extract_best_thumbnail_candidates(video_path: Path, count: int = 5) -> List[Dict[str, Any]]:
    """Sample candidate frames and rank by sharpness & natural contrast (avoiding black/blurry frames)."""
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    candidates: List[Dict[str, Any]] = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = total_frames / max(fps, 1.0)
        probes = min(14, max(count * 2, 4))
        for i in range(probes):
            ts = duration * (i + 0.5) / probes
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            luma = float(np.mean(gray))
            sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            # Penalize very dark or blown-out frames
            exposure_penalty = 0.3 if (luma < 25 or luma > 235) else 1.0
            score = round(sharp * exposure_penalty, 2)
            frame_name = f"cand_{video_path.stem}_{i:02d}.jpg"
            out_img = paths["Thumbnails"] / frame_name
            cv2.imwrite(str(out_img), frame)
            candidates.append(
                {
                    "timestamp": round(ts, 2),
                    "sharpness_score": score,
                    "image_path": str(out_img),
                    "filename": frame_name,
                }
            )
    finally:
        cap.release()

    candidates.sort(key=lambda x: x["sharpness_score"], reverse=True)
    return candidates[:count]


class ThumbnailSeoService:
    """Local thumbnail frame compositor + Gemini/Ollama/Local SEO generator."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()
        self.storage_root = self.db.db_path.parent.parent if db is not None else DEFAULT_STORAGE_ROOT
        self.gemini = GeminiService(self.db)
        self.ollama = OllamaService(self.db)

    def compose_thumbnail(self, req: ThumbnailComposeRequest) -> Dict[str, Any]:
        paths = ensure_storage_layout(self.storage_root)
        video = self.db.get_video(req.video_id)
        if not video:
            raise FileNotFoundError(f"Video not found: {req.video_id}")
        vp = Path(video["file_path"])
        if not vp.exists():
            raise FileNotFoundError(f"Video file missing: {vp}")

        cap = cv2.VideoCapture(str(vp))
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, req.timestamp) * 1000.0)
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        cap.release()
        if not ok or frame is None:
            raise RuntimeError("Could not extract frame for thumbnail.")

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        img = Image.fromarray(rgb).resize((1280, 720), Image.Resampling.LANCZOS).convert("RGBA")

        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        accent = req.accent_color.lstrip("#")
        try:
            ar, ag, ab = int(accent[0:2], 16), int(accent[2:4], 16), int(accent[4:6], 16)
        except Exception:
            ar, ag, ab = 245, 158, 11

        headline_font = _load_font(86, bold=True)
        sub_font = _load_font(42, bold=True)

        headline = (req.headline or video["title"]).upper()[:50]
        subheadline = req.subheadline.upper()[:60]

        if req.layout == "bold_left":
            draw.rectangle([0, 0, 620, 720], fill=(10, 10, 16, 175))
            draw.rectangle([48, 220, 62, 500], fill=(ar, ag, ab, 255))
            draw.text((88, 220), headline[:22], font=headline_font, fill=(255, 255, 255, 255))
            if len(headline) > 22:
                draw.text((88, 320), headline[22:44], font=headline_font, fill=(ar, ag, ab, 255))
            if subheadline:
                draw.text((88, 440), subheadline, font=sub_font, fill=(228, 228, 231, 255))
        elif req.layout == "center_badge":
            draw.rectangle([120, 480, 1160, 660], fill=(9, 9, 11, 200))
            draw.rectangle([120, 480, 1160, 492], fill=(ar, ag, ab, 255))
            draw.text((160, 510), headline[:32], font=headline_font, fill=(255, 255, 255, 255))
            if subheadline:
                draw.text((160, 602), subheadline, font=sub_font, fill=(ar, ag, ab, 255))
        elif req.layout == "split_contrast":
            draw.polygon([(0, 0), (740, 0), (540, 720), (0, 720)], fill=(15, 23, 42, 205))
            draw.text((54, 240), headline[:20], font=headline_font, fill=(ar, ag, ab, 255))
            if subheadline:
                draw.text((54, 360), subheadline, font=sub_font, fill=(255, 255, 255, 255))

        composed = Image.alpha_composite(img, overlay).convert("RGB")
        out_path = paths["Thumbnails"] / f"thumb_{video['id']}_{uuid.uuid4().hex[:6]}.jpg"
        composed.save(out_path, format="JPEG", quality=92)
        self.db.update_video_fields(video["id"], thumbnail_path=str(out_path))
        return {"thumbnail_path": str(out_path), "filename": out_path.name, "width": 1280, "height": 720}

    def generate_seo_package(self, req: SeoGenerateRequest) -> Dict[str, Any]:
        paths = ensure_storage_layout(self.storage_root)
        video = self.db.get_video(req.video_id)
        if not video:
            raise FileNotFoundError(f"Video not found: {req.video_id}")
        vp = Path(video["file_path"])
        probe = probe_media(vp) if vp.exists() else {}
        duration = probe.get("duration", video.get("duration", 0.0))

        transcript_data: Dict[str, Any] = {}
        t_path = video.get("transcript_path")
        if t_path and Path(t_path).exists():
            transcript_data = json.loads(Path(t_path).read_text(encoding="utf-8"))

        text_excerpt = (transcript_data.get("text") or "")[:3000]
        segments = transcript_data.get("segments", [])[:40]
        prompt = (
            "Generate complete YouTube SEO metadata, timestamped chapters, and 3 clickable thumbnail concepts.\n"
            f"Video Title: {video['title']}\n"
            f"Duration: {duration:.1f}s\n"
            f"Topic Hint: {req.topic_hint or 'General creator content'}\n"
            f"Transcript excerpt: {text_excerpt}\n"
            f"Timestamped segments: {json.dumps([{'start': s['start'], 'text': s['text']} for s in segments[:25]])}\n"
            "Return JSON with: titles (5 options), description, tags (12-18 tags), "
            "chapters ([{'time': '00:00', 'title': '...'}]), thumbnail_concepts ([{'headline': '...', 'visual_note': '...', 'layout': 'bold_left'}]), summary."
        )

        engine_used = "local_template"
        fallback_notice = None
        seo: Optional[SeoPackage] = None

        if req.prefer_gemini:
            ready, reason = self.gemini.is_ready()
            if ready:
                try:
                    seo = self.gemini.generate_structured(
                        prompt=prompt,
                        schema_model=SeoPackage,
                        task_type="seo_and_thumbnail_concepts",
                    )
                    engine_used = "gemini"
                except (GeminiQuotaExhaustedError, Exception) as exc:
                    fallback_notice = f"Gemini fallback triggered: {exc}"
            else:
                fallback_notice = f"Gemini unavailable ({reason}); using local AI."

        if seo is None:
            try:
                st = self.ollama.get_status()
                if st.get("running") and st.get("selected_model"):
                    seo = self.ollama.generate_structured(prompt=prompt, schema_model=SeoPackage)
                    engine_used = "ollama"
            except Exception:
                pass

        if seo is None:
            seo = self._local_seo_fallback(video["title"], req.topic_hint, duration, segments, text_excerpt)

        frame_candidates = extract_best_thumbnail_candidates(vp, count=4) if vp.exists() else []
        payload = {
            **seo.model_dump(),
            "video_id": video["id"],
            "engine_used": engine_used,
            "fallback_notice": fallback_notice,
            "frame_candidates": frame_candidates,
        }
        meta_out = paths["Projects"] / f"{video['id']}_seo.json"
        meta_out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        merged_meta = dict(video.get("metadata", {}))
        merged_meta["seo"] = payload
        self.db.update_video_fields(video["id"], metadata=merged_meta)
        return payload

    def _local_seo_fallback(
        self,
        title: str,
        topic_hint: str,
        duration: float,
        segments: List[Dict[str, Any]],
        transcript_text: str,
    ) -> SeoPackage:
        base_topic = (topic_hint or title).strip()
        titles = [
            f"{base_topic} — Complete Guide",
            f"How to Master {base_topic} (Step by Step)",
            f"What Nobody Tells You About {base_topic}",
            f"{base_topic}: Key Highlights & Breakdown",
            f"Stop Making This Mistake With {base_topic}",
        ]
        chapters = [{"time": "00:00", "title": "Introduction"}]
        if segments and len(segments) >= 3:
            step = max(1, len(segments) // 4)
            for idx in range(step, len(segments), step):
                sec = int(float(segments[idx]["start"]))
                mm, ss = divmod(sec, 60)
                chapters.append({"time": f"{mm:02d}:{ss:02d}", "title": segments[idx]["text"][:45].strip() or "Next Point"})
        elif duration > 20:
            half = int(duration // 2)
            mm, ss = divmod(half, 60)
            chapters.append({"time": f"{mm:02d}:{ss:02d}", "title": "Main Breakdown"})

        words = [w.strip(".,!?\"'").lower() for w in (base_topic + " " + transcript_text[:400]).split()]
        keywords = []
        for w in words:
            if len(w) > 3 and w not in keywords and w.isalpha():
                keywords.append(w)
            if len(keywords) >= 12:
                break

        chap_text = "\n".join(f"{c['time']} - {c['title']}" for c in chapters)
        description = (
            f"{base_topic}\n\n"
            f"{(transcript_text[:280] + '...') if transcript_text else 'Edited locally with Creator Studio AI.'}\n\n"
            f"Chapters:\n{chap_text}\n"
        )
        return SeoPackage(
            titles=titles,
            description=description,
            tags=keywords or ["video", "tutorial", "creator", "highlights"],
            chapters=chapters,
            thumbnail_concepts=[
                {"headline": base_topic[:24].upper(), "visual_note": "High-contrast left banner over sharpest speaker frame", "layout": "bold_left"},
                {"headline": "KEY TAKEAWAY", "visual_note": "Bottom accent badge over expressive moment", "layout": "center_badge"},
                {"headline": "WATCH THIS", "visual_note": "Diagonal split contrast frame", "layout": "split_contrast"},
            ],
            summary=transcript_text[:300] or f"Local summary for {base_topic} ({duration:.1f}s).",
        )
