from __future__ import annotations

import json
import mimetypes
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout, safe_resolve_under
from ..db.database import get_db, utc_now_iso
from ..db.models import (
    BatchQueueCreateRequest,
    BrandKitProfileRequest,
    CreativeDirectorProfile,
    CreativeDirectorRunRequest,
    ExplainerGraphicSpec,
    MultiPlatformAdaptRequest,
    MulticamAnalyzeRequest,
    MulticamApplyRequest,
    ProxyGenerateRequest,
    QcFixApplyRequest,
    ShotMatchRequest,
    SpeechAnalyzeRequest,
    SpeechApplyRequest,
    StoryboardReorderRequest,
    SubtitleTranslateRequest,
    TimelineClip,
    TimelineState,
    VoiceFxSettings,
    build_pro_director_tracks,
)
from ..services.batch_engine import get_batch_service
from ..services.creative_director import (
    BrandKitManager,
    CreativeDirectorEngine,
    FinalCreativeReviewService,
    MultiPlatformAdapter,
    ProjectVersionService,
)
from ..services.motion_graphics import render_explainer_graphic, suggest_explainer_graphics_from_transcript
from ..services.multicam_engine import MultiCamService
from ..services.orchestrator import get_orchestrator
from ..services.qc_service import QualityControlService
from ..services.speech_editor import SpeechEditorService
from ..services.storage import StorageService
from ..services.storyboard_engine import StoryboardService
from ..services.style_analyzer import compare_and_match_shots
from ..services.transcription import parse_srt_or_vtt, translate_transcript_segments, write_srt, write_vtt
from ..services.vision_cv import track_subject_trajectory
from ..services.voice_studio import VOICE_PRESETS, VoiceStudioService

router = APIRouter(prefix="/api/studio", tags=["studio-v3"])


# ── Module 1: AI Creative Director ──


@router.post("/creative-director/run")
def run_creative_director(req: CreativeDirectorRunRequest) -> Dict[str, Any]:
    db = get_db()
    if not db.get_project(req.project_id) or not db.get_video(req.video_id):
        raise HTTPException(status_code=404, detail="Project or video not found")
    job = get_orchestrator().dispatch_creative_director(req)
    return {"job": job}


@router.get("/creative-director/{project_id}")
def get_creative_director(project_id: str) -> Dict[str, Any]:
    return {"creative_direction": get_db().get_creative_direction(project_id)}


@router.put("/creative-director/{project_id}/apply")
def apply_creative_director_profile(
    project_id: str,
    profile: CreativeDirectorProfile,
    graphics: Optional[List[Dict[str, Any]]] = Body(default=None),
) -> Dict[str, Any]:
    try:
        res = CreativeDirectorEngine().apply_profile_to_project(project_id, profile, graphics)
        cd = get_db().get_creative_direction(project_id)
        if cd:
            cd["profile"] = profile.model_dump()
            cd["status"] = "applied"
            cd["updated_at"] = utc_now_iso()
            get_db().save_creative_direction(cd)
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ── Module 2: AI Storyboard & Story Flow ──


@router.post("/storyboard/build")
def build_storyboard(project_id: str = Query(...), video_id: str = Query(...), whisper_model: str = Query(default="base")) -> Dict[str, Any]:
    db = get_db()
    sb = StoryboardService(db).build_storyboard(project_id, video_id, whisper_model=whisper_model)
    cd = db.get_creative_direction(project_id) or {
        "id": f"cd_{uuid.uuid4().hex[:10]}",
        "project_id": project_id,
        "video_id": video_id,
        "prompt": "",
        "profile": {},
        "blueprint": {},
        "multicam": {},
        "review": {},
        "status": "draft",
        "created_at": utc_now_iso(),
    }
    cd["storyboard"] = sb
    cd["updated_at"] = utc_now_iso()
    db.save_creative_direction(cd)
    return {"storyboard": sb}


