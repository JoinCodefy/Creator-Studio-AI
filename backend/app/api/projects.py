from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..config import DEFAULT_STORAGE_ROOT, SUPPORTED_AUDIO_EXTS, SUPPORTED_IMAGE_EXTS, ensure_storage_layout
from ..db.database import get_db, utc_now_iso
from ..db.models import ProjectCreateRequest, RenderRequest, TimelineClip, TimelineState
from ..services.auto_editor_ai import apply_pro_retention_polish, remap_transcript_to_timeline, select_best_short_window
from ..services.ffmpeg_engine import LUT_FILTERS, render_quick_webm_preview
from ..services.orchestrator import get_orchestrator
from ..services.scene_service import analyze_audio_energy_timeline
from ..services.sfx_engine import ensure_sfx_pack
from ..services.transcription import build_animated_ass
from .library import _stream_file_with_ranges

router = APIRouter(prefix="/api/projects", tags=["projects"])


class TimelineUpdateRequest(BaseModel):
    timeline: TimelineState


@router.get("")
def list_projects() -> dict:
    return {"projects": get_db().list_projects()}


@router.post("")
def create_project(req: ProjectCreateRequest) -> dict:
    db = get_db()
    clips: List[TimelineClip] = []
    w, h, fps = req.width, req.height, req.fps
    explicit_canvas = bool(req.aspect_ratio) or (req.width != 1920 or req.height != 1080)
    if req.aspect_ratio == "9:16" and w >= h:
        w, h = 1080, 1920
    elif req.aspect_ratio == "1:1":
        w, h = 1080, 1080
    elif req.aspect_ratio == "4:5":
        w, h = 1080, 1350

    aspect = req.aspect_ratio or ("9:16" if h > w else ("1:1" if abs(w - h) < 20 else ("4:5" if h > int(w * 1.1) else "16:9")))
    target_short_dur: Optional[int] = min(60, max(10, int(req.target_duration_sec or 30))) if aspect == "9:16" else req.target_duration_sec

    if req.source_video_id:
        vid = db.get_video(req.source_video_id)
        if not vid:
            raise HTTPException(status_code=404, detail="Source video not found")
        if not explicit_canvas:
            w = vid.get("width") or w
            h = vid.get("height") or h
        fps = vid.get("fps") or fps
        dur = max(1.0, float(vid.get("duration") or 5.0))
        clip_start = 0.0
        clip_end = dur
        clip_label = vid["title"]
        if aspect == "9:16" and target_short_dur and dur > target_short_dur + 0.5:
            tr_segs = None
            if vid.get("transcript_path") and Path(vid["transcript_path"]).exists():
                try:
                    tr_segs = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8")).get("segments")
                except Exception:
                    tr_segs = None
            vp_src = Path(vid["file_path"])
            en_info = analyze_audio_energy_timeline(vp_src) if vp_src.exists() else {}
            clip_start, clip_end = select_best_short_window(
                dur,
                float(target_short_dur),
                transcript_segments=tr_segs,
                active_segments=en_info.get("active_segments"),
                energy_curve=en_info.get("energy_curve"),
            )
            clip_label = f"{vid['title']} ({target_short_dur}s Best Highlight)"
        clips.append(
            TimelineClip(
                id=f"clip_{uuid.uuid4().hex[:8]}",
                track_id="v1",
                source_path=vid["file_path"],
                video_id=vid["id"],
                label=clip_label,
                clip_type="video",
                source_start=round(clip_start, 3),
                source_end=round(clip_end, 3),
                timeline_start=0.0,
            )
        )

    tl = TimelineState(width=w, height=h, fps=fps, aspect_ratio=aspect, clips=clips, target_duration_sec=target_short_dur)
    now = utc_now_iso()
    proj = {
        "id": f"proj_{uuid.uuid4().hex[:10]}",
        "name": req.name,
        "mode": req.mode,
        "source_video_id": req.source_video_id,
        "style_profile_id": req.style_profile_id,
        "timeline": tl.model_dump(),
        "undo_stack": [],
        "redo_stack": [],
        "width": w,
        "height": h,
        "fps": fps,
        "status": "draft",
        "created_at": now,
        "updated_at": now,
    }
    db.create_project(proj)
    return proj


