from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from ..db.database import Database, get_db, utc_now_iso
from ..db.models import AutoEditRequest, RenderRequest, SeoGenerateRequest, YouTubeToShortsRequest
from .orchestrator import get_orchestrator


class BatchProductionService:
    """Module 15: Multi-project & multi-video batch queue manager (render, auto_edit, shorts, subtitles, seo) with retry & cancel."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()
        self._cancel_flags: Dict[str, threading.Event] = {}
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="studio-batch")

    def create_and_start_batch(self, title: str, action_type: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        batch_id = f"batch_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        norm_items: List[Dict[str, Any]] = []
        for idx, it in enumerate(items):
            norm_items.append({
                "index": idx,
                "item_id": it.get("item_id") or f"bi_{idx + 1:02d}",
                "project_id": it.get("project_id"),
                "video_id": it.get("video_id"),
                "params": it.get("params", {}),
                "status": "queued",
                "job_id": None,
                "error": "",
            })

        batch = {
            "id": batch_id,
            "title": title.strip() or f"Batch {action_type}",
            "action_type": action_type,
            "items": norm_items,
            "status": "queued",
            "progress": 0.0,
            "completed_count": 0,
            "failed_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        self.db.save_batch_queue(batch)
        self._launch_worker(batch_id)
        return batch

    def _launch_worker(self, batch_id: str) -> None:
        ev = threading.Event()
        self._cancel_flags[batch_id] = ev

        def _worker() -> None:
            orch = get_orchestrator()
            batch = self.db.get_batch_queue(batch_id)
            if not batch:
                return
            batch["status"] = "running"
            self.db.save_batch_queue(batch)

            items = batch["items"]
            total = max(1, len(items))
            for item in items:
                if ev.is_set():
                    if item["status"] in ("queued", "running"):
                        item["status"] = "cancelled"
                    continue
                if item["status"] == "completed":
                    continue
                item["status"] = "running"
                item["error"] = ""
                self.db.save_batch_queue(batch)

                try:
                    p = item.get("params", {})
                    act = batch["action_type"]
                    job: Optional[Dict[str, Any]] = None
                    if act == "render":
                        pid = item.get("project_id")
                        if not pid:
                            raise ValueError("project_id required for batch render")
                        job = orch.dispatch_render(
                            RenderRequest(
                                project_id=pid,
                                resolution=p.get("resolution", "1080p"),
                                codec=p.get("codec", "h264"),
                                quality=p.get("quality", "balanced"),
                                burn_subtitles=bool(p.get("burn_subtitles", True)),
                                output_name=p.get("output_name"),
                            )
                        )
                    elif act == "auto_edit":
                        vid_id = item.get("video_id")
                        if not vid_id:
                            raise ValueError("video_id required for auto_edit")
                        job = orch.dispatch_auto_edit(
                            AutoEditRequest(video_id=vid_id, mode="full_auto", prefer_gemini=bool(p.get("prefer_gemini", True)))
                        )
                    elif act == "shorts":
                        vid_id = item.get("video_id")
                        if not vid_id:
                            raise ValueError("video_id required for shorts")
                        job = orch.dispatch_youtube_shorts(YouTubeToShortsRequest(local_video_id=vid_id, auto_render=True))
                    elif act == "thumbnail_seo":
                        vid_id = item.get("video_id")
                        if not vid_id:
                            raise ValueError("video_id required for thumbnail_seo")
                        job = orch.dispatch_seo(SeoGenerateRequest(video_id=vid_id, topic_hint=p.get("topic_hint", "")))
                    elif act == "subtitles":
                        vid_id = item.get("video_id")
                        if not vid_id:
                            raise ValueError("video_id required for subtitles")
                        from .transcription import transcribe_video
                        v = self.db.get_video(vid_id)
                        if not v:
                            raise FileNotFoundError("Video not found")
                        from pathlib import Path
                        res_tr = transcribe_video(Path(v["file_path"]), model_size=p.get("whisper_model", "base"), language=p.get("language"))
                        self.db.update_video_fields(vid_id, transcript_path=res_tr["transcript_path"])

                    if job:
                        item["job_id"] = job["id"]
                        # Wait cleanly until the child job finishes or batch cancels
                        while not ev.is_set():
                            cur = self.db.get_job(job["id"])
                            if cur and cur["status"] in ("completed", "failed", "cancelled"):
                                if cur["status"] == "completed":
                                    item["status"] = "completed"
                                else:
                                    item["status"] = cur["status"]
                                    item["error"] = cur.get("error_text", "")
                                break
                            ev.wait(1.0)
                    elif item["status"] == "running":
                        item["status"] = "completed"
                except Exception as exc:
                    item["status"] = "failed"
                    item["error"] = str(exc)

                done_c = sum(1 for x in items if x["status"] == "completed")
                fail_c = sum(1 for x in items if x["status"] == "failed")
                batch["completed_count"] = done_c
                batch["failed_count"] = fail_c
                batch["progress"] = round(((done_c + fail_c) / total) * 100.0, 1)
                self.db.save_batch_queue(batch)

            done_c = sum(1 for x in items if x["status"] == "completed")
            fail_c = sum(1 for x in items if x["status"] == "failed")
            batch["completed_count"] = done_c
            batch["failed_count"] = fail_c
            batch["progress"] = 100.0
            batch["status"] = "cancelled" if ev.is_set() else ("completed" if fail_c == 0 else ("completed_with_errors" if done_c > 0 else "failed"))
            self.db.save_batch_queue(batch)
            self._cancel_flags.pop(batch_id, None)

        self._pool.submit(_worker)

    def retry_failed(self, batch_id: str) -> Dict[str, Any]:
        batch = self.db.get_batch_queue(batch_id)
        if not batch:
            raise FileNotFoundError("Batch queue not found")
        for it in batch["items"]:
            if it["status"] in ("failed", "cancelled"):
                it["status"] = "queued"
                it["error"] = ""
        batch["status"] = "queued"
        self.db.save_batch_queue(batch)
        self._launch_worker(batch_id)
        return batch

    def cancel_batch(self, batch_id: str) -> Dict[str, Any]:
        ev = self._cancel_flags.get(batch_id)
        if ev:
            ev.set()
        batch = self.db.get_batch_queue(batch_id)
        if batch:
            batch["status"] = "cancelled"
            self.db.save_batch_queue(batch)
        return batch or {"id": batch_id, "status": "cancelled"}


_batch_svc: Optional[BatchProductionService] = None


def get_batch_service() -> BatchProductionService:
    global _batch_svc
    if _batch_svc is None:
        _batch_svc = BatchProductionService()
    return _batch_svc
