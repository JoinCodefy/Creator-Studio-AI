from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout
from ..db.database import get_db, utc_now_iso
from ..db.models import (
    AutoEditRequest,
    GeminiSettingsUpdate,
    OllamaSettingsUpdate,
    SeoGenerateRequest,
    StyleAnalyzeRequest,
    ThumbnailComposeRequest,
    TimelineState,
)
from ..services.auto_editor_ai import remap_transcript_to_timeline
from ..services.gemini_service import GeminiService
from ..services.ollama_service import OllamaService
from ..services.orchestrator import get_orchestrator
from ..services.thumbnail_seo import ThumbnailSeoService, extract_best_thumbnail_candidates
from ..services.transcription import _realign_text_into_segments, build_animated_ass, transcribe_video, write_srt

router = APIRouter(prefix="/api/ai", tags=["ai"])


class OllamaPullRequest(BaseModel):
    model: str
    consent_confirmed: bool = False


class StyleUpdateRequest(BaseModel):
    name: str
    description: str = ""
    ai_profile: Dict[str, Any] = {}


class TranscribeRequest(BaseModel):
    video_id: str
    model_size: str = "small"
    language: str = "auto"


class TranscriptSegmentItem(BaseModel):
    id: int = 0
    start: float
    end: float
    text: str


class TranscriptUpdateRequest(BaseModel):
    segments: List[TranscriptSegmentItem]
    project_id: Optional[str] = None


@router.get("/gemini/settings")
def get_gemini_settings() -> dict:
    svc = GeminiService()
    return {"settings": svc.get_settings(), "usage": svc.get_usage_summary()}


@router.put("/gemini/settings")
def update_gemini_settings(req: GeminiSettingsUpdate) -> dict:
    svc = GeminiService()
    updated = svc.update_settings(
        api_key=req.api_key,
        enabled=req.enabled,
        selected_model=req.selected_model,
        local_fallback_enabled=req.local_fallback_enabled,
        allow_cloud_media_upload=req.allow_cloud_media_upload,
    )
    return {"settings": updated, "usage": svc.get_usage_summary()}


@router.post("/gemini/test")
def test_gemini_connection() -> dict:
    return GeminiService().test_connection()


@router.post("/gemini/reset-quota-flag")
def reset_gemini_quota_flag() -> dict:
    return {"settings": GeminiService().update_settings(reset_quota_flag=True)}


