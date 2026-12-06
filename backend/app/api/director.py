from __future__ import annotations

import json
import mimetypes
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from ..db.database import get_db, utc_now_iso
from ..db.models import (
    CustomAssetUpdateRequest,
    DirectorAnalyzePlanRequest,
    DirectorApplyPlanRequest,
    DirectorControls,
    DirectorManualPlacementRequest,
    DirectorPlacement,
    DirectorPlacementPatchRequest,
    RenderRequest,
)
from ..services.asset_intelligence import AssetIntelligenceService
from ..services.media_director import MediaDirectorEngine
from ..services.orchestrator import get_orchestrator

router = APIRouter(prefix="/api/director", tags=["ai-media-director"])


@router.get("/assets")
def list_director_assets(
    project_id: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    storage_mode: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    assets = get_db().list_custom_assets(
        project_id=project_id,
        category=category,
        storage_mode=storage_mode,
        search=search,
    )
    return {"assets": assets}


@router.post("/assets/upload")
async def upload_director_assets(
    files: List[UploadFile] = File(...),
    category: str = Form(...),
    storage_mode: str = Form(default="temporary"),
    project_id: Optional[str] = Form(default=None),
    description: str = Form(default=""),
    tags_json: str = Form(default="[]"),
    prefer_gemini: bool = Form(default=True),
) -> Dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="No files provided.")
    try:
        parsed_tags = [str(t) for t in json.loads(tags_json or "[]")] if tags_json else []
    except Exception:
        parsed_tags = [t.strip() for t in str(tags_json).split(",") if t.strip()]

    svc = AssetIntelligenceService()
    uploaded: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    with tempfile.TemporaryDirectory(prefix="dir_up_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for uf in files:
            orig_name = uf.filename or f"asset_{uuid.uuid4().hex[:6]}"
            tmp_file = tmp_root / Path(orig_name).name
            try:
                with tmp_file.open("wb") as handle:
                    shutil.copyfileobj(uf.file, handle)
                rec = svc.ingest_uploaded_file(
                    temp_upload_path=tmp_file,
                    original_filename=orig_name,
                    category=category,
                    storage_mode=storage_mode,
                    project_id=project_id,
                    description=description,
                    tags=parsed_tags,
                    prefer_gemini=prefer_gemini,
                )
                uploaded.append(rec)
            except Exception as exc:
                errors.append({"filename": orig_name, "error": str(exc)})
            finally:
                try:
                    await uf.close()
                except Exception:
                    pass

    if not uploaded and errors:
        raise HTTPException(status_code=400, detail=errors[0]["error"])
    return {"assets": uploaded, "errors": errors}


@router.post("/assets/{asset_id}/replace")
async def replace_director_asset_file(
    asset_id: str,
    file: UploadFile = File(...),
    prefer_gemini: bool = Form(default=True),
) -> Dict[str, Any]:
    db = get_db()
    existing = db.get_custom_asset(asset_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Custom asset not found")

    svc = AssetIntelligenceService(db=db)
    old_path = Path(existing["file_path"])
    with tempfile.TemporaryDirectory(prefix="dir_rep_") as tmp_dir:
        orig_name = file.filename or old_path.name
        tmp_file = Path(tmp_dir) / Path(orig_name).name
        try:
            with tmp_file.open("wb") as handle:
                shutil.copyfileobj(file.file, handle)
            rec = svc.ingest_uploaded_file(
                temp_upload_path=tmp_file,
                original_filename=orig_name,
                category=existing["category"],
                storage_mode=existing["storage_mode"],
                project_id=existing.get("project_id"),
                name=existing.get("name"),
                description=existing.get("description"),
                tags=existing.get("tags"),
                prefer_gemini=prefer_gemini,
                asset_id_override=asset_id,
            )
            if old_path.exists() and str(old_path) != rec["file_path"]:
                try:
                    old_path.relative_to(svc.storage_root)
                    old_path.unlink(missing_ok=True)
                except ValueError:
                    pass
            return {"asset": rec}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            try:
                await file.close()
            except Exception:
                pass


@router.patch("/assets/{asset_id}")
def update_director_asset(asset_id: str, req: CustomAssetUpdateRequest) -> Dict[str, Any]:
    db = get_db()
    asset = db.get_custom_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Custom asset not found")

    svc = AssetIntelligenceService(db=db)
    if req.storage_mode and req.storage_mode != asset["storage_mode"]:
        asset = svc.change_storage_mode(asset_id, req.storage_mode, project_id=asset.get("project_id"))

    if req.name is not None:
        asset["name"] = req.name.strip()
    if req.description is not None:
        asset["description"] = req.description.strip()
    if req.tags is not None:
        asset["tags"] = [t.strip().lower() for t in req.tags if t.strip()]
    if req.category is not None:
        asset["category"] = req.category

    asset["updated_at"] = utc_now_iso()
    db.upsert_custom_asset(asset)
    return {"asset": asset}


@router.delete("/assets/{asset_id}")
def delete_director_asset(asset_id: str) -> Dict[str, Any]:
    try:
        return AssetIntelligenceService().delete_asset(asset_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{project_id}/cleanup-temp")
def cleanup_project_temporary_assets(project_id: str) -> Dict[str, Any]:
    return AssetIntelligenceService().cleanup_temporary_project_assets(project_id)


@router.get("/assets/{asset_id}/file")
def stream_director_asset_file(asset_id: str):
    asset = get_db().get_custom_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    p = Path(asset["file_path"])
    if not p.exists():
        raise HTTPException(status_code=404, detail="Asset file missing on disk")
    media_type = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
    return FileResponse(str(p), media_type=media_type)


@router.get("/assets/{asset_id}/preview")
def stream_director_asset_preview(asset_id: str):
    asset = get_db().get_custom_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    cand = Path(asset.get("preview_path") or asset["file_path"])
    if not cand.exists():
        cand = Path(asset["file_path"])
    if not cand.exists():
        raise HTTPException(status_code=404, detail="Preview unavailable")
    media_type = mimetypes.guess_type(str(cand))[0] or "image/png"
    return FileResponse(str(cand), media_type=media_type)


@router.post("/plan")
def start_director_plan_job(req: DirectorAnalyzePlanRequest) -> Dict[str, Any]:
    db = get_db()
    if not db.get_project(req.project_id):
        raise HTTPException(status_code=404, detail="Selected project not found")
    if not db.get_video(req.video_id):
        raise HTTPException(status_code=404, detail="Selected video not found")
    job = get_orchestrator().dispatch_director_plan(req)
    return {"job": job}


@router.get("/projects/{project_id}/plan")
def get_project_director_plan(project_id: str) -> Dict[str, Any]:
    plan = get_db().get_latest_director_plan(project_id)
    return {"plan": plan}


@router.patch("/plans/{plan_id}/placements/{placement_id}")
def patch_director_placement(plan_id: str, placement_id: str, req: DirectorPlacementPatchRequest) -> Dict[str, Any]:
    db = get_db()
    plan = db.get_director_plan(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Director plan not found")

    updated_list: List[Dict[str, Any]] = []
    target_found = False
    updates = req.model_dump(exclude_none=True)
    for item in plan.get("placements", []):
        if item.get("id") == placement_id:
            item = {**item, **updates}
            if float(item.get("end_time", 0.0)) <= float(item.get("start_time", 0.0)):
                raise HTTPException(status_code=400, detail="end_time must be greater than start_time")
            target_found = True
        updated_list.append(item)

    if not target_found:
        raise HTTPException(status_code=404, detail="Placement not found")

    plan["placements"] = updated_list
    plan["qc_report"] = MediaDirectorEngine(db).validate_and_qc_placements(
        [DirectorPlacement(**p) for p in updated_list],
        plan.get("video_analysis", {}),
        DirectorControls(**(plan.get("controls") or {})),
    )
    plan["updated_at"] = utc_now_iso()
    db.save_director_plan(plan)
    return {"plan": plan}


@router.post("/plans/{plan_id}/placements/approve-all")
def approve_all_director_placements(plan_id: str, approved: bool = Query(default=True)) -> Dict[str, Any]:
    db = get_db()
    plan = db.get_director_plan(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Director plan not found")
    for item in plan.get("placements", []):
        item["approved"] = approved
    plan["updated_at"] = utc_now_iso()
    db.save_director_plan(plan)
    return {"plan": plan}


@router.post("/plans/{plan_id}/placements/manual")
def add_manual_director_placement(plan_id: str, req: DirectorManualPlacementRequest) -> Dict[str, Any]:
    db = get_db()
    plan = db.get_director_plan(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Director plan not found")
    asset = db.get_custom_asset(req.asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    cat = asset["category"]
    kind = asset.get("analysis", {}).get("kind", "image")
    dur_default = float(asset.get("duration") or (3.5 if cat != "sound_effect" else 1.2))
    dur_default = max(0.3, min(8.0, dur_default))
    end_t = round(req.end_time if req.end_time else (req.start_time + dur_default), 2)

    if cat in ("sound_effect", "bgm"):
        track_type, track_id, asset_type = "audio", ("a3_bgm" if cat == "bgm" else "a2"), "audio"
    elif cat == "broll_video":
        track_type, track_id, asset_type = "video", "v2", "video"
    elif cat in ("overlay_sticker", "logo_brand"):
        track_type, track_id, asset_type = "overlay", "v5_stickers", ("logo" if cat == "logo_brand" else "sticker")
    else:
        track_type, track_id, asset_type = "overlay", ("v3_pip_vid" if kind == "video" else "v3_pip_img"), "pip"

    plc = DirectorPlacement(
        id=f"plc_{uuid.uuid4().hex[:8]}",
        asset_id=asset["id"],
        asset_name=asset["name"],
        category=cat,
        asset_type=asset_type,
        start_time=round(req.start_time, 2),
        end_time=end_t,
        source_trim_start=0.0,
        source_trim_end=round(end_t - req.start_time, 2) if asset_type in ("video", "audio") else None,
        track_type=track_type,
        track_id=track_id,
        placement_type="manual_placement",
        volume=req.volume if req.volume is not None else (0.16 if cat == "bgm" else 0.7),
        scale=req.scale if req.scale is not None else (1.0 if cat == "broll_video" else 0.28),
        x=req.x if req.x is not None else 0.7,
        y=req.y if req.y is not None else 0.1,
        pip_layout="fullscreen" if cat == "broll_video" else req.pip_layout,
        animation_in=req.animation_in,
        animation_out=req.animation_out,
        confidence=1.0,
        signal_breakdown={"manual_placement": 1.0},
        reason="Manually positioned by editor in Timeline Director",
        approved=True,
    )

    plan["placements"] = sorted([*plan.get("placements", []), plc.model_dump()], key=lambda x: x["start_time"])
    plan["qc_report"] = MediaDirectorEngine(db).validate_and_qc_placements(
        [DirectorPlacement(**p) for p in plan["placements"]],
        plan.get("video_analysis", {}),
        DirectorControls(**(plan.get("controls") or {})),
    )
    plan["updated_at"] = utc_now_iso()
    db.save_director_plan(plan)
    return {"plan": plan, "placement": plc.model_dump()}


@router.delete("/plans/{plan_id}/placements/{placement_id}")
def delete_director_placement(plan_id: str, placement_id: str) -> Dict[str, Any]:
    db = get_db()
    plan = db.get_director_plan(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Director plan not found")
    plan["placements"] = [p for p in plan.get("placements", []) if p.get("id") != placement_id]
    plan["qc_report"] = MediaDirectorEngine(db).validate_and_qc_placements(
        [DirectorPlacement(**p) for p in plan["placements"]],
        plan.get("video_analysis", {}),
        DirectorControls(**(plan.get("controls") or {})),
    )
    plan["updated_at"] = utc_now_iso()
    db.save_director_plan(plan)
    return {"plan": plan}


@router.post("/plans/{plan_id}/apply")
def apply_director_plan(plan_id: str, req: DirectorApplyPlanRequest) -> Dict[str, Any]:
    try:
        res = MediaDirectorEngine().apply_plan_to_timeline(plan_id, apply_approved_only=req.apply_approved_only)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    render_job = None
    if req.trigger_preview_render:
        render_job = get_orchestrator().dispatch_render(
            RenderRequest(
                project_id=req.project_id,
                resolution="1080p",
                codec="h264",
                quality="balanced",
                burn_subtitles=True,
                output_name=f"director_preview_{plan_id[-6:]}",
            )
        )
    return {**res, "render_job": render_job}


@router.post("/projects/{project_id}/undo")
def undo_project_director(project_id: str, plan_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    try:
        return MediaDirectorEngine().undo_director_apply(project_id, plan_id=plan_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/plans/{plan_id}/qc")
def rerun_director_qc(plan_id: str) -> Dict[str, Any]:
    db = get_db()
    plan = db.get_director_plan(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Director plan not found")
    qc = MediaDirectorEngine(db).validate_and_qc_placements(
        [DirectorPlacement(**p) for p in plan.get("placements", [])],
        plan.get("video_analysis", {}),
        DirectorControls(**(plan.get("controls") or {})),
    )
    plan["qc_report"] = qc
    plan["updated_at"] = utc_now_iso()
    db.save_director_plan(plan)
    return {"qc_report": qc, "plan": plan}
