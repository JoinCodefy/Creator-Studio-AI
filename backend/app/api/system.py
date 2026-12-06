from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from ..config import APP_NAME, APP_VERSION, DEFAULT_STORAGE_ROOT, ensure_storage_layout, get_workspace_config_file, is_cloud_runtime
from ..db.database import get_db
from ..services.hardware import detect_hardware
from ..services.orchestrator import get_job_live_frame_path, get_orchestrator
from ..services.qc_service import QualityControlService
from ..services.secrets import SecretStore, get_persistent_user_config_dir, is_shared_multiuser_context
from ..services.storage import StorageService

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/health")
def health() -> dict:
    is_cloud = is_cloud_runtime()
    multi_user = is_shared_multiuser_context()
    return {
        "status": "ok",
        "app": APP_NAME,
        "version": APP_VERSION,
        "storage_mode": "hybrid_cloud" if multi_user else "local_desktop",
        "local_engine": not is_cloud,
        "multi_user_isolated": multi_user,
        "supports_client_byok": True,
        "supports_local_engine_bridge": True,
        "persistent_config_dir": None if multi_user else str(get_persistent_user_config_dir()),
    }


@router.get("/hardware")
def hardware(refresh: bool = Query(default=False)) -> dict:
    return detect_hardware(force_refresh=refresh)


@router.get("/storage")
def storage_overview() -> dict:
    return StorageService().folder_overview()


@router.get("/agents")
def list_agents() -> dict:
    orch = get_orchestrator()
    return {
        "agents": orch.get_roster(),
        "jobs": get_db().list_jobs(limit=60),
        "logs": get_db().list_agent_logs(limit=120),
    }


@router.get("/jobs")
def list_jobs(limit: int = Query(default=50, ge=1, le=200)) -> dict:
    return {"jobs": get_db().list_jobs(limit=limit)}


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = get_db().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/jobs/{job_id}/live-frame")
def get_job_live_frame(job_id: str):
    if not get_db().get_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    fp = get_job_live_frame_path(job_id)
    if not fp.exists():
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    for attempt in range(4):
        try:
            data = fp.read_bytes()
            if len(data) >= 128 and data.startswith(b"\xff\xd8") and (data.endswith(b"\xff\xd9") or attempt == 3):
                return Response(
                    content=data,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
                )
        except OSError:
            pass
        time.sleep(0.025)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/jobs/{job_id}/live-stream")
