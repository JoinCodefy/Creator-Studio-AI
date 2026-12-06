from __future__ import annotations

import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

# Allow programmatic video playback continuation across edited timeline cuts/chunks inside QtWebEngine
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--autoplay-policy=no-user-gesture-required")

# PyInstaller --windowed sets stdout/stderr to None; store logs cleanly in user AppData (writable even when installed under Program Files).
_BOOT_LOG_DIR = (
    Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    / "CreatorStudioAI"
    / "Logs"
)
_BOOT_LOG_DIR.mkdir(parents=True, exist_ok=True)
_BOOT_LOG_FILE = _BOOT_LOG_DIR / "desktop_boot.log"

if sys.stdout is None:
    sys.stdout = open(_BOOT_LOG_FILE, "a", encoding="utf-8", buffering=1)
if sys.stderr is None:
    sys.stderr = sys.stdout

import httpx
import uvicorn
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if not getattr(sys, "frozen", False) and str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import APP_NAME, HOST, PORT  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402


def _wait_for_server(url: str, timeout_sec: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{url}/api/system/health", timeout=1.0)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


class _ExternalLinkCatcher(QWebEnginePage):
    def acceptNavigationRequest(self, url, nav_type, is_main_frame):  # type: ignore[override]
        if url.isValid() and url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)
        return False


class StudioWebPage(QWebEnginePage):
    def createWindow(self, win_type):  # type: ignore[override]
        catcher = _ExternalLinkCatcher(self)
        return catcher

    def chooseFiles(self, mode, old_files, accepted_mime_types):  # type: ignore[override]
        is_video = any("video" in m.lower() for m in (accepted_mime_types or []))
        filt = (
            "Video Files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v);;All Files (*.*)"
            if is_video
            else "All Files (*.*)"
        )
        if mode == QWebEnginePage.FileSelectionMode.FileSelectOpenMultiple:
            files, _ = QFileDialog.getOpenFileNames(None, "Select Video File(s)", "", filt)
            return files
        file_path, _ = QFileDialog.getOpenFileName(None, "Select File", "", filt)
        return [file_path] if file_path else []


class CreatorStudioWindow(QMainWindow):
    def __init__(self, url: str, server_ref: object | None = None) -> None:
        super().__init__()
        self._server_ref = server_ref
        self.setWindowTitle(APP_NAME)
        self.resize(1440, 900)
        self.view = QWebEngineView(self)
        self.page = StudioWebPage(self.view)
        self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.view.setPage(self.page)
        self.view.setUrl(QUrl(url))
        self.setCentralWidget(self.view)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self._server_ref is not None and hasattr(self._server_ref, "should_exit"):
            try:
                setattr(self._server_ref, "should_exit", True)
            except Exception:
                pass
        super().closeEvent(event)


def _is_our_server(url: str) -> bool:
    try:
        r = httpx.get(f"{url}/api/system/health", timeout=0.8)
        return r.status_code == 200 and r.json().get("app") == APP_NAME
    except Exception:
        return False


def _pick_runtime_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])


def main() -> None:
    engine_only = any(arg in ("--engine-only", "--headless", "--server-only") for arg in sys.argv[1:])
    try:
        preferred_url = f"http://{HOST}:{PORT}"
        server_obj = None
        if _is_our_server(preferred_url):
            base_url = preferred_url
        else:
            run_port = _pick_runtime_port(PORT)
            base_url = f"http://{HOST}:{run_port}"
            config = uvicorn.Config(
                fastapi_app,
                host=HOST,
                port=run_port,
                log_level="warning",
                log_config=None,
                use_colors=False,
            )
            server_obj = uvicorn.Server(config)
            if engine_only:
                print(f"Creator Studio AI Local Engine listening on {base_url}")
                server_obj.run()
                return
            t = threading.Thread(target=server_obj.run, daemon=True)
            t.start()
            _wait_for_server(base_url, timeout_sec=20.0)

        if engine_only:
            print(f"Creator Studio AI Local Engine already active on {base_url}")
            while True:
                time.sleep(3600)

        qt_app = QApplication(sys.argv)
        qt_app.setApplicationName(APP_NAME)
        win = CreatorStudioWindow(base_url, server_ref=server_obj)
        win.show()
        sys.exit(qt_app.exec())
    except Exception:
        with open(_BOOT_LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(traceback.format_exc() + "\n")
        raise


if __name__ == "__main__":
    main()
