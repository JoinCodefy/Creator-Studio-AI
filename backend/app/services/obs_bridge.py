from __future__ import annotations

import base64
import contextvars
import hashlib
import json
import logging
import os
import re
import secrets as py_secrets
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx
import psutil
from websockets.sync.client import connect as ws_connect

from ..config import DEFAULT_STORAGE_ROOT, SUPPORTED_VIDEO_EXTS, ensure_storage_layout, is_cloud_runtime
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import ShortAdjustRenderRequest
from .ffmpeg_engine import get_ffmpeg_exe
from .secrets import SecretStore, get_secret_store, is_shared_multiuser_context
from .shorts_engine import ShortsEngine
from .storage import StorageService, probe_media

log = logging.getLogger("obs_bridge")

OBS_SETTING_KEY = "obs_studio"
OBS_PASSWORD_SECRET = "obs_ws_password"
OBS_CAPTURES_KEY = "obs_live_captures"
OBS_WATCH_EXTS = SUPPORTED_VIDEO_EXTS | {".flv", ".ts"}

_WATCHER_LOCK = threading.Lock()
_WATCHER_STOP = threading.Event()
_WATCHER_THREAD: Optional[threading.Thread] = None
_SEEN_WATCH_FILES: Dict[str, tuple[float, int]] = {}

_OBS_SETUP_LOCK = threading.Lock()
_OBS_SETUP_TASKS: Dict[str, Dict[str, Any]] = {}


def _find_obs_exe() -> Optional[str]:
    for name in ("obs64", "obs32", "obs"):
        found = shutil.which(name)
        if found:
            return found
    if os.name == "nt":
        pf = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        pf86 = Path(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)")
        local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        candidates = [
            pf / "obs-studio" / "bin" / "64bit" / "obs64.exe",
            pf86 / "obs-studio" / "bin" / "64bit" / "obs64.exe",
            local_app / "Programs" / "obs-studio" / "bin" / "64bit" / "obs64.exe",
            local_app / "Microsoft" / "WinGet" / "Links" / "obs64.exe",
        ]
        for cand in candidates:
            if cand.exists():
                return str(cand)
        wg_pkg = local_app / "Microsoft" / "WinGet" / "Packages"
        if wg_pkg.exists():
            for exe in wg_pkg.glob("*OBS*/*/bin/64bit/obs64.exe"):
                if exe.exists():
                    return str(exe)
    elif os.name == "posix":
        for cand in (Path("/Applications/OBS.app/Contents/MacOS/OBS"), Path("/usr/bin/obs"), Path("/usr/local/bin/obs")):
            if cand.exists():
                return str(cand)
    return None


def _is_obs_running() -> bool:
    try:
        for proc in psutil.process_iter(["name"]):
            nm = str(proc.info.get("name") or "").lower()
            if nm in ("obs64.exe", "obs32.exe", "obs.exe", "obs"):
                return True
    except Exception:
        pass
    return False


def _get_obs_config_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return base / "obs-studio"
    if os.name == "posix" and Path("/Applications").exists():
        return Path.home() / "Library" / "Application Support" / "obs-studio"
    return Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "obs-studio"


def _read_obs_ws_config() -> tuple[Path, Dict[str, Any]]:
    cfg_path = _get_obs_config_root() / "plugin_config" / "obs-websocket" / "config.json"
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return cfg_path, data
        except Exception:
            pass
    return cfg_path, {}


def _detect_obs_record_dir_from_profiles() -> str:
    prof_root = _get_obs_config_root() / "basic" / "profiles"
    if prof_root.exists():
        for ini in sorted(prof_root.glob("*/basic.ini")):
            try:
                txt = ini.read_text(encoding="utf-8", errors="ignore")
                for line in txt.splitlines():
                    if line.startswith("RecFilePath="):
                        p = line.split("=", 1)[1].strip().replace("\\\\", "\\")
                        if p and Path(p).exists():
                            return str(Path(p))
            except Exception:
                continue
    vids = Path.home() / "Videos"
    return str(vids) if vids.exists() else ""


