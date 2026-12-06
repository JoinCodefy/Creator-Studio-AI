from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import (
    CATEGORY_TO_SUBDIR,
    DEFAULT_STORAGE_ROOT,
    SUPPORTED_VIDEO_EXTS,
    ensure_storage_layout,
    get_ffmpeg_exe,
    get_ffprobe_exe,
    safe_resolve_under,
)
from ..db.database import Database, get_db


_PROXY_LOCK_GUARD = threading.Lock()
_PROXY_LOCKS: Dict[str, threading.Lock] = {}
_PREWARM_ACTIVE: set[str] = set()


def _get_proxy_lock(key: str) -> threading.Lock:
    with _PROXY_LOCK_GUARD:
        if key not in _PROXY_LOCKS:
            _PROXY_LOCKS[key] = threading.Lock()
        return _PROXY_LOCKS[key]


def probe_media(file_path: Path) -> Dict[str, Any]:
    """Extract duration, resolution, FPS, codecs, and bitrate via ffprobe."""
    ffprobe_exe = get_ffprobe_exe()
    cmd = [
        ffprobe_exe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        data = json.loads(proc.stdout)
    except Exception:
        return {}

    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})

    fps = 30.0
    rate_str = v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "30/1"
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            if d > 0:
                fps = round(float(num) / d, 3)
        except ValueError:
            pass

    def _safe_float(v: Any, default: float = 0.0) -> float:
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    def _safe_int(v: Any, default: int = 0) -> int:
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    return {
        "duration": round(_safe_float(fmt.get("duration") or v_stream.get("duration")), 3),
        "width": _safe_int(v_stream.get("width")),
        "height": _safe_int(v_stream.get("height")),
        "fps": fps,
        "codec": str(v_stream.get("codec_name") or ""),
        "audio_codec": str(a_stream.get("codec_name") or ""),
        "audio_sample_rate": _safe_int(a_stream.get("sample_rate")),
        "bitrate": _safe_int(fmt.get("bit_rate")),
        "has_audio": bool(a_stream),
    }


def generate_video_thumbnail(video_path: Path, thumb_out: Path, timestamp: float = 1.0) -> bool:
    """Extract a sharp JPEG thumbnail using FFmpeg without altering the source video."""
    thumb_out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = get_ffmpeg_exe()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-ss",
        f"{max(0.0, timestamp):.2f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        "scale=640:-2",
        "-q:v",
        "3",
        str(thumb_out),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=15.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and thumb_out.exists() and thumb_out.stat().st_size > 0:
            return True
    except Exception:
        pass
    # Retry at t=0.0 for ultra-short videos
    if timestamp > 0.0:
        return generate_video_thumbnail(video_path, thumb_out, timestamp=0.0)
    return False


