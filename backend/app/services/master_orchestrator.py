from __future__ import annotations

import contextvars
import copy
import json
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import (
    AgentProfileSaveRequest,
    AutoEditRequest,
    CreativeDirectorRunRequest,
    DirectorControls,
    ExplainerGraphicSpec,
    RenderRequest,
    ResourceLimits,
    SeoGenerateRequest,
    SpeechAnalyzeRequest,
    ThumbnailComposeRequest,
    TimelineClip,
    TimelineState,
    ToolSelectRequest,
    VoiceFxSettings,
    WorkflowNodeApprovalRequest,
    WorkflowPlanRequest,
    YouTubeToShortsRequest,
    build_pro_director_tracks,
)
from .auto_editor_ai import AutoEditorAI, remap_transcript_to_timeline, select_best_short_window
from .creative_director import CreativeDirectorEngine
from .ffmpeg_engine import detect_audio_clipping_and_silence, render_timeline
from .hardware import detect_hardware
from .media_director import MediaDirectorEngine
from .media_fetcher import prepare_broll_overlay_cards
from .motion_graphics import render_explainer_graphic, suggest_explainer_graphics_from_transcript
from .qc_service import QualityControlService
from .scene_service import analyze_audio_energy_timeline, detect_active_segments_auto_editor, detect_scenes
from .sfx_engine import ensure_sfx_pack
from .shorts_engine import ShortsEngine
from .speech_editor import SpeechEditorService
from .storage import probe_media
from .storyboard_engine import StoryboardService
from .thumbnail_seo import ThumbnailSeoService
from .tool_registry import ToolRegistryService
from .transcription import build_animated_ass, transcribe_video, write_srt
from .vision_cv import analyze_visual_characteristics, compute_face_crop_center, track_subject_trajectory
from .voice_studio import VOICE_PRESETS, VoiceStudioService
from .youtube_upload import YouTubeUploadService


SPECIALIST_AGENTS: List[Dict[str, Any]] = [
    {
        "id": "ai_project_manager",
        "name": "AI Project Manager",
        "role": "Master Planner & Coordinator",
        "category": "planning",
        "default_tool": "gemini_api",
        "fallback_tool": "ollama",
        "uses_llm": True,
        "description": "Interprets user brief, checks hardware & tools, creates creative blueprint, and coordinates agents.",
    },
    {
        "id": "video_analyst",
        "name": "Video Analyst Agent",
        "role": "Scene, Shot & Visual Telemetry",
        "category": "analysis",
        "default_tool": "scenedetect",
        "fallback_tool": "opencv",
        "uses_llm": False,
        "description": "Probes streams, detects scenes, and evaluates blur, exposure, faces, and clipping.",
    },
    {
        "id": "storytelling_agent",
        "name": "Storytelling Agent",
        "role": "Hook, Narrative & Story Flow",
        "category": "planning",
        "default_tool": "scenedetect",
        "fallback_tool": "ffmpeg",
        "uses_llm": True,
        "description": "Maps scenes to narrative roles (hook/setup/proof/CTA) and spots repetition or missing context.",
    },
    {
        "id": "transcription_agent",
        "name": "Transcription Agent",
        "role": "Speech ASR & Subtitle Sync",
        "category": "audio_speech",
        "default_tool": "faster_whisper",
        "fallback_tool": "openai_whisper",
        "uses_llm": False,
        "description": "Extracts word-level Hinglish/English speech timestamps and prepares stylized SRT/ASS captions.",
    },
    {
        "id": "smart_cutting_agent",
        "name": "Smart Cutting Agent",
        "role": "Dead-Air, Filler & Pacing Cuts",
        "category": "editing",
        "default_tool": "ffmpeg",
        "fallback_tool": "auto_editor",
        "uses_llm": True,
        "description": "Trims long silences/fillers cleanly, builds beat pacing, and validates timeline alignment.",
    },
    {
        "id": "broll_agent",
        "name": "B-Roll Agent",
        "role": "Custom Asset & Topic Visual Placement",
        "category": "media",
        "default_tool": "opencv",
        "fallback_tool": "ffmpeg",
        "uses_llm": True,
        "description": "Places user B-roll/PIP/Logos intelligently via Media Director and fetches relevant concept visuals.",
    },
    {
        "id": "sound_designer_agent",
        "name": "Sound Designer Agent",
        "role": "SFX Whooshes, Hits & Dialogue Ducking",
        "category": "audio_speech",
        "default_tool": "ffmpeg",
        "fallback_tool": "librosa",
        "uses_llm": False,
        "description": "Aligns transition SFX impacts cleanly on cuts and keeps voice clarity undisturbed.",
    },
    {
        "id": "motion_graphics_agent",
        "name": "Motion Graphics Agent",
        "role": "Lower Thirds, KPI Cards & Callouts",
        "category": "motion_graphics",
        "default_tool": "html_css_compositor",
        "fallback_tool": "svg_rasterizer",
        "uses_llm": True,
        "description": "Suggests and renders animated metric cards, topic badges, and clean overlays.",
    },
    {
        "id": "camera_director_agent",
        "name": "Camera Director Agent",
        "role": "Face Tracking & Micro-Zoom Framing",
        "category": "vision",
        "default_tool": "opencv",
        "fallback_tool": "mediapipe",
        "uses_llm": False,
        "description": "Applies smooth zoom rhythm cues and subject-centered framing keyframes.",
    },
    {
        "id": "colorist_agent",
        "name": "Colorist Agent",
        "role": "Shot Matching & Creator Grading",
        "category": "finishing",
        "default_tool": "opencv",
        "fallback_tool": "ffmpeg",
        "uses_llm": False,
        "description": "Applies balanced exposure, contrast, and creator LUT look across main clips.",
    },
    {
        "id": "audio_engineer_agent",
        "name": "Audio Engineer Agent",
        "role": "Noise Cleanup, EQ & -14 LUFS Mastering",
        "category": "audio_speech",
        "default_tool": "ffmpeg",
        "fallback_tool": "demucs",
        "uses_llm": False,
        "description": "Configures voice polish chain (high-pass, de-ess, compression, loudness normalization).",
    },
    {
        "id": "thumbnail_agent",
        "name": "Thumbnail & SEO Agent",
        "role": "CTR Cover Art & Video Metadata",
        "category": "packaging",
        "default_tool": "html_css_compositor",
        "fallback_tool": "opencv",
        "uses_llm": True,
        "description": "Selects sharpest frame, composes high-contrast thumbnail, and generates YouTube titles/tags.",
    },
    {
        "id": "shorts_creator_agent",
        "name": "Shorts Creator Agent",
        "role": "Viral Vertical 9:16 Highlights",
        "category": "packaging",
        "default_tool": "faster_whisper",
        "fallback_tool": "scenedetect",
        "uses_llm": True,
        "description": "Identifies top high-retention 20-55s hook windows ready for YouTube Shorts/Reels export.",
    },
    {
        "id": "quality_inspector_agent",
        "name": "Quality Inspector Agent",
        "role": "Audio, Sync, Gap & Render Pre-Flight QC",
        "category": "qc",
        "default_tool": "ffprobe",
        "fallback_tool": "opencv",
        "uses_llm": False,
        "description": "Audits timeline integrity, overlaps, loudness, pacing, and auto-repairs timing anomalies.",
    },
    {
        "id": "rendering_agent",
        "name": "Rendering Agent",
        "role": "1080p / 2K Batched Encoding & Integrity Check",
        "category": "rendering",
        "default_tool": "ffmpeg",
        "fallback_tool": "ffmpeg",
        "uses_llm": False,
        "description": "Compiles synchronized captions, renders final MP4 via GPU/CPU, and verifies output playback.",
    },
    {
        "id": "youtube_publisher_agent",
        "name": "YouTube Publisher Agent",
        "role": "Private-First Upload & Playlist Attach",
        "category": "publishing",
        "default_tool": "youtube_data_api",
        "fallback_tool": "youtube_data_api",
        "uses_llm": False,
        "description": "Prepares private upload package and uploads only when explicitly confirmed by user.",
    },
]

SPECIALIST_BY_ID: Dict[str, Dict[str, Any]] = {a["id"]: a for a in SPECIALIST_AGENTS}

BASE_DAG_DEPS: Dict[str, List[str]] = {
    "ai_project_manager": [],
    "video_analyst": ["ai_project_manager"],
    "transcription_agent": ["ai_project_manager"],
    "storytelling_agent": ["video_analyst", "transcription_agent"],
    "smart_cutting_agent": ["video_analyst", "transcription_agent", "storytelling_agent"],
    "broll_agent": ["smart_cutting_agent"],
    "sound_designer_agent": ["smart_cutting_agent"],
    "motion_graphics_agent": ["smart_cutting_agent"],
    "camera_director_agent": ["smart_cutting_agent"],
    "colorist_agent": ["smart_cutting_agent"],
    "audio_engineer_agent": ["smart_cutting_agent"],
    "thumbnail_agent": ["video_analyst", "transcription_agent"],
    "shorts_creator_agent": ["smart_cutting_agent"],
    "quality_inspector_agent": [
        "smart_cutting_agent",
        "broll_agent",
        "sound_designer_agent",
        "motion_graphics_agent",
        "camera_director_agent",
        "colorist_agent",
        "audio_engineer_agent",
    ],
    "rendering_agent": ["quality_inspector_agent"],
    "youtube_publisher_agent": ["rendering_agent"],
}

ALL_AGENTS_EXCEPT_PUBLISH = [a["id"] for a in SPECIALIST_AGENTS if a["id"] != "youtube_publisher_agent"]

