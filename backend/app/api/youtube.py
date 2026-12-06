from __future__ import annotations

import html
import json

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from ..db.database import get_db
from ..db.models import YouTubeScheduleCreateRequest, YouTubeScheduleUpdateRequest, YouTubeUploadRequest
from ..services.orchestrator import get_orchestrator
from ..services.secrets import bind_request_client_context, get_request_session_id, reset_request_client_context
from ..services.youtube_upload import YouTubeUploadService, _resolve_app_oauth_client, get_pending_oauth_meta

router = APIRouter(prefix="/api/youtube", tags=["youtube"])
oauth_relay_router = APIRouter(prefix="/api/oauth/google", tags=["youtube"])


class ClientSecretsPayload(BaseModel):
    client_secrets_json: str


class QuickClientPayload(BaseModel):
    client_id: str
    client_secret: str


class SelectChannelPayload(BaseModel):
    channel_id: str


class DisconnectAccountPayload(BaseModel):
    account_id: str | None = None
    channel_id: str | None = None


class ImportOAuthTokenPayload(BaseModel):
    token: str
    refresh_token: str = ""
    expiry: str | None = None
    expires_in: int | None = None
    scopes: list[str] | None = None
    relay_refresh_url: str | None = None


@oauth_relay_router.get("/status")
def local_oauth_relay_status(request: Request) -> dict:
    app_cfg = _resolve_app_oauth_client()
    base = str(request.base_url).rstrip("/")
    return {
        "configured": app_cfg is not None,
        "mode": "app_default" if app_cfg else "not_configured",
        "redirect_uri": f"{base}/api/youtube/oauth/callback",
    }


@router.get("/status")
def youtube_status() -> dict:
    return YouTubeUploadService().get_status()


@router.post("/client-secrets")
def save_client_secrets(req: ClientSecretsPayload) -> dict:
    try:
        return YouTubeUploadService().save_client_secrets(req.client_secrets_json)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/quick-client")
def save_quick_client(req: QuickClientPayload) -> dict:
    try:
        return YouTubeUploadService().save_quick_client(req.client_id, req.client_secret)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/oauth/start")
def start_oauth(
    request: Request,
    redirect_uri: str | None = Query(default=None),
    login_hint: str | None = Query(default=None),
) -> dict:
    try:
        base_cb = f"{str(request.base_url).rstrip('/')}/api/youtube/oauth/callback"
        return YouTubeUploadService().create_auth_url(
            redirect_uri=redirect_uri or base_cb,
            login_hint=login_hint,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/oauth/callback", response_class=HTMLResponse)
def oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str = Query(default=""),
    error: str | None = Query(default=None),
) -> str:
    if error:
        safe_err = html.escape(error)
        return (
            "<html><body style='background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;'>"
            "<h2>Google Sign-In Cancelled</h2>"
            f"<p>Google returned: <code>{safe_err}</code>. You can close this window and retry anytime.</p>"
            "</body></html>"
        )
    if not code:
        return (
            "<html><body style='background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;'>"
            "<h2>Missing Authorization Code</h2>"
            "<p>No OAuth code received from Google. Please close this tab and try again.</p>"
            "</body></html>"
        )

    meta = get_pending_oauth_meta(state)
    ctx_tokens = None
    if meta.get("session_id") and not get_request_session_id():
        ctx_tokens = bind_request_client_context(session_id=str(meta["session_id"]))
    try:
        base_cb = f"{str(request.base_url).rstrip('/')}/api/youtube/oauth/callback"
        res = YouTubeUploadService().complete_oauth_callback(code=code, state=state, fallback_redirect_uri=base_cb)
        ch_list = res.get("channels", [])
        ch_count = len(ch_list)
        ch_names = ", ".join(html.escape(str(c.get("title") or "Channel")) for c in ch_list[:3]) or "YouTube Account"
        payload_js = json.dumps(
            {
                "type": "csai_youtube_connected",
                "selected_channel_id": res.get("selected_channel_id", ""),
                "channels_count": ch_count,
            }
        )
        return (
            "<html><body style='background:#0B0D12;color:#f4f4f5;font-family:system-ui,sans-serif;padding:40px;'>"
            "<div style='max-width:520px;margin:0 auto;border:1px solid rgba(255,255,255,0.12);border-radius:16px;padding:28px;background:#121620;'>"
            "<div style='display:inline-block;padding:4px 10px;border-radius:999px;background:rgba(16,185,129,0.18);color:#6ee7b7;font-size:12px;font-weight:700;'>Google Account Connected</div>"
            f"<h2 style='margin:14px 0 8px;'>YouTube Connected ({ch_count} channel)</h2>"
            f"<p style='color:#cbd5e1;font-size:14px;'>Channel: <strong>{ch_names}</strong><br/>Returning you to Creator Studio AI...</p>"
            "</div>"
            "<script>"
            f"try{{if(window.opener){{window.opener.postMessage({payload_js},'*');}}}}catch(e){{}}"
            "setTimeout(function(){try{window.close();}catch(e){}}, 900);"
            "</script>"
            "</body></html>"
        )
    except Exception as exc:
        safe_exc = html.escape(str(exc))
        return (
            "<html><body style='background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;'>"
            f"<h2>YouTube OAuth Error</h2><p>{safe_exc}</p></body></html>"
        )
    finally:
        if ctx_tokens is not None:
            reset_request_client_context(ctx_tokens)