@router.get("/sfx-pack")
def list_sfx_pack() -> dict:
    pack = ensure_sfx_pack(DEFAULT_STORAGE_ROOT)
    return {"sfx": list(pack.values())}


@router.get("/broll-asset")
def get_broll_asset(path: str) -> FileResponse:
    """Safely serve locally cached B-Roll card images/videos created inside storage_root."""
    resolved = Path(path).resolve()
    allowed_roots = [DEFAULT_STORAGE_ROOT.resolve(), get_db().db_path.parent.parent.resolve()]
    if not any(resolved.is_relative_to(r) for r in allowed_roots):
        raise HTTPException(status_code=403, detail="Access denied outside project storage")
    if not resolved.exists() or not resolved.is_file():
        raise HTTPException(status_code=404, detail="B-Roll asset not found")
    if resolved.suffix.lower() not in (SUPPORTED_IMAGE_EXTS | SUPPORTED_AUDIO_EXTS | {".mp4", ".webm", ".mov"}):
        raise HTTPException(status_code=400, detail="Unsupported asset extension")
    return FileResponse(resolved)


class ProjectRenameRequest(BaseModel):
    name: str


@router.patch("/{project_id}")
def rename_project(project_id: str, req: ProjectRenameRequest) -> dict:
    db = get_db()
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    clean = req.name.strip()
    if not clean:
        raise HTTPException(status_code=400, detail="Project name cannot be empty")
    db.rename_project(project_id, clean)
    return db.get_project(project_id) or {**proj, "name": clean}


@router.delete("/{project_id}")
def delete_project(project_id: str) -> dict:
    db = get_db()
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    db.delete_project(project_id)
    return {"deleted": True, "project_id": project_id}


@router.get("/{project_id}")
def get_project(project_id: str) -> dict:
    proj = get_db().get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    return proj


@router.put("/{project_id}/timeline")
def update_timeline(project_id: str, req: TimelineUpdateRequest) -> dict:
    db = get_db()
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    undo = list(proj.get("undo_stack", []))
    undo.append(proj["timeline"])
    undo = undo[-30:]
    db.update_project_timeline(project_id, req.timeline.model_dump(), undo, [])
    return db.get_project(project_id) or proj


@router.post("/{project_id}/undo")
def undo_timeline(project_id: str) -> dict:
    db = get_db()
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    undo = list(proj.get("undo_stack", []))
    redo = list(proj.get("redo_stack", []))
    if not undo:
        return proj
    redo.append(proj["timeline"])
    prev_tl = undo.pop()
    db.update_project_timeline(project_id, prev_tl, undo, redo[-30:])
    return db.get_project(project_id) or proj


@router.post("/{project_id}/redo")
def redo_timeline(project_id: str) -> dict:
    db = get_db()
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    undo = list(proj.get("undo_stack", []))
    redo = list(proj.get("redo_stack", []))
    if not redo:
        return proj
    undo.append(proj["timeline"])
    next_tl = redo.pop()
    db.update_project_timeline(project_id, next_tl, undo[-30:], redo)
    return db.get_project(project_id) or proj