@router.post("/storyboard/reorder")
def reorder_storyboard_scenes(req: StoryboardReorderRequest) -> Dict[str, Any]:
    db = get_db()
    cd = db.get_creative_direction(req.project_id)
    sb = (cd or {}).get("storyboard")
    if not sb or not sb.get("scenes"):
        raise HTTPException(status_code=400, detail="Generate storyboard first before reordering.")
    by_id = {s["scene_id"]: s for s in sb["scenes"]}
    reordered_scenes = [by_id[sid] for sid in req.ordered_scene_ids if sid in by_id]
    if not reordered_scenes:
        raise HTTPException(status_code=400, detail="No valid scene IDs provided.")
    sb["scenes"] = reordered_scenes
    sb["current_order"] = [s["scene_id"] for s in reordered_scenes]
    sb["updated_at"] = utc_now_iso()
    cd["storyboard"] = sb
    cd["updated_at"] = utc_now_iso()
    db.save_creative_direction(cd)
    applied = StoryboardService(db).apply_scene_order_to_timeline(req.project_id, reordered_scenes, sb["current_order"]) if req.apply_to_timeline else None
    return {"storyboard": sb, "applied": applied}


@router.get("/storyboard/thumb/{project_id}/{filename}")
def get_storyboard_thumb(project_id: str, filename: str):
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    p = safe_resolve_under(paths["Thumbnails"], paths["Thumbnails"] / f"sb_{project_id}" / Path(filename).name)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(str(p), media_type="image/jpeg")


# ── Module 3: Multi-Camera Intelligence ──


@router.post("/multicam/analyze")
def analyze_multicam(req: MulticamAnalyzeRequest) -> Dict[str, Any]:
    db = get_db()
    mc = MultiCamService(db).analyze_cameras(req.project_id, req.camera_video_ids, min_switch_sec=req.min_switch_sec)
    proj = db.get_project(req.project_id)
    cd = db.get_creative_direction(req.project_id) or {
        "id": f"cd_{uuid.uuid4().hex[:10]}",
        "project_id": req.project_id,
        "video_id": (proj or {}).get("source_video_id") or req.camera_video_ids[0],
        "prompt": "",
        "profile": {},
        "blueprint": {},
        "storyboard": {},
        "review": {},
        "status": "draft",
        "created_at": utc_now_iso(),
    }
    cd["multicam"] = mc
    cd["updated_at"] = utc_now_iso()
    db.save_creative_direction(cd)
    return {"multicam": mc}


@router.post("/multicam/apply")
def apply_multicam(req: MulticamApplyRequest) -> Dict[str, Any]:
    db = get_db()
    cd = db.get_creative_direction(req.project_id)
    mc = (cd or {}).get("multicam")
    if not mc or not mc.get("cameras"):
        raise HTTPException(status_code=400, detail="Run multi-cam sync analysis first.")
    res = MultiCamService(db).apply_multicam_to_timeline(
        req.project_id, mc["cameras"], mc["switches"], manual_offsets_sec=req.manual_offsets_sec
    )
    return res


# ── Module 4: Smart Silence & Speech Editor ──


class _SpeechApplyPayload(SpeechApplyRequest):
    cuts: List[Dict[str, Any]] = []