BUILTIN_AGENT_PROFILES: List[Dict[str, Any]] = [
    {
        "id": "prof_yt_pro",
        "name": "Professional YouTube Editor",
        "description": "Full 16:9 retention pacing, tight silence cuts, topic B-roll, motion graphics, voice mastering & thumbnail.",
        "enabled_agents": list(ALL_AGENTS_EXCEPT_PUBLISH),
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "small"},
        "enabled_tools": ["ffmpeg", "faster_whisper", "scenedetect", "opencv", "html_css_compositor"],
        "editing_prefs": {"aspect": "16:9", "subtitle_style": "fintalks_glow", "lut": "teal_orange", "voice_preset": "crisp_creator"},
        "render_prefs": {"resolution": "1080p", "burn_subtitles": True, "use_hardware_accel": True},
        "qc_prefs": {"strict": True, "max_silent_gap_sec": 1.2},
        "is_builtin": True,
    },
    {
        "id": "prof_docu_cine",
        "name": "Cinematic Documentary Editor",
        "description": "Story-first pacing, atmospheric sound design, subtle film color grade, 2K sharp export & gentle transitions.",
        "enabled_agents": [
            "ai_project_manager", "video_analyst", "storytelling_agent", "transcription_agent",
            "smart_cutting_agent", "broll_agent", "sound_designer_agent", "colorist_agent",
            "audio_engineer_agent", "thumbnail_agent", "quality_inspector_agent", "rendering_agent",
        ],
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "small"},
        "enabled_tools": ["ffmpeg", "faster_whisper", "scenedetect", "opencv"],
        "editing_prefs": {"aspect": "16:9", "subtitle_style": "documentary_subtle", "lut": "cinematic_warm", "voice_preset": "broadcast_warm"},
        "render_prefs": {"resolution": "2k", "burn_subtitles": True, "use_hardware_accel": True},
        "qc_prefs": {"strict": True, "max_silent_gap_sec": 2.0},
        "is_builtin": True,
    },
    {
        "id": "prof_edu",
        "name": "Educational Video Editor",
        "description": "Concept clarity, KPI explainer callouts, readable glowing captions, filler cleanup & structured flow.",
        "enabled_agents": list(ALL_AGENTS_EXCEPT_PUBLISH),
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "small"},
        "enabled_tools": ["ffmpeg", "faster_whisper", "scenedetect", "html_css_compositor", "svg_rasterizer"],
        "editing_prefs": {"aspect": "16:9", "subtitle_style": "fintalks_glow", "lut": "vibrant_creator", "voice_preset": "studio_podcast"},
        "render_prefs": {"resolution": "1080p", "burn_subtitles": True, "use_hardware_accel": True},
        "qc_prefs": {"strict": True},
        "is_builtin": True,
    },
    {
        "id": "prof_tech_review",
        "name": "Tech Review Editor",
        "description": "Crisp studio voice, spec comparison callouts, fast B-roll overlays, dynamic zooms & 2K crisp render.",
        "enabled_agents": list(ALL_AGENTS_EXCEPT_PUBLISH),
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "small"},
        "enabled_tools": ["ffmpeg", "faster_whisper", "scenedetect", "opencv", "html_css_compositor"],
        "editing_prefs": {"aspect": "16:9", "subtitle_style": "bold_yellow", "lut": "vibrant_creator", "voice_preset": "crisp_creator"},
        "render_prefs": {"resolution": "2k", "burn_subtitles": True, "use_hardware_accel": True},
        "qc_prefs": {"strict": True},
        "is_builtin": True,
    },
    {
        "id": "prof_podcast",
        "name": "Podcast Editor",
        "description": "Broadcast vocal clarity, multi-pause dialogue cleanup, highlight shorts extraction & light punch-in zooms.",
        "enabled_agents": [
            "ai_project_manager", "video_analyst", "transcription_agent", "smart_cutting_agent",
            "camera_director_agent", "audio_engineer_agent", "shorts_creator_agent",
            "thumbnail_agent", "quality_inspector_agent", "rendering_agent",
        ],
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "small"},
        "enabled_tools": ["ffmpeg", "faster_whisper", "opencv"],
        "editing_prefs": {"aspect": "16:9", "subtitle_style": "fintalks_glow", "lut": "vibrant_creator", "voice_preset": "studio_podcast"},
        "render_prefs": {"resolution": "1080p", "burn_subtitles": True, "use_hardware_accel": True},
        "qc_prefs": {"strict": True},
        "is_builtin": True,
    },
    {
        "id": "prof_gaming",
        "name": "Gaming Editor",
        "description": "Fast highlight pace, impactful SFX hits, punchy subtitles, zoom reactions & action-oriented shorts.",
        "enabled_agents": [
            "ai_project_manager", "video_analyst", "transcription_agent", "smart_cutting_agent",
            "sound_designer_agent", "motion_graphics_agent", "shorts_creator_agent",
            "thumbnail_agent", "quality_inspector_agent", "rendering_agent",
        ],
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "base"},
        "enabled_tools": ["ffmpeg", "faster_whisper", "scenedetect", "html_css_compositor"],
        "editing_prefs": {"aspect": "16:9", "subtitle_style": "bold_yellow", "lut": "vibrant_creator", "voice_preset": "crisp_creator"},
        "render_prefs": {"resolution": "1080p", "burn_subtitles": True, "use_hardware_accel": True},
        "qc_prefs": {"strict": False},
        "is_builtin": True,
    },
    {
        "id": "prof_vlog",
        "name": "Vlog Editor",
        "description": "Energetic jump cuts, natural color lift, B-roll storytelling & balanced outdoor noise cleanup.",
        "enabled_agents": [
            "ai_project_manager", "video_analyst", "storytelling_agent", "transcription_agent",
            "smart_cutting_agent", "broll_agent", "sound_designer_agent", "colorist_agent",
            "audio_engineer_agent", "quality_inspector_agent", "rendering_agent",
        ],
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "small"},
        "enabled_tools": ["ffmpeg", "faster_whisper", "scenedetect", "opencv"],
        "editing_prefs": {"aspect": "16:9", "subtitle_style": "minimal_clean", "lut": "cinematic_warm", "voice_preset": "clean_minimal"},
        "render_prefs": {"resolution": "1080p", "burn_subtitles": False, "use_hardware_accel": True},
        "qc_prefs": {"strict": False},
        "is_builtin": True,
    },
    {
        "id": "prof_shorts",
        "name": "Shorts Editor",
        "description": "Vertical 9:16 hook-first editing, face centering, bold glowing subtitles, kinetic zooms & SFX transitions.",
        "enabled_agents": [
            "ai_project_manager", "video_analyst", "transcription_agent", "smart_cutting_agent",
            "broll_agent", "sound_designer_agent", "motion_graphics_agent", "camera_director_agent",
            "audio_engineer_agent", "shorts_creator_agent", "quality_inspector_agent", "rendering_agent",
        ],
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "small"},
        "enabled_tools": ["ffmpeg", "faster_whisper", "opencv", "html_css_compositor"],
        "editing_prefs": {"aspect": "9:16", "subtitle_style": "fintalks_glow", "lut": "teal_orange", "voice_preset": "crisp_creator"},
        "render_prefs": {"resolution": "shorts_1080p", "burn_subtitles": True, "use_hardware_accel": True},
        "qc_prefs": {"strict": True},
        "is_builtin": True,
    },
    {
        "id": "prof_full_auto",
        "name": "Fully Automatic Editor",
        "description": "Hands-off Auto Pilot pipeline: detects hardware, selects free AI/local tools, edits, QCs, and renders.",
        "enabled_agents": list(ALL_AGENTS_EXCEPT_PUBLISH),
        "preferred_models": {"reasoning": "auto_free_first", "whisper": "auto"},
        "enabled_tools": ["auto"],
        "editing_prefs": {"aspect": "16:9", "subtitle_style": "fintalks_glow", "lut": "teal_orange", "voice_preset": "crisp_creator"},
        "render_prefs": {"resolution": "1080p", "burn_subtitles": True, "use_hardware_accel": True},
        "qc_prefs": {"strict": True},
        "is_builtin": True,
    },
]


def seed_builtin_agent_profiles(db: Optional[Database] = None) -> int:
    database = db or get_db()
    existing_ids = {p["id"] for p in database.list_agent_profiles()}
    added = 0
    for prof in BUILTIN_AGENT_PROFILES:
        if prof["id"] not in existing_ids:
            database.upsert_agent_profile(copy.deepcopy(prof))
            added += 1
    return added


def recover_interrupted_workflows(db: Optional[Database] = None) -> int:
    """Crash recovery: transition dangling 'running' workflows from terminated processes cleanly to 'paused'."""
    database = db or get_db()
    recovered = 0
    for wf in database.list_agent_workflows(limit=50):
        if wf.get("status") == "running":
            for n in wf.get("nodes", []):
                if n.get("status") == "running":
                    n["status"] = "paused"
                    n["message"] = "Paused after unexpected shutdown; click Resume or Retry to continue."
            wf["status"] = "paused"
            wf["paused"] = True
            logs = list(wf.get("logs") or [])
            logs.append(f"[{utc_now_iso()}] Crash recovery: paused previously interrupted workflow.")
            wf["logs"] = logs[-120:]
            database.save_agent_workflow(wf)
            recovered += 1
    return recovered


_RUNNERS_LOCK = threading.Lock()
_ACTIVE_RUNNERS: Dict[str, Dict[str, Any]] = {}