@router.post("/{project_id}/apply-style/{style_id}")
def apply_style_to_project(project_id: str, style_id: str) -> dict:
    db = get_db()
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    style = db.get_style_profile(style_id)
    if not style:
        raise HTTPException(status_code=404, detail="Style profile not found")

    ap = style.get("ai_profile") or {}
    ct = (style.get("metrics") or {}).get("color_targets") or {}
    mood = str(ap.get("color_mood") or "none")
    lut = mood if mood in LUT_FILTERS else "none"
    zoom_pat = str(ap.get("zoom_pattern") or "none")
    zoom_eff = "punch_in" if "punch" in zoom_pat else ("slow_push" if ("push" in zoom_pat or "subtle" in zoom_pat) else "none")
    pref_trans = str(ap.get("preferred_transition") or "none")
    trans_in = "crossfade" if "cross" in pref_trans else ("fade" if "fade" in pref_trans else ("zoom" if "zoom" in pref_trans else "none"))
    sub_style = str(ap.get("subtitle_style") or "")

    tl = TimelineState.model_validate(proj["timeline"])
    undo = list(proj.get("undo_stack", []))
    undo.append(proj["timeline"])
    undo = undo[-30:]

    if sub_style:
        tl.subtitle_style = sub_style
    for idx, c in enumerate(tl.clips):
        if c.clip_type in ("video", "broll"):
            c.lut_preset = lut  # type: ignore[assignment]
            c.color["contrast"] = max(0.5, min(2.0, round(float(ct.get("contrast", c.color.get("contrast", 1.0))), 2)))
            c.color["saturation"] = max(0.0, min(2.5, round(float(ct.get("saturation", c.color.get("saturation", 1.0))), 2)))
            c.color["brightness"] = max(-0.5, min(0.5, round(float(ct.get("brightness", c.color.get("brightness", 0.0))), 2)))
            c.zoom_effect = zoom_eff  # type: ignore[assignment]
            if idx > 0 and trans_in != "none":
                c.transition_in = trans_in  # type: ignore[assignment]
                c.transition_duration = 0.35

    db.update_project_timeline(project_id, tl.model_dump(), undo, [])
    updated = db.get_project(project_id) or proj
    updated["applied_style"] = style["name"]
    return updated


@router.post("/{project_id}/pro-polish")
def pro_polish_project(project_id: str) -> dict:
    db = get_db()
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    tl = TimelineState.model_validate(proj["timeline"])
    style = db.get_style_profile(proj["style_profile_id"]) if proj.get("style_profile_id") else None

    segments: List[Dict[str, Any]] = []
    if proj.get("source_video_id"):
        src_vid = db.get_video(proj["source_video_id"])
        if src_vid and src_vid.get("transcript_path") and Path(src_vid["transcript_path"]).exists():
            try:
                segments = json.loads(Path(src_vid["transcript_path"]).read_text(encoding="utf-8")).get("segments", [])
            except Exception:
                segments = []

    polished = apply_pro_retention_polish(
        tl,
        transcript_segments=segments,
        style_profile=style,
        storage_root=DEFAULT_STORAGE_ROOT,
        fallback_title=proj["name"],
        include_bgm=True,
    )
    if segments:
        paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
        v1_clips = [c for c in polished.clips if c.clip_type == "video" and c.track_id == "v1"]
        tl_segs = remap_transcript_to_timeline(segments, v1_clips)
        ass_out = paths["Subtitles"] / f"{project_id}_{polished.subtitle_style}.ass"
        build_animated_ass(tl_segs, ass_out, template=polished.subtitle_style, play_res_x=polished.width, play_res_y=polished.height)

    undo = list(proj.get("undo_stack", []))
    undo.append(proj["timeline"])
    db.update_project_timeline(project_id, polished.model_dump(), undo[-30:], [])
    return db.get_project(project_id) or proj


@router.post("/{project_id}/preview")
def generate_project_preview(project_id: str) -> dict:
    db = get_db()
    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    tl = TimelineState.model_validate(proj["timeline"])
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    previews_dir = paths["Projects"] / "previews"
    previews_dir.mkdir(parents=True, exist_ok=True)
    out_path = previews_dir / f"{project_id}.webm"
    proj_ass = paths["Subtitles"] / f"{project_id}_{tl.subtitle_style}.ass"
    vid_ass = paths["Subtitles"] / f"{proj.get('source_video_id')}_{tl.subtitle_style}.ass"
    ass_candidate = proj_ass if proj_ass.exists() else vid_ass
    try:
        res = render_quick_webm_preview(
            tl,
            out_path,
            subtitle_ass_path=ass_candidate if ass_candidate.exists() else None,
            max_duration_sec=20.0,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Preview render failed: {exc}") from exc
    return {
        "project_id": project_id,
        "preview_url": f"/api/projects/{project_id}/preview-video",
        **res,
    }


@router.get("/{project_id}/preview-video")
def stream_project_preview(project_id: str, request: Request):
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    vp = paths["Projects"] / "previews" / f"{project_id}.webm"
    if not vp.exists():
        raise HTTPException(status_code=404, detail="Preview video not generated yet")
    return _stream_file_with_ranges(vp, request, "video/webm")


@router.post("/render")
def start_render(req: RenderRequest) -> dict:
    return get_orchestrator().dispatch_render(req)
