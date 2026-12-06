from __future__ import annotations

import mimetypes
import shutil
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from ..config import CATEGORY_TO_SUBDIR, DEFAULT_STORAGE_ROOT, SUPPORTED_VIDEO_EXTS, ensure_storage_layout, safe_resolve_under
from ..db.database import get_db
from ..services.storage import StorageService

router = APIRouter(prefix="/api/library", tags=["library"])


class ImportLocalPathRequest(BaseModel):
    path: str
    category: str = "raw"
    title: Optional[str] = None
    copy_file: bool = True


class RecoverVideoRequest(BaseModel):
    new_path: Optional[str] = None


class DeleteVideoRequest(BaseModel):
    confirmed: bool = False
    delete_file_from_disk: bool = True


@router.post("/scan")
def scan_library(prune_missing: bool = Query(default=True)) -> dict:
    return StorageService().scan_library(prune_missing=prune_missing)


@router.get("/videos")
def list_videos(
    category: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    include_missing: bool = Query(default=False),
) -> dict:
    svc = StorageService()
    svc.scan_library(prune_missing=True)
    items = get_db().list_videos(category=category, search=search, include_missing=include_missing)
    return {"videos": items}


@router.get("/videos/{video_id}")
def get_video(video_id: str) -> dict:
    rec = get_db().get_video(video_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Video not found")
    return rec


@router.post("/import-upload")
async def import_upload(
    file: UploadFile = File(...),
    category: str = Form(default="raw"),
    title: Optional[str] = Form(default=None),
) -> dict:
    if category not in CATEGORY_TO_SUBDIR:
        raise HTTPException(status_code=400, detail=f"Invalid category: {category}")
    ext = Path(file.filename or "video.mp4").suffix.lower()
    if ext not in SUPPORTED_VIDEO_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {ext}")

    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    dest_dir = paths[CATEGORY_TO_SUBDIR[category]]
    stem = "".join(c if c.isalnum() or c in " -_." else "_" for c in Path(file.filename or "upload").stem).strip() or "upload"
    dest = dest_dir / f"{stem}{ext}"
    if dest.exists():
        dest = dest_dir / f"{stem}_{uuid.uuid4().hex[:6]}{ext}"

    with dest.open("wb") as out:
        while chunk := await file.read(4 * 1024 * 1024):
            out.write(chunk)

    return StorageService().register_generated_video(dest, category=category, title=title or stem, status="imported")


@router.post("/import-path")
def import_local_path(req: ImportLocalPathRequest) -> dict:
    try:
        cleaned = req.path.strip().strip('"').strip("'")
        src = Path(cleaned).expanduser().resolve()
        return StorageService().import_local_file(
            src,
            category=req.category,
            title=req.title,
            copy_file=req.copy_file,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/videos/{video_id}/recover")
def recover_video(video_id: str, req: RecoverVideoRequest) -> dict:
    try:
        return StorageService().recover_missing_video(video_id, new_path_str=req.new_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/videos/{video_id}/open-folder")
def open_video_in_explorer(video_id: str) -> dict:
    import os
    import subprocess

    rec = get_db().get_video(video_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Video not found")
    vp = Path(rec["file_path"]).resolve()
    if not vp.exists():
        raise HTTPException(status_code=404, detail="Video file missing on disk")
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(vp)])
    return {"opened": True, "path": str(vp), "folder": str(vp.parent)}


@router.delete("/videos/{video_id}")
def delete_video(video_id: str, req: DeleteVideoRequest) -> dict:
    if not req.confirmed:
        raise HTTPException(status_code=400, detail="Explicit user confirmation required before deletion.")
    try:
        StorageService().delete_video(video_id, confirmed=req.confirmed, delete_file_from_disk=req.delete_file_from_disk)
        return {"deleted": True, "video_id": video_id}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/videos/{video_id}/thumbnail")
def get_video_thumbnail(video_id: str):
    rec = get_db().get_video(video_id)
    if not rec or not rec.get("thumbnail_path"):
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    tp = Path(rec["thumbnail_path"])
    if not tp.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file missing")
    safe_resolve_under(DEFAULT_STORAGE_ROOT, tp)
    return FileResponse(str(tp), media_type="image/jpeg")


@router.get("/thumbnails/{filename}")
def get_named_thumbnail(filename: str):
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    tp = safe_resolve_under(paths["Thumbnails"], filename)
    if not tp.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file not found")
    return FileResponse(str(tp), media_type="image/jpeg")


def _stream_file_with_ranges(vp: Path, request: Request, mime_type: str):
    file_size = vp.stat().st_size
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(str(vp), media_type=mime_type, headers={"Accept-Ranges": "bytes"})

    byte_range = range_header.replace("bytes=", "").split("-")
    start = int(byte_range[0]) if byte_range[0] else 0
    end = int(byte_range[1]) if len(byte_range) > 1 and byte_range[1] else min(start + 2 * 1024 * 1024 - 1, file_size - 1)
    end = min(end, file_size - 1)
    length = max(0, end - start + 1)

    def iter_bytes():
        with vp.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
    }
    return StreamingResponse(iter_bytes(), status_code=206, media_type=mime_type, headers=headers)


@router.get("/videos/{video_id}/stream")
def stream_video(video_id: str, request: Request):
    """HTTP Range-aware video streaming for smooth scrubbing and frame-accurate seeking."""
    rec = get_db().get_video(video_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Video not found")
    vp = Path(rec["file_path"])
    if not vp.exists():
        raise HTTPException(status_code=404, detail="Video file missing on disk")
    if not (rec.get("metadata") or {}).get("linked_external"):
        safe_resolve_under(DEFAULT_STORAGE_ROOT, vp)
    elif vp.suffix.lower() not in SUPPORTED_VIDEO_EXTS:
        raise HTTPException(status_code=403, detail="Unsupported video extension")

    mime_type = mimetypes.guess_type(str(vp))[0] or "video/mp4"
    return _stream_file_with_ranges(vp, request, mime_type)


@router.get("/videos/{video_id}/preview-webm")
def stream_webm_proxy(video_id: str, request: Request, start: float = Query(default=0.0, ge=0.0)):
    """Serve a fast VP8/Opus WebM proxy so HEVC/H.264 plays inside QtWebEngine & all browsers."""
    try:
        proxy_path = StorageService().get_or_build_webm_proxy(video_id, start_sec=start)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _stream_file_with_ranges(proxy_path, request, "video/webm")
