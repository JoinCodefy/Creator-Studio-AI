from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe SQLite WAL persistence layer for Creator Studio AI."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        if db_path is None:
            paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
            db_path = paths["Database"] / "creator_studio.db"
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS videos (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    file_path TEXT UNIQUE NOT NULL,
                    category TEXT NOT NULL,
                    duration REAL DEFAULT 0,
                    width INTEGER DEFAULT 0,
                    height INTEGER DEFAULT 0,
                    fps REAL DEFAULT 30,
                    codec TEXT DEFAULT '',
                    audio_codec TEXT DEFAULT '',
                    bitrate INTEGER DEFAULT 0,
                    file_size INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    modified_at TEXT NOT NULL,
                    status TEXT DEFAULT 'imported',
                    youtube_status TEXT DEFAULT 'not_uploaded',
                    thumbnail_path TEXT,
                    transcript_path TEXT,
                    metadata_json TEXT DEFAULT '{}',
                    missing INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'manual',
                    source_video_id TEXT,
                    style_profile_id TEXT,
                    timeline_json TEXT NOT NULL,
                    undo_stack_json TEXT NOT NULL DEFAULT '[]',
                    redo_stack_json TEXT NOT NULL DEFAULT '[]',
                    width INTEGER DEFAULT 1920,
                    height INTEGER DEFAULT 1080,
                    fps REAL DEFAULT 30,
                    status TEXT DEFAULT 'draft',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS style_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    reference_video_ids_json TEXT NOT NULL DEFAULT '[]',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    ai_profile_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    job_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    progress REAL DEFAULT 0.0,
                    stage TEXT DEFAULT 'queued',
                    agent_name TEXT DEFAULT 'Director Agent',
                    payload_json TEXT DEFAULT '{}',
                    result_json TEXT DEFAULT '{}',
                    error_text TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agent_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT,
                    agent_name TEXT NOT NULL,
                    level TEXT NOT NULL DEFAULT 'INFO',
                    message TEXT NOT NULL,
                    structured_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS gemini_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    model TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    input_tokens_est INTEGER DEFAULT 0,
                    output_tokens_est INTEGER DEFAULT 0,
                    latency_ms INTEGER DEFAULT 0,
                    used_media_upload INTEGER DEFAULT 0,
                    error_code TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS qc_reports (
                    id TEXT PRIMARY KEY,
                    target_path TEXT NOT NULL,
                    project_id TEXT,
                    passed INTEGER NOT NULL DEFAULT 0,
                    issues_json TEXT NOT NULL DEFAULT '[]',
                    checks_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS youtube_uploads (
                    id TEXT PRIMARY KEY,
                    video_id TEXT NOT NULL,
                    channel_id TEXT DEFAULT '',
                    channel_title TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    tags_json TEXT DEFAULT '[]',
                    category_id TEXT DEFAULT '22',
                    privacy_status TEXT NOT NULL DEFAULT 'private',
                    made_for_kids INTEGER DEFAULT 0,
                    thumbnail_path TEXT,
                    youtube_video_id TEXT DEFAULT '',
                    youtube_url TEXT DEFAULT '',
                    publish_at TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    error_text TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS youtube_schedules (
                    id TEXT PRIMARY KEY,
                    video_id TEXT DEFAULT '',
                    source_job_id TEXT DEFAULT '',
                    channel_id TEXT DEFAULT '',
                    channel_title TEXT DEFAULT '',
                    playlist_id TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    tags_json TEXT DEFAULT '[]',
                    category_id TEXT DEFAULT '22',
                    privacy_status TEXT NOT NULL DEFAULT 'private',
                    made_for_kids INTEGER DEFAULT 0,
                    thumbnail_path TEXT,
                    scheduled_for TEXT NOT NULL,
                    schedule_mode TEXT NOT NULL DEFAULT 'local_auto_queue',
                    status TEXT NOT NULL DEFAULT 'scheduled',
                    youtube_upload_id TEXT DEFAULT '',
                    youtube_video_id TEXT DEFAULT '',
                    youtube_url TEXT DEFAULT '',
                    error_text TEXT DEFAULT '',
                    explicit_confirm INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS custom_assets (
                    id TEXT PRIMARY KEY,
                    project_id TEXT,
                    category TEXT NOT NULL,
                    storage_mode TEXT NOT NULL DEFAULT 'temporary',
                    name TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    preview_path TEXT DEFAULT '',
                    mime_type TEXT DEFAULT '',
                    asset_format TEXT NOT NULL,
                    file_size INTEGER DEFAULT 0,
                    duration REAL DEFAULT 0.0,
                    width INTEGER DEFAULT 0,
                    height INTEGER DEFAULT 0,
                    fps REAL DEFAULT 0.0,
                    has_alpha INTEGER DEFAULT 0,
                    has_audio INTEGER DEFAULT 0,
                    description TEXT DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    analysis_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_custom_assets_proj ON custom_assets(project_id, storage_mode, category);

                CREATE TABLE IF NOT EXISTS director_plans (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'ai_assisted',
                    controls_json TEXT NOT NULL DEFAULT '{}',
                    video_analysis_json TEXT NOT NULL DEFAULT '{}',
                    placements_json TEXT NOT NULL DEFAULT '[]',
                    qc_report_json TEXT NOT NULL DEFAULT '{}',
                    pre_apply_timeline_json TEXT DEFAULT '',
                    applied INTEGER NOT NULL DEFAULT 0,
                    preview_output_path TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'draft',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_director_plans_proj ON director_plans(project_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS brand_kits (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    channel_handle TEXT DEFAULT '',
                    logo_path TEXT DEFAULT '',
                    watermark_enabled INTEGER DEFAULT 0,
                    watermark_position TEXT DEFAULT 'top_right',
                    primary_color TEXT DEFAULT '#6366F1',
                    secondary_color TEXT DEFAULT '#F59E0B',
                    font_family TEXT DEFAULT 'Segoe UI Bold',
                    subtitle_template TEXT DEFAULT 'fintalks_glow',
                    intro_path TEXT DEFAULT '',
                    outro_path TEXT DEFAULT '',
                    lower_third_style TEXT DEFAULT 'glass_card',
                    cta_text TEXT DEFAULT 'Subscribe for more!',
                    thumbnail_layout TEXT DEFAULT 'bold_left',
                    export_defaults_json TEXT NOT NULL DEFAULT '{}',
                    is_default INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS project_versions (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    trigger_type TEXT NOT NULL DEFAULT 'manual',
                    notes TEXT DEFAULT '',
                    snapshot_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_proj_ver ON project_versions(project_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS creative_directions (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    prompt TEXT NOT NULL DEFAULT '',
                    audience TEXT DEFAULT 'General Creators & Viewers',
                    category TEXT DEFAULT 'Educational / Explainer',
                    profile_json TEXT NOT NULL DEFAULT '{}',
                    blueprint_json TEXT NOT NULL DEFAULT '{}',
                    storyboard_json TEXT NOT NULL DEFAULT '{}',
                    multicam_json TEXT NOT NULL DEFAULT '{}',
                    review_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'draft',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cd_proj ON creative_directions(project_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS batch_queues (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    items_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'queued',
                    progress REAL DEFAULT 0.0,
                    completed_count INTEGER DEFAULT 0,
                    failed_count INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agent_workflows (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'auto_pilot',
                    prompt TEXT NOT NULL DEFAULT '',
                    profile_id TEXT DEFAULT '',
                    resource_limits_json TEXT NOT NULL DEFAULT '{}',
                    selected_tools_json TEXT NOT NULL DEFAULT '{}',
                    selected_models_json TEXT NOT NULL DEFAULT '{}',
                    nodes_json TEXT NOT NULL DEFAULT '[]',
                    logs_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'planned',
                    paused INTEGER DEFAULT 0,
                    progress REAL DEFAULT 0.0,
                    error_text TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wf_proj ON agent_workflows(project_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS agent_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    enabled_agents_json TEXT NOT NULL DEFAULT '[]',
                    preferred_models_json TEXT NOT NULL DEFAULT '{}',
                    enabled_tools_json TEXT NOT NULL DEFAULT '[]',
                    editing_prefs_json TEXT NOT NULL DEFAULT '{}',
                    render_prefs_json TEXT NOT NULL DEFAULT '{}',
                    qc_prefs_json TEXT NOT NULL DEFAULT '{}',
                    is_builtin INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            cols_yt = {r["name"] for r in conn.execute("PRAGMA table_info(youtube_uploads)").fetchall()}
            if "publish_at" not in cols_yt:
                conn.execute("ALTER TABLE youtube_uploads ADD COLUMN publish_at TEXT DEFAULT ''")
        self._seed_default_settings()

    def _seed_default_settings(self) -> None:
        defaults = {
            "gemini": {
                "enabled": False,
                "selected_model": "",
                "local_fallback_enabled": True,
                "allow_cloud_media_upload": False,
                "quota_exhausted": False,
                "quota_exhausted_reason": "",
            },
            "ollama": {
                "base_url": "http://127.0.0.1:11434",
                "selected_model": "",
                "auto_fallback": True,
            },
            "storage": {
                "root": str(DEFAULT_STORAGE_ROOT),
            },
            "youtube": {
                "client_secrets_configured": False,
                "connected": False,
                "selected_channel_id": "",
                "selected_channel_title": "",
            },
        }
        for key, val in defaults.items():
            if self.get_setting(key) is None:
                self.set_setting(key, val)

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.connect() as conn:
            row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
            if row is None:
                return default
            return json.loads(row["value_json"])

    def set_setting(self, key: str, value: Any) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO settings(key, value_json, updated_at)
                VALUES(?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (key, json.dumps(value), now),
            )

    def upsert_video(self, record: Dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO videos(
                    id, title, file_path, category, duration, width, height, fps, codec,
                    audio_codec, bitrate, file_size, created_at, modified_at, status,
                    youtube_status, thumbnail_path, transcript_path, metadata_json, missing
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    title=excluded.title,
                    category=excluded.category,
                    duration=excluded.duration,
                    width=excluded.width,
                    height=excluded.height,
                    fps=excluded.fps,
                    codec=excluded.codec,
                    audio_codec=excluded.audio_codec,
                    bitrate=excluded.bitrate,
                    file_size=excluded.file_size,
                    modified_at=excluded.modified_at,
                    thumbnail_path=COALESCE(excluded.thumbnail_path, videos.thumbnail_path),
                    transcript_path=COALESCE(excluded.transcript_path, videos.transcript_path),
                    metadata_json=excluded.metadata_json,
                    missing=excluded.missing
                """,
                (
                    record["id"],
                    record["title"],
                    record["file_path"],
                    record["category"],
                    record.get("duration", 0.0),
                    record.get("width", 0),
                    record.get("height", 0),
                    record.get("fps", 30.0),
                    record.get("codec", ""),
                    record.get("audio_codec", ""),
                    record.get("bitrate", 0),
                    record.get("file_size", 0),
                    record["created_at"],
                    record["modified_at"],
                    record.get("status", "imported"),
                    record.get("youtube_status", "not_uploaded"),
                    record.get("thumbnail_path"),
                    record.get("transcript_path"),
                    json.dumps(record.get("metadata", {})),
                    1 if record.get("missing") else 0,
                ),
            )

    def _row_to_video(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
        d["missing"] = bool(d["missing"])
        return d

    def list_videos(
        self,
        category: Optional[str] = None,
        search: Optional[str] = None,
        include_missing: bool = True,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if category:
            clauses.append("category = ?")
            params.append(category)
        if search:
            clauses.append("(LOWER(title) LIKE ? OR LOWER(file_path) LIKE ?)")
            term = f"%{search.lower()}%"
            params.extend([term, term])
        if not include_missing:
            clauses.append("missing = 0")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(f"SELECT * FROM videos {where} ORDER BY modified_at DESC", params).fetchall()
            return [self._row_to_video(r) for r in rows]

    def get_video(self, video_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
            return self._row_to_video(row) if row else None

    def update_video_fields(self, video_id: str, **fields: Any) -> None:
        if not fields:
            return
        mapped: Dict[str, Any] = {}
        for k, v in fields.items():
            if k == "metadata":
                mapped["metadata_json"] = json.dumps(v)
            elif k == "missing":
                mapped["missing"] = 1 if v else 0
            else:
                mapped[k] = v
        cols = ", ".join(f"{k} = ?" for k in mapped.keys())
        vals = list(mapped.values()) + [video_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE videos SET {cols} WHERE id = ?", vals)

    def delete_video(self, video_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))

    def create_project(self, data: Dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO projects(
                    id, name, mode, source_video_id, style_profile_id, timeline_json,
                    undo_stack_json, redo_stack_json, width, height, fps, status, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["id"],
                    data["name"],
                    data.get("mode", "manual"),
                    data.get("source_video_id"),
                    data.get("style_profile_id"),
                    json.dumps(data["timeline"]),
                    json.dumps(data.get("undo_stack", [])),
                    json.dumps(data.get("redo_stack", [])),
                    data.get("width", 1920),
                    data.get("height", 1080),
                    data.get("fps", 30.0),
                    data.get("status", "draft"),
                    data["created_at"],
                    data["updated_at"],
                ),
            )

    def _row_to_project(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["timeline"] = json.loads(d.pop("timeline_json"))
        d["undo_stack"] = json.loads(d.pop("undo_stack_json") or "[]")
        d["redo_stack"] = json.loads(d.pop("redo_stack_json") or "[]")
        return d

    def heal_orphaned_projects(self) -> int:
        """Re-link projects/clips whose video_id became stale when files were re-imported."""
        repaired = 0
        with self.connect() as conn:
            v_rows = conn.execute("SELECT id, file_path FROM videos").fetchall()
            if not v_rows:
                return 0
            by_id = {r["id"]: r["file_path"] for r in v_rows}
            by_path = {Path(r["file_path"]).resolve().as_posix().lower(): (r["id"], r["file_path"]) for r in v_rows if r["file_path"]}
            by_name = {Path(r["file_path"]).name.lower(): (r["id"], r["file_path"]) for r in v_rows if r["file_path"]}

            def _resolve_vid(vid_id: Optional[str], src_path: str) -> Optional[tuple[str, str]]:
                if vid_id and vid_id in by_id:
                    return vid_id, by_id[vid_id]
                if src_path:
                    p_key = Path(src_path).resolve().as_posix().lower() if Path(src_path).exists() else src_path.replace("\\", "/").lower()
                    if p_key in by_path:
                        return by_path[p_key]
                    n_key = Path(src_path).name.lower()
                    if n_key in by_name:
                        return by_name[n_key]
                return None

            p_rows = conn.execute("SELECT id, source_video_id, timeline_json FROM projects").fetchall()
            for pr in p_rows:
                tl = json.loads(pr["timeline_json"])
                src_vid = pr["source_video_id"]
                changed = False
                resolved_proj_vid: Optional[str] = src_vid if (src_vid and src_vid in by_id) else None

                for clip in tl.get("clips", []):
                    c_vid = clip.get("video_id")
                    c_path = clip.get("source_path") or ""
                    if c_vid and c_vid in by_id:
                        if not resolved_proj_vid and clip.get("clip_type") in ("video", "broll"):
                            resolved_proj_vid = c_vid
                        continue
                    if clip.get("clip_type") in ("video", "broll", "audio") or c_path:
                        hit = _resolve_vid(c_vid, c_path)
                        if hit:
                            clip["video_id"], clip["source_path"] = hit
                            changed = True
                            if not resolved_proj_vid and clip.get("clip_type") in ("video", "broll"):
                                resolved_proj_vid = hit[0]

                if resolved_proj_vid and resolved_proj_vid != src_vid:
                    src_vid = resolved_proj_vid
                    changed = True

                if changed:
                    conn.execute(
                        "UPDATE projects SET source_video_id=?, timeline_json=?, updated_at=? WHERE id=?",
                        (src_vid, json.dumps(tl), utc_now_iso(), pr["id"]),
                    )
                    repaired += 1
        return repaired

    def list_projects(self) -> List[Dict[str, Any]]:
        self.heal_orphaned_projects()
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            return [self._row_to_project(r) for r in rows]

    def get_project(self, project_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not row:
                return None
            proj = self._row_to_project(row)
        src_vid = proj.get("source_video_id")
        if src_vid and not self.get_video(src_vid):
            if self.heal_orphaned_projects():
                return self.get_project(project_id)
        return proj

    def update_project_timeline(
        self,
        project_id: str,
        timeline: Dict[str, Any],
        undo_stack: List[Any],
        redo_stack: List[Any],
        status: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            if status:
                conn.execute(
                    """
                    UPDATE projects
                    SET timeline_json=?, undo_stack_json=?, redo_stack_json=?, status=?, updated_at=?
                    WHERE id=?
                    """,
                    (json.dumps(timeline), json.dumps(undo_stack), json.dumps(redo_stack), status, now, project_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE projects
                    SET timeline_json=?, undo_stack_json=?, redo_stack_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (json.dumps(timeline), json.dumps(undo_stack), json.dumps(redo_stack), now, project_id),
                )

    def rename_project(self, project_id: str, name: str) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute("UPDATE projects SET name=?, updated_at=? WHERE id=?", (name, now, project_id))

    def delete_project(self, project_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM projects WHERE id=?", (project_id,))

    def save_style_profile(self, profile: Dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO style_profiles(
                    id, name, description, reference_video_ids_json, metrics_json, ai_profile_json, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    description=excluded.description,
                    reference_video_ids_json=excluded.reference_video_ids_json,
                    metrics_json=excluded.metrics_json,
                    ai_profile_json=excluded.ai_profile_json,
                    updated_at=excluded.updated_at
                """,
                (
                    profile["id"],
                    profile["name"],
                    profile.get("description", ""),
                    json.dumps(profile.get("reference_video_ids", [])),
                    json.dumps(profile.get("metrics", {})),
                    json.dumps(profile.get("ai_profile", {})),
                    profile["created_at"],
                    profile["updated_at"],
                ),
            )

    def _row_to_style(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["reference_video_ids"] = json.loads(d.pop("reference_video_ids_json") or "[]")
        d["metrics"] = json.loads(d.pop("metrics_json") or "{}")
        d["ai_profile"] = json.loads(d.pop("ai_profile_json") or "{}")
        return d

    def list_style_profiles(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM style_profiles ORDER BY updated_at DESC").fetchall()
            return [self._row_to_style(r) for r in rows]

    def get_style_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM style_profiles WHERE id = ?", (profile_id,)).fetchone()
            return self._row_to_style(row) if row else None

    def delete_style_profile(self, profile_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM style_profiles WHERE id = ?", (profile_id,))

    def create_job(self, job: Dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs(
                    id, job_type, title, status, progress, stage, agent_name,
                    payload_json, result_json, error_text, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job["id"],
                    job["job_type"],
                    job["title"],
                    job.get("status", "queued"),
                    job.get("progress", 0.0),
                    job.get("stage", "queued"),
                    job.get("agent_name", "Director Agent"),
                    json.dumps(job.get("payload", {})),
                    json.dumps(job.get("result", {})),
                    job.get("error_text", ""),
                    job["created_at"],
                    job["updated_at"],
                ),
            )

    def update_job(self, job_id: str, **fields: Any) -> None:
        mapped: Dict[str, Any] = {"updated_at": utc_now_iso()}
        for k, v in fields.items():
            if k == "payload":
                mapped["payload_json"] = json.dumps(v)
            elif k == "result":
                mapped["result_json"] = json.dumps(v)
            else:
                mapped[k] = v
        cols = ", ".join(f"{k} = ?" for k in mapped.keys())
        vals = list(mapped.values()) + [job_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)

    def _row_to_job(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
        d["result"] = json.loads(d.pop("result_json") or "{}")
        return d

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._row_to_job(row) if row else None

    def list_jobs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            return [self._row_to_job(r) for r in rows]

    def delete_job(self, job_id: str) -> bool:
        with self.connect() as conn:
            conn.execute("DELETE FROM agent_logs WHERE job_id = ?", (job_id,))
            cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return bool(cur.rowcount)

    def delete_jobs_by_status(self, statuses: List[str], job_type: Optional[str] = None) -> int:
        allowed = {"completed", "failed", "cancelled"}
        target_statuses = [s for s in statuses if s in allowed]
        if not target_statuses:
            return 0
        placeholders = ",".join("?" for _ in target_statuses)
        with self.connect() as conn:
            where_sql = f"status IN ({placeholders})"
            params: List[Any] = list(target_statuses)
            if job_type:
                where_sql += " AND job_type = ?"
                params.append(job_type)
            job_ids = [
                r["id"]
                for r in conn.execute(f"SELECT id FROM jobs WHERE {where_sql}", params).fetchall()
            ]
            if not job_ids:
                return 0
            id_ph = ",".join("?" for _ in job_ids)
            conn.execute(f"DELETE FROM agent_logs WHERE job_id IN ({id_ph})", job_ids)
            cur = conn.execute(f"DELETE FROM jobs WHERE id IN ({id_ph})", job_ids)
            return int(cur.rowcount or 0)

    def recover_interrupted_jobs(self) -> int:
        """Mark any leftover queued/running jobs from an unexpected shutdown as recoverable failures."""
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'failed',
                    stage = 'interrupted',
                    error_text = 'Interrupted by app restart/shutdown — click Retry to resume.',
                    updated_at = ?
                WHERE status IN ('queued', 'running')
                """,
                (now,),
            )
            return int(cur.rowcount or 0)

    def log_agent_event(
        self,
        agent_name: str,
        message: str,
        level: str = "INFO",
        job_id: Optional[str] = None,
        structured: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_logs(job_id, agent_name, level, message, structured_json, created_at)
                VALUES(?, ?, ?, ?, ?, ?)
                """,
                (job_id, agent_name, level, message, json.dumps(structured or {}), utc_now_iso()),
            )

    def list_agent_logs(self, job_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if job_id:
                rows = conn.execute(
                    "SELECT * FROM agent_logs WHERE job_id = ? ORDER BY id DESC LIMIT ?",
                    (job_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_logs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["structured"] = json.loads(d.pop("structured_json") or "{}")
                result.append(d)
            return result

    def log_gemini_request(
        self,
        model: str,
        task_type: str,
        status: str,
        input_tokens_est: int = 0,
        output_tokens_est: int = 0,
        latency_ms: int = 0,
        used_media_upload: bool = False,
        error_code: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO gemini_requests(
                    model, task_type, status, input_tokens_est, output_tokens_est,
                    latency_ms, used_media_upload, error_code, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    model,
                    task_type,
                    status,
                    input_tokens_est,
                    output_tokens_est,
                    latency_ms,
                    1 if used_media_upload else 0,
                    error_code,
                    utc_now_iso(),
                ),
            )

    def list_gemini_requests(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM gemini_requests ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["used_media_upload"] = bool(d["used_media_upload"])
                out.append(d)
            return out

    def save_qc_report(self, report: Dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO qc_reports(id, target_path, project_id, passed, issues_json, checks_json, created_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report["id"],
                    report["target_path"],
                    report.get("project_id"),
                    1 if report["passed"] else 0,
                    json.dumps(report["issues"]),
                    json.dumps(report["checks"]),
                    report["created_at"],
                ),
            )

    def list_qc_reports(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM qc_reports ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["passed"] = bool(d["passed"])
                d["issues"] = json.loads(d.pop("issues_json") or "[]")
                d["checks"] = json.loads(d.pop("checks_json") or "{}")
                out.append(d)
            return out

    def save_youtube_upload(self, upload: Dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO youtube_uploads(
                    id, video_id, channel_id, channel_title, title, description, tags_json,
                    category_id, privacy_status, made_for_kids, thumbnail_path,
                    youtube_video_id, youtube_url, publish_at, status, error_text, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    youtube_video_id=excluded.youtube_video_id,
                    youtube_url=excluded.youtube_url,
                    publish_at=excluded.publish_at,
                    status=excluded.status,
                    error_text=excluded.error_text,
                    updated_at=excluded.updated_at
                """,
                (
                    upload["id"],
                    upload["video_id"],
                    upload.get("channel_id", ""),
                    upload.get("channel_title", ""),
                    upload["title"],
                    upload.get("description", ""),
                    json.dumps(upload.get("tags", [])),
                    upload.get("category_id", "22"),
                    upload.get("privacy_status", "private"),
                    1 if upload.get("made_for_kids") else 0,
                    upload.get("thumbnail_path"),
                    upload.get("youtube_video_id", ""),
                    upload.get("youtube_url", ""),
                    upload.get("publish_at", "") or "",
                    upload.get("status", "pending"),
                    upload.get("error_text", ""),
                    upload["created_at"],
                    upload["updated_at"],
                ),
            )

    def list_youtube_uploads(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM youtube_uploads ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["tags"] = json.loads(d.pop("tags_json") or "[]")
                d["made_for_kids"] = bool(d["made_for_kids"])
                out.append(d)
            return out

    def _row_to_youtube_schedule(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["tags"] = json.loads(d.pop("tags_json") or "[]")
        d["made_for_kids"] = bool(d.get("made_for_kids", 0))
        d["explicit_confirm"] = bool(d.get("explicit_confirm", 0))
        return d

    def save_youtube_schedule(self, sched: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO youtube_schedules(
                    id, video_id, source_job_id, channel_id, channel_title, playlist_id,
                    title, description, tags_json, category_id, privacy_status, made_for_kids,
                    thumbnail_path, scheduled_for, schedule_mode, status,
                    youtube_upload_id, youtube_video_id, youtube_url, error_text, explicit_confirm,
                    created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    video_id=excluded.video_id,
                    source_job_id=excluded.source_job_id,
                    channel_id=excluded.channel_id,
                    channel_title=excluded.channel_title,
                    playlist_id=excluded.playlist_id,
                    title=excluded.title,
                    description=excluded.description,
                    tags_json=excluded.tags_json,
                    category_id=excluded.category_id,
                    privacy_status=excluded.privacy_status,
                    made_for_kids=excluded.made_for_kids,
                    thumbnail_path=excluded.thumbnail_path,
                    scheduled_for=excluded.scheduled_for,
                    schedule_mode=excluded.schedule_mode,
                    status=excluded.status,
                    youtube_upload_id=excluded.youtube_upload_id,
                    youtube_video_id=excluded.youtube_video_id,
                    youtube_url=excluded.youtube_url,
                    error_text=excluded.error_text,
                    explicit_confirm=excluded.explicit_confirm,
                    updated_at=excluded.updated_at
                """,
                (
                    sched["id"],
                    sched.get("video_id", ""),
                    sched.get("source_job_id", ""),
                    sched.get("channel_id", ""),
                    sched.get("channel_title", ""),
                    sched.get("playlist_id", ""),
                    sched["title"],
                    sched.get("description", ""),
                    json.dumps(sched.get("tags", [])),
                    sched.get("category_id", "22"),
                    sched.get("privacy_status", "private"),
                    1 if sched.get("made_for_kids") else 0,
                    sched.get("thumbnail_path"),
                    sched["scheduled_for"],
                    sched.get("schedule_mode", "local_auto_queue"),
                    sched.get("status", "scheduled"),
                    sched.get("youtube_upload_id", ""),
                    sched.get("youtube_video_id", ""),
                    sched.get("youtube_url", ""),
                    sched.get("error_text", ""),
                    1 if sched.get("explicit_confirm") else 0,
                    sched.get("created_at") or now,
                    sched.get("updated_at") or now,
                ),
            )

    def list_youtube_schedules(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM youtube_schedules ORDER BY scheduled_for ASC, created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_youtube_schedule(r) for r in rows]

    def get_youtube_schedule(self, schedule_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM youtube_schedules WHERE id = ?", (schedule_id,)).fetchone()
            return self._row_to_youtube_schedule(row) if row else None

    def delete_youtube_schedule(self, schedule_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM youtube_schedules WHERE id = ?", (schedule_id,))
            return cur.rowcount > 0

    # ── AI Smart Media Director: Custom Assets & Placement Plans ──

    def _row_to_custom_asset(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["has_alpha"] = bool(d.get("has_alpha", 0))
        d["has_audio"] = bool(d.get("has_audio", 0))
        d["tags"] = json.loads(d.pop("tags_json") or "[]")
        d["analysis"] = json.loads(d.pop("analysis_json") or "{}")
        return d

    def upsert_custom_asset(self, asset: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO custom_assets(
                    id, project_id, category, storage_mode, name, original_filename,
                    file_path, preview_path, mime_type, asset_format, file_size,
                    duration, width, height, fps, has_alpha, has_audio,
                    description, tags_json, analysis_json, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    project_id=excluded.project_id,
                    category=excluded.category,
                    storage_mode=excluded.storage_mode,
                    name=excluded.name,
                    file_path=excluded.file_path,
                    preview_path=excluded.preview_path,
                    mime_type=excluded.mime_type,
                    asset_format=excluded.asset_format,
                    file_size=excluded.file_size,
                    duration=excluded.duration,
                    width=excluded.width,
                    height=excluded.height,
                    fps=excluded.fps,
                    has_alpha=excluded.has_alpha,
                    has_audio=excluded.has_audio,
                    description=excluded.description,
                    tags_json=excluded.tags_json,
                    analysis_json=excluded.analysis_json,
                    updated_at=excluded.updated_at
                """,
                (
                    asset["id"],
                    asset.get("project_id"),
                    asset["category"],
                    asset.get("storage_mode", "temporary"),
                    asset["name"],
                    asset.get("original_filename", asset["name"]),
                    asset["file_path"],
                    asset.get("preview_path", ""),
                    asset.get("mime_type", ""),
                    asset.get("asset_format", ""),
                    int(asset.get("file_size", 0) or 0),
                    float(asset.get("duration", 0.0) or 0.0),
                    int(asset.get("width", 0) or 0),
                    int(asset.get("height", 0) or 0),
                    float(asset.get("fps", 0.0) or 0.0),
                    1 if asset.get("has_alpha") else 0,
                    1 if asset.get("has_audio") else 0,
                    asset.get("description", ""),
                    json.dumps(asset.get("tags", [])),
                    json.dumps(asset.get("analysis", {})),
                    asset.get("created_at", now),
                    asset.get("updated_at", now),
                ),
            )

    def get_custom_asset(self, asset_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM custom_assets WHERE id = ?", (asset_id,)).fetchone()
            return self._row_to_custom_asset(row) if row else None

    def list_custom_assets(
        self,
        project_id: Optional[str] = None,
        category: Optional[str] = None,
        storage_mode: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if storage_mode == "permanent":
            clauses.append("storage_mode = 'permanent'")
        elif storage_mode == "temporary":
            clauses.append("storage_mode = 'temporary'")
            if project_id:
                clauses.append("project_id = ?")
                params.append(project_id)
        elif project_id:
            clauses.append("(storage_mode = 'permanent' OR project_id = ?)")
            params.append(project_id)
        if category:
            clauses.append("category = ?")
            params.append(category)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM custom_assets {where} ORDER BY storage_mode ASC, updated_at DESC",
                params,
            ).fetchall()
            out = [self._row_to_custom_asset(r) for r in rows]
        if search:
            q = search.strip().lower()
            out = [
                a for a in out
                if q in a.get("name", "").lower()
                or q in a.get("description", "").lower()
                or any(q in str(t).lower() for t in a.get("tags", []))
                or q in str(a.get("category", "")).lower()
            ]
        return out

    def delete_custom_asset(self, asset_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM custom_assets WHERE id = ?", (asset_id,))

    def list_temp_project_assets(self, project_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM custom_assets WHERE project_id = ? AND storage_mode = 'temporary'",
                (project_id,),
            ).fetchall()
            return [self._row_to_custom_asset(r) for r in rows]

    def _row_to_director_plan(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["controls"] = json.loads(d.pop("controls_json") or "{}")
        d["video_analysis"] = json.loads(d.pop("video_analysis_json") or "{}")
        d["placements"] = json.loads(d.pop("placements_json") or "[]")
        d["qc_report"] = json.loads(d.pop("qc_report_json") or "{}")
        pre_raw = d.pop("pre_apply_timeline_json") or ""
        d["pre_apply_timeline"] = json.loads(pre_raw) if pre_raw else None
        d["applied"] = bool(d.get("applied", 0))
        return d

    def save_director_plan(self, plan: Dict[str, Any]) -> None:
        now = utc_now_iso()
        pre_tl = plan.get("pre_apply_timeline")
        pre_str = json.dumps(pre_tl) if pre_tl is not None else ""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO director_plans(
                    id, project_id, video_id, mode, controls_json, video_analysis_json,
                    placements_json, qc_report_json, pre_apply_timeline_json, applied,
                    preview_output_path, status, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    mode=excluded.mode,
                    controls_json=excluded.controls_json,
                    video_analysis_json=excluded.video_analysis_json,
                    placements_json=excluded.placements_json,
                    qc_report_json=excluded.qc_report_json,
                    pre_apply_timeline_json=excluded.pre_apply_timeline_json,
                    applied=excluded.applied,
                    preview_output_path=excluded.preview_output_path,
                    status=excluded.status,
                    updated_at=excluded.updated_at
                """,
                (
                    plan["id"],
                    plan["project_id"],
                    plan["video_id"],
                    plan.get("mode", "ai_assisted"),
                    json.dumps(plan.get("controls", {})),
                    json.dumps(plan.get("video_analysis", {})),
                    json.dumps(plan.get("placements", [])),
                    json.dumps(plan.get("qc_report", {})),
                    pre_str,
                    1 if plan.get("applied") else 0,
                    plan.get("preview_output_path", ""),
                    plan.get("status", "draft"),
                    plan.get("created_at", now),
                    plan.get("updated_at", now),
                ),
            )

    def get_director_plan(self, plan_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM director_plans WHERE id = ?", (plan_id,)).fetchone()
            return self._row_to_director_plan(row) if row else None

    def get_latest_director_plan(self, project_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM director_plans WHERE project_id = ? ORDER BY updated_at DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            return self._row_to_director_plan(row) if row else None

    # ── V3: Brand Kits, Project Versions, Creative Direction & Batch Queues ──

    def _row_to_brand_kit(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["watermark_enabled"] = bool(d.get("watermark_enabled", 0))
        d["is_default"] = bool(d.get("is_default", 0))
        d["export_defaults"] = json.loads(d.pop("export_defaults_json") or "{}")
        return d

    def upsert_brand_kit(self, kit: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            if kit.get("is_default"):
                conn.execute("UPDATE brand_kits SET is_default = 0")
            conn.execute(
                """
                INSERT INTO brand_kits(
                    id, name, channel_handle, logo_path, watermark_enabled, watermark_position,
                    primary_color, secondary_color, font_family, subtitle_template,
                    intro_path, outro_path, lower_third_style, cta_text, thumbnail_layout,
                    export_defaults_json, is_default, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    channel_handle=excluded.channel_handle,
                    logo_path=excluded.logo_path,
                    watermark_enabled=excluded.watermark_enabled,
                    watermark_position=excluded.watermark_position,
                    primary_color=excluded.primary_color,
                    secondary_color=excluded.secondary_color,
                    font_family=excluded.font_family,
                    subtitle_template=excluded.subtitle_template,
                    intro_path=excluded.intro_path,
                    outro_path=excluded.outro_path,
                    lower_third_style=excluded.lower_third_style,
                    cta_text=excluded.cta_text,
                    thumbnail_layout=excluded.thumbnail_layout,
                    export_defaults_json=excluded.export_defaults_json,
                    is_default=excluded.is_default,
                    updated_at=excluded.updated_at
                """,
                (
                    kit["id"],
                    kit["name"],
                    kit.get("channel_handle", ""),
                    kit.get("logo_path", ""),
                    1 if kit.get("watermark_enabled") else 0,
                    kit.get("watermark_position", "top_right"),
                    kit.get("primary_color", "#6366F1"),
                    kit.get("secondary_color", "#F59E0B"),
                    kit.get("font_family", "Segoe UI Bold"),
                    kit.get("subtitle_template", "fintalks_glow"),
                    kit.get("intro_path", ""),
                    kit.get("outro_path", ""),
                    kit.get("lower_third_style", "glass_card"),
                    kit.get("cta_text", "Subscribe for more!"),
                    kit.get("thumbnail_layout", "bold_left"),
                    json.dumps(kit.get("export_defaults", {})),
                    1 if kit.get("is_default") else 0,
                    kit.get("created_at", now),
                    kit.get("updated_at", now),
                ),
            )

    def list_brand_kits(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM brand_kits ORDER BY is_default DESC, updated_at DESC").fetchall()
            return [self._row_to_brand_kit(r) for r in rows]

    def get_brand_kit(self, kit_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM brand_kits WHERE id = ?", (kit_id,)).fetchone()
            return self._row_to_brand_kit(row) if row else None

    def delete_brand_kit(self, kit_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM brand_kits WHERE id = ?", (kit_id,))

    def create_project_version(self, ver: Dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO project_versions(id, project_id, label, trigger_type, notes, snapshot_json, created_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ver["id"],
                    ver["project_id"],
                    ver["label"],
                    ver.get("trigger_type", "manual"),
                    ver.get("notes", ""),
                    json.dumps(ver["snapshot"]),
                    ver.get("created_at", utc_now_iso()),
                ),
            )

    def list_project_versions(self, project_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM project_versions WHERE project_id = ? ORDER BY created_at DESC LIMIT 60",
                (project_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["snapshot"] = json.loads(d.pop("snapshot_json") or "{}")
                out.append(d)
            return out

    def get_project_version(self, version_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM project_versions WHERE id = ?", (version_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["snapshot"] = json.loads(d.pop("snapshot_json") or "{}")
            return d

    def rename_project_version(self, version_id: str, label: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE project_versions SET label = ? WHERE id = ?", (label.strip(), version_id))

    def _row_to_creative_direction(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        for k in ("profile", "blueprint", "storyboard", "multicam", "review"):
            d[k] = json.loads(d.pop(f"{k}_json") or "{}")
        return d

    def save_creative_direction(self, rec: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO creative_directions(
                    id, project_id, video_id, prompt, audience, category,
                    profile_json, blueprint_json, storyboard_json, multicam_json, review_json,
                    status, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    prompt=excluded.prompt,
                    audience=excluded.audience,
                    category=excluded.category,
                    profile_json=excluded.profile_json,
                    blueprint_json=excluded.blueprint_json,
                    storyboard_json=excluded.storyboard_json,
                    multicam_json=excluded.multicam_json,
                    review_json=excluded.review_json,
                    status=excluded.status,
                    updated_at=excluded.updated_at
                """,
                (
                    rec["id"],
                    rec["project_id"],
                    rec["video_id"],
                    rec.get("prompt", ""),
                    rec.get("audience", "General Creators & Viewers"),
                    rec.get("category", "Educational / Explainer"),
                    json.dumps(rec.get("profile", {})),
                    json.dumps(rec.get("blueprint", {})),
                    json.dumps(rec.get("storyboard", {})),
                    json.dumps(rec.get("multicam", {})),
                    json.dumps(rec.get("review", {})),
                    rec.get("status", "draft"),
                    rec.get("created_at", now),
                    rec.get("updated_at", now),
                ),
            )

    def get_creative_direction(self, project_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM creative_directions WHERE project_id = ? ORDER BY updated_at DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            return self._row_to_creative_direction(row) if row else None

    def save_batch_queue(self, batch: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO batch_queues(
                    id, title, action_type, items_json, status, progress,
                    completed_count, failed_count, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    items_json=excluded.items_json,
                    status=excluded.status,
                    progress=excluded.progress,
                    completed_count=excluded.completed_count,
                    failed_count=excluded.failed_count,
                    updated_at=excluded.updated_at
                """,
                (
                    batch["id"],
                    batch["title"],
                    batch["action_type"],
                    json.dumps(batch.get("items", [])),
                    batch.get("status", "queued"),
                    float(batch.get("progress", 0.0)),
                    int(batch.get("completed_count", 0)),
                    int(batch.get("failed_count", 0)),
                    batch.get("created_at", now),
                    batch.get("updated_at", now),
                ),
            )

    def list_batch_queues(self, limit: int = 40) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM batch_queues ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["items"] = json.loads(d.pop("items_json") or "[]")
                out.append(d)
            return out

    def get_batch_queue(self, batch_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM batch_queues WHERE id = ?", (batch_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["items"] = json.loads(d.pop("items_json") or "[]")
            return d

    def delete_batch_queue(self, batch_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM batch_queues WHERE id = ?", (batch_id,))
            return bool(cur.rowcount)

    # ── Master Agent Control Center: Workflows & Agent Profiles ──

    def _row_to_workflow(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["resource_limits"] = json.loads(d.pop("resource_limits_json") or "{}")
        d["selected_tools"] = json.loads(d.pop("selected_tools_json") or "{}")
        d["selected_models"] = json.loads(d.pop("selected_models_json") or "{}")
        d["nodes"] = json.loads(d.pop("nodes_json") or "[]")
        d["logs"] = json.loads(d.pop("logs_json") or "[]")
        d["paused"] = bool(d.get("paused", 0))
        return d

    def save_agent_workflow(self, wf: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_workflows(
                    id, project_id, video_id, mode, prompt, profile_id,
                    resource_limits_json, selected_tools_json, selected_models_json,
                    nodes_json, logs_json, status, paused, progress, error_text,
                    created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    mode=excluded.mode,
                    prompt=excluded.prompt,
                    profile_id=excluded.profile_id,
                    resource_limits_json=excluded.resource_limits_json,
                    selected_tools_json=excluded.selected_tools_json,
                    selected_models_json=excluded.selected_models_json,
                    nodes_json=excluded.nodes_json,
                    logs_json=excluded.logs_json,
                    status=excluded.status,
                    paused=excluded.paused,
                    progress=excluded.progress,
                    error_text=excluded.error_text,
                    updated_at=excluded.updated_at
                """,
                (
                    wf["id"],
                    wf["project_id"],
                    wf["video_id"],
                    wf.get("mode", "auto_pilot"),
                    wf.get("prompt", ""),
                    wf.get("profile_id", ""),
                    json.dumps(wf.get("resource_limits", {})),
                    json.dumps(wf.get("selected_tools", {})),
                    json.dumps(wf.get("selected_models", {})),
                    json.dumps(wf.get("nodes", [])),
                    json.dumps(wf.get("logs", [])[-120:]),
                    wf.get("status", "planned"),
                    1 if wf.get("paused") else 0,
                    float(wf.get("progress", 0.0)),
                    wf.get("error_text", ""),
                    wf.get("created_at", now),
                    wf.get("updated_at", now),
                ),
            )

    def get_agent_workflow(self, wf_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM agent_workflows WHERE id = ?", (wf_id,)).fetchone()
            return self._row_to_workflow(row) if row else None

    def list_agent_workflows(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM agent_workflows ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
            return [self._row_to_workflow(r) for r in rows]

    def _row_to_agent_profile(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["enabled_agents"] = json.loads(d.pop("enabled_agents_json") or "[]")
        d["preferred_models"] = json.loads(d.pop("preferred_models_json") or "{}")
        d["enabled_tools"] = json.loads(d.pop("enabled_tools_json") or "[]")
        d["editing_prefs"] = json.loads(d.pop("editing_prefs_json") or "{}")
        d["render_prefs"] = json.loads(d.pop("render_prefs_json") or "{}")
        d["qc_prefs"] = json.loads(d.pop("qc_prefs_json") or "{}")
        d["is_builtin"] = bool(d.get("is_builtin", 0))
        return d

    def upsert_agent_profile(self, prof: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_profiles(
                    id, name, description, enabled_agents_json, preferred_models_json,
                    enabled_tools_json, editing_prefs_json, render_prefs_json, qc_prefs_json,
                    is_builtin, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    description=excluded.description,
                    enabled_agents_json=excluded.enabled_agents_json,
                    preferred_models_json=excluded.preferred_models_json,
                    enabled_tools_json=excluded.enabled_tools_json,
                    editing_prefs_json=excluded.editing_prefs_json,
                    render_prefs_json=excluded.render_prefs_json,
                    qc_prefs_json=excluded.qc_prefs_json,
                    updated_at=excluded.updated_at
                """,
                (
                    prof["id"],
                    prof["name"],
                    prof.get("description", ""),
                    json.dumps(prof.get("enabled_agents", [])),
                    json.dumps(prof.get("preferred_models", {})),
                    json.dumps(prof.get("enabled_tools", [])),
                    json.dumps(prof.get("editing_prefs", {})),
                    json.dumps(prof.get("render_prefs", {})),
                    json.dumps(prof.get("qc_prefs", {})),
                    1 if prof.get("is_builtin") else 0,
                    prof.get("created_at", now),
                    prof.get("updated_at", now),
                ),
            )

    def list_agent_profiles(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM agent_profiles ORDER BY is_builtin DESC, name ASC").fetchall()
            return [self._row_to_agent_profile(r) for r in rows]

    def get_agent_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (profile_id,)).fetchone()
            return self._row_to_agent_profile(row) if row else None

    def delete_agent_profile(self, profile_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM agent_profiles WHERE id = ? AND is_builtin = 0", (profile_id,))


_db_instance: Optional[Database] = None


def get_db() -> Database:
    global _db_instance
    if _db_instance is None:
        _db_instance = Database()
    return _db_instance