@router.post("/import-oauth-token")
def import_oauth_token(req: ImportOAuthTokenPayload) -> dict:
    try:
        return YouTubeUploadService().import_oauth_token(
            token=req.token,
            refresh_token=req.refresh_token,
            expiry=req.expiry,
            expires_in=req.expires_in,
            scopes=req.scopes,
            relay_refresh_url=req.relay_refresh_url,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/select-channel")
def select_youtube_channel(req: SelectChannelPayload) -> dict:
    try:
        return YouTubeUploadService().select_channel(req.channel_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/accounts/disconnect")
def disconnect_youtube_account(req: DisconnectAccountPayload) -> dict:
    try:
        return YouTubeUploadService().disconnect_account(account_id=req.account_id, channel_id=req.channel_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/disconnect")
def disconnect_youtube() -> dict:
    return YouTubeUploadService().disconnect()


@router.get("/channels")
def list_channels() -> dict:
    try:
        return {"channels": YouTubeUploadService().list_channels()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/playlists")
def list_playlists(channel_id: str | None = Query(default=None)) -> dict:
    try:
        return {"playlists": YouTubeUploadService().list_playlists(channel_id=channel_id)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/upload")
def upload_to_youtube(req: YouTubeUploadRequest) -> dict:
    if not req.explicit_confirm:
        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation is required after reviewing preview, channel, title, description, tags, thumbnail, and privacy.",
        )
    return get_orchestrator().dispatch_youtube_upload(req)


@router.get("/history")
def upload_history() -> dict:
    return {"uploads": get_db().list_youtube_uploads(limit=100)}


@router.get("/studio-overview")
def studio_overview() -> dict:
    try:
        return YouTubeUploadService().get_studio_overview()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/schedules")
def list_schedules() -> dict:
    return {"schedules": YouTubeUploadService().list_schedules()}


@router.post("/schedules")
def create_schedule(req: YouTubeScheduleCreateRequest) -> dict:
    try:
        return YouTubeUploadService().create_schedule(req)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/schedules/{schedule_id}")
def update_schedule(schedule_id: str, req: YouTubeScheduleUpdateRequest) -> dict:
    try:
        return YouTubeUploadService().update_schedule(schedule_id, req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/schedules/{schedule_id}/run-now")
def run_schedule_now(schedule_id: str) -> dict:
    try:
        return YouTubeUploadService().trigger_schedule_upload(schedule_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/schedules/{schedule_id}")
def delete_schedule(schedule_id: str) -> dict:
    try:
        YouTubeUploadService().delete_schedule(schedule_id)
        return {"deleted": True, "schedule_id": schedule_id}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
