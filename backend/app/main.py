from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import ai, control_center, director, library, obs, projects, shorts, studio_v3, system, youtube
from .config import APP_NAME, APP_VERSION, DEFAULT_STORAGE_ROOT, FRONTEND_DIST_DIR, HOST, PORT, ensure_storage_layout, is_cloud_runtime
from .db.database import get_db
from .services.hardware import detect_hardware
from .services.master_orchestrator import recover_interrupted_workflows, seed_builtin_agent_profiles
from .services.obs_bridge import ObsBridgeService
from .services.secrets import bind_request_client_context, reset_request_client_context
from .services.storage import StorageService
from .services.style_analyzer import ensure_built_in_presets, ensure_fintalks_preset_style
from .services.youtube_upload import start_youtube_scheduler


def _configure_logging() -> None:
    import sys

    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    log_file = paths["Logs"] / "creator_studio.log"
    handlers: list[logging.Handler] = [logging.FileHandler(log_file, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    _configure_logging()
    ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    db = get_db()
    db.recover_interrupted_jobs()
    recover_interrupted_workflows(db)
    seed_builtin_agent_profiles(db)
    ensure_fintalks_preset_style(db)
    ensure_built_in_presets(db)
    StorageService().scan_library()
    if ObsBridgeService().get_settings().get("auto_shorts_enabled"):
        ObsBridgeService().ensure_watcher_started()
    start_youtube_scheduler()
    threading.Thread(target=detect_hardware, daemon=True).start()
    yield


app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        f"http://127.0.0.1:{PORT}",
        f"http://localhost:{PORT}",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ],
    allow_origin_regex=r"^https://.*$",
    allow_credentials=False,
    allow_private_network=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def bind_request_byok_middleware(request: Request, call_next):
    """Bind per-request BYOK key, session isolation, and Chrome Private Network Access headers."""
    client_host = (request.client.host if request.client else "") or ""
    is_local_client = client_host in ("127.0.0.1", "::1", "localhost", "testclient", "")
    shared_mode = is_cloud_runtime() or (not is_local_client)
    tokens = bind_request_client_context(
        api_key=request.headers.get("X-Gemini-Api-Key"),
        session_id=request.headers.get("X-Client-Session-Id"),
        shared_multiuser=shared_mode,
    )
    try:
        response = await call_next(request)
        if request.headers.get("Access-Control-Request-Private-Network") or request.headers.get("Origin"):
            response.headers["Access-Control-Allow-Private-Network"] = "true"
        return response
    finally:
        reset_request_client_context(tokens)

app.include_router(system.router)
app.include_router(library.router)
app.include_router(projects.router)
app.include_router(ai.router)
app.include_router(shorts.router)
app.include_router(youtube.router)
app.include_router(youtube.oauth_relay_router)
app.include_router(director.router)
app.include_router(studio_v3.router)
app.include_router(control_center.router)
app.include_router(obs.router)

if FRONTEND_DIST_DIR.exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        if full_path and candidate.is_file():
            try:
                candidate.relative_to(FRONTEND_DIST_DIR.resolve())
                return FileResponse(str(candidate))
            except ValueError:
                pass
        return FileResponse(str(FRONTEND_DIST_DIR / "index.html"))
else:

    @app.get("/")
    def api_root_status() -> dict:
        return {
            "app": APP_NAME,
            "version": APP_VERSION,
            "message": "Frontend build not found yet. Run npm run build in frontend/.",
        }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=HOST, port=PORT, reload=False)