def _default_obs_settings() -> Dict[str, Any]:
    return {
        "host": "127.0.0.1",
        "port": 4455,
        "enabled": False,
        "watch_folder": "",
        "auto_shorts_enabled": False,
        "duration_preset": 30,
        "subtitle_template": "fintalks_glow",
        "capture_window_sec": 45,
        "face_tracking": True,
        "zoom_animation": True,
    }


def _obs_ws_rpc(host: str, port: int, password: str, calls: List[tuple[str, Optional[Dict[str, Any]]]]) -> List[Dict[str, Any]]:
    """Execute one or more OBS WebSocket v5 requests over a short-lived authenticated session."""
    url = f"ws://{host.strip() or '127.0.0.1'}:{int(port or 4455)}"
    results: List[Dict[str, Any]] = []
    with ws_connect(url, open_timeout=3.0, close_timeout=2.0) as ws:
        hello = json.loads(ws.recv(timeout=3.0))
        if hello.get("op") != 0:
            raise RuntimeError("Unexpected handshake from OBS WebSocket")

        identify_d: Dict[str, Any] = {"rpcVersion": 1}
        auth_cfg = (hello.get("d") or {}).get("authentication")
        if auth_cfg:
            if not password:
                raise PermissionError("OBS WebSocket password required")
            secret = base64.b64encode(
                hashlib.sha256((password + auth_cfg["salt"]).encode("utf-8")).digest()
            ).decode("ascii")
            identify_d["authentication"] = base64.b64encode(
                hashlib.sha256((secret + auth_cfg["challenge"]).encode("utf-8")).digest()
            ).decode("ascii")

        ws.send(json.dumps({"op": 1, "d": identify_d}))
        identified = json.loads(ws.recv(timeout=3.0))
        if identified.get("op") != 2:
            raise PermissionError("OBS WebSocket authentication failed — verify password")

        for req_type, req_data in calls:
            req_id = f"cs_{uuid.uuid4().hex[:8]}"
            payload: Dict[str, Any] = {"requestType": req_type, "requestId": req_id}
            if req_data is not None:
                payload["requestData"] = req_data
            ws.send(json.dumps({"op": 6, "d": payload}))
            while True:
                msg = json.loads(ws.recv(timeout=4.0))
                if msg.get("op") == 7 and (msg.get("d") or {}).get("requestId") == req_id:
                    d = msg["d"]
                    status = d.get("requestStatus") or {}
                    results.append({"ok": bool(status.get("result")), "comment": status.get("comment", ""), "data": d.get("responseData") or {}})
                    break
    return results