class MasterOrchestratorService:
    """DAG-based Master AI Agent Orchestrator coordinating 16 specialist agents with hardware/tool selection & safety gates."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()
        seed_builtin_agent_profiles(self.db)
        self.storage_root = self.db.db_path.parent.parent if getattr(self.db, "db_path", None) else DEFAULT_STORAGE_ROOT

    def list_specialist_agents(self) -> List[Dict[str, Any]]:
        return copy.deepcopy(SPECIALIST_AGENTS)

    def list_profiles(self) -> List[Dict[str, Any]]:
        seed_builtin_agent_profiles(self.db)
        return self.db.list_agent_profiles()

    def save_profile(self, req: AgentProfileSaveRequest) -> Dict[str, Any]:
        pid = (req.id or "").strip() or f"prof_custom_{uuid.uuid4().hex[:8]}"
        existing = self.db.get_agent_profile(pid)
        prof = {
            "id": pid,
            "name": req.name.strip(),
            "description": req.description.strip(),
            "enabled_agents": [a for a in req.enabled_agents if a in SPECIALIST_BY_ID] or list(ALL_AGENTS_EXCEPT_PUBLISH),
            "preferred_models": req.preferred_models,
            "enabled_tools": req.enabled_tools,
            "editing_prefs": req.editing_prefs,
            "render_prefs": req.render_prefs,
            "qc_prefs": req.qc_prefs,
            "is_builtin": bool(existing.get("is_builtin")) if existing else False,
            "updated_at": utc_now_iso(),
        }
        self.db.upsert_agent_profile(prof)
        return self.db.get_agent_profile(pid) or prof

    def delete_profile(self, profile_id: str) -> None:
        prof = self.db.get_agent_profile(profile_id)
        if not prof:
            raise FileNotFoundError(f"Agent profile '{profile_id}' not found")
        if prof.get("is_builtin"):
            raise ValueError("Built-in profiles cannot be deleted (edit or duplicate into a custom profile instead).")
        self.db.delete_agent_profile(profile_id)

    def _resolve_active_dag(self, enabled_agents: List[str], mode: str) -> List[Dict[str, Any]]:
        enabled_set = {a for a in enabled_agents if a in SPECIALIST_BY_ID}
        if not enabled_set:
            enabled_set = set(ALL_AGENTS_EXCEPT_PUBLISH)

        # Transitive closure over omitted dependencies so enabled subset always forms a valid DAG
        def _active_deps(aid: str, seen: Optional[set[str]] = None) -> List[str]:
            seen = seen or set()
            out: List[str] = []
            for dep in BASE_DAG_DEPS.get(aid, []):
                if dep in seen:
                    continue
                seen.add(dep)
                if dep in enabled_set:
                    if dep not in out:
                        out.append(dep)
                else:
                    for td in _active_deps(dep, seen):
                        if td not in out:
                            out.append(td)
            return out

        nodes: List[Dict[str, Any]] = []
        for idx, meta in enumerate(SPECIALIST_AGENTS):
            aid = meta["id"]
            is_enabled = aid in enabled_set
            deps = _active_deps(aid) if is_enabled else []
            requires_approval = False
            if mode == "hybrid" and is_enabled and aid in ("rendering_agent", "youtube_publisher_agent"):
                requires_approval = True
            elif aid == "youtube_publisher_agent" and is_enabled:
                requires_approval = True

            nodes.append(
                {
                    "id": aid,
                    "step_index": idx + 1,
                    "name": meta["name"],
                    "role": meta["role"],
                    "category": meta["category"],
                    "enabled": is_enabled,
                    "depends_on": deps,
                    "requires_approval": requires_approval,
                    "approved": False if requires_approval else True,
                    "status": "waiting" if is_enabled else "skipped",
                    "tool_used": meta["default_tool"],
                    "model_used": "",
                    "retries": 0,
                    "started_at": None,
                    "finished_at": None,
                    "duration_sec": 0.0,
                    "message": "Queued in DAG" if is_enabled else "Disabled for this workflow",
                    "outputs": {},
                    "error": "",
                }
            )
        return nodes

    def _ensure_project_for_workflow(
        self,
        req: WorkflowPlanRequest,
        vid: Dict[str, Any],
        aspect: str,
        res_hint: str,
        short_target_sec: Optional[int] = None,
    ) -> str:
        if req.project_id:
            existing = self.db.get_project(req.project_id)
            if existing:
                try:
                    tl_ex = TimelineState.model_validate(existing["timeline"])
                    changed = False
                    if tl_ex.aspect_ratio != aspect:
                        tl_ex.aspect_ratio = aspect  # type: ignore[assignment]
                        tl_ex.width, tl_ex.height = (
                            ((1440, 2560) if "2k" in res_hint.lower() else (1080, 1920))
                            if aspect == "9:16"
                            else ((2560, 1440) if "2k" in res_hint.lower() else (1920, 1080))
                        )
                        changed = True
                    if aspect == "9:16" and short_target_sec and tl_ex.target_duration_sec != short_target_sec:
                        tl_ex.target_duration_sec = short_target_sec
                        changed = True
                    if changed:
                        self.db.update_project_timeline(
                            existing["id"],
                            tl_ex.model_dump(),
                            existing.get("undo_stack", []),
                            existing.get("redo_stack", []),
                            status=existing.get("status", "draft"),
                        )
                except Exception:
                    pass
                return existing["id"]
        w, h = (
            ((1440, 2560) if "2k" in res_hint.lower() else (1080, 1920))
            if aspect == "9:16"
            else ((2560, 1440) if "2k" in res_hint.lower() else (1920, 1080))
        )
        dur = max(0.5, float(vid.get("duration") or 5.0))
        clip_start = 0.0
        clip_end = dur
        if aspect == "9:16" and short_target_sec and dur > short_target_sec + 0.5:
            vp_src = Path(vid["file_path"])
            en_info = analyze_audio_energy_timeline(vp_src) if vp_src.exists() else {}
            clip_start, clip_end = select_best_short_window(
                dur,
                float(short_target_sec),
                active_segments=en_info.get("active_segments"),
                energy_curve=en_info.get("energy_curve"),
            )
        pid = f"proj_orch_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        tl = TimelineState(
            width=w,
            height=h,
            fps=round(float(vid.get("fps") or 30.0), 3),
            aspect_ratio=aspect,
            subtitle_style=str(req.editing_prefs.get("subtitle_style") or "fintalks_glow"),
            target_duration_sec=short_target_sec if aspect == "9:16" else None,
            tracks=build_pro_director_tracks(),
            clips=[
                TimelineClip(
                    id=f"clip_{uuid.uuid4().hex[:8]}",
                    track_id="v1",
                    source_path=vid["file_path"],
                    video_id=vid["id"],
                    label=vid.get("title") or Path(vid["file_path"]).name or "Source Video",
                    clip_type="video",
                    source_start=round(clip_start, 3),
                    source_end=round(clip_end, 3),
                    timeline_start=0.0,
                )
            ],
        )
        self.db.create_project(
            {
                "id": pid,
                "name": f"Control Center: {vid.get('title') or Path(vid['file_path']).name or pid}",
                "mode": "ai",
                "source_video_id": vid["id"],
                "style_profile_id": req.editing_prefs.get("style_profile_id") or "style_fintalks_preset",
                "timeline": tl.model_dump(),
                "width": w,
                "height": h,
                "fps": tl.fps,
                "status": "draft",
                "created_at": now,
                "updated_at": now,
            }
        )
        return pid

    def create_workflow_plan(self, req: WorkflowPlanRequest) -> Dict[str, Any]:
        vid = self.db.get_video(req.video_id)
        if not vid:
            raise FileNotFoundError(f"Source video '{req.video_id}' not found")
        if not Path(vid["file_path"]).exists():
            raise FileNotFoundError(f"Source video file missing on disk: {vid['file_path']}")

        hw = detect_hardware()
        reg = ToolRegistryService(self.db)
        tools_snap = reg.probe_all_tools()
        models_cat = reg.get_ai_models_catalog()

        prof = self.db.get_agent_profile(req.profile_id) if req.profile_id else None
        if not prof:
            prof = self.db.get_agent_profile("prof_full_auto" if req.mode == "auto_pilot" else "prof_yt_pro")

        merged_editing = {**(prof.get("editing_prefs", {}) if prof else {}), **(req.editing_prefs or {})}
        merged_render = {
            **hw["recommendations"]["render_settings"],
            **(prof.get("render_prefs", {}) if prof else {}),
            **(req.render_prefs or {}),
        }
        aspect = str(
            merged_editing.get("aspect")
            or ("9:16" if str(merged_render.get("resolution") or "").lower().startswith("shorts") else "16:9")
        )
        merged_editing["aspect"] = aspect
        short_cap_i: Optional[int] = (
            min(60, max(10, int(merged_editing.get("target_duration_sec") or 30)))
            if aspect == "9:16"
            else None
        )
        if short_cap_i is not None:
            merged_editing["target_duration_sec"] = short_cap_i

        if req.enabled_agents is not None:
            enabled_agents = list(req.enabled_agents)
        elif req.mode == "auto_pilot" or req.mode == "hybrid":
            enabled_agents = list((prof or {}).get("enabled_agents") or ALL_AGENTS_EXCEPT_PUBLISH)
        else:
            enabled_agents = list((prof or {}).get("enabled_agents") or ["ai_project_manager", "transcription_agent", "smart_cutting_agent", "quality_inspector_agent", "rendering_agent"])

        tool_sel = reg.select_tools_for_requirements(
            ToolSelectRequest(
                require_subtitles="transcription_agent" in enabled_agents,
                require_scene_detect="video_analyst" in enabled_agents or "storytelling_agent" in enabled_agents,
                require_cutting_render="smart_cutting_agent" in enabled_agents or "rendering_agent" in enabled_agents,
                require_motion_graphics="motion_graphics_agent" in enabled_agents,
                require_audio_separation="audio_engineer_agent" in enabled_agents,
                require_object_tracking="camera_director_agent" in enabled_agents,
                require_ai_reasoning=True,
                manual_overrides=req.selected_tools or {},
            ),
            hardware=hw,
            tools_snapshot=tools_snap,
        )

        # Bound concurrency automatically to hardware recommendation & requested ceiling
        hw_max = int(hw["recommendations"].get("max_concurrent_agents") or 2)
        eff_limits = req.resource_limits.model_copy()
        eff_limits.max_concurrent_tasks = max(1, min(eff_limits.max_concurrent_tasks, max(2, hw_max + 1)))

        selected_tools_map = {slot: info["tool_id"] for slot, info in tool_sel["selected"].items()}
        selected_models_map = {
            "reasoning_engine": models_cat["active_reasoning_engine"],
            "gemini_model": (req.selected_models or {}).get("gemini_model") or models_cat["gemini"]["selected_model"],
            "ollama_model": (req.selected_models or {}).get("ollama_model") or models_cat["ollama"]["selected_model"],
            "whisper_model": (req.selected_models or {}).get("whisper_model") or hw["recommendations"]["whisper_model"],
            "compute_mode": hw["recommended_compute_mode"],
        }

        project_id = self._ensure_project_for_workflow(
            req,
            vid,
            aspect,
            str(merged_render.get("resolution", "1080p")),
            short_target_sec=short_cap_i,
        )
        nodes = self._resolve_active_dag(enabled_agents, req.mode)
        for n in nodes:
            aid = n["id"]
            if aid in ("ai_project_manager", "storytelling_agent"):
                n["tool_used"] = selected_tools_map.get("ai_reasoning", n["tool_used"])
                n["model_used"] = selected_models_map["gemini_model"] if models_cat["gemini"]["ready"] else (selected_models_map["ollama_model"] or "local_rules")
            elif aid == "transcription_agent":
                n["tool_used"] = selected_tools_map.get("transcription", n["tool_used"])
                n["model_used"] = f"whisper:{selected_models_map['whisper_model']}"
            elif aid in ("video_analyst",):
                n["tool_used"] = selected_tools_map.get("scene_detection", n["tool_used"])
            elif aid in ("smart_cutting_agent", "rendering_agent"):
                n["tool_used"] = selected_tools_map.get("cutting_render", "ffmpeg")
            elif aid == "motion_graphics_agent":
                n["tool_used"] = selected_tools_map.get("motion_graphics", "html_css_compositor")
            elif aid == "camera_director_agent":
                n["tool_used"] = selected_tools_map.get("object_tracking", "opencv")

        wf_id = f"wf_{uuid.uuid4().hex[:10]}"
        initial_status = "waiting_for_approval" if (req.mode == "hybrid" and not req.auto_start) else "planned"
        wf = {
            "id": wf_id,
            "project_id": project_id,
            "video_id": vid["id"],
            "mode": req.mode,
            "prompt": req.prompt.strip(),
            "profile_id": prof["id"] if prof else "",
            "resource_limits": {
                **eff_limits.model_dump(),
                "editing_prefs": merged_editing,
                "render_prefs": merged_render,
                "warnings": tool_sel.get("warnings", []),
            },
            "selected_tools": selected_tools_map,
            "selected_models": selected_models_map,
            "nodes": nodes,
            "logs": [
                f"[{utc_now_iso()}] Planned {req.mode} workflow for '{Path(vid['file_path']).name}' with {sum(1 for n in nodes if n['enabled'])} active agents (reasoning={selected_models_map['reasoning_engine']}, whisper={selected_models_map['whisper_model']}, encoder={merged_render.get('encoder')})."
            ],
            "status": initial_status,
            "paused": False,
            "progress": 0.0,
            "error_text": "",
            "created_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
        }
        self.db.save_agent_workflow(wf)
        if req.auto_start:
            return self.start_workflow(wf_id)
        return wf

    def get_workflow(self, wf_id: str) -> Dict[str, Any]:
        wf = self.db.get_agent_workflow(wf_id)
        if not wf:
            raise FileNotFoundError(f"Workflow '{wf_id}' not found")
        return wf

    def list_workflows(self, limit: int = 40) -> List[Dict[str, Any]]:
        return self.db.list_agent_workflows(limit=limit)

    def _append_log(self, wf: Dict[str, Any], line: str) -> None:
        logs = list(wf.get("logs") or [])
        logs.append(f"[{utc_now_iso()}] {line}")
        wf["logs"] = logs[-120:]

    def _recompute_progress(self, wf: Dict[str, Any]) -> float:
        enabled_nodes = [n for n in wf["nodes"] if n.get("enabled")]
        if not enabled_nodes:
            return 100.0
        done_weight = sum(1.0 for n in enabled_nodes if n["status"] in ("completed", "skipped"))
        running_weight = sum(
            min(0.95, max(0.12, float(n.get("sub_progress") or 15.0) / 100.0))
            for n in enabled_nodes
            if n["status"] == "running"
        )
        pct = round(min(100.0, 100.0 * (done_weight + running_weight) / len(enabled_nodes)), 1)
        wf["progress"] = pct
        return pct

    def _update_node_subprogress(
        self,
        wf_id: str,
        node_id: str,
        sub_pct: float,
        stage_msg: str,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> None:
        wf_lock = ctx.get("_wf_lock") if isinstance(ctx, dict) else None
        throttle_map = ctx.setdefault("_sub_throttle", {}) if isinstance(ctx, dict) else {}
        now_m = time.monotonic()
        clamped_sub = round(max(1.0, min(98.0, float(sub_pct))), 1)
        prev_ts, prev_pct, prev_msg = throttle_map.get(node_id, (0.0, -1.0, ""))
        if stage_msg == prev_msg and abs(clamped_sub - prev_pct) < 5.0 and (now_m - prev_ts) < 0.45:
            return
        throttle_map[node_id] = (now_m, clamped_sub, stage_msg)

        def _apply() -> None:
            wf = self.db.get_agent_workflow(wf_id)
            if not wf:
                return
            node = next((n for n in wf["nodes"] if n["id"] == node_id), None)
            if not node or node.get("status") != "running":
                return
            node["sub_progress"] = clamped_sub
            if stage_msg:
                node["message"] = str(stage_msg)[:220]
            self._recompute_progress(wf)
            self.db.save_agent_workflow(wf)

        if wf_lock is not None:
            with wf_lock:
                _apply()
        else:
            _apply()

    def _validate_timeline_state(self, tl: TimelineState) -> TimelineState:
        """Sanity check every editing instruction before committing to project timeline."""
        if tl.width <= 0 or tl.height <= 0:
            raise ValueError(f"Invalid timeline frame dimensions: {tl.width}x{tl.height}")
        valid_clips: List[TimelineClip] = []
        for clip in tl.clips:
            if clip.source_end <= clip.source_start:
                continue
            if clip.timeline_start < 0:
                clip.timeline_start = 0.0
            clip.speed = max(0.25, min(4.0, float(clip.speed or 1.0)))
            clip.volume = max(0.0, min(3.0, float(clip.volume if clip.volume is not None else 1.0)))
            valid_clips.append(clip)

        # Keep V1 strictly non-overlapping to guarantee zero dialogue double-echo
        v1 = sorted([c for c in valid_clips if c.track_id.lower() == "v1"], key=lambda c: c.timeline_start)
        others = [c for c in valid_clips if c.track_id.lower() != "v1"]
        cursor = 0.0
        clean_v1: List[TimelineClip] = []
        for c in v1:
            dur = max(0.2, (c.source_end - c.source_start) / max(c.speed, 0.25))
            if c.timeline_start < cursor - 0.01:
                c.timeline_start = round(cursor, 3)
            cursor = round(c.timeline_start + dur, 3)
            clean_v1.append(c)

        tl.clips = clean_v1 + others
        return tl

    def _save_project_timeline(self, project_id: str, tl: TimelineState, status: Optional[str] = None) -> None:
        self._validate_timeline_state(tl)
        cur_proj = self.db.get_project(project_id)
        if not cur_proj:
            return
        self.db.update_project_timeline(
            project_id,
            tl.model_dump(),
            cur_proj.get("undo_stack", []),
            cur_proj.get("redo_stack", []),
            status=status or cur_proj.get("status", "draft"),
        )

    def _execute_specialist_node(
        self,
        wf_id: str,
        node_id: str,
        ctx: Dict[str, Any],
        proj_lock: threading.Lock,
    ) -> Dict[str, Any]:
        wf = self.get_workflow(wf_id)
        project_id = wf["project_id"]
        video_id = wf["video_id"]
        vid = self.db.get_video(video_id)
        if not vid:
            raise FileNotFoundError(f"Video '{video_id}' vanished")
        vpath = Path(vid["file_path"])
        limits_cfg = wf.get("resource_limits") or {}
        editing_prefs = dict(limits_cfg.get("editing_prefs") or {})
        render_prefs = dict(limits_cfg.get("render_prefs") or {})
        models_cfg = dict(wf.get("selected_models") or {})
        whisper_model = str(models_cfg.get("whisper_model") or "small")
        if whisper_model == "auto":
            whisper_model = detect_hardware()["recommendations"]["whisper_model"]

        existing_proj = self.db.get_project(project_id) or {}
        existing_tl = existing_proj.get("timeline") or {}
        res_hint = str(render_prefs.get("resolution") or "").lower()
        target_aspect = str(
            editing_prefs.get("aspect")
            or ("9:16" if res_hint.startswith("shorts") else existing_tl.get("aspect_ratio") or "16:9")
        )
        is_short_916 = target_aspect == "9:16"
        short_target_sec = (
            min(60, max(10, int(editing_prefs.get("target_duration_sec") or existing_tl.get("target_duration_sec") or 30)))
            if is_short_916
            else None
        )

        def _ensure_short_window() -> Optional[tuple[float, float, int]]:
            if not is_short_916 or short_target_sec is None:
                return None
            with proj_lock:
                cached_sw = ctx.get("short_window")
                if cached_sw:
                    return cached_sw
                pr = ctx.get("probe") or probe_media(vpath)
                ctx["probe"] = pr
                dur_tot = max(0.5, float(pr.get("duration") or vid.get("duration") or 1.0))
                if dur_tot <= float(short_target_sec) + 0.5:
                    sw = (0.0, round(dur_tot, 3), int(short_target_sec))
                else:
                    tr_segs = None
                    if vid.get("transcript_path") and Path(vid["transcript_path"]).exists():
                        try:
                            tr_segs = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8")).get("segments")
                        except Exception:
                            tr_segs = None
                    ae_res = detect_active_segments_auto_editor(vpath) if not tr_segs else {}
                    ae_segs = ae_res.get("active_segments")
                    en_curve = ae_res.get("energy_curve") or (analyze_audio_energy_timeline(vpath).get("energy_curve") if pr.get("has_audio", True) else [])
                    ws, we = select_best_short_window(dur_tot, float(short_target_sec), tr_segs, ae_segs, energy_curve=en_curve)
                    sw = (ws, we, int(short_target_sec))
                ctx["short_window"] = sw
                return sw

        # Optional deterministic failure hook solely when workflow tests inject a simulated failure once
        inject = ctx.get("fault_inject_once")
        if isinstance(inject, set) and node_id in inject:
            inject.remove(node_id)
            raise RuntimeError(f"Simulated recoverable failure on '{node_id}'")

        # 1. AI Project Manager
        if node_id == "ai_project_manager":
            self._update_node_subprogress(wf_id, node_id, 6.0, "Initializing AI Creative Blueprint & analyzing project context...", ctx)
            sw_pre = _ensure_short_window()
            cd = CreativeDirectorEngine(self.db)
            prompt_eff = wf.get("prompt") or "Professional Creator Studio edit"
            if sw_pre:
                prompt_eff = f"[9:16 VERTICAL SHORT — Target {sw_pre[2]}s highlight ({sw_pre[0]:.1f}s..{sw_pre[1]:.1f}s), max 60s] {prompt_eff}"
            cd_res = cd.direct_project(
                CreativeDirectorRunRequest(
                    project_id=project_id,
                    video_id=video_id,
                    prompt=prompt_eff,
                    auto_apply=False,
                    prefer_gemini=models_cfg.get("reasoning_engine") == "gemini_free_tier",
                ),
                progress_cb=lambda p, m: self._update_node_subprogress(wf_id, node_id, p, m, ctx),
            )
            ctx["creative_blueprint"] = cd_res
            return {
                "summary": f"Blueprint built ({cd_res['profile'].get('content_category', 'Creator')})",
                "engine": cd_res.get("engine_used", "local"),
                "pacing": cd_res["profile"].get("pacing", "balanced"),
            }

        # 2. Video Analyst Agent
        if node_id == "video_analyst":
            sw_pre = _ensure_short_window()
            self._update_node_subprogress(wf_id, node_id, 15.0, "Probing video codecs, FPS & resolution...", ctx)
            probe = ctx.get("probe") or probe_media(vpath)
            dur = max(0.5, float(probe.get("duration") or vid.get("duration") or 1.0))
            self._update_node_subprogress(wf_id, node_id, 42.0, "Detecting scene transitions with PySceneDetect...", ctx)
            scenes = detect_scenes(vpath, threshold=27.0, min_scene_len_sec=1.5)
            if sw_pre and dur > (sw_pre[1] - sw_pre[0]) + 0.5:
                scenes = [
                    {**sc, "start": round(max(sw_pre[0], float(sc["start"])), 3), "end": round(min(sw_pre[1], float(sc["end"])), 3)}
                    for sc in scenes
                    if min(sw_pre[1], float(sc["end"])) - max(sw_pre[0], float(sc["start"])) >= 0.35
                ] or [{"scene_id": "short_01", "start": sw_pre[0], "end": sw_pre[1], "duration": round(sw_pre[1] - sw_pre[0], 3)}]
            self._update_node_subprogress(wf_id, node_id, 72.0, "Analyzing frame sharpness, lighting & framing...", ctx)
            vis = analyze_visual_characteristics(vpath, max_samples=12)
            self._update_node_subprogress(wf_id, node_id, 90.0, "Scanning audio peaks & silence regions...", ctx)
            audio_diag = detect_audio_clipping_and_silence(vpath, dur) if probe.get("has_audio", True) else {"silences": [], "max_volume_db": -20.0}
            ctx["probe"] = probe
            ctx["scenes"] = scenes
            ctx["visual_analysis"] = vis
            ctx["audio_diag"] = audio_diag
            return {
                "summary": f"{len(scenes)} scenes, {round(sw_pre[1] - sw_pre[0], 1) if sw_pre else dur:.1f}s ({probe.get('width')}x{probe.get('height')})",
                "scenes_count": len(scenes),
                "duration": round(sw_pre[1] - sw_pre[0], 2) if sw_pre else round(dur, 2),
                "blur_score": vis.get("sharpness_score"),
            }

        # 3. Transcription Agent
        if node_id == "transcription_agent":
            sw_pre = _ensure_short_window()
            probe = ctx.get("probe") or probe_media(vpath)
            tr_data: Dict[str, Any] = {"segments": [], "text": "", "language": "auto"}
            if vid.get("transcript_path") and Path(vid["transcript_path"]).exists():
                self._update_node_subprogress(wf_id, node_id, 85.0, "Loading cached word-level transcript...", ctx)
                try:
                    loaded_tr = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8"))
                    if sw_pre:
                        sub_segs = [
                            s for s in loaded_tr.get("segments", [])
                            if float(s.get("end", 0)) > sw_pre[0] and float(s.get("start", 0)) < sw_pre[1]
                        ]
                        tr_data = {**loaded_tr, "segments": sub_segs, "text": " ".join(s.get("text", "") for s in sub_segs)}
                    else:
                        tr_data = loaded_tr
                except Exception:
                    tr_data = {"segments": [], "text": "", "language": "auto"}
            elif probe.get("has_audio", True):
                self._update_node_subprogress(
                    wf_id,
                    node_id,
                    12.0,
                    f"Transcribing {'Short highlight' if sw_pre else 'dialogue'} with Faster-Whisper ({whisper_model})...",
                    ctx,
                )
                tr_data = transcribe_video(
                    vpath,
                    model_size=whisper_model,
                    progress_cb=lambda p, m: self._update_node_subprogress(wf_id, node_id, p, m, ctx),
                    clip_start=sw_pre[0] if sw_pre else None,
                    clip_end=sw_pre[1] if sw_pre else None,
                )
                if not sw_pre:
                    paths = ensure_storage_layout(self.storage_root)
                    tr_file = paths["Subtitles"] / f"{video_id}.transcript.json"
                    tr_file.write_text(json.dumps(tr_data, ensure_ascii=False, indent=2), encoding="utf-8")
                    srt_file = paths["Subtitles"] / f"{video_id}.srt"
                    write_srt(tr_data.get("segments", []), srt_file)
                    self.db.update_video_fields(video_id, transcript_path=str(tr_file))

            ctx["transcript"] = tr_data
            return {
                "summary": f"{len(tr_data.get('segments', []))} caption segments transcribed ({tr_data.get('language', 'auto')})",
                "segments_count": len(tr_data.get("segments", [])),
                "language": tr_data.get("language", "auto"),
            }

        # 4. Storytelling Agent
        if node_id == "storytelling_agent":
            sw_pre = _ensure_short_window()
            self._update_node_subprogress(wf_id, node_id, 30.0, "Building scene-by-scene storyboard & narrative beats...", ctx)
            sb = StoryboardService(self.db).build_storyboard(
                project_id,
                video_id,
                whisper_model=whisper_model,
                start_sec=sw_pre[0] if sw_pre else None,
                end_sec=sw_pre[1] if sw_pre else None,
                transcript_override=ctx.get("transcript") if sw_pre else None,
            )
            ctx["storyboard"] = sb
            roles = [s.get("role", "body") for s in sb.get("scenes", [])]
            return {
                "summary": f"{len(roles)} story beats ({len(sb.get('missing_context_alerts', []))} alerts)",
                "roles": roles[:10],
                "alerts": sb.get("missing_context_alerts", [])[:5],
            }

        # 5. Smart Cutting Agent
        if node_id == "smart_cutting_agent":
            # Build clean AI pacing edit preserving full video span (16:9) OR best <=60s highlight (9:16 Shorts)
            ae = AutoEditorAI(self.db)
            sw_pre = _ensure_short_window()
            aspect = target_aspect
            self._update_node_subprogress(
                wf_id,
                node_id,
                10.0,
                f"Planning {'9:16 Short highlight' if is_short_916 else 'full-video'} cuts & silence trims...",
                ctx,
            )
            res_dict = ae.build_edit_project(
                AutoEditRequest(
                    video_id=video_id,
                    project_name=f"Control Center: {vid.get('title') or Path(vid['file_path']).name}",
                    mode="fully_automatic",
                    style_profile_id=str(editing_prefs.get("style_profile_id") or "style_fintalks_preset"),
                    remove_silence=True,
                    add_subtitles=True,
                    subtitle_style=str(editing_prefs.get("subtitle_style") or "fintalks_glow"),
                    prefer_gemini=(models_cfg.get("reasoning_engine") == "gemini_free_tier"),
                    target_aspect=aspect,
                    whisper_model=whisper_model,
                    transcript_language="auto",
                    enable_internet_broll=True,
                    target_duration_sec=short_target_sec if is_short_916 else None,
                    short_window_start=sw_pre[0] if sw_pre else None,
                    short_window_end=sw_pre[1] if sw_pre else None,
                ),
                progress_cb=lambda p, m, eta=None: self._update_node_subprogress(wf_id, node_id, min(85.0, float(p or 20.0) * 0.85), m, ctx),
            )
            # Adopt the generated high-polish timeline into workflow's project_id safely
            built_proj = res_dict.get("project") or {}
            built_id = built_proj.get("id")
            if res_dict.get("transcript") and not ctx.get("transcript"):
                ctx["transcript"] = res_dict["transcript"]
            with proj_lock:
                cur_proj = self.db.get_project(project_id)
                if built_proj and cur_proj:
                    tl = TimelineState.model_validate(built_proj["timeline"])
                    if "2k" in res_hint:
                        tl.width, tl.height = (1440, 2560) if aspect == "9:16" else (2560, 1440)
                    elif aspect == "9:16":
                        tl.width, tl.height = 1080, 1920
                        tl.aspect_ratio = "9:16"
                    if is_short_916:
                        tl.target_duration_sec = short_target_sec
                    self._save_project_timeline(project_id, tl, status="ai_cut_ready")
                    ctx["v1_count"] = sum(1 for c in tl.clips if c.track_id.lower() == "v1")
                # Clean up helper temporary duplicate project if a separate proj_ was created
                if built_id and built_id != project_id:
                    with self.db.connect() as conn:
                        conn.execute("DELETE FROM projects WHERE id=?", (built_id,))
            # Analyze fillers/pauses metrics for transparency report (reusing Short-scoped transcript!)
            speech_report = SpeechEditorService(self.db).analyze_dialogue(
                SpeechAnalyzeRequest(project_id=project_id, video_id=video_id, whisper_model=whisper_model),
                transcript_override=ctx.get("transcript"),
            )
            ctx["speech_report"] = speech_report
            return {
                "summary": f"Built {ctx.get('v1_count', 1)} synchronized pacing cuts (found {len(speech_report.get('cuts', []))} pause/filler cues)",
                "engine": res_dict.get("engine_used", "local"),
                "cuts_count": ctx.get("v1_count", 1),
            }

        # 6. B-Roll Agent
        if node_id == "broll_agent":
            temp_assets = self.db.list_temp_project_assets(project_id)
            perm_assets = self.db.list_custom_assets(storage_mode="permanent")
            if temp_assets or perm_assets:
                eng = MediaDirectorEngine(self.db)
                plan = eng.build_placement_plan(
                    project_id,
                    video_id,
                    DirectorControls(mode="full_auto", max_overlay_count=6, prefer_gemini=models_cfg.get("reasoning_engine") == "gemini_free_tier"),
                )
                if plan.get("placements"):
                    plan_id = plan.get("id") or plan.get("plan_id")
                    with proj_lock:
                        eng.apply_plan_to_timeline(plan_id, apply_approved_only=False)
                    return {
                        "summary": f"Placed {len(plan['placements'])} custom Media Director assets cleanly",
                        "plan_id": plan_id,
                        "placements": len(plan["placements"]),
                    }
            # Fallback / supplement: ensure topic B-roll overlay cards exist on V2/V3 if segments available
            tr = ctx.get("transcript") or {}
            segs = tr.get("segments", [])
            if segs:
                cards = prepare_broll_overlay_cards(
                    segs,
                    fallback_title=str(vid.get("title") or ""),
                    storage_root=self.storage_root,
                    target_w=1920 if str(editing_prefs.get("aspect") or "16:9") == "16:9" else 1080,
                    target_h=1080 if str(editing_prefs.get("aspect") or "16:9") == "16:9" else 1920,
                    max_cues=4,
                )
                with proj_lock:
                    proj = self.db.get_project(project_id)
                    tl = TimelineState.model_validate(proj["timeline"])
                    existing_v2 = [c for c in tl.clips if c.track_id.lower() == "v2"]
                    added = 0
                    if not existing_v2 and cards:
                        for card in cards[:4]:
                            card_file = str(card.get("card_path") or card.get("path") or "")
                            if not card_file or not Path(card_file).exists():
                                continue
                            tl.clips.append(
                                TimelineClip(
                                    id=f"broll_{uuid.uuid4().hex[:8]}",
                                    track_id="v2",
                                    source_path=card_file,
                                    label=str(card.get("keyword") or card.get("label") or "B-Roll Card"),
                                    clip_type="broll",
                                    source_start=0.0,
                                    source_end=round(max(0.5, float(card.get("duration") or 3.5)), 2),
                                    timeline_start=round(max(0.0, float(card.get("at_sec") or card.get("start") or 2.0)), 2),
                                    overlay_style={"x": 0.68, "y": 0.12, "scale": 0.28, "border_radius": 18},
                                )
                            )
                            added += 1
                    self._save_project_timeline(project_id, tl)
                return {"summary": f"Verified {len(existing_v2) + added} topic B-roll overlays on timeline"}
            return {"summary": "No custom/topic B-roll segments needed"}

        # 7. Sound Designer Agent
        if node_id == "sound_designer_agent":
            sfx_pack = ensure_sfx_pack(self.storage_root)
            with proj_lock:
                proj = self.db.get_project(project_id)
                tl = TimelineState.model_validate(proj["timeline"])
                existing_sfx = [c for c in tl.clips if c.track_id.lower() in ("a2", "sfx")]
                added = 0
                if not existing_sfx:
                    v1 = sorted([c for c in tl.clips if c.track_id.lower() == "v1"], key=lambda c: c.timeline_start)
                    sfx_cycle = [
                        ("whip", 0.24),
                        ("whoosh", 0.38),
                        ("flash_riser", 0.42),
                        ("pop", 0.14),
                    ]
                    boom_path = sfx_pack.get("boom_hit", {}).get("path")
                    if boom_path and Path(boom_path).exists():
                        tl.clips.append(
                            TimelineClip(
                                id=f"sfx_{uuid.uuid4().hex[:8]}",
                                track_id="a2",
                                source_path=boom_path,
                                label="Hook Impact Boom",
                                clip_type="audio",
                                source_start=0.0,
                                source_end=0.60,
                                timeline_start=0.0,
                                volume=0.88,
                            )
                        )
                        added += 1
                    for idx_s, c in enumerate(v1[1:8]):
                        sk, slen = sfx_cycle[idx_s % len(sfx_cycle)]
                        s_item = sfx_pack.get(sk) or sfx_pack.get("whoosh") or {}
                        sp_s = s_item.get("path")
                        if sp_s and Path(sp_s).exists():
                            tl.clips.append(
                                TimelineClip(
                                    id=f"sfx_{uuid.uuid4().hex[:8]}",
                                    track_id="a2",
                                    source_path=sp_s,
                                    label=s_item.get("label") or "Cut SFX",
                                    clip_type="audio",
                                    source_start=0.0,
                                    source_end=slen,
                                    timeline_start=max(0.0, round(c.timeline_start - 0.10, 2)),
                                    volume=0.84,
                                )
                            )
                            added += 1
                    self._save_project_timeline(project_id, tl)
            return {"summary": f"{len(existing_sfx) + added} cut-synced SFX accents active"}

        # 8. Motion Graphics Agent
        if node_id == "motion_graphics_agent":
            tr = ctx.get("transcript") or {}
            segs = tr.get("segments", [])
            specs = suggest_explainer_graphics_from_transcript(segs)[:2] if segs else []
            rendered = 0
            with proj_lock:
                proj = self.db.get_project(project_id)
                tl = TimelineState.model_validate(proj["timeline"])
                paths = ensure_storage_layout(self.storage_root)
                mg_dir = paths["Projects"] / f"mg_{project_id}"
                mg_dir.mkdir(parents=True, exist_ok=True)
                for idx, spec_dict in enumerate(specs):
                    out_png = mg_dir / f"mg_card_{idx + 1}.png"
                    g_spec = ExplainerGraphicSpec.model_validate(spec_dict)
                    render_explainer_graphic(g_spec, out_png)
                    if out_png.exists():
                        st = float(spec_dict.get("start_time") or (3.0 + idx * 12.0))
                        dur_g = max(1.5, float(spec_dict.get("duration") or 3.5))
                        tl.clips.append(
                            TimelineClip(
                                id=f"mg_{uuid.uuid4().hex[:8]}",
                                track_id="v2",
                                source_path=str(out_png),
                                label=str(spec_dict.get("title") or "Explainer Badge"),
                                clip_type="motion_gfx",
                                source_start=0.0,
                                source_end=round(dur_g, 2),
                                timeline_start=round(max(0.5, st), 2),
                                overlay_style={"x": spec_dict.get("x", 0.06), "y": spec_dict.get("y", 0.72), "scale": spec_dict.get("scale", 0.34)},
                            )
                        )
                        rendered += 1
                self._save_project_timeline(project_id, tl)
            return {"summary": f"Rendered {rendered} animated HTML/Pillow explainer overlays", "graphics_added": rendered}

        # 9. Camera Director Agent
        if node_id == "camera_director_agent":
            traj = track_subject_trajectory(vpath, start_time=0.0, end_time=min(30.0, float(vid.get("duration") or 10.0)), sample_interval_sec=1.5)
            with proj_lock:
                proj = self.db.get_project(project_id)
                tl = TimelineState.model_validate(proj["timeline"])
                tl.face_tracking_enabled = True
                zoomed = 0
                for idx, clip in enumerate(tl.clips):
                    if clip.track_id.lower() == "v1" and (not clip.zoom_effect or clip.zoom_effect == "none"):
                        clip.zoom_effect = "slow_push" if idx % 2 == 0 else "zoom_out"
                        zoomed += 1
                self._save_project_timeline(project_id, tl)
            return {"summary": f"Tracked {len(traj.get('keyframes', []))} framing points & balanced zoom rhythm ({zoomed} clips)"}

        # 10. Colorist Agent
        if node_id == "colorist_agent":
            _lut_map = {
                "none": "none",
                "cinematic_warm": "cinematic_warm",
                "film_warm": "cinematic_warm",
                "teal_orange": "teal_orange",
                "cinematic_teal_warm": "teal_orange",
                "vibrant_creator": "vibrant_creator",
                "tech_punch": "vibrant_creator",
                "vibrant_punch": "vibrant_creator",
                "clean_neutral": "none",
                "bw_dramatic": "bw_dramatic",
            }
            raw_lut = str(editing_prefs.get("lut") or "teal_orange").lower()
            lut = _lut_map.get(raw_lut, "teal_orange")
            with proj_lock:
                proj = self.db.get_project(project_id)
                tl = TimelineState.model_validate(proj["timeline"])
                updated = 0
                for clip in tl.clips:
                    if clip.track_id.lower() == "v1" and (not clip.lut_preset or clip.lut_preset == "none") and lut != "none":
                        clip.lut_preset = lut
                        updated += 1
                self._save_project_timeline(project_id, tl)
            return {"summary": f"Applied '{lut}' balanced color grade across {updated} clips"}

        # 11. Audio Engineer Agent
        if node_id == "audio_engineer_agent":
            preset_key = str(editing_prefs.get("voice_preset") or "crisp_creator")
            if preset_key not in VOICE_PRESETS:
                preset_key = "crisp_creator"
            preset_vals = {
                k: v
                for k, v in VOICE_PRESETS[preset_key].items()
                if k in VoiceFxSettings.model_fields and k not in ("enabled", "preset")
            }
            vfx = VoiceFxSettings(enabled=True, preset=preset_key, **preset_vals)
            with proj_lock:
                VoiceStudioService(self.db).apply_voice_fx_to_project(project_id, vfx)
            return {"summary": f"Mastered dialogue chain ({preset_key}, -14 LUFS target)", "preset": preset_key}

        # 12. Thumbnail & SEO Agent
        if node_id == "thumbnail_agent":
            svc = ThumbnailSeoService(self.db)
            dur = float((ctx.get("probe") or {}).get("duration") or vid.get("duration") or 6.0)
            thumb = svc.compose_thumbnail(
                ThumbnailComposeRequest(
                    video_id=video_id,
                    timestamp=round(dur * 0.25, 2),
                    headline=str(vid.get("title") or "PRO CREATOR EDIT")[:36].upper(),
                    subheadline="AI MASTERED",
                    layout="bold_left",
                    accent_color="#FACC15",
                )
            )
            seo = svc.generate_seo_package(SeoGenerateRequest(video_id=video_id, prefer_gemini=(models_cfg.get("reasoning_engine") == "gemini_free_tier")))
            top_title = (seo.get("titles") or [seo.get("title") or vid.get("title") or "Untitled"])[0]
            ctx["thumbnail"] = thumb
            ctx["seo"] = seo
            return {"summary": "Generated crisp thumbnail & YouTube SEO package", "thumbnail_path": thumb.get("thumbnail_path"), "title": top_title}

        # 13. Shorts Creator Agent
        if node_id == "shorts_creator_agent":
            shorts_svc = ShortsEngine(self.db)
            res_shorts = shorts_svc.find_highlight_candidates(
                YouTubeToShortsRequest(
                    local_video_id=video_id,
                    duration_preset=30,
                    max_shorts=2,
                    auto_render=False,
                    whisper_model=whisper_model,
                    prefer_gemini=(models_cfg.get("reasoning_engine") == "gemini_free_tier"),
                )
            )
            cand_list = list(res_shorts.get("candidates") or []) if isinstance(res_shorts, dict) else list(res_shorts or [])
            ctx["shorts_candidates"] = cand_list
            return {"summary": f"Identified {len(cand_list)} vertical 9:16 viral hook windows", "candidates": cand_list}

        # 14. Quality Inspector Agent
        if node_id == "quality_inspector_agent":
            qc_svc = QualityControlService(self.db)
            with proj_lock:
                qc_report = qc_svc.run_video_qc(video_id=video_id, project_id=project_id)
                safe_fixes = [f["id"] for f in qc_report.get("proposed_fixes", []) if f.get("safe_auto_fix")]
                if safe_fixes:
                    qc_svc.apply_approved_fixes(project_id, safe_fixes[:4])
            ctx["qc_report"] = qc_report
            return {
                "summary": f"QC Score {qc_report.get('technical_score', 85)}/100 ({len(qc_report.get('issues', []))} checks)",
                "score": qc_report.get("technical_score", 85),
                "issues": qc_report.get("issues", [])[:6],
            }

        # 15. Rendering Agent
        if node_id == "rendering_agent":
            with proj_lock:
                proj = self.db.get_project(project_id)
                tl = self._validate_timeline_state(TimelineState.model_validate(proj["timeline"]))
            paths = ensure_storage_layout(self.storage_root)
            res_raw = str(render_prefs.get("resolution") or "1080p").lower()
            res = res_raw if res_raw in ("1080p", "2k", "shorts_1080p", "shorts_2k") else ("2k" if "2k" in res_raw else "1080p")
            burn_subs = bool(render_prefs.get("burn_subtitles", True))
            use_hw = bool(render_prefs.get("use_hardware_accel", True))
            out_dir = paths["Videos/Final-2K"] if res in ("2k", "shorts_2k") else (paths["Videos/Shorts"] if "shorts" in res else paths["Videos/Final-1080p"])
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = uuid.uuid4().hex[:6]
            safe_stem = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in Path(vid["file_path"]).stem)[:36]
            out_path = out_dir / f"{safe_stem}_AI_{res}_{stamp}.mp4"

            ass_path: Optional[Path] = None
            if burn_subs:
                tr = ctx.get("transcript")
                if not tr and vid.get("transcript_path") and Path(vid["transcript_path"]).exists():
                    try:
                        tr = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8"))
                    except Exception:
                        tr = None
                segs = (tr or {}).get("segments", [])
                if segs:
                    v1_clips = [c for c in tl.clips if c.track_id.lower() == "v1"]
                    remapped = remap_transcript_to_timeline(segs, v1_clips)
                    if remapped:
                        ass_path = paths["Subtitles"] / f"{project_id}_{stamp}.ass"
                        build_animated_ass(
                            remapped,
                            ass_path,
                            template=tl.subtitle_style or "fintalks_glow",
                            play_res_x=tl.width,
                            play_res_y=tl.height,
                        )

            raw_fps = float(tl.fps or 30.0)
            snap_fps = min((24, 25, 30, 50, 60), key=lambda f: abs(f - raw_fps))
            short_cap = (
                float(min(60, max(10, int(tl.target_duration_sec or short_target_sec or 60))))
                if (res.startswith("shorts_") or tl.aspect_ratio == "9:16")
                else None
            )
            rreq = RenderRequest(
                project_id=project_id,
                resolution=res,
                fps=snap_fps,
                codec="h264",
                video_bitrate_kbps=int(render_prefs.get("bitrate_kbps") or (14000 if res in ("2k", "shorts_2k") else 8000)),
                audio_bitrate_kbps=192,
                use_hardware_accel=use_hw,
                burn_subtitles=bool(ass_path and ass_path.exists()),
                output_name=out_path.stem,
                max_duration_sec=short_cap,
            )
            self._update_node_subprogress(wf_id, node_id, 12.0, f"Compiling FFmpeg {res.upper()} render timeline...", ctx)
            render_info = render_timeline(
                tl,
                rreq,
                out_path,
                subtitle_ass_path=ass_path,
                progress_cb=lambda p, m="Encoding video...": self._update_node_subprogress(wf_id, node_id, max(15.0, float(p or 0.0)), str(m), ctx),
            )
            if not out_path.exists() or out_path.stat().st_size < 1024:
                raise RuntimeError("Rendered output file missing or empty")
            out_probe = probe_media(out_path)
            cat = "final_2k" if res in ("2k", "shorts_2k") else ("shorts" if "shorts" in res else "final_1080p")
            out_vid_id = f"vid_out_{uuid.uuid4().hex[:8]}"
            now_iso = utc_now_iso()
            self.db.upsert_video(
                {
                    "id": out_vid_id,
                    "title": out_path.stem,
                    "file_path": str(out_path),
                    "category": cat,
                    "duration": out_probe.get("duration") or render_info.get("duration_seconds") or 0.0,
                    "width": out_probe.get("width") or tl.width,
                    "height": out_probe.get("height") or tl.height,
                    "fps": out_probe.get("fps") or tl.fps,
                    "codec": out_probe.get("codec") or "h264",
                    "audio_codec": out_probe.get("audio_codec") or "aac",
                    "bitrate": int(out_probe.get("bitrate") or 0),
                    "file_size": int(out_path.stat().st_size),
                    "created_at": now_iso,
                    "modified_at": now_iso,
                    "status": "exported",
                }
            )
            ctx["rendered_video_id"] = out_vid_id
            ctx["rendered_output_path"] = str(out_path)
            return {
                "summary": f"Rendered {out_path.name} ({out_probe.get('width')}x{out_probe.get('height')}, {out_probe.get('duration', 0):.1f}s)",
                "output_path": str(out_path),
                "output_video_id": out_vid_id,
                "duration": out_probe.get("duration"),
            }

        # 16. YouTube Publisher Agent (Always private-first & requires explicit approval)
        if node_id == "youtube_publisher_agent":
            yt = YouTubeUploadService(self.db)
            status = yt.get_status()
            seo = ctx.get("seo") or {}
            staged_title = (seo.get("titles") or [seo.get("title") or vid.get("title") or Path(vid["file_path"]).name])[0]
            return {
                "summary": f"Private upload package staged (OAuth connected={status.get('connected', False)}; manual publish confirmation required)",
                "oauth_connected": bool(status.get("connected", False)),
                "staged_title": staged_title,
                "rendered_video_id": ctx.get("rendered_video_id"),
            }

        return {"summary": f"Agent '{node_id}' completed"}

    def _run_dag_loop(self, wf_id: str, ctx: Dict[str, Any]) -> None:
        proj_lock = threading.Lock()
        wf_lock = ctx.setdefault("_wf_lock", threading.Lock())
        try:
            with wf_lock:
                wf = self.get_workflow(wf_id)
            limits = wf.get("resource_limits") or {}
            max_workers = max(1, min(6, int(limits.get("max_concurrent_tasks") or 2)))
            max_retries = max(0, min(3, int(limits.get("max_retries") if limits.get("max_retries") is not None else 1)))
            timeout_sec = max(30, min(3600, int(limits.get("task_timeout_sec") or 600)))

            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=f"dag_{wf_id[-6:]}") as pool:
                in_flight: Dict[Any, str] = {}

                while True:
                    with _RUNNERS_LOCK:
                        runner = _ACTIVE_RUNNERS.get(wf_id, {})
                        cancel_ev: Optional[threading.Event] = runner.get("cancel_event")

                    done_loop = False
                    with wf_lock:
                        wf = self.get_workflow(wf_id)

                        if cancel_ev and cancel_ev.is_set():
                            for n in wf["nodes"]:
                                if n["status"] in ("waiting", "running", "waiting_for_approval"):
                                    n["status"] = "paused" if wf.get("paused") else "failed"
                                    if not wf.get("paused"):
                                        n["error"] = "Cancelled by user"
                            wf["status"] = "paused" if wf.get("paused") else "cancelled"
                            self._append_log(wf, "Workflow cancelled by user.")
                            self._recompute_progress(wf)
                            self.db.save_agent_workflow(wf)
                            done_loop = True
                        elif wf.get("paused") and not in_flight:
                            wf["status"] = "paused"
                            self._recompute_progress(wf)
                            self.db.save_agent_workflow(wf)
                            done_loop = True
                        else:
                            by_id = {n["id"]: n for n in wf["nodes"]}
                            if not wf.get("paused"):
                                for n in wf["nodes"]:
                                    if n["status"] != "waiting" or not n.get("enabled"):
                                        continue
                                    deps = n.get("depends_on") or []
                                    if any(by_id[d]["status"] == "failed" for d in deps if d in by_id):
                                        n["status"] = "failed"
                                        n["error"] = "Upstream dependency failed"
                                        n["message"] = "Blocked by upstream failure"
                                        self.db.save_agent_workflow(wf)
                                        continue
                                    if not all(by_id[d]["status"] in ("completed", "skipped") for d in deps if d in by_id):
                                        continue
                                    if n.get("requires_approval") and not n.get("approved"):
                                        n["status"] = "waiting_for_approval"
                                        n["message"] = "Paused at checkpoint awaiting user approval"
                                        self._append_log(wf, f"Checkpoint: '{n['name']}' is waiting for user approval.")
                                        self.db.save_agent_workflow(wf)
                                        continue

                                    if len(in_flight) < max_workers and n["id"] not in in_flight.values():
                                        n["status"] = "running"
                                        n["sub_progress"] = 5.0
                                        n["started_at"] = utc_now_iso()
                                        n["message"] = f"Running with {n.get('tool_used', 'builtin')}..."
                                        self._append_log(wf, f"Started {n['name']} ({n.get('tool_used', 'builtin')}).")
                                        self._recompute_progress(wf)
                                        self.db.save_agent_workflow(wf)
                                        req_ctx = contextvars.copy_context()
                                        fut = pool.submit(req_ctx.run, self._execute_specialist_node, wf_id, n["id"], ctx, proj_lock)
                                        in_flight[fut] = n["id"]

                            if not in_flight:
                                wf = self.get_workflow(wf_id)
                                statuses = {n["status"] for n in wf["nodes"] if n.get("enabled")}
                                if any(n["status"] == "waiting_for_approval" for n in wf["nodes"] if n.get("enabled")):
                                    wf["status"] = "waiting_for_approval"
                                elif wf.get("paused"):
                                    wf["status"] = "paused"
                                elif "failed" in statuses:
                                    wf["status"] = "failed"
                                    self._append_log(wf, "Workflow stopped due to failed agent node(s).")
                                elif "waiting" in statuses:
                                    wf["status"] = "failed"
                                    wf["error_text"] = "Unresolvable DAG dependency state."
                                else:
                                    wf["status"] = "completed"
                                    self._append_log(wf, "All active specialist agents completed cleanly.")
                                self._recompute_progress(wf)
                                self.db.save_agent_workflow(wf)
                                done_loop = True

                    if done_loop:
                        break

                    done, _ = wait(list(in_flight.keys()), timeout=min(timeout_sec, 600), return_when=FIRST_COMPLETED)
                    if not done:
                        continue
                    for fut in done:
                        nid = in_flight.pop(fut)
                        try:
                            out = fut.result()
                            exc_err = None
                        except Exception as exc:
                            out = None
                            exc_err = exc

                        with wf_lock:
                            wf = self.get_workflow(wf_id)
                            node = next(n for n in wf["nodes"] if n["id"] == nid)
                            t0_iso = node.get("started_at")
                            node["finished_at"] = utc_now_iso()
                            if exc_err is None:
                                node["status"] = "completed"
                                node["sub_progress"] = 100.0
                                node["outputs"] = out or {}
                                node["error"] = ""
                                node["message"] = str((out or {}).get("summary") or "Completed")
                                self._append_log(wf, f"Completed {node['name']}: {node['message']}")
                            else:
                                retries = int(node.get("retries") or 0)
                                if retries < max_retries and not (cancel_ev and cancel_ev.is_set()):
                                    node["retries"] = retries + 1
                                    node["sub_progress"] = 0.0
                                    node["status"] = "waiting"
                                    node["message"] = f"Retrying ({retries + 1}/{max_retries}) after error: {str(exc_err)[:120]}"
                                    self._append_log(wf, f"Transient error in {node['name']}; queued retry {retries + 1}/{max_retries}: {exc_err}")
                                else:
                                    node["status"] = "failed"
                                    node["error"] = str(exc_err)[:300]
                                    node["message"] = f"Failed: {str(exc_err)[:140]}"
                                    self._append_log(wf, f"Failed {node['name']}: {exc_err}")
                            if t0_iso:
                                node["duration_sec"] = round(max(0.01, float(node.get("duration_sec") or 0.1)), 2)
                            self._recompute_progress(wf)
                            self.db.save_agent_workflow(wf)
        finally:
            with _RUNNERS_LOCK:
                _ACTIVE_RUNNERS.pop(wf_id, None)

    def start_workflow(self, wf_id: str, fault_inject_once: Optional[set[str]] = None) -> Dict[str, Any]:
        wf = self.get_workflow(wf_id)
        with _RUNNERS_LOCK:
            if wf_id in _ACTIVE_RUNNERS:
                return wf
            if wf["status"] in ("completed", "cancelled"):
                return wf
            wf["status"] = "running"
            wf["paused"] = False
            self._append_log(wf, "Execution started.")
            self.db.save_agent_workflow(wf)
            ctx: Dict[str, Any] = {}
            if fault_inject_once:
                ctx["fault_inject_once"] = set(fault_inject_once)
            cancel_ev = threading.Event()
            req_ctx = contextvars.copy_context()
            t = threading.Thread(target=req_ctx.run, args=(self._run_dag_loop, wf_id, ctx), daemon=True, name=f"orch-{wf_id[-6:]}")
            _ACTIVE_RUNNERS[wf_id] = {"thread": t, "cancel_event": cancel_ev, "ctx": ctx}
            t.start()
        return self.get_workflow(wf_id)

    def pause_workflow(self, wf_id: str) -> Dict[str, Any]:
        wf = self.get_workflow(wf_id)
        wf["paused"] = True
        if wf["status"] == "running":
            self._append_log(wf, "Pause requested; halting new agent dispatches.")
        with _RUNNERS_LOCK:
            if wf_id not in _ACTIVE_RUNNERS:
                wf["status"] = "paused"
        self.db.save_agent_workflow(wf)
        return wf

    def resume_workflow(self, wf_id: str) -> Dict[str, Any]:
        wf = self.get_workflow(wf_id)
        wf["paused"] = False
        self._append_log(wf, "Resuming paused DAG workflow.")
        self.db.save_agent_workflow(wf)
        return self.start_workflow(wf_id)

    def cancel_workflow(self, wf_id: str) -> Dict[str, Any]:
        wf = self.get_workflow(wf_id)
        with _RUNNERS_LOCK:
            runner = _ACTIVE_RUNNERS.get(wf_id)
            if runner:
                runner["cancel_event"].set()
                return wf
        for n in wf["nodes"]:
            if n["status"] in ("waiting", "running", "waiting_for_approval", "paused"):
                n["status"] = "failed"
                n["error"] = "Cancelled by user"
        wf["status"] = "cancelled"
        wf["paused"] = False
        self._append_log(wf, "Workflow cancelled.")
        self.db.save_agent_workflow(wf)
        return wf

    def retry_workflow_node(self, wf_id: str, node_id: str) -> Dict[str, Any]:
        wf = self.get_workflow(wf_id)
        target = next((n for n in wf["nodes"] if n["id"] == node_id), None)
        if not target:
            raise FileNotFoundError(f"Node '{node_id}' not found in workflow '{wf_id}'")
        # Wait if runner still winding down briefly
        t_dead = time.monotonic() + 3.0
        while time.monotonic() < t_dead:
            with _RUNNERS_LOCK:
                if wf_id not in _ACTIVE_RUNNERS:
                    break
            time.sleep(0.1)

        # Reset target node & downstream failed/blocked nodes
        reset_ids = {node_id}
        changed = True
        while changed:
            changed = False
            for n in wf["nodes"]:
                if n["id"] not in reset_ids and n.get("enabled") and any(d in reset_ids for d in (n.get("depends_on") or [])):
                    if n["status"] in ("failed", "paused", "waiting"):
                        reset_ids.add(n["id"])
                        changed = True

        for n in wf["nodes"]:
            if n["id"] in reset_ids and n.get("enabled"):
                n["status"] = "waiting"
                n["error"] = ""
                n["retries"] = 0
                n["message"] = "Queued for retry"

        wf["paused"] = False
        wf["error_text"] = ""
        self._append_log(wf, f"Retrying from node '{target['name']}' (+{len(reset_ids) - 1} downstream nodes).")
        self.db.save_agent_workflow(wf)
        return self.start_workflow(wf_id)

    def approve_workflow_and_continue(self, wf_id: str, req: WorkflowNodeApprovalRequest) -> Dict[str, Any]:
        wf = self.get_workflow(wf_id)
        approved_set = set(req.approved_node_ids or [])
        skipped_set = set(req.skipped_node_ids or [])
        approve_all_waiting = not approved_set and not skipped_set

        for n in wf["nodes"]:
            if n["id"] in skipped_set:
                n["enabled"] = False
                n["status"] = "skipped"
                n["message"] = "Skipped at user approval gate"
            elif approve_all_waiting or n["id"] in approved_set or (req.auto_render and n["id"] == "rendering_agent"):
                if n.get("requires_approval") or n["status"] == "waiting_for_approval":
                    n["approved"] = True
                    if n["status"] == "waiting_for_approval":
                        n["status"] = "waiting"
                        n["message"] = "Approved by user"

        wf["paused"] = False
        self._append_log(wf, "User approved Hybrid/Checkpoint workflow plan; continuing execution.")
        self.db.save_agent_workflow(wf)
        return self.start_workflow(wf_id)
