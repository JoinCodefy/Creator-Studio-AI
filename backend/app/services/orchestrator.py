from __future__ import annotations

import contextvars
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..config import CATEGORY_TO_SUBDIR, DEFAULT_STORAGE_ROOT, ensure_storage_layout
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import (
    AutoEditRequest,
    CreativeDirectorRunRequest,
    DirectorAnalyzePlanRequest,
    RenderRequest,
    SeoGenerateRequest,
    StyleAnalyzeRequest,
    TimelineState,
    YouTubeToShortsRequest,
    YouTubeUploadRequest,
)
from .auto_editor_ai import AutoEditorAI
from .creative_director import CreativeDirectorEngine
from .ffmpeg_engine import extract_preview_frame, render_timeline
from .media_director import MediaDirectorEngine
from .qc_service import QualityControlService
from .shorts_engine import ShortsEngine
from .storage import StorageService
from .style_analyzer import ReferenceStyleAnalyzer
from .thumbnail_seo import ThumbnailSeoService
from .youtube_upload import YouTubeUploadService


AGENT_ROSTER = [
    {"name": "Director Agent", "role": "Central workflow planner, routing & recovery", "engine": "Orchestrator"},
    {"name": "Gemini Intelligence Agent", "role": "Free-tier Google GenAI structured reasoning", "engine": "google-genai"},
    {"name": "Reference Style Agent", "role": "OpenCV/FFmpeg + AI style DNA extraction", "engine": "OpenCV + AI"},
    {"name": "Video Editor Agent", "role": "Non-destructive timeline compilation & cuts", "engine": "Timeline + Auto-Editor"},
    {"name": "Shorts Generator Agent", "role": "9:16 face-tracked reframing & highlight scoring", "engine": "YuNet + FFmpeg"},
    {"name": "Subtitle Agent", "role": "Local Faster-Whisper ASR & animated ASS captions", "engine": "Faster-Whisper + libass"},
    {"name": "Audio Agent", "role": "Silence removal, noise reduction & LUFS loudnorm", "engine": "Auto-Editor + FFmpeg"},
    {"name": "Color Grading Agent", "role": "LUTs, contrast, saturation, blur & glow filters", "engine": "FFmpeg Filtergraph"},
    {"name": "B-roll Agent", "role": "Overlay scheduling & B-roll placement suggestions", "engine": "FFmpeg Overlay"},
    {"name": "Thumbnail Agent", "role": "Sharpest frame extraction & Pillow layout composition", "engine": "OpenCV + Pillow"},
    {"name": "SEO Agent", "role": "Titles, descriptions, tags & timestamped chapters", "engine": "Gemini / Ollama / Local"},
    {"name": "Quality Control Agent", "role": "10-point pre-render and pre-upload validation", "engine": "FFprobe + OpenCV"},
    {"name": "YouTube Upload Agent", "role": "OAuth 2.0 resumable private-first publishing", "engine": "YouTube Data API v3"},
    {"name": "Storage Agent", "role": "Local folder management, scanning & recovery", "engine": "SQLite + FileSystem"},
]


def get_job_live_frame_path(job_id: str) -> Path:
    """Return the per-job JPEG path updated live while rendering/processing."""
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    return paths["Projects"] / "live_frames" / f"{job_id}.jpg"