async def stream_job_live_preview(job_id: str):
    """Stream smooth multipart MJPEG live encoder frames while a job is queued/running."""
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    fp = get_job_live_frame_path(job_id)

    async def _gen():
        last_mtime = 0
        idle_checks = 0
        while True:
            sent = False
            if fp.exists():
                try:
                    st = fp.stat()
                    if st.st_mtime_ns != last_mtime and st.st_size >= 128:
                        data = fp.read_bytes()
                        if len(data) >= 128 and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
                            last_mtime = st.st_mtime_ns
                            idle_checks = 0
                            sent = True
                            yield (
                                b"--frame\r\n"
                                b"Content-Type: image/jpeg\r\n"
                                + f"Content-Length: {len(data)}\r\n\r\n".encode("ascii")
                                + data
                                + b"\r\n"
                            )
                except OSError:
                    pass
            if not sent:
                idle_checks += 1
                if idle_checks % 5 == 0:
                    j = db.get_job(job_id)
                    if not j or j.get("status") not in ("queued", "running"):
                        break
            await asyncio.sleep(0.05)

    return StreamingResponse(
        _gen(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    return get_orchestrator().cancel_job(job_id)


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str) -> dict:
    try:
        return get_orchestrator().retry_job(job_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/jobs/{job_id}")
def delete_job(job_id: str, force: bool = Query(default=False)) -> dict:
    db = get_db()
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("status") in ("running", "queued"):
        if not force:
            raise HTTPException(status_code=400, detail="Cancel active job before deleting, or set force=true.")
        try:
            get_orchestrator().cancel_job(job_id)
        except Exception:
            pass
    deleted = db.delete_job(job_id)
    try:
        get_job_live_frame_path(job_id).unlink(missing_ok=True)
    except Exception:
        pass
    return {"deleted": deleted, "job_id": job_id}


@router.delete("/jobs")
def clear_jobs(
    scope: Literal["failed", "completed", "finished"] = Query(default="failed"),
    job_type: Optional[str] = Query(default=None),
) -> dict:
    scope_map = {
        "failed": ["failed", "cancelled"],
        "completed": ["completed"],
        "finished": ["completed", "failed", "cancelled"],
    }
    count = get_db().delete_jobs_by_status(scope_map[scope], job_type=job_type)
    return {"deleted_count": count, "scope": scope}


@router.post("/qc")
def run_qc(video_id: str | None = None, project_id: str | None = None) -> dict:
    if not video_id and not project_id:
        raise HTTPException(status_code=400, detail="Provide video_id or project_id")
    return QualityControlService().run_video_qc(video_id=video_id, project_id=project_id)


@router.get("/qc")
def list_qc_reports() -> dict:
    return {"reports": get_db().list_qc_reports(limit=50)}


class BrandKitUpdate(BaseModel):
    channel_handle: str = Field(default="", max_length=40)
    watermark_enabled: bool = False
    accent_color: str = Field(default="#2DD4BF", max_length=16)
    default_captions_lang: Literal["auto", "hinglish", "en", "hi"] = "auto"
    pexels_api_key: Optional[str] = None


class WorkspaceUpdateRequest(BaseModel):
    workspace_dir: str = Field(..., min_length=2, max_length=260)


class WhisperPrepareRequest(BaseModel):
    model_size: Literal["tiny", "base", "small"] = "base"


@router.get("/brand-kit")
def get_brand_kit() -> dict:
    db = get_db()
    cfg = dict(db.get_setting("brand_kit", {}) or {})
    sec = SecretStore(DEFAULT_STORAGE_ROOT)
    px = sec.get_secret("pexels_api_key")
    return {
        "brand_kit": {
            "channel_handle": str(cfg.get("channel_handle") or ""),
            "watermark_enabled": bool(cfg.get("watermark_enabled", False)),
            "accent_color": str(cfg.get("accent_color") or "#2DD4BF"),
            "default_captions_lang": str(cfg.get("default_captions_lang") or "auto"),
            "has_pexels_key": bool(px),
            "pexels_key_masked": sec.mask_secret(px) if px else "",
        }
    }


@router.put("/brand-kit")
def update_brand_kit(req: BrandKitUpdate) -> dict:
    db = get_db()
    cfg = {
        "channel_handle": req.channel_handle.strip(),
        "watermark_enabled": req.watermark_enabled,
        "accent_color": req.accent_color.strip() or "#2DD4BF",
        "default_captions_lang": req.default_captions_lang,
    }
    db.set_setting("brand_kit", cfg)
    sec = SecretStore(DEFAULT_STORAGE_ROOT)
    if req.pexels_api_key is not None:
        cleaned = req.pexels_api_key.strip()
        if cleaned:
            sec.set_secret("pexels_api_key", cleaned)
        else:
            sec.delete_secret("pexels_api_key")
    return get_brand_kit()


def _dir_stats(folder: Path) -> dict:
    if not folder.exists():
        return {"files": 0, "bytes": 0, "mb": 0.0}
    files = [f for f in folder.rglob("*") if f.is_file()]
    total = sum(f.stat().st_size for f in files)
    return {"files": len(files), "bytes": total, "mb": round(total / (1024 * 1024), 2)}


@router.get("/cache")
def get_cache_overview() -> dict:
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    proj = paths["Projects"]
    whisper_dir = paths["Models"] / "whisper"
    proxies = _dir_stats(proj / "proxies")
    previews = _dir_stats(proj / "previews")
    broll = _dir_stats(proj / "broll_cache")
    live = _dir_stats(proj / "live_frames")
    models = _dir_stats(whisper_dir)
    reclaimable_bytes = proxies["bytes"] + previews["bytes"] + broll["bytes"] + live["bytes"]
    return {
        "storage_root": str(DEFAULT_STORAGE_ROOT),
        "workspace_config_file": str(get_workspace_config_file()),
        "whisper_ready": any(whisper_dir.glob("models--*")) if whisper_dir.exists() else False,
        "reclaimable_mb": round(reclaimable_bytes / (1024 * 1024), 2),
        "buckets": {
            "proxies": proxies,
            "previews": previews,
            "broll_cache": broll,
            "live_frames": live,
            "whisper_models": models,
        },
    }


@router.post("/cache/clear")
def clear_temp_cache() -> dict:
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    proj = paths["Projects"]
    removed_files = 0
    reclaimed_bytes = 0
    for sub in ("proxies", "previews", "broll_cache", "live_frames"):
        d = proj / sub
        if not d.exists():
            continue
        for f in d.rglob("*"):
            if f.is_file():
                try:
                    sz = f.stat().st_size
                    f.unlink(missing_ok=True)
                    removed_files += 1
                    reclaimed_bytes += sz
                except OSError:
                    pass
    return {
        "cleared_files": removed_files,
        "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2),
    }


@router.post("/workspace")
def set_workspace_dir(req: WorkspaceUpdateRequest) -> dict:
    target = Path(req.workspace_dir.strip().strip('"').strip("'")).expanduser().resolve()
    try:
        ensure_storage_layout(target)
        test_probe = target / "Database" / ".write_check"
        test_probe.write_text("ok", encoding="utf-8")
        test_probe.unlink(missing_ok=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Cannot write to folder '{target}': {exc}") from exc
    cfg_file = get_workspace_config_file()
    cfg_file.write_text(json.dumps({"workspace_dir": str(target)}, indent=2), encoding="utf-8")
    return {
        "workspace_dir": str(target),
        "restart_required": str(target) != str(DEFAULT_STORAGE_ROOT),
        "message": "Workspace saved. Restart app to load videos & projects from the new folder.",
    }


@router.post("/whisper/prepare")
def prepare_whisper_model(req: WhisperPrepareRequest) -> dict:
    from ..services.transcription import _get_whisper_model

    def _run(job_id: str, cancel, prog) -> dict:
        prog(15.0, f"Downloading / verifying Whisper '{req.model_size}' offline model...")
        _get_whisper_model(model_size=req.model_size)
        prog(100.0, f"Offline Whisper '{req.model_size}' model ready on disk")
        return {"model_size": req.model_size, "ready": True}

    return get_orchestrator().submit_job(
        "whisper_prepare",
        f"Prepare Offline Speech Model ({req.model_size})",
        "Subtitle Agent",
        req.model_dump(),
        _run,
    )