@router.post("/speech/analyze")
def analyze_speech_cuts(req: SpeechAnalyzeRequest) -> Dict[str, Any]:
    try:
        return SpeechEditorService().analyze_dialogue(req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/speech/apply")
def apply_speech_cuts(req: _SpeechApplyPayload) -> Dict[str, Any]:
    try:
        ProjectVersionService().create_snapshot(req.project_id, "Pre-Speech & Silence Edit", trigger_type="auto_speech")
        return SpeechEditorService().apply_speech_cuts(
            req.project_id,
            req.cuts,
            approved_cut_ids=req.approved_cut_ids,
            add_jump_cut_zoom=req.add_jump_cut_zoom,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ── Module 5: AI Portrait & Face Tracking ──


class PortraitTrackRequest(BaseModel):
    project_id: str
    video_id: str
    background_blur: float = 0.0
    face_tracking_enabled: bool = True
    tracked_label: str = ""
    apply_to_timeline: bool = True


@router.post("/portrait/track")
def track_portrait_and_apply(req: PortraitTrackRequest) -> Dict[str, Any]:
    db = get_db()
    vid = db.get_video(req.video_id)
    proj = db.get_project(req.project_id)
    if not vid or not proj:
        raise HTTPException(status_code=404, detail="Video or project not found")
    vpath = Path(vid["file_path"])
    traj = track_subject_trajectory(vpath, sample_interval_sec=0.8)

    if req.apply_to_timeline:
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]
        tl.face_tracking_enabled = req.face_tracking_enabled
        tl.background_blur = max(0.0, min(1.0, req.background_blur))
        if req.tracked_label.strip():
            track_ids = {t.id for t in tl.tracks}
            for pt in build_pro_director_tracks():
                if pt.id not in track_ids:
                    tl.tracks.append(pt)
            mb = traj["median_box"]
            tl.clips.append(
                TimelineClip(
                    id=f"callout_{uuid.uuid4().hex[:6]}",
                    track_id="s2_ovr",
                    source_path="",
                    label=f"Callout: {req.tracked_label.strip()[:24]}",
                    clip_type="text",
                    source_start=0.0,
                    source_end=4.0,
                    timeline_start=0.5,
                    text_overlay={
                        "text": req.tracked_label.strip(),
                        "y": f"h*{max(0.08, min(0.7, mb['cy'] - 0.18)):.2f}",
                        "color": "#38BDF8",
                        "font_size": 42,
                    },
                )
            )
        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        db.update_project_timeline(req.project_id, tl.model_dump(), undo, [])
    return {"trajectory": traj, "applied": req.apply_to_timeline}


# ── Module 6: AI Voice Studio ──


@router.get("/voice/presets")
def get_voice_presets() -> Dict[str, Any]:
    return {"presets": VOICE_PRESETS}


class VoiceAbPreviewRequest(BaseModel):
    video_id: str
    settings: VoiceFxSettings
    start_sec: float = 0.0
    duration_sec: float = 8.0


@router.post("/voice/ab-preview")
def generate_voice_ab_preview(req: VoiceAbPreviewRequest) -> Dict[str, Any]:
    try:
        return VoiceStudioService().render_ab_preview(req.video_id, req.settings, start_sec=req.start_sec, duration_sec=req.duration_sec)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/voice/preview-file/{filename}")
def stream_voice_preview_file(filename: str):
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    vo_dir = paths["Audio"] / "voice_preview"
    p = safe_resolve_under(vo_dir, vo_dir / Path(filename).name)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Preview file not found")
    return FileResponse(str(p), media_type="audio/wav")


@router.post("/voice/apply/{project_id}")
def apply_voice_fx(project_id: str, settings: VoiceFxSettings) -> Dict[str, Any]:
    try:
        return VoiceStudioService().apply_voice_fx_to_project(project_id, settings)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/voice/voiceover-upload")
async def upload_voiceover_track(
    project_id: str = Form(...),
    timeline_start: float = Form(default=0.0),
    volume: float = Form(default=1.0),
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="vo_up_") as td:
        orig = file.filename or "voiceover.wav"
        tmp = Path(td) / Path(orig).name
        with tmp.open("wb") as fh:
            shutil.copyfileobj(file.file, fh)
        await file.close()
        return VoiceStudioService().attach_voiceover_to_project(project_id, tmp, orig, timeline_start=timeline_start, volume=volume)


# ── Module 7: AI Explainer Graphics ──


@router.get("/graphics/suggest/{video_id}")
def suggest_explainer_graphics(video_id: str) -> Dict[str, Any]:
    vid = get_db().get_video(video_id)
    if not vid:
        raise HTTPException(status_code=404, detail="Video not found")
    segs = []
    if vid.get("transcript_path") and Path(vid["transcript_path"]).exists():
        segs = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8")).get("segments", [])
    return {"suggestions": suggest_explainer_graphics_from_transcript(segs), "segments_scanned": len(segs)}


@router.post("/graphics/render-add")
def render_and_add_explainer_graphic(spec: ExplainerGraphicSpec) -> Dict[str, Any]:
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    gfx_dir = paths["Projects"] / "explainer_gfx"
    gid = f"gfx_{uuid.uuid4().hex[:8]}"
    out_png = gfx_dir / f"{gid}.png"
    render_explainer_graphic(spec, out_png)

    timeline = None
    if spec.project_id:
        db = get_db()
        proj = db.get_project(spec.project_id)
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]
        tids = {t.id for t in tl.tracks}
        for pt in build_pro_director_tracks():
            if pt.id not in tids:
                tl.tracks.append(pt)
        tl.clips.append(
            TimelineClip(
                id=gid,
                track_id="v4_gfx",
                source_path=str(out_png),
                label=f"GFX: {spec.title[:22]}",
                clip_type="motion_gfx",
                source_start=0.0,
                source_end=round(spec.duration, 2),
                timeline_start=round(spec.start_time, 2),
                overlay_style={
                    "x": spec.x,
                    "y": spec.y,
                    "scale": spec.scale,
                    "opacity": 0.96,
                    "pip_layout": "card",
                    "animation_in": "pop",
                    "animation_out": "fade",
                    "fade_in": 0.25,
                    "fade_out": 0.25,
                },
            )
        )
        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        db.update_project_timeline(spec.project_id, tl.model_dump(), undo, [])
        timeline = tl.model_dump()

    return {"graphic_id": gid, "preview_url": f"/api/studio/graphics/file/{out_png.name}", "path": str(out_png), "timeline": timeline}