class StorageService:
    """Local Creator-Studio-AI media scanner, organizer, and recovery manager."""

    def __init__(self, db: Optional[Database] = None, storage_root: Path = DEFAULT_STORAGE_ROOT) -> None:
        self.db = db or get_db()
        self.storage_root = storage_root
        self.paths = ensure_storage_layout(storage_root)

    def _stable_id_for_path(self, file_path: Path) -> str:
        digest = hashlib.sha1(str(file_path.resolve()).lower().encode("utf-8")).hexdigest()[:16]
        return f"vid_{digest}"

    def scan_library(self, prune_missing: bool = True) -> Dict[str, Any]:
        """Scan all category directories, index real files, and optionally prune deleted files from DB."""
        self.paths = ensure_storage_layout(self.storage_root)
        discovered_paths: set[str] = set()
        added_or_updated = 0

        existing_by_path = {v["file_path"]: v for v in self.db.list_videos(include_missing=True)}

        for category, rel_dir in CATEGORY_TO_SUBDIR.items():
            folder = self.paths[rel_dir]
            for item in folder.rglob("*"):
                if not item.is_file() or item.suffix.lower() not in SUPPORTED_VIDEO_EXTS:
                    continue
                resolved = str(item.resolve())
                discovered_paths.add(resolved)
                stat = item.stat()
                mod_iso = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
                cre_iso = datetime.fromtimestamp(stat.st_ctime, tz=timezone.utc).isoformat()
                prev = existing_by_path.get(resolved)

                # Skip re-probing unchanged indexed files unless thumbnail or metadata probe failed previously
                if (
                    prev
                    and prev.get("modified_at") == mod_iso
                    and prev.get("file_size") == stat.st_size
                    and not prev.get("missing")
                    and float(prev.get("duration") or 0) > 0
                    and int(prev.get("width") or 0) > 0
                ):
                    if prev.get("thumbnail_path") and Path(prev["thumbnail_path"]).exists():
                        continue

                probe = probe_media(item)
                vid_id = prev["id"] if prev else self._stable_id_for_path(item)
                thumb_path = self.paths["Thumbnails"] / f"{vid_id}.jpg"
                thumb_ts = min(max(probe.get("duration", 2.0) * 0.25, 0.2), 5.0)
                if not thumb_path.exists():
                    generate_video_thumbnail(item, thumb_path, timestamp=thumb_ts)

                record = {
                    "id": vid_id,
                    "title": prev["title"] if prev else item.stem,
                    "file_path": resolved,
                    "category": category,
                    "duration": probe.get("duration", 0.0),
                    "width": probe.get("width", 0),
                    "height": probe.get("height", 0),
                    "fps": probe.get("fps", 30.0),
                    "codec": probe.get("codec", ""),
                    "audio_codec": probe.get("audio_codec", ""),
                    "bitrate": probe.get("bitrate", 0),
                    "file_size": stat.st_size,
                    "created_at": prev["created_at"] if prev else cre_iso,
                    "modified_at": mod_iso,
                    "status": prev["status"] if prev else ("ready" if category != "raw" else "raw"),
                    "youtube_status": prev["youtube_status"] if prev else "not_uploaded",
                    "thumbnail_path": str(thumb_path) if thumb_path.exists() else None,
                    "transcript_path": prev.get("transcript_path") if prev else None,
                    "metadata": {**(prev.get("metadata", {}) if prev else {}), "has_audio": probe.get("has_audio", True)},
                    "missing": False,
                }
                self.db.upsert_video(record)
                added_or_updated += 1

        missing_count = 0
        pruned_count = 0
        for path_str, row in existing_by_path.items():
            if path_str not in discovered_paths:
                exists_now = Path(path_str).exists()
                if exists_now and (row.get("metadata") or {}).get("linked_external"):
                    if row.get("missing"):
                        self.db.update_video_fields(row["id"], missing=False)
                elif not exists_now:
                    if prune_missing:
                        # Remove missing DB record + local thumbnail cache cleanly so deleted videos disappear
                        tp = row.get("thumbnail_path")
                        if tp:
                            try:
                                safe_resolve_under(self.storage_root, Path(tp)).unlink(missing_ok=True)
                            except Exception:
                                pass
                        self.db.delete_video(row["id"])
                        pruned_count += 1
                    else:
                        self.db.update_video_fields(row["id"], missing=True)
                        missing_count += 1

        self.db.heal_orphaned_projects()
        return {
            "scanned_count": len(discovered_paths),
            "updated_count": added_or_updated,
            "missing_count": missing_count,
            "pruned_count": pruned_count,
            "storage_root": str(self.storage_root),
        }

    def register_generated_video(
        self,
        file_path: Path,
        category: str,
        title: Optional[str] = None,
        status: str = "rendered",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Index a newly exported/downloaded video into SQLite and generate its thumbnail."""
        resolved = file_path.resolve()
        probe = probe_media(resolved)
        stat = resolved.stat()
        vid_id = self._stable_id_for_path(resolved)
        thumb_path = self.paths["Thumbnails"] / f"{vid_id}.jpg"
        generate_video_thumbnail(resolved, thumb_path, timestamp=min(max(probe.get("duration", 1.0) * 0.25, 0.2), 3.0))
        now = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
        rec = {
            "id": vid_id,
            "title": title or resolved.stem,
            "file_path": str(resolved),
            "category": category,
            "duration": probe.get("duration", 0.0),
            "width": probe.get("width", 0),
            "height": probe.get("height", 0),
            "fps": probe.get("fps", 30.0),
            "codec": probe.get("codec", ""),
            "audio_codec": probe.get("audio_codec", ""),
            "bitrate": probe.get("bitrate", 0),
            "file_size": stat.st_size,
            "created_at": now,
            "modified_at": now,
            "status": status,
            "youtube_status": "not_uploaded",
            "thumbnail_path": str(thumb_path) if thumb_path.exists() else None,
            "metadata": metadata or {},
            "missing": False,
        }
        self.db.upsert_video(rec)
        out = self.db.get_video(vid_id) or rec
        codec = str(out.get("codec") or "").lower()
        if category in ("raw", "reference", "edited", "final_1080p", "final_2k") and codec and "h264" not in codec:
            self.prewarm_webm_proxy_async(out["id"])
        return out

    def prewarm_webm_proxy_async(self, video_id: str) -> None:
        """Build initial 60s WebM proxy chunk asynchronously so non-H264 previews open immediately."""
        with _PROXY_LOCK_GUARD:
            if video_id in _PREWARM_ACTIVE:
                return
            _PREWARM_ACTIVE.add(video_id)

        def _worker() -> None:
            try:
                self.get_or_build_webm_proxy(video_id, start_sec=0.0)
            except Exception:
                pass
            finally:
                with _PROXY_LOCK_GUARD:
                    _PREWARM_ACTIVE.discard(video_id)

        threading.Thread(target=_worker, daemon=True, name=f"proxy-warm-{video_id[:6]}").start()

    def import_local_file(
        self,
        src_path: Path,
        category: str = "raw",
        title: Optional[str] = None,
        copy_file: bool = True,
    ) -> Dict[str, Any]:
        """Import a local video either by copying into Creator-Studio-AI or linking read-only in place."""
        if category not in CATEGORY_TO_SUBDIR:
            raise ValueError(f"Unsupported category: {category}")
        if not src_path.exists() or not src_path.is_file():
            raise FileNotFoundError(f"Source file not found: {src_path}")
        if src_path.suffix.lower() not in SUPPORTED_VIDEO_EXTS:
            raise ValueError(f"Unsupported video format: {src_path.suffix}")

        safe_stem = "".join(c if c.isalnum() or c in " -_." else "_" for c in src_path.stem).strip() or "video"
        if not copy_file:
            return self.register_generated_video(
                src_path.resolve(),
                category=category,
                title=title or safe_stem,
                status="linked",
                metadata={"linked_external": True},
            )

        dest_dir = self.paths[CATEGORY_TO_SUBDIR[category]]
        dest = dest_dir / f"{safe_stem}{src_path.suffix.lower()}"
        if dest.exists():
            dest = dest_dir / f"{safe_stem}_{uuid.uuid4().hex[:6]}{src_path.suffix.lower()}"
        shutil.copy2(src_path, dest)
        return self.register_generated_video(dest, category=category, title=title or safe_stem, status="imported")

    def get_or_build_webm_proxy(self, video_id: str, start_sec: float = 0.0, max_duration_sec: float = 60.0) -> Path:
        """Build and cache a lightweight VP8/Opus WebM preview proxy for universal desktop/browser playback."""
        rec = self.db.get_video(video_id)
        if not rec:
            raise FileNotFoundError("Video not found")
        src = Path(rec["file_path"])
        if not src.exists():
            raise FileNotFoundError(f"Video file missing: {src}")

        proxy_dir = self.paths["Projects"] / "proxies"
        proxy_dir.mkdir(parents=True, exist_ok=True)

        # Remove stale abandoned temp files older than 5 minutes so disk stays tidy
        now_epoch = time.time()
        for stale in proxy_dir.glob("*.tmp.webm"):
            try:
                if (now_epoch - stale.stat().st_mtime) > 300:
                    stale.unlink(missing_ok=True)
            except OSError:
                pass

        probe = probe_media(src)
        dur = float(probe.get("duration") or rec.get("duration") or 0.0)
        is_long = dur > (max_duration_sec + 20.0)
        bucket = int(max(0.0, start_sec) // 60) * 60 if is_long else 0
        suffix = f"_s{bucket}" if is_long else ""
        proxy_out = proxy_dir / f"{video_id}{suffix}.webm"

        lock = _get_proxy_lock(f"{video_id}{suffix}")
        with lock:
            has_audio = probe.get("has_audio", False)
            if proxy_out.exists() and proxy_out.stat().st_size > 1024:
                if has_audio and not probe_media(proxy_out).get("has_audio", False):
                    proxy_out.unlink(missing_ok=True)
                else:
                    return proxy_out

            def _run_proxy_encode(use_hwaccel: bool) -> bool:
                tmp_out = proxy_dir / f"{video_id}{suffix}.{uuid.uuid4().hex[:6]}.tmp.webm"
                cmd = [get_ffmpeg_exe(), "-y"]
                if use_hwaccel:
                    cmd.extend(["-hwaccel", "auto"])
                if is_long:
                    cmd.extend(["-ss", str(bucket), "-t", str(int(max_duration_sec))])
                cmd.extend(
                    [
                        "-i",
                        str(src),
                        "-vf",
                        "scale='min(480,iw)':-2" if is_long else "scale='min(640,iw)':-2",
                        "-c:v",
                        "libvpx",
                        "-deadline",
                        "realtime",
                        "-cpu-used",
                        "12",
                        "-threads",
                        "8",
                        "-b:v",
                        "650k" if is_long else "850k",
                    ]
                )
                if has_audio:
                    cmd.extend(["-c:a", "libopus", "-b:a", "64k"])
                else:
                    cmd.append("-an")
                cmd.append(str(tmp_out))

                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=120,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if proc.returncode == 0 and tmp_out.exists() and tmp_out.stat().st_size > 1024:
                    tmp_out.replace(proxy_out)
                    return True
                tmp_out.unlink(missing_ok=True)
                if not use_hwaccel:
                    raise RuntimeError(f"Preview proxy generation failed: {(proc.stderr or '')[-300:]}")
                return False

            if not _run_proxy_encode(True):
                _run_proxy_encode(False)
            return proxy_out

    def recover_missing_video(self, video_id: str, new_path_str: Optional[str] = None) -> Dict[str, Any]:
        """Recover a missing video by searching Creator-Studio-AI or relinking to a valid file."""
        rec = self.db.get_video(video_id)
        if not rec:
            raise FileNotFoundError("Video record not found")

        if new_path_str:
            candidate = Path(new_path_str).expanduser().resolve()
            if not candidate.exists():
                raise FileNotFoundError(f"Relink target does not exist: {candidate}")
        else:
            filename = Path(rec["file_path"]).name
            matches = list(self.storage_root.rglob(filename))
            if not matches:
                raise FileNotFoundError(f"Could not find '{filename}' inside {self.storage_root}")
            candidate = matches[0].resolve()

        probe = probe_media(candidate)
        stat = candidate.stat()
        self.db.update_video_fields(
            video_id,
            file_path=str(candidate),
            duration=probe.get("duration", rec["duration"]),
            width=probe.get("width", rec["width"]),
            height=probe.get("height", rec["height"]),
            file_size=stat.st_size,
            missing=False,
        )
        return self.db.get_video(video_id) or rec

    def delete_video(self, video_id: str, confirmed: bool = False, delete_file_from_disk: bool = True) -> None:
        if not confirmed:
            raise PermissionError("Explicit confirmation required before deleting any video.")
        rec = self.db.get_video(video_id)
        if not rec:
            raise FileNotFoundError("Video not found")
        if delete_file_from_disk and not (rec.get("metadata") or {}).get("linked_external"):
            p = Path(rec["file_path"])
            if p.exists():
                try:
                    safe_resolve_under(self.storage_root, p)
                    p.unlink()
                except ValueError:
                    pass
        if rec.get("thumbnail_path"):
            tp = Path(rec["thumbnail_path"])
            if tp.exists():
                try:
                    safe_resolve_under(self.storage_root, tp)
                    tp.unlink()
                except Exception:
                    pass
        self.db.delete_video(video_id)

    def folder_overview(self) -> Dict[str, Any]:
        self.paths = ensure_storage_layout(self.storage_root)
        folders = []
        for rel in CATEGORY_TO_SUBDIR.values():
            p = self.paths[rel]
            files = [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in SUPPORTED_VIDEO_EXTS]
            size_bytes = sum(f.stat().st_size for f in files)
            folders.append({"folder": rel, "path": str(p), "file_count": len(files), "size_bytes": size_bytes})
        return {"storage_root": str(self.storage_root), "folders": folders, "resources": self.get_system_resources()}

    def get_system_resources(self) -> Dict[str, Any]:
        """Measure free disk space, low-disk warning threshold, and system RAM availability."""
        try:
            du = shutil.disk_usage(str(self.storage_root))
            free_gb = round(du.free / (1024**3), 2)
            total_gb = round(du.total / (1024**3), 2)
        except Exception:
            free_gb, total_gb = 0.0, 0.0

        ram_free_gb = None
        if os.name == "nt":
            try:
                import ctypes

                class _MemStat(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_uint32),
                        ("dwMemoryLoad", ctypes.c_uint32),
                        ("ullTotalPhys", ctypes.c_uint64),
                        ("ullAvailPhys", ctypes.c_uint64),
                        ("ullTotalPageFile", ctypes.c_uint64),
                        ("ullAvailPageFile", ctypes.c_uint64),
                        ("ullTotalVirtual", ctypes.c_uint64),
                        ("ullAvailVirtual", ctypes.c_uint64),
                        ("sullAvailExtendedVirtual", ctypes.c_uint64),
                    ]

                ms = _MemStat()
                ms.dwLength = ctypes.sizeof(_MemStat)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                    ram_free_gb = round(ms.ullAvailPhys / (1024**3), 2)
            except Exception:
                pass

        return {
            "disk_free_gb": free_gb,
            "disk_total_gb": total_gb,
            "low_disk_warning": bool(free_gb > 0 and free_gb < 5.0),
            "ram_available_gb": ram_free_gb,
        }

    def generate_smart_proxy_file(self, video_id: str, resolution: str = "480p") -> Dict[str, Any]:
        """Generate a selectable-resolution full MP4 H.264 proxy for smooth NLE scrubbing while preserving original master."""
        rec = self.db.get_video(video_id)
        if not rec:
            raise FileNotFoundError("Video not found")
        src = Path(rec["file_path"])
        if not src.exists():
            raise FileNotFoundError(f"Source file missing: {src}")

        height_map = {"360p": 360, "480p": 480, "720p": 720}
        target_h = height_map.get(resolution, 480)
        proxy_dir = self.paths["Projects"] / "proxies"
        proxy_dir.mkdir(parents=True, exist_ok=True)
        out_mp4 = proxy_dir / f"{video_id}_{resolution}.mp4"
        if out_mp4.exists() and out_mp4.stat().st_size > 2048:
            return {"video_id": video_id, "resolution": resolution, "proxy_path": str(out_mp4), "cached": True, "size_bytes": out_mp4.stat().st_size}

        probe = probe_media(src)
        tmp_mp4 = proxy_dir / f"{video_id}_{resolution}.{uuid.uuid4().hex[:6]}.tmp.mp4"
        cmd = [
            get_ffmpeg_exe(), "-y", "-i", str(src),
            "-vf", f"scale=-2:'min({target_h},ih)',format=yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
            "-movflags", "+faststart",
        ]
        if probe.get("has_audio"):
            cmd.extend(["-c:a", "aac", "-b:a", "128k"])
        else:
            cmd.append("-an")
        cmd.append(str(tmp_mp4))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode != 0 or not tmp_mp4.exists():
            tmp_mp4.unlink(missing_ok=True)
            raise RuntimeError(f"Smart proxy generation failed: {(proc.stderr or '')[-300:]}")
        tmp_mp4.replace(out_mp4)
        return {"video_id": video_id, "resolution": resolution, "proxy_path": str(out_mp4), "cached": False, "size_bytes": out_mp4.stat().st_size}

    def list_proxies(self) -> List[Dict[str, Any]]:
        proxy_dir = self.paths["Projects"] / "proxies"
        if not proxy_dir.exists():
            return []
        items = []
        for f in sorted(proxy_dir.glob("*")):
            if f.is_file() and f.suffix.lower() in (".mp4", ".webm"):
                items.append({"filename": f.name, "path": str(f), "size_bytes": f.stat().st_size})
        return items