class ObsBridgeService:
    """Connects Creator Studio AI with OBS Studio (WebSocket v5 + Recording/Replay Folder Auto-Shorts)."""

    def __init__(
        self,
        db: Optional[Database] = None,
        secrets: Optional[SecretStore] = None,
        storage_root: Optional[Path] = None,
    ) -> None:
        self.db = db or get_db()
        self.secrets = secrets or get_secret_store()
        self.storage_root = storage_root or DEFAULT_STORAGE_ROOT

    def get_settings(self) -> Dict[str, Any]:
        stored = self.db.get_setting(OBS_SETTING_KEY, {}) or {}
        merged = {**_default_obs_settings(), **stored}
        merged["has_password"] = bool(self.secrets.get_secret(OBS_PASSWORD_SECRET))
        return merged

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        cur = self.db.get_setting(OBS_SETTING_KEY, {}) or {}
        if "password" in patch and patch["password"] is not None:
            pw = str(patch.pop("password"))
            if pw:
                self.secrets.set_secret(OBS_PASSWORD_SECRET, pw)
            else:
                self.secrets.delete_secret(OBS_PASSWORD_SECRET)
        merged = {**_default_obs_settings(), **cur, **{k: v for k, v in patch.items() if v is not None}}
        self.db.set_setting(OBS_SETTING_KEY, merged)
        if merged.get("auto_shorts_enabled") and merged.get("watch_folder"):
            self.ensure_watcher_started()
        elif not merged.get("auto_shorts_enabled"):
            self.stop_watcher()
        return self.get_settings()

    def connect(self, host: str = "127.0.0.1", port: int = 4455, password: Optional[str] = None) -> Dict[str, Any]:
        pw = password if password is not None else (self.secrets.get_secret(OBS_PASSWORD_SECRET) or "")
        res = _obs_ws_rpc(
            host,
            port,
            pw,
            [
                ("GetVersion", None),
                ("GetRecordDirectory", None),
                ("GetSceneList", None),
                ("GetRecordStatus", None),
                ("GetStreamStatus", None),
            ],
        )
        ver_d, rec_dir_d, _scene_d, _rec_d, _str_d = res
        rec_dir = str((rec_dir_d.get("data") or {}).get("recordDirectory") or "")
        cfg = self.update_settings(
            {
                "host": host.strip() or "127.0.0.1",
                "port": int(port or 4455),
                "password": password,
                "enabled": True,
                "watch_folder": self.get_settings().get("watch_folder") or rec_dir,
            }
        )
        return {"connected": True, "obs_version": (ver_d.get("data") or {}).get("obsVersion", ""), "settings": cfg, **self.get_status()}

    def disconnect(self) -> Dict[str, Any]:
        self.update_settings({"enabled": False, "auto_shorts_enabled": False})
        return self.get_status(probe_live=False)

    def get_status(self, probe_live: bool = True) -> Dict[str, Any]:
        cfg = self.get_settings()
        live: Dict[str, Any] = {
            "connected": False,
            "obs_version": "",
            "streaming": False,
            "stream_timecode": "",
            "recording": False,
            "record_timecode": "",
            "record_output_path": "",
            "replay_buffer_active": False,
            "current_scene": "",
            "scenes": [],
            "record_directory": cfg.get("watch_folder") or "",
            "connection_error": "",
        }
        if probe_live and cfg.get("enabled"):
            try:
                pw = self.secrets.get_secret(OBS_PASSWORD_SECRET) or ""
                ver, rec_dir, scenes, rec_st, str_st, rep_st = _obs_ws_rpc(
                    cfg["host"],
                    cfg["port"],
                    pw,
                    [
                        ("GetVersion", None),
                        ("GetRecordDirectory", None),
                        ("GetSceneList", None),
                        ("GetRecordStatus", None),
                        ("GetStreamStatus", None),
                        ("GetReplayBufferStatus", None),
                    ],
                )
                live["connected"] = True
                live["obs_version"] = (ver.get("data") or {}).get("obsVersion", "")
                live["record_directory"] = str((rec_dir.get("data") or {}).get("recordDirectory") or cfg.get("watch_folder") or "")
                sc_data = scenes.get("data") or {}
                live["current_scene"] = sc_data.get("currentProgramSceneName", "")
                live["scenes"] = [s.get("sceneName", "") for s in sc_data.get("scenes", []) if s.get("sceneName")]
                r_data = rec_st.get("data") or {}
                live["recording"] = bool(r_data.get("outputActive"))
                live["record_timecode"] = str(r_data.get("outputTimecode") or "")
                live["record_output_path"] = str(r_data.get("outputPath") or "")
                s_data = str_st.get("data") or {}
                live["streaming"] = bool(s_data.get("outputActive"))
                live["stream_timecode"] = str(s_data.get("outputTimecode") or "")
                live["replay_buffer_active"] = bool((rep_st.get("data") or {}).get("outputActive"))
            except Exception as exc:
                live["connection_error"] = str(exc)

        captures = self.db.get_setting(OBS_CAPTURES_KEY, []) or []
        with _WATCHER_LOCK:
            watcher_alive = bool(_WATCHER_THREAD and _WATCHER_THREAD.is_alive())
        obs_exe = _find_obs_exe()
        _ws_path, ws_cfg = _read_obs_ws_config()
        with _OBS_SETUP_LOCK:
            latest_setup = next(reversed(list(_OBS_SETUP_TASKS.values())), None)
        return {
            **live,
            "settings": cfg,
            "watcher_running": watcher_alive,
            "captures": captures[:30],
            "local_bridge_required": is_cloud_runtime() or is_shared_multiuser_context(),
            "obs_installed": bool(obs_exe),
            "obs_exe_path": str(obs_exe or ""),
            "obs_running": _is_obs_running(),
            "ws_config_enabled": bool(ws_cfg.get("server_enabled")),
            "detected_record_dir": live["record_directory"] or _detect_obs_record_dir_from_profiles(),
            "setup_task": dict(latest_setup) if latest_setup else None,
        }

    def _auto_configure_obs_websocket(self, preferred_port: int = 4455) -> tuple[int, str]:
        cfg_path, ws_cfg = _read_obs_ws_config()
        port = int(ws_cfg.get("server_port") or preferred_port or 4455)
        existing_pw = str(ws_cfg.get("server_password") or "")
        saved_pw = self.secrets.get_secret(OBS_PASSWORD_SECRET) or ""

        if ws_cfg.get("server_enabled"):
            effective_pw = existing_pw if ws_cfg.get("auth_required", True) else ""
            if effective_pw:
                self.secrets.set_secret(OBS_PASSWORD_SECRET, effective_pw)
            return port, effective_pw

        effective_pw = existing_pw or saved_pw or py_secrets.token_urlsafe(12)
        new_cfg = {
            **ws_cfg,
            "alerts_enabled": False,
            "auth_required": True,
            "first_load": False,
            "server_enabled": True,
            "server_password": effective_pw,
            "server_port": port,
        }
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(new_cfg, indent=4), encoding="utf-8")
        self.secrets.set_secret(OBS_PASSWORD_SECRET, effective_pw)
        return port, effective_pw

    @staticmethod
    def _launch_obs_executable(obs_exe: str) -> None:
        creation_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(
            [obs_exe, "--disable-shutdown-check"],
            cwd=str(Path(obs_exe).parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags,
        )

    @staticmethod
    def get_setup_task(task_id: str) -> Dict[str, Any]:
        with _OBS_SETUP_LOCK:
            t = _OBS_SETUP_TASKS.get(task_id)
            if not t:
                raise FileNotFoundError(f"OBS setup task not found: {task_id}")
            return dict(t)

    def start_auto_setup(
        self,
        explicit_confirm_install: bool = False,
        enable_auto_shorts: bool = True,
        duration_preset: int = 30,
        restart_if_ws_disabled: bool = False,
    ) -> Dict[str, Any]:
        obs_exe = _find_obs_exe()
        if not obs_exe and not explicit_confirm_install:
            raise PermissionError(
                "OBS Studio system par install nahi hai. Confirm karein taaki Creator Studio AI OBS install, open aur link kar sake."
            )

        task_id = f"obs_setup_{uuid.uuid4().hex[:8]}"
        task_rec: Dict[str, Any] = {
            "task_id": task_id,
            "status": "running",
            "progress": 5.0,
            "stage": "Checking OBS Studio on this PC..." if obs_exe else "Preparing OBS Studio installation...",
            "obs_installed": bool(obs_exe),
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "error_text": "",
            "connected": False,
            "started_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
        }
        with _OBS_SETUP_LOCK:
            _OBS_SETUP_TASKS[task_id] = task_rec

        def _upd(**fields: Any) -> None:
            with _OBS_SETUP_LOCK:
                t = _OBS_SETUP_TASKS.get(task_id)
                if t:
                    t.update(fields)
                    t["updated_at"] = utc_now_iso()

        def _worker() -> None:
            try:
                cur_exe = _find_obs_exe()
                # Step 1: Install OBS Studio automatically if missing
                if not cur_exe:
                    winget = shutil.which("winget")
                    installed_ok = False
                    if winget:
                        _upd(progress=10.0, stage="Installing OBS Studio via winget...")
                        proc = subprocess.Popen(
                            [winget, "install", "--id", "OBSProject.OBSStudio", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                        cur_p = 12.0
                        assert proc.stdout is not None
                        for raw_l in proc.stdout:
                            clean = raw_l.strip()
                            if not clean:
                                continue
                            m_pct = re.search(r"(\d{1,3})\s*%", clean)
                            if m_pct:
                                cur_p = max(cur_p, min(62.0, 12.0 + float(m_pct.group(1)) * 0.5))
                            elif "downloading" in clean.lower():
                                cur_p = min(55.0, cur_p + 1.5)
                                _upd(progress=round(cur_p, 1), stage="Downloading OBS Studio...")
                            elif "installing" in clean.lower():
                                cur_p = max(cur_p, 58.0)
                                _upd(progress=round(cur_p, 1), stage="Running OBS Studio installer...")
                        rc = proc.wait(timeout=300)
                        installed_ok = rc == 0 and bool(_find_obs_exe())

                    if not installed_ok and os.name == "nt":
                        _upd(progress=15.0, stage="Fetching latest official OBS Studio Windows installer...")
                        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                            rel = client.get("https://api.github.com/repos/obsproject/obs-studio/releases/latest").json()
                        assets = rel.get("assets") or []
                        exe_asset = next(
                            (
                                a
                                for a in assets
                                if str(a.get("name", "")).lower().endswith("-windows-x64-installer.exe")
                                or str(a.get("name", "")).lower().endswith("-full-installer-x64.exe")
                            ),
                            None,
                        )
                        if not exe_asset or not exe_asset.get("browser_download_url"):
                            raise RuntimeError("Could not find official OBS Studio Windows installer release.")
                        paths = ensure_storage_layout(self.storage_root)
                        installer_path = paths["Models"] / "tools_bin" / "OBSStudioInstaller.exe"
                        installer_path.parent.mkdir(parents=True, exist_ok=True)
                        with httpx.Client(timeout=httpx.Timeout(30.0, read=180.0), follow_redirects=True) as client:
                            with client.stream("GET", exe_asset["browser_download_url"]) as resp:
                                resp.raise_for_status()
                                tot_b = int(resp.headers.get("content-length") or 0)
                                tot_mb = round(tot_b / (1024 * 1024), 1) if tot_b > 0 else 135.0
                                got = 0
                                last_e = 0.0
                                with open(installer_path, "wb") as fh:
                                    for chunk in resp.iter_bytes(chunk_size=131072):
                                        if not chunk:
                                            continue
                                        fh.write(chunk)
                                        got += len(chunk)
                                        now = time.monotonic()
                                        if now - last_e >= 0.25:
                                            last_e = now
                                            got_mb = round(got / (1024 * 1024), 1)
                                            pct = round(16.0 + min(1.0, got / max(tot_b, 120 * 1024 * 1024)) * 44.0, 1)
                                            _upd(
                                                progress=pct,
                                                stage=f"Downloading OBS Studio ({got_mb}/{tot_mb} MB)...",
                                                downloaded_mb=got_mb,
                                                total_mb=tot_mb,
                                            )
                        _upd(progress=64.0, stage="Installing OBS Studio silently...")
                        subprocess.run([str(installer_path), "/S"], check=False, timeout=240)
                        installer_path.unlink(missing_ok=True)

                    cur_exe = _find_obs_exe()
                    if not cur_exe:
                        raise RuntimeError("OBS Studio installer finished par obs64.exe path nahi mila. Windows installer / UAC confirm check karein.")

                _upd(obs_installed=True, progress=70.0, stage="Configuring OBS WebSocket v5 (Port 4455)...")
                port, pw = self._auto_configure_obs_websocket(int(self.get_settings().get("port") or 4455))

                # Step 2: Try quick connect first if OBS is already running
                already_up = _is_obs_running()
                connected_now = False
                if already_up:
                    try:
                        self.connect("127.0.0.1", port, pw)
                        connected_now = True
                    except Exception:
                        if restart_if_ws_disabled:
                            _upd(progress=74.0, stage="Restarting OBS to apply WebSocket config...")
                            for proc in psutil.process_iter(["name"]):
                                try:
                                    if str(proc.info.get("name") or "").lower() in ("obs64.exe", "obs32.exe", "obs.exe"):
                                        proc.terminate()
                                except Exception:
                                    continue
                            time.sleep(1.8)
                            already_up = False
                        else:
                            raise RuntimeError(
                                "OBS chal raha hai par WebSocket port 4455 band hai. WebSocket enable karne ke liye OBS ko ek baar close karke dubara Open & Auto-Link dabayein (ya Restart & Link allow karein)."
                            )

                # Step 3: Launch OBS app cleanly if not running
                if not already_up and not connected_now:
                    _upd(progress=78.0, stage="Opening OBS Studio app...")
                    self._launch_obs_executable(cur_exe)
                    deadline = time.monotonic() + 24.0
                    attempt = 0
                    while time.monotonic() < deadline:
                        attempt += 1
                        _upd(
                            progress=min(96.0, round(82.0 + attempt * 1.1, 1)),
                            stage="Waiting for OBS Studio WebSocket handshake...",
                        )
                        try:
                            self.connect("127.0.0.1", port, pw)
                            connected_now = True
                            break
                        except Exception:
                            time.sleep(0.8)

                if not connected_now:
                    raise RuntimeError("OBS Studio khul gaya hai, par WebSocket 4455 response nahi aaya. OBS me Tools -> WebSocket Server check karein.")

                # Step 4: Auto-enable Watch Folder + Auto-Shorts if requested
                st_after = self.get_status(probe_live=True)
                rec_dir = st_after.get("record_directory") or _detect_obs_record_dir_from_profiles()
                self.update_settings(
                    {
                        "host": "127.0.0.1",
                        "port": port,
                        "watch_folder": rec_dir,
                        "auto_shorts_enabled": bool(enable_auto_shorts and rec_dir),
                        "duration_preset": duration_preset if duration_preset in (15, 30, 45, 60) else 30,
                    }
                )
                _upd(
                    status="completed",
                    progress=100.0,
                    connected=True,
                    stage=f"OBS Studio Opened & Auto-Linked (Port {port})!",
                )
            except Exception as exc:
                _upd(status="failed", error_text=str(exc)[:400], stage=f"OBS Setup Failed: {str(exc)[:140]}")

        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(_worker,), daemon=True).start()
        return dict(task_rec)

    def control(self, action: str, scene_name: Optional[str] = None) -> Dict[str, Any]:
        cfg = self.get_settings()
        pw = self.secrets.get_secret(OBS_PASSWORD_SECRET) or ""
        act_map = {
            "start_record": ("StartRecord", None),
            "stop_record": ("StopRecord", None),
            "start_replay": ("StartReplayBuffer", None),
            "stop_replay": ("StopReplayBuffer", None),
            "save_replay": ("SaveReplayBuffer", None),
            "switch_scene": ("SetCurrentProgramScene", {"sceneName": scene_name or ""}),
        }
        if action not in act_map:
            raise ValueError(f"Unsupported OBS action: {action}")
        req_t, req_d = act_map[action]
        res = _obs_ws_rpc(cfg["host"], cfg["port"], pw, [(req_t, req_d)])[0]
        if not res["ok"] and res["comment"]:
            raise RuntimeError(res["comment"])
        return {"action": action, "response": res["data"], "status": self.get_status(probe_live=True)}

    def _record_capture_entry(self, entry: Dict[str, Any]) -> None:
        captures = list(self.db.get_setting(OBS_CAPTURES_KEY, []) or [])
        captures = [c for c in captures if c.get("id") != entry["id"]]
        captures.insert(0, entry)
        self.db.set_setting(OBS_CAPTURES_KEY, captures[:40])

    def _extract_tail_clip_from_file(self, src_path: Path, seconds: int) -> Path:
        """Non-destructively slice trailing N seconds from an active/saved OBS recording into an editable MP4."""
        paths = ensure_storage_layout(self.storage_root)
        dest_dir = paths["Videos/Raw"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        out_mp4 = dest_dir / f"OBS_Clip_{uuid.uuid4().hex[:8]}.mp4"
        ffmpeg = get_ffmpeg_exe()
        cmd = [
            ffmpeg,
            "-y",
            "-sseof",
            f"-{max(8, int(seconds))}",
            "-i",
            str(src_path),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not out_mp4.exists() or out_mp4.stat().st_size < 4096:
            # Fallback if container doesn't support -sseof cleanly: full remux/copy
            fallback_cmd = [
                ffmpeg,
                "-y",
                "-i",
                str(src_path),
                "-t",
                str(max(8, int(seconds))),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                str(out_mp4),
            ]
            proc2 = subprocess.run(fallback_cmd, capture_output=True, text=True, timeout=180)
            if proc2.returncode != 0 or not out_mp4.exists():
                raise RuntimeError(f"FFmpeg could not extract OBS clip: {proc.stderr[-300:] or proc2.stderr[-300:]}")
        return out_mp4

    def _run_short_from_clip(
        self,
        raw_vid: Dict[str, Any],
        title: str,
        duration_preset: int,
        subtitle_template: str,
        face_tracking: bool,
        zoom_animation: bool,
        capture_id: str,
    ) -> Dict[str, Any]:
        from .auto_editor_ai import select_best_short_window
        from .scene_service import analyze_audio_energy_timeline

        dur = max(2.0, float(raw_vid.get("duration") or duration_preset))
        if dur > float(duration_preset) + 0.5:
            vp_src = Path(raw_vid["file_path"])
            en_info = analyze_audio_energy_timeline(vp_src) if vp_src.exists() else {}
            start_t, end_t = select_best_short_window(
                dur,
                float(duration_preset),
                active_segments=en_info.get("active_segments"),
                energy_curve=en_info.get("energy_curve"),
            )
        else:
            start_t = 0.0
            end_t = dur
        out_vid = ShortsEngine(db=self.db).render_vertical_short(
            ShortAdjustRenderRequest(
                video_id=raw_vid["id"],
                start_time=round(start_t, 2),
                end_time=round(min(dur, max(start_t + 2.0, end_t)), 2),
                title=title,
                face_tracking=face_tracking,
                subtitle_template=subtitle_template,
                zoom_animation=zoom_animation,
                enable_motion_overlays=True,
                enable_internet_broll=False,
                resolution="shorts_1080p",
            )
        )
        self._record_capture_entry(
            {
                "id": capture_id,
                "title": title,
                "source_video_id": raw_vid["id"],
                "short_video_id": out_vid["id"],
                "short_title": out_vid["title"],
                "duration": out_vid.get("duration", 0.0),
                "status": "completed",
                "created_at": utc_now_iso(),
            }
        )
        return out_vid

    def _dispatch_obs_short_job(
        self,
        raw_vid: Dict[str, Any],
        title: str,
        duration_preset: int,
        subtitle_template: str,
        face_tracking: bool,
        zoom_animation: bool,
    ) -> Dict[str, Any]:
        job_id = f"job_obs_{uuid.uuid4().hex[:10]}"
        capture_id = f"obs_cap_{uuid.uuid4().hex[:8]}"
        now = utc_now_iso()
        job = {
            "id": job_id,
            "job_type": "obs_live_short",
            "title": f"OBS Live Short: {title}",
            "status": "running",
            "progress": 15.0,
            "stage": "Extracting & framing 9:16 vertical Short...",
            "agent_name": "OBS Live Director",
            "payload": {"source_video_id": raw_vid["id"]},
            "result": {},
            "error_text": "",
            "created_at": now,
            "updated_at": now,
        }
        self.db.create_job(job)
        self._record_capture_entry(
            {
                "id": capture_id,
                "title": title,
                "source_video_id": raw_vid["id"],
                "short_video_id": None,
                "short_title": title,
                "duration": raw_vid.get("duration", 0.0),
                "status": "processing",
                "created_at": now,
            }
        )

        def _worker() -> None:
            try:
                out_vid = self._run_short_from_clip(
                    raw_vid, title, duration_preset, subtitle_template, face_tracking, zoom_animation, capture_id
                )
                self.db.update_job(
                    job_id,
                    status="completed",
                    progress=100.0,
                    stage="9:16 Short ready",
                    result={"video": out_vid},
                )
            except Exception as exc:
                self._record_capture_entry(
                    {
                        "id": capture_id,
                        "title": title,
                        "source_video_id": raw_vid["id"],
                        "short_video_id": None,
                        "status": "failed",
                        "error": str(exc),
                        "created_at": now,
                    }
                )
                self.db.update_job(
                    job_id,
                    status="failed",
                    stage="Failed",
                    error_text=str(exc),
                )

        threading.Thread(target=_worker, daemon=True, name=f"obs_{capture_id}").start()
        return {"job": job, "capture_id": capture_id, "source_video": raw_vid}

    def capture_live_short(
        self,
        duration_sec: Optional[int] = None,
        title: str = "",
        source_file_path: Optional[str] = None,
        sync_render: bool = False,
    ) -> Dict[str, Any]:
        """Capture latest OBS Replay / Live Recording slice and turn it into a 9:16 Short."""
        cfg = self.get_settings()
        window_sec = int(duration_sec or cfg.get("capture_window_sec") or 45)
        preset = int(cfg.get("duration_preset") or 30)
        if preset not in (15, 30, 45, 60):
            preset = 30
        tpl = str(cfg.get("subtitle_template") or "fintalks_glow")
        src_path: Optional[Path] = Path(source_file_path) if source_file_path else None

        if src_path is None:
            status = self.get_status(probe_live=True)
            if status["connected"] and status["replay_buffer_active"]:
                self.control("save_replay")
                time.sleep(0.9)
            rec_out = status.get("record_output_path")
            if rec_out and Path(rec_out).exists():
                src_path = Path(rec_out)
            else:
                watch_dir = Path(status.get("record_directory") or cfg.get("watch_folder") or "")
                if watch_dir.exists() and watch_dir.is_dir():
                    cands = [
                        p
                        for p in watch_dir.iterdir()
                        if p.is_file() and p.suffix.lower() in OBS_WATCH_EXTS
                    ]
                    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                    if cands:
                        src_path = cands[0]

        if src_path is None or not src_path.exists():
            raise FileNotFoundError(
                "No active OBS recording, saved replay, or video found in Watch Folder. "
                "Start Recording / Replay Buffer in OBS or set your OBS Recording Folder path."
            )

        extracted = self._extract_tail_clip_from_file(src_path, window_sec)
        clip_title = title.strip() or f"OBS Live Highlight ({src_path.stem})"
        raw_vid = StorageService(db=self.db, storage_root=self.storage_root).register_generated_video(
            extracted, category="raw", title=clip_title, status="obs_captured", metadata={"obs_source": str(src_path)}
        )

        if sync_render:
            cap_id = f"obs_cap_{uuid.uuid4().hex[:8]}"
            short_vid = self._run_short_from_clip(
                raw_vid,
                clip_title,
                preset,
                tpl,
                bool(cfg.get("face_tracking", True)),
                bool(cfg.get("zoom_animation", True)),
                cap_id,
            )
            return {"capture_id": cap_id, "source_video": raw_vid, "short_video": short_vid}

        return self._dispatch_obs_short_job(
            raw_vid,
            clip_title,
            preset,
            tpl,
            bool(cfg.get("face_tracking", True)),
            bool(cfg.get("zoom_animation", True)),
        )

    def scan_watch_folder_once(self, process_newest: bool = False) -> Dict[str, Any]:
        cfg = self.get_settings()
        wf_str = str(cfg.get("watch_folder") or "").strip()
        if not wf_str:
            return {"files": [], "triggered": 0}
        wf_dir = Path(wf_str)
        if not wf_dir.exists() or not wf_dir.is_dir():
            return {"files": [], "triggered": 0}

        now_s = time.time()
        cands = sorted(
            [p for p in wf_dir.iterdir() if p.is_file() and p.suffix.lower() in OBS_WATCH_EXTS],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        triggered = 0
        for p in cands[:5]:
            st = p.stat()
            if (now_s - st.st_mtime) < 1.5 or st.st_size < 16384:
                continue
            key = str(p.resolve())
            sig = (round(st.st_mtime, 1), st.st_size)
            if _SEEN_WATCH_FILES.get(key) == sig:
                continue
            _SEEN_WATCH_FILES[key] = sig
            if process_newest or cfg.get("auto_shorts_enabled"):
                self.capture_live_short(source_file_path=key, sync_render=False)
                triggered += 1
                if process_newest:
                    break
        return {"files": [str(p) for p in cands[:10]], "triggered": triggered}

    def ensure_watcher_started(self) -> None:
        global _WATCHER_THREAD
        with _WATCHER_LOCK:
            if _WATCHER_THREAD and _WATCHER_THREAD.is_alive():
                return
            _WATCHER_STOP.clear()

            def _loop() -> None:
                while not _WATCHER_STOP.is_set():
                    try:
                        cfg = self.get_settings()
                        if cfg.get("auto_shorts_enabled") and cfg.get("watch_folder"):
                            self.scan_watch_folder_once(process_newest=False)
                    except Exception as exc:
                        log.debug("OBS watch loop error: %s", exc)
                    _WATCHER_STOP.wait(4.0)

            _WATCHER_THREAD = threading.Thread(target=_loop, daemon=True, name="obs_folder_watcher")
            _WATCHER_THREAD.start()

    def stop_watcher(self) -> None:
        _WATCHER_STOP.set()
