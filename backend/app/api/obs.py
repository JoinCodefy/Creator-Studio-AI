from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services.obs_bridge import ObsBridgeService

router = APIRouter(prefix="/api/obs", tags=["obs"])


class ObsConnectRequest(BaseModel):
    host: str = "127.0.0.1"
    port: int = 4455
    password: Optional[str] = None


class ObsAutoSetupRequest(BaseModel):
    explicit_confirm_install: bool = False
    enable_auto_shorts: bool = True
    duration_preset: Literal[15, 30, 45, 60] = 30
    restart_if_ws_disabled: bool = False


class ObsSettingsUpdateRequest(BaseModel):
    host: Optional[str] = None
    port: Optional[int] = None
    password: Optional[str] = None
    watch_folder: Optional[str] = None
    auto_shorts_enabled: Optional[bool] = None
    duration_preset: Optional[Literal[15, 30, 45, 60]] = None
    subtitle_template: Optional[Literal["fintalks_glow", "highlight", "word_pop", "punchy", "studio", "minimal"]] = None
    capture_window_sec: Optional[int] = None
    face_tracking: Optional[bool] = None
    zoom_animation: Optional[bool] = None


class ObsControlRequest(BaseModel):
    action: Literal["start_record", "stop_record", "start_replay", "stop_replay", "save_replay", "switch_scene"]
    scene_name: Optional[str] = None


class ObsCaptureShortRequest(BaseModel):
    duration_sec: Optional[int] = None
    title: str = ""
    source_file_path: Optional[str] = None
    sync_render: bool = False


@router.get("/status")
def obs_status(probe: bool = True) -> dict:
    return ObsBridgeService().get_status(probe_live=probe)


@router.post("/connect")
def obs_connect(req: ObsConnectRequest) -> dict:
    try:
        return ObsBridgeService().connect(host=req.host, port=req.port, password=req.password)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/disconnect")
def obs_disconnect() -> dict:
    return ObsBridgeService().disconnect()


@router.put("/settings")
def obs_update_settings(req: ObsSettingsUpdateRequest) -> dict:
    try:
        cfg = ObsBridgeService().update_settings(req.model_dump(exclude_none=True))
        return {"settings": cfg, **ObsBridgeService().get_status(probe_live=False)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/control")
def obs_control(req: ObsControlRequest) -> dict:
    try:
        return ObsBridgeService().control(req.action, scene_name=req.scene_name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/capture-short")
def obs_capture_short(req: ObsCaptureShortRequest) -> dict:
    try:
        return ObsBridgeService().capture_live_short(
            duration_sec=req.duration_sec,
            title=req.title,
            source_file_path=req.source_file_path,
            sync_render=req.sync_render,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/scan-folder")
def obs_scan_folder(process_newest: bool = False) -> dict:
    try:
        return ObsBridgeService().scan_watch_folder_once(process_newest=process_newest)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auto-setup")
def obs_auto_setup(payload: ObsAutoSetupRequest) -> dict:
    try:
        return ObsBridgeService().start_auto_setup(
            explicit_confirm_install=payload.explicit_confirm_install,
            enable_auto_shorts=payload.enable_auto_shorts,
            duration_preset=payload.duration_preset,
            restart_if_ws_disabled=payload.restart_if_ws_disabled,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/auto-setup/{task_id}")
def obs_auto_setup_status(task_id: str) -> dict:
    try:
        return ObsBridgeService().get_setup_task(task_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