class MultiAgentOrchestrator:
    """Real multi-agent background task queue with structured communication, logs, cancellation, and retry."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()
        self.executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="csai-agent")
        self._cancel_events: Dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def get_roster(self) -> List[Dict[str, Any]]:
        running = [j for j in self.db.list_jobs(limit=30) if j["status"] in ("queued", "running")]
        active_agents = {j["agent_name"]: j["title"] for j in running}
        out = []
        for ag in AGENT_ROSTER:
            busy_title = active_agents.get(ag["name"])
            out.append({**ag, "status": "working" if busy_title else "idle", "current_task": busy_title})
        return out

    def submit_job(
        self,
        job_type: str,
        title: str,
        agent_name: str,
        payload: Dict[str, Any],
        runner: Callable[[str, threading.Event, Callable[[float, str], None]], Dict[str, Any]],
    ) -> Dict[str, Any]:
        job_id = f"job_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        cancel_ev = threading.Event()
        with self._lock:
            self._cancel_events[job_id] = cancel_ev

        job_rec = {
            "id": job_id,
            "job_type": job_type,
            "title": title,
            "status": "queued",
            "progress": 0.0,
            "stage": "queued",
            "agent_name": agent_name,
            "payload": payload,
            "result": {},
            "error_text": "",
            "created_at": now,
            "updated_at": now,
        }
        self.db.create_job(job_rec)
        self.db.log_agent_event(
            agent_name="Director Agent",
            message=f"Dispatched '{title}' to {agent_name}",
            job_id=job_id,
            structured={"event": "dispatch", "job_type": job_type, "target_agent": agent_name},
        )

        def _worker() -> None:
            t_start = time.monotonic()
            state_lock = threading.Lock()
            hb_stop = threading.Event()
            state: Dict[str, Any] = {
                "pct": 2.0,
                "stage": "starting",
                "eta": None,
                "extra": {},
                "checkpoint_pct": 2.0,
                "last_emit": time.monotonic(),
            }

            def _progress(
                pct: float,
                stage: str,
                eta_seconds: Optional[float] = None,
                extra: Optional[Dict[str, Any]] = None,
            ) -> None:
                elapsed = round(time.monotonic() - t_start, 1)
                with state_lock:
                    clamped = min(99.5, max(0.0, float(pct)))
                    next_pct = max(state["pct"], clamped)
                    state["checkpoint_pct"] = max(state["checkpoint_pct"], clamped)
                    state["pct"] = round(next_pct, 1)
                    state["stage"] = stage
                    state["last_emit"] = time.monotonic()
                    if eta_seconds is None and next_pct > 3.0 and next_pct < 99.0:
                        eta_seconds = max(0.0, round(elapsed * (100.0 - next_pct) / max(next_pct, 1.0), 1))
                    state["eta"] = eta_seconds
                    if extra:
                        state["extra"].update(extra)
                    payload_res = {**state["extra"], "eta_seconds": eta_seconds, "elapsed_seconds": elapsed}
                    stage_out = state["stage"]
                    pct_out = state["pct"]
                self.db.update_job(job_id, progress=pct_out, stage=stage_out, result=payload_res)

            def _heartbeat() -> None:
                while not hb_stop.wait(0.45):
                    if cancel_ev.is_set():
                        return
                    with state_lock:
                        now_m = time.monotonic()
                        elapsed = round(now_m - t_start, 1)
                        # Gently advance elapsed & micro-step up to +4% above last checkpoint during blocking calls
                        ceiling = min(95.0, state["checkpoint_pct"] + 4.0)
                        if (now_m - state["last_emit"]) >= 0.75 and state["pct"] < ceiling:
                            state["pct"] = round(min(ceiling, state["pct"] + 0.5), 1)
                        pct_out = state["pct"]
                        stage_out = state["stage"]
                        eta_out = state["eta"]
                        if eta_out is not None and (now_m - state["last_emit"]) >= 0.9:
                            eta_out = max(0.5, round(eta_out - 0.5, 1))
                            state["eta"] = eta_out
                        payload_res = {**state["extra"], "eta_seconds": eta_out, "elapsed_seconds": elapsed}
                    self.db.update_job(job_id, progress=pct_out, stage=stage_out, result=payload_res)

            t_hb = threading.Thread(target=_heartbeat, daemon=True)
            try:
                if cancel_ev.is_set():
                    self.db.update_job(job_id, status="cancelled", stage="cancelled")
                    return
                self.db.update_job(job_id, status="running", progress=2.0, stage="starting", result={"eta_seconds": None, "elapsed_seconds": 0.0})
                t_hb.start()
                result = runner(job_id, cancel_ev, _progress)
                hb_stop.set()
                t_hb.join(timeout=1.0)
                if cancel_ev.is_set():
                    self.db.update_job(job_id, status="cancelled", stage="cancelled")
                    return
                if isinstance(result, dict):
                    result = {**result, "elapsed_seconds": round(time.monotonic() - t_start, 1), "eta_seconds": 0.0}
                self.db.update_job(job_id, status="completed", progress=100.0, stage="completed", result=result)
                self.db.log_agent_event(
                    agent_name=agent_name,
                    message=f"Completed '{title}'",
                    job_id=job_id,
                    structured={"event": "completed", "keys": list(result.keys())},
                )
            except InterruptedError as exc:
                hb_stop.set()
                t_hb.join(timeout=1.0)
                self.db.update_job(job_id, status="cancelled", stage="cancelled", error_text=str(exc))
                self.db.log_agent_event(agent_name=agent_name, message=str(exc), level="WARN", job_id=job_id)
            except Exception as exc:
                hb_stop.set()
                t_hb.join(timeout=1.0)
                self.db.update_job(job_id, status="failed", stage="failed", error_text=str(exc))
                self.db.log_agent_event(
                    agent_name=agent_name,
                    message=f"Failed '{title}': {exc}",
                    level="ERROR",
                    job_id=job_id,
                )
            finally:
                hb_stop.set()
                with self._lock:
                    self._cancel_events.pop(job_id, None)

        ctx = contextvars.copy_context()
        self.executor.submit(ctx.run, _worker)
        return self.db.get_job(job_id) or job_rec

    def cancel_job(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            ev = self._cancel_events.get(job_id)
        if ev:
            ev.set()
        self.db.update_job(job_id, status="cancelled", stage="cancelling")
        self.db.log_agent_event("Director Agent", f"Cancellation requested for {job_id}", level="WARN", job_id=job_id)
        return self.db.get_job(job_id) or {"id": job_id, "status": "cancelled"}

    def retry_job(self, job_id: str) -> Dict[str, Any]:
        old = self.db.get_job(job_id)
        if not old:
            raise FileNotFoundError(f"Job not found: {job_id}")
        jtype = old["job_type"]
        payload = old.get("payload", {})
        if jtype == "render":
            return self.dispatch_render(RenderRequest(**payload))
        if jtype == "auto_edit":
            return self.dispatch_auto_edit(AutoEditRequest(**payload))
        if jtype == "style_analyze":
            return self.dispatch_style_analysis(StyleAnalyzeRequest(**payload))
        if jtype == "youtube_shorts":
            return self.dispatch_youtube_shorts(YouTubeToShortsRequest(**payload))
        if jtype == "seo_generate":
            return self.dispatch_seo(SeoGenerateRequest(**payload))
        if jtype == "youtube_upload":
            return self.dispatch_youtube_upload(YouTubeUploadRequest(**payload))
        if jtype == "director_plan":
            return self.dispatch_director_plan(DirectorAnalyzePlanRequest(**payload))
        if jtype == "creative_director":
            return self.dispatch_creative_director(CreativeDirectorRunRequest(**payload))
        raise ValueError(f"Retry not supported for job_type '{jtype}'")

    # --- High-level multi-agent dispatches ---

    def dispatch_style_analysis(self, req: StyleAnalyzeRequest) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[..., None]) -> Dict[str, Any]:
            prog(8.0, "Preparing reference videos & links", 25.0)
            total_refs = len(req.reference_video_ids) + len(req.reference_urls)
            self.db.log_agent_event("Reference Style Agent", f"Cloning style from {total_refs} reference video(s)", job_id=job_id)
            live_fp = get_job_live_frame_path(job_id)
            res = ReferenceStyleAnalyzer(self.db, live_frame_path=live_fp).analyze_references(
                req.name,
                req.reference_video_ids,
                prefer_gemini=req.prefer_gemini,
                reference_urls=req.reference_urls,
                rights_confirmed=req.rights_confirmed,
                progress_cb=prog,
            )
            return res

        return self.submit_job("style_analyze", f"Style Clone: {req.name}", "Reference Style Agent", req.model_dump(), _run)

    def dispatch_auto_edit(self, req: AutoEditRequest) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[..., None]) -> Dict[str, Any]:
            vid = self.db.get_video(req.video_id)
            dur = float((vid or {}).get("duration") or 30.0)
            est_sec = round(max(6.0, dur * 0.25), 1)
            prog(10.0, "Running SceneDetect, Faster-Whisper & Auto-Editor", est_sec)
            self.db.log_agent_event("Subtitle Agent", "Transcribing speech with Faster-Whisper", job_id=job_id)
            self.db.log_agent_event("Audio Agent", "Detecting silence & loudness levels", job_id=job_id)
            live_fp = get_job_live_frame_path(job_id)
            res = AutoEditorAI(self.db, live_frame_path=live_fp).build_edit_project(
                req,
                progress_cb=prog,
                cancel_event=cancel,
            )
            self.db.log_agent_event(
                "Video Editor Agent",
                f"Built timeline with {len(res['project']['timeline']['clips'])} clip(s) via {res['engine_used']}",
                job_id=job_id,
                structured={"engine": res["engine_used"]},
            )
            return res

        return self.submit_job("auto_edit", f"AI Auto-Edit ({req.mode})", "Video Editor Agent", req.model_dump(), _run)

    def dispatch_render(self, req: RenderRequest) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[..., None]) -> Dict[str, Any]:
            paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
            proj = self.db.get_project(req.project_id)
            if not proj:
                raise FileNotFoundError(f"Project not found: {req.project_id}")
            tl = TimelineState.model_validate(proj["timeline"])

            prog(4.0, "Running Quality Control pre-check", None)
            qc = QualityControlService(self.db).run_video_qc(project_id=req.project_id)
            self.db.log_agent_event("Quality Control Agent", f"Pre-render QC: {len(qc['issues'])} note(s)", job_id=job_id)
            if not qc["passed"]:
                raise RuntimeError(f"QC blocked render: {qc['issues'][0]['message']}")

            cat = {
                "1080p": "final_1080p",
                "2k": "final_2k",
                "shorts_1080p": "shorts",
                "shorts_2k": "shorts",
            }[req.resolution]
            out_dir = paths[CATEGORY_TO_SUBDIR[cat]]
            safe_name = "".join(c if c.isalnum() or c in " -_." else "_" for c in (req.output_name or proj["name"])).strip() or "render"
            out_file = out_dir / f"{safe_name}_{req.resolution}_{uuid.uuid4().hex[:5]}.mp4"

            proj_ass = paths["Subtitles"] / f"{proj['id']}_{tl.subtitle_style}.ass"
            vid_ass = paths["Subtitles"] / f"{proj.get('source_video_id')}_{tl.subtitle_style}.ass"
            ass_candidate = proj_ass if proj_ass.exists() else vid_ass
            self.db.log_agent_event("Color Grading Agent", "Applying timeline grading & transitions", job_id=job_id)
            last_eta: Dict[str, Optional[float]] = {"eta": None}

            def _eta_cb(eta: Optional[float]) -> None:
                last_eta["eta"] = eta

            def _ff_prog(pct: float, stage: str) -> None:
                prog(max(8.0, pct), stage, last_eta["eta"])

            prog(
                7.0,
                "Preparing live timeline preview & color grade",
                None,
                extra={
                    "preview_clips": [c.model_dump() for c in tl.clips if c.clip_type in ("video", "broll", "text")],
                    "preview_aspect": tl.aspect_ratio,
                },
            )
            live_fp = get_job_live_frame_path(job_id)
            if tl.clips:
                first_c = tl.clips[0]
                if first_c.source_path:
                    extract_preview_frame(
                        Path(first_c.source_path),
                        live_fp,
                        at_sec=first_c.source_start,
                        target_w=tl.width,
                        target_h=tl.height,
                        color=first_c.color,
                        lut_preset=first_c.lut_preset,
                    )
            render_res = render_timeline(
                tl,
                req,
                out_file,
                subtitle_ass_path=ass_candidate if ass_candidate.exists() else None,
                progress_cb=_ff_prog,
                cancel_event=cancel,
                eta_cb=_eta_cb,
                live_frame_path=live_fp,
            )
            vid_rec = StorageService(self.db).register_generated_video(
                out_file,
                category=cat,
                title=req.output_name or proj["name"],
                status="rendered",
                metadata={"project_id": req.project_id, **render_res},
            )
            self.db.log_agent_event("Storage Agent", f"Indexed exported video '{vid_rec['title']}'", job_id=job_id)
            post_qc = QualityControlService(self.db).run_video_qc(video_id=vid_rec["id"], project_id=req.project_id)
            return {"video": vid_rec, "render": render_res, "qc_report": post_qc}

        return self.submit_job("render", f"Export {req.resolution.upper()} ({req.codec})", "Video Editor Agent", req.model_dump(), _run)

    def dispatch_youtube_shorts(self, req: YouTubeToShortsRequest) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[..., None]) -> Dict[str, Any]:
            prog(10.0, "Importing & transcribing media", 35.0)
            self.db.log_agent_event("Shorts Generator Agent", "Starting Shorts discovery & 9:16 YuNet reframing", job_id=job_id)
            live_fp = get_job_live_frame_path(job_id)
            if req.local_video_id:
                src_vid = self.db.get_video(req.local_video_id)
                if src_vid and src_vid.get("file_path"):
                    extract_preview_frame(
                        Path(src_vid["file_path"]),
                        live_fp,
                        at_sec=min(5.0, float(src_vid.get("duration") or 5.0) * 0.25),
                        target_w=1080,
                        target_h=1920,
                    )
            res = ShortsEngine(self.db, live_frame_path=live_fp).find_highlight_candidates(
                req,
                progress_cb=prog,
                cancel_event=cancel,
            )
            return res

        return self.submit_job("youtube_shorts", "YouTube / Video to Shorts", "Shorts Generator Agent", req.model_dump(), _run)

    def dispatch_youtube_import(self, youtube_url: str, rights_confirmed: bool) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[..., None]) -> Dict[str, Any]:
            prog(5.0, "Checking YouTube source metadata...", 25.0)
            self.db.log_agent_event("YouTube Import Agent", f"Importing 16:9 YouTube video for 9:16 Studio", job_id=job_id)
            vid = ShortsEngine(self.db).import_youtube_url(
                youtube_url,
                rights_confirmed=rights_confirmed,
                progress_cb=lambda pct, st: prog(pct, st),
                cancel_event=cancel,
            )
            return {"video": vid}

        return self.submit_job(
            "youtube_import",
            "YouTube 16:9 Import",
            "YouTube Import Agent",
            {"youtube_url": youtube_url, "rights_confirmed": rights_confirmed},
            _run,
        )

    def dispatch_seo(self, req: SeoGenerateRequest) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[[float, str], None]) -> Dict[str, Any]:
            prog(20.0, "Analyzing transcript & extracting frames")
            self.db.log_agent_event("SEO Agent", "Generating titles, tags, description & chapters", job_id=job_id)
            return ThumbnailSeoService(self.db).generate_seo_package(req)

        return self.submit_job("seo_generate", "Thumbnail & SEO Package", "SEO Agent", req.model_dump(), _run)

    def dispatch_youtube_upload(self, req: YouTubeUploadRequest) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[[float, str], None]) -> Dict[str, Any]:
            prog(5.0, "Running pre-upload QC check")
            qc = QualityControlService(self.db).run_video_qc(video_id=req.video_id)
            if not qc["passed"]:
                raise RuntimeError(f"Pre-upload QC failed: {qc['issues'][0]['message']}")
            self.db.log_agent_event("YouTube Upload Agent", f"Uploading '{req.title}' ({req.privacy_status})", job_id=job_id)
            res = YouTubeUploadService(self.db).upload_video(req, progress_cb=prog)
            return {"upload": res, "qc_report": qc}

        return self.submit_job("youtube_upload", f"YouTube Upload: {req.title}", "YouTube Upload Agent", req.model_dump(), _run)

    def dispatch_director_plan(self, req: DirectorAnalyzePlanRequest) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[..., None]) -> Dict[str, Any]:
            prog(5.0, "Preparing AI Smart Media Director", 20.0)
            self.db.log_agent_event("Director Agent", f"Starting Smart Media Director pass ({req.controls.mode})", job_id=job_id)
            live_fp = get_job_live_frame_path(job_id)
            vid = self.db.get_video(req.video_id)
            if vid and vid.get("file_path") and Path(vid["file_path"]).exists():
                try:
                    extract_preview_frame(
                        Path(vid["file_path"]),
                        live_fp,
                        at_sec=min(4.0, float(vid.get("duration") or 4.0) * 0.2),
                        target_w=960,
                        target_h=540,
                    )
                except Exception:
                    pass

            engine = MediaDirectorEngine(self.db)
            plan = engine.build_placement_plan(
                project_id=req.project_id,
                video_id=req.video_id,
                controls=req.controls,
                progress_cb=lambda pct, st: prog(pct, st, None, {"plan_stage": st}),
            )
            if cancel.is_set():
                raise InterruptedError("Media Director job cancelled")

            applied_res: Optional[Dict[str, Any]] = None
            if req.controls.mode == "full_auto":
                prog(95.0, "Applying FULL AUTO plan to non-destructive multi-track timeline")
                applied_res = engine.apply_plan_to_timeline(plan["id"], apply_approved_only=True)
                plan = self.db.get_director_plan(plan["id"]) or plan

            return {"plan": plan, "applied": applied_res}

        return self.submit_job(
            "director_plan",
            f"AI Media Director ({req.controls.mode.upper()})",
            "Director Agent",
            req.model_dump(),
            _run,
        )

    def dispatch_creative_director(self, req: CreativeDirectorRunRequest) -> Dict[str, Any]:
        def _run(job_id: str, cancel: threading.Event, prog: Callable[..., None]) -> Dict[str, Any]:
            self.db.log_agent_event("Director Agent", f"Running Creative Director brief: {req.prompt[:80]}", job_id=job_id)
            eng = CreativeDirectorEngine(self.db)
            cd_rec = eng.direct_project(req, progress_cb=lambda pct, st: prog(pct, st, None, {"cd_stage": st}))
            if cancel.is_set():
                raise InterruptedError("Creative Director cancelled")
            return {"creative_direction": cd_rec}

        return self.submit_job(
            "creative_director",
            "AI Creative Director Pass",
            "Director Agent",
            req.model_dump(),
            _run,
        )


_orchestrator: Optional[MultiAgentOrchestrator] = None


def get_orchestrator() -> MultiAgentOrchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = MultiAgentOrchestrator()
    return _orchestrator
