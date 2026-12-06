from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..db.database import get_db
from ..db.models import ShortAdjustRenderRequest, YouTubeToShortsRequest
from ..services.orchestrator import get_orchestrator
from ..services.shorts_engine import (
    NotWidescreenShortError,
    ShortsEngine,
    UnsafeURLError,
    is_youtube_shorts_url,
    validate_widescreen_for_shorts,
)
from ..services.storage import probe_media

router = APIRouter(prefix="/api/shorts", tags=["shorts"])


class ValidateSourceRequest(BaseModel):
    youtube_url: Optional[str] = None
    local_video_id: Optional[str] = None


class ImportYouTubeUrlRequest(BaseModel):
    youtube_url: str
    rights_confirmed: bool = False


def _validate_request_source(youtube_url: Optional[str], local_video_id: Optional[str]) -> dict:
    if local_video_id:
        vid = get_db().get_video(local_video_id)
        if not vid:
            raise HTTPException(status_code=404, detail="Selected local video was not found.")
        vp = Path(vid["file_path"])
        if not vp.exists():
            raise HTTPException(status_code=404, detail=f"Video file missing on disk: {vp}")
        probe = probe_media(vp)
        w = probe.get("width") or int(vid.get("width") or 0)
        h = probe.get("height") or int(vid.get("height") or 0)
        res = validate_widescreen_for_shorts(w, h)
        return {**res, "title": vid["title"], "source_type": "local"}

    if youtube_url:
        return {**ShortsEngine().probe_youtube_source(youtube_url), "source_type": "youtube"}

    raise HTTPException(status_code=400, detail="Provide either youtube_url or local_video_id.")


@router.post("/validate-source")
def validate_source(req: ValidateSourceRequest) -> dict:
    try:
        return _validate_request_source(req.youtube_url, req.local_video_id)
    except NotWidescreenShortError as exc:
        raise HTTPException(status_code=400, detail=exc.to_detail()) from exc
    except UnsafeURLError as exc:
        raise HTTPException(status_code=400, detail={"code": "UNSAFE_URL", "message": str(exc)}) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "SOURCE_ERROR", "message": str(exc)}) from exc


@router.post("/import-youtube")
def import_youtube_for_project(req: ImportYouTubeUrlRequest) -> dict:
    if not req.rights_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Please confirm you own or have permission to import this YouTube video.",
        )
    if is_youtube_shorts_url(req.youtube_url):
        raise HTTPException(
            status_code=400,
            detail=NotWidescreenShortError(
                "ALREADY_SHORT_URL",
                "Yeh pehle se ek YouTube Short video ka link hai! Shorts sirf 16:9 widescreen videos se hi banaye ja sakte hain.",
            ).to_detail(),
        )
    try:
        _validate_request_source(req.youtube_url, None)
    except NotWidescreenShortError as exc:
        raise HTTPException(status_code=400, detail=exc.to_detail()) from exc
    except UnsafeURLError as exc:
        raise HTTPException(status_code=400, detail={"code": "UNSAFE_URL", "message": str(exc)}) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "SOURCE_ERROR", "message": str(exc)}) from exc
    return get_orchestrator().dispatch_youtube_import(req.youtube_url, req.rights_confirmed)


@router.post("/generate")
def generate_shorts(req: YouTubeToShortsRequest) -> dict:
    if req.youtube_url and not req.rights_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Please confirm you own or have permission to process the YouTube URL.",
        )
    if req.youtube_url and is_youtube_shorts_url(req.youtube_url):
        raise HTTPException(
            status_code=400,
            detail=NotWidescreenShortError(
                "ALREADY_SHORT_URL",
                "Yeh pehle se ek YouTube Short video ka link hai! Shorts sirf 16:9 widescreen videos se hi banaye ja sakte hain. "
                "(This link is already a YouTube Short (/shorts/). Please provide a 16:9 widescreen video.)",
            ).to_detail(),
        )
    try:
        _validate_request_source(req.youtube_url, req.local_video_id)
    except NotWidescreenShortError as exc:
        raise HTTPException(status_code=400, detail=exc.to_detail()) from exc
    except UnsafeURLError as exc:
        raise HTTPException(status_code=400, detail={"code": "UNSAFE_URL", "message": str(exc)}) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "SOURCE_ERROR", "message": str(exc)}) from exc

    return get_orchestrator().dispatch_youtube_shorts(req)


@router.post("/render-one")
def render_adjusted_short(req: ShortAdjustRenderRequest) -> dict:
    try:
        return ShortsEngine().render_vertical_short(req)
    except NotWidescreenShortError as exc:
        raise HTTPException(status_code=400, detail=exc.to_detail()) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