@router.get("/graphics/file/{filename}")
def get_explainer_graphic_file(filename: str):
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    gfx_dir = paths["Projects"] / "explainer_gfx"
    p = safe_resolve_under(gfx_dir, gfx_dir / Path(filename).name)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Graphic not found")
    return FileResponse(str(p), media_type="image/png")


# ── Module 8: Reference Shot Matching ──


@router.post("/shot-match/apply")
def run_shot_matching(req: ShotMatchRequest) -> Dict[str, Any]:
    try:
        return compare_and_match_shots(
            get_db(),
            project_id=req.project_id,
            reference_video_id=req.reference_video_id,
            match_strength=req.match_strength,
            exposure_adjust=req.exposure_adjust,
            temp_adjust=req.temp_adjust,
            contrast_adjust=req.contrast_adjust,
            saturation_adjust=req.saturation_adjust,
            protect_skin_tones=req.protect_skin_tones,
            apply_to_timeline=req.apply_to_timeline,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ── Module 9: Multilingual Video Studio (Translation, SRT/VTT Import & Export, Dubbing Consent) ──


@router.post("/subtitles/translate")
def translate_subtitles(req: SubtitleTranslateRequest) -> Dict[str, Any]:
    db = get_db()
    vid = db.get_video(req.video_id)
    if not vid:
        raise HTTPException(status_code=404, detail="Video not found")
    if not vid.get("transcript_path") or not Path(vid["transcript_path"]).exists():
        raise HTTPException(status_code=400, detail="Transcribe video first before translating captions.")

    tr_path = Path(vid["transcript_path"])
    tr = json.loads(tr_path.read_text(encoding="utf-8"))
    segs = tr.get("segments", [])
    translated, engine_used = translate_transcript_segments(segs, req.target_language, prefer_gemini=req.prefer_gemini)
    tr["segments"] = translated
    tr["language"] = req.target_language
    tr["text"] = " ".join(s["text"] for s in translated).strip()

    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    out_srt = paths["Subtitles"] / f"{req.video_id}_{req.target_language}.srt"
    out_vtt = paths["Subtitles"] / f"{req.video_id}_{req.target_language}.vtt"
    write_srt(translated, out_srt)
    write_vtt(translated, out_vtt)
    tr["srt_path"] = str(out_srt)
    tr["vtt_path"] = str(out_vtt)
    tr_path.write_text(json.dumps(tr, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"video_id": req.video_id, "language": req.target_language, "engine": engine_used, "segments": translated, "srt_path": str(out_srt), "vtt_path": str(out_vtt)}


@router.get("/subtitles/export/{video_id}")
def export_subtitle_file(video_id: str, fmt: str = Query(default="srt")):
    vid = get_db().get_video(video_id)
    if not vid or not vid.get("transcript_path") or not Path(vid["transcript_path"]).exists():
        raise HTTPException(status_code=404, detail="Transcript not found")
    tr = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8"))
    segs = tr.get("segments", [])
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    if fmt.lower() == "vtt":
        out = paths["Subtitles"] / f"{video_id}_export.vtt"
        write_vtt(segs, out)
        return Response(content=out.read_text(encoding="utf-8"), media_type="text/vtt", headers={"Content-Disposition": f'attachment; filename="{video_id}.vtt"'})
    out = paths["Subtitles"] / f"{video_id}_export.srt"
    write_srt(segs, out)
    return Response(content=out.read_text(encoding="utf-8"), media_type="application/x-subrip", headers={"Content-Disposition": f'attachment; filename="{video_id}.srt"'})


@router.post("/subtitles/import")
async def import_subtitle_file(video_id: str = Form(...), language: str = Form(default="auto"), file: UploadFile = File(...)) -> Dict[str, Any]:
    db = get_db()
    vid = db.get_video(video_id)
    if not vid:
        raise HTTPException(status_code=404, detail="Video not found")
    raw = (await file.read()).decode("utf-8", errors="replace")
    await file.close()
    segs = parse_srt_or_vtt(raw)
    if not segs:
        raise HTTPException(status_code=400, detail="Could not parse any valid SRT or WebVTT cues.")

    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    tr_path = Path(vid["transcript_path"]) if vid.get("transcript_path") else (paths["Subtitles"] / f"{video_id}_imported.transcript.json")
    srt_path = paths["Subtitles"] / f"{video_id}_imported.srt"
    vtt_path = paths["Subtitles"] / f"{video_id}_imported.vtt"
    write_srt(segs, srt_path)
    write_vtt(segs, vtt_path)
    payload = {
        "language": language,
        "text": " ".join(s["text"] for s in segs),
        "segments": segs,
        "transcript_path": str(tr_path),
        "srt_path": str(srt_path),
        "vtt_path": str(vtt_path),
    }
    tr_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    db.update_video_fields(video_id, transcript_path=str(tr_path))
    return payload


@router.post("/subtitles/dub-attach")
async def attach_dubbed_audio_track(
    project_id: str = Form(...),
    language_label: str = Form(default="Dubbed"),
    voice_owner_consent: bool = Form(default=False),
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    if not voice_owner_consent:
        raise HTTPException(status_code=403, detail="Explicit permission from the voice owner is required for dubbed/synthetic audio tracks.")
    with tempfile.TemporaryDirectory(prefix="dub_up_") as td:
        orig = file.filename or f"dub_{language_label}.wav"
        tmp = Path(td) / Path(orig).name
        with tmp.open("wb") as fh:
            shutil.copyfileobj(file.file, fh)
        await file.close()
        return VoiceStudioService().attach_voiceover_to_project(project_id, tmp, f"Dub ({language_label}) - {orig}", timeline_start=0.0, volume=1.0)


# ── Module 10: Smart Proxy & Performance Engine ──


@router.post("/proxies/generate")
def generate_proxy(req: ProxyGenerateRequest) -> Dict[str, Any]:
    try:
        return StorageService().generate_smart_proxy_file(req.video_id, resolution=req.resolution)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/proxies/list")
def list_proxies() -> Dict[str, Any]:
    svc = StorageService()
    return {"proxies": svc.list_proxies(), "resources": svc.get_system_resources()}


@router.get("/proxies/stream/{filename}")
def stream_smart_proxy(filename: str):
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    p_dir = paths["Projects"] / "proxies"
    p = safe_resolve_under(p_dir, p_dir / Path(filename).name)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Proxy not found")
    return FileResponse(str(p), media_type=mimetypes.guess_type(str(p))[0] or "video/mp4")


# ── Module 11: Project Version Control ──


class _SnapshotCreateReq(BaseModel):
    project_id: str
    label: str = "Manual Snapshot"
    notes: str = ""


class _SnapshotRestoreReq(BaseModel):
    project_id: str
    version_id: str


@router.post("/versions/snapshot")
def create_project_snapshot(req: _SnapshotCreateReq) -> Dict[str, Any]:
    return {"version": ProjectVersionService().create_snapshot(req.project_id, req.label, notes=req.notes)}


@router.get("/versions/compare")
def compare_snapshots(version_a: str = Query(...), version_b: str = Query(...)) -> Dict[str, Any]:
    return ProjectVersionService().compare_versions(version_a, version_b)


@router.get("/versions/export/{project_id}")
def export_portable_project(project_id: str) -> Dict[str, Any]:
    return ProjectVersionService().export_portable_bundle(project_id)


@router.post("/versions/import")
def import_portable_project(bundle: Dict[str, Any]) -> Dict[str, Any]:
    return ProjectVersionService().import_portable_bundle(bundle)


@router.post("/versions/restore")
def restore_snapshot(req: _SnapshotRestoreReq) -> Dict[str, Any]:
    return ProjectVersionService().restore_version(req.project_id, req.version_id)


@router.patch("/versions/{version_id}/rename")
def rename_snapshot(version_id: str, label: str = Query(...)) -> Dict[str, Any]:
    get_db().rename_project_version(version_id, label)
    return {"renamed": True, "version_id": version_id, "label": label}


@router.get("/versions/{project_id}")
def list_project_snapshots(project_id: str) -> Dict[str, Any]:
    return {"versions": get_db().list_project_versions(project_id)}


# ── Module 12: Multi-Platform Adaptation ──


@router.post("/adapt")
def adapt_project_platforms(req: MultiPlatformAdaptRequest) -> Dict[str, Any]:
    return MultiPlatformAdapter().adapt_project(
        req.project_id, req.platforms, create_child_projects=req.create_child_projects, render_exports=req.render_exports
    )


# ── Module 13: Final Quality Inspector + Safe Fixes ──


@router.post("/qc/inspect")
def run_final_quality_inspector(project_id: Optional[str] = Query(default=None), video_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    return {"qc_report": QualityControlService().run_video_qc(video_id=video_id, project_id=project_id)}


@router.post("/qc/apply-fixes")
def apply_qc_fixes(req: QcFixApplyRequest) -> Dict[str, Any]:
    ProjectVersionService().create_snapshot(req.project_id, "Pre-QC Approved Fixes", trigger_type="auto_qc")
    return QualityControlService().apply_approved_fixes(req.project_id, req.approved_fix_ids)


# ── Module 14: Brand Kit Manager ──


@router.get("/brand-kits")
def list_brand_kits() -> Dict[str, Any]:
    return {"brand_kits": get_db().list_brand_kits()}


@router.post("/brand-kits")
def upsert_brand_kit_profile(req: BrandKitProfileRequest) -> Dict[str, Any]:
    now = utc_now_iso()
    kit_id = req.id or f"bk_{uuid.uuid4().hex[:8]}"
    existing = get_db().get_brand_kit(kit_id) if req.id else None
    rec = {
        **req.model_dump(),
        "id": kit_id,
        "created_at": existing["created_at"] if existing else now,
        "updated_at": now,
    }
    get_db().upsert_brand_kit(rec)
    return {"brand_kit": get_db().get_brand_kit(kit_id)}


@router.delete("/brand-kits/{kit_id}")
def delete_brand_kit_profile(kit_id: str) -> Dict[str, Any]:
    get_db().delete_brand_kit(kit_id)
    return {"deleted": True, "id": kit_id}


@router.post("/brand-kits/{kit_id}/apply/{project_id}")
def apply_brand_kit_to_project(kit_id: str, project_id: str) -> Dict[str, Any]:
    return BrandKitManager().apply_to_project(project_id, kit_id)


# ── Module 15: Batch Video Production ──


@router.get("/batches")
def list_batches() -> Dict[str, Any]:
    return {"batches": get_db().list_batch_queues()}


@router.post("/batches")
def create_batch(req: BatchQueueCreateRequest) -> Dict[str, Any]:
    return {"batch": get_batch_service().create_and_start_batch(req.title, req.action_type, req.items)}


@router.post("/batches/{batch_id}/retry")
def retry_batch(batch_id: str) -> Dict[str, Any]:
    return {"batch": get_batch_service().retry_failed(batch_id)}


@router.post("/batches/{batch_id}/cancel")
def cancel_batch(batch_id: str) -> Dict[str, Any]:
    return {"batch": get_batch_service().cancel_batch(batch_id)}


@router.delete("/batches/{batch_id}")
def delete_batch(batch_id: str) -> Dict[str, Any]:
    db = get_db()
    b = db.get_batch_queue(batch_id)
    if not b:
        raise HTTPException(status_code=404, detail="Batch not found")
    if b.get("status") in ("running", "queued"):
        try:
            get_batch_service().cancel_batch(batch_id)
        except Exception:
            pass
    return {"deleted": db.delete_batch_queue(batch_id), "batch_id": batch_id}


# ── Module 16: Final Creative Review ──


@router.post("/review/run")
def run_creative_review(project_id: str = Query(...), video_id: str = Query(...)) -> Dict[str, Any]:
    db = get_db()
    cd = db.get_creative_direction(project_id)
    rev = FinalCreativeReviewService(db).run_review(project_id, video_id, storyboard=(cd or {}).get("storyboard"))
    return {"review": rev}


@router.post("/review/apply-fixes")
def apply_creative_review_fixes(req: QcFixApplyRequest) -> Dict[str, Any]:
    db = get_db()
    proj = db.get_project(req.project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    ProjectVersionService(db).create_snapshot(req.project_id, "Pre-Review Approved Fixes", trigger_type="auto_review")

    qc_ids = [f for f in req.approved_fix_ids if not f.startswith("rev_")]
    if qc_ids:
        QualityControlService(db).apply_approved_fixes(req.project_id, qc_ids)
        proj = db.get_project(req.project_id)

    tl = TimelineState.model_validate(proj["timeline"])
    old_tl = proj["timeline"]
    applied = list(qc_ids)
    if "rev_add_rhythm" in req.approved_fix_ids:
        for idx, c in enumerate(tl.clips):
            if c.clip_type == "video" and c.zoom_effect == "none":
                c.zoom_effect = "subtle" if idx % 2 == 0 else "punch_in"
        applied.append("rev_add_rhythm")
    if "rev_voice_fx" in req.approved_fix_ids:
        tl.voice_fx = VOICE_PRESETS["studio_podcast"]
        tl.noise_reduction = True
        tl.normalize_audio = True
        applied.append("rev_voice_fx")

    undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
    db.update_project_timeline(req.project_id, tl.model_dump(), undo, [])
    return {"project_id": req.project_id, "applied_fixes": applied, "timeline": tl.model_dump()}