@router.get("/gemini/models")
def list_gemini_models() -> dict:
    try:
        return {"models": GeminiService().list_available_models()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/ollama/status")
def get_ollama_status() -> dict:
    return OllamaService().get_status()


@router.put("/ollama/settings")
def update_ollama_settings(req: OllamaSettingsUpdate) -> dict:
    try:
        return OllamaService().update_settings(req.base_url, req.selected_model, req.auto_fallback)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ollama/start")
def start_ollama() -> dict:
    started = OllamaService().start_runtime_if_installed()
    return {"started": started, "status": OllamaService().get_status()}


@router.post("/ollama/pull")
def pull_ollama_model(req: OllamaPullRequest) -> dict:
    if not req.consent_confirmed:
        raise HTTPException(status_code=400, detail="User consent required before downloading local model weights.")

    def _run(job_id: str, cancel, prog) -> dict:
        return OllamaService().pull_model(req.model, consent_confirmed=True, progress_cb=prog)

    return get_orchestrator().submit_job("ollama_pull", f"Pull Ollama model: {req.model}", "Director Agent", req.model_dump(), _run)


@router.get("/styles")
def list_styles() -> dict:
    return {"styles": get_db().list_style_profiles()}


@router.post("/styles/analyze")
def analyze_style(req: StyleAnalyzeRequest) -> dict:
    return get_orchestrator().dispatch_style_analysis(req)


@router.put("/styles/{profile_id}")
def update_style(profile_id: str, req: StyleUpdateRequest) -> dict:
    db = get_db()
    existing = db.get_style_profile(profile_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Style profile not found")
    existing["name"] = req.name
    existing["description"] = req.description
    if req.ai_profile:
        existing["ai_profile"] = req.ai_profile
    existing["updated_at"] = utc_now_iso()
    db.save_style_profile(existing)
    return existing


@router.delete("/styles/{profile_id}")
def delete_style(profile_id: str) -> dict:
    get_db().delete_style_profile(profile_id)
    return {"deleted": True}


@router.post("/auto-edit")
def run_auto_edit(req: AutoEditRequest) -> dict:
    return get_orchestrator().dispatch_auto_edit(req)


@router.post("/transcribe")
def run_transcription(req: TranscribeRequest) -> dict:
    vid = get_db().get_video(req.video_id)
    if not vid:
        raise HTTPException(status_code=404, detail="Video not found")
    res = transcribe_video(Path(vid["file_path"]), model_size=req.model_size, language=req.language)
    get_db().update_video_fields(req.video_id, transcript_path=res["transcript_path"])
    return res


@router.get("/transcript/{video_id}")
def get_transcript(video_id: str) -> dict:
    vid = get_db().get_video(video_id)
    if not vid or not vid.get("transcript_path"):
        return {"segments": [], "text": ""}
    tp = Path(vid["transcript_path"])
    if not tp.exists():
        return {"segments": [], "text": ""}
    return json.loads(tp.read_text(encoding="utf-8"))


@router.put("/transcript/{video_id}")
def update_transcript(video_id: str, req: TranscriptUpdateRequest) -> dict:
    db = get_db()
    vid = db.get_video(video_id)
    if not vid:
        raise HTTPException(status_code=404, detail="Video not found")
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    tp = Path(vid["transcript_path"]) if vid.get("transcript_path") else None
    existing: Dict[str, Any] = {}
    if tp and tp.exists():
        try:
            existing = json.loads(tp.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    if not tp:
        sig = hashlib.sha1(str(vid["file_path"]).encode("utf-8")).hexdigest()[:12]
        tp = paths["Subtitles"] / f"{sig}_edited.transcript.json"

    raw_segs = [
        {"id": i, "start": max(0.0, float(s.start)), "end": max(float(s.start) + 0.05, float(s.end)), "text": s.text.strip()}
        for i, s in enumerate(req.segments)
        if s.text.strip()
    ]
    clean_segs = _realign_text_into_segments(raw_segs, [s["text"] for s in raw_segs])
    srt_p = Path(existing["srt_path"]) if existing.get("srt_path") else tp.with_suffix("").with_suffix(".srt")
    write_srt(clean_segs, srt_p)

    updated = {
        **existing,
        "language": existing.get("language") or "en",
        "duration": existing.get("duration") or vid.get("duration") or 0.0,
        "text": " ".join(s["text"] for s in clean_segs).strip(),
        "segments": clean_segs,
        "transcript_path": str(tp),
        "srt_path": str(srt_p),
    }
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text(json.dumps(updated, indent=2, ensure_ascii=False), encoding="utf-8")
    db.update_video_fields(video_id, transcript_path=str(tp))

    if req.project_id:
        proj = db.get_project(req.project_id)
        if proj:
            tl = TimelineState.model_validate(proj["timeline"])
            v1 = [c for c in tl.clips if c.clip_type == "video" and c.track_id == "v1"]
            tl_segs = remap_transcript_to_timeline(clean_segs, v1)
            ass_out = paths["Subtitles"] / f"{req.project_id}_{tl.subtitle_style}.ass"
            build_animated_ass(tl_segs, ass_out, template=tl.subtitle_style, play_res_x=tl.width, play_res_y=tl.height)

    return updated


@router.post("/seo")
def generate_seo(req: SeoGenerateRequest) -> dict:
    return get_orchestrator().dispatch_seo(req)


@router.get("/thumbnails/candidates/{video_id}")
def thumbnail_candidates(video_id: str) -> dict:
    vid = get_db().get_video(video_id)
    if not vid:
        raise HTTPException(status_code=404, detail="Video not found")
    return {"candidates": extract_best_thumbnail_candidates(Path(vid["file_path"]), count=5)}


@router.post("/thumbnails/compose")
def compose_thumbnail(req: ThumbnailComposeRequest) -> dict:
    try:
        return ThumbnailSeoService().compose_thumbnail(req)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
