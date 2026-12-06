from __future__ import annotations

import copy
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, Field

from ..db.database import Database, get_db, utc_now_iso
from ..db.models import (
    CreativeDirectorProfile,
    CreativeDirectorRunRequest,
    ExplainerGraphicSpec,
    RenderRequest,
    TimelineClip,
    TimelineState,
    VoiceFxSettings,
    build_pro_director_tracks,
)
from .gemini_service import GeminiService
from .media_director import MediaDirectorEngine
from .motion_graphics import render_explainer_graphic, suggest_explainer_graphics_from_transcript
from .ollama_service import OllamaService
from .qc_service import QualityControlService
from .storage import probe_media
from .storyboard_engine import StoryboardService
from .transcription import transcribe_video
from .vision_cv import analyze_visual_characteristics, compute_face_crop_center, track_subject_trajectory
from .voice_studio import VOICE_PRESETS

PLATFORM_SPECS: Dict[str, Dict[str, Any]] = {
    "youtube_landscape_16_9": {"label": "YouTube 16:9", "aspect": "16:9", "width": 1920, "height": 1080, "res": "1080p", "pip_x": 0.7, "pip_y": 0.08, "sub_pos": "bottom"},
    "youtube_shorts_9_16": {"label": "YouTube Shorts 9:16", "aspect": "9:16", "width": 1080, "height": 1920, "res": "shorts_1080p", "pip_x": 0.56, "pip_y": 0.09, "sub_pos": "center"},
    "instagram_reels_9_16": {"label": "Instagram Reels 9:16", "aspect": "9:16", "width": 1080, "height": 1920, "res": "shorts_1080p", "pip_x": 0.54, "pip_y": 0.1, "sub_pos": "center"},
    "instagram_feed_4_5": {"label": "Instagram Feed 4:5", "aspect": "4:5", "width": 1080, "height": 1350, "res": "1080p", "pip_x": 0.62, "pip_y": 0.08, "sub_pos": "bottom"},
    "square_1_1": {"label": "Square 1:1", "aspect": "1:1", "width": 1080, "height": 1080, "res": "1080p", "pip_x": 0.62, "pip_y": 0.08, "sub_pos": "bottom"},
}


class _PromptIntentSpec(BaseModel):
    target_audience: str = "YouTube & Short-Form Creators"
    content_category: str = "Educational / Creator"
    pacing: str = "balanced"
    tone: str = "Engaging & Clear"
    color_intent: str = "vibrant_creator"
    caption_style: str = "fintalks_glow"
    enable_broll: bool = True
    enable_sfx: bool = True
    enable_zoom_effects: bool = True
    enable_graphics: bool = True
    enable_voice_polish: bool = True
    enable_face_tracking: bool = False
    decisions_explained: List[str] = Field(default_factory=list)


class _EditorialReviewAI(BaseModel):
    storytelling_notes: str = ""
    engagement_notes: str = ""
    editing_rhythm_notes: str = ""
    recommendations: List[str] = Field(default_factory=list)


class ProjectVersionService:
    """Module 11: Named snapshots, auto-backups, version diff comparison, restore & portable bundle export/import."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def create_snapshot(
        self,
        project_id: str,
        label: str,
        trigger_type: str = "manual",
        notes: str = "",
    ) -> Dict[str, Any]:
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        rec = {
            "id": f"ver_{uuid.uuid4().hex[:10]}",
            "project_id": project_id,
            "label": label.strip() or "Snapshot",
            "trigger_type": trigger_type,
            "notes": notes,
            "snapshot": {
                "project_name": proj["name"],
                "mode": proj.get("mode", "manual"),
                "source_video_id": proj.get("source_video_id"),
                "style_profile_id": proj.get("style_profile_id"),
                "timeline": copy.deepcopy(proj["timeline"]),
            },
            "created_at": utc_now_iso(),
        }
        self.db.create_project_version(rec)
        return rec

    def compare_versions(self, version_a_id: str, version_b_id: str) -> Dict[str, Any]:
        va = self.db.get_project_version(version_a_id)
        vb = self.db.get_project_version(version_b_id)
        if not va or not vb:
            raise FileNotFoundError("One or both project versions not found")
        tl_a = va["snapshot"].get("timeline", {})
        tl_b = vb["snapshot"].get("timeline", {})
        clips_a = {c["id"]: c for c in tl_a.get("clips", [])}
        clips_b = {c["id"]: c for c in tl_b.get("clips", [])}
        added = [clips_b[cid]["label"] for cid in clips_b if cid not in clips_a]
        removed = [clips_a[cid]["label"] for cid in clips_a if cid not in clips_b]
        modified = [
            clips_b[cid]["label"]
            for cid in clips_a
            if cid in clips_b and clips_a[cid] != clips_b[cid]
        ]
        return {
            "version_a": {"id": va["id"], "label": va["label"], "clip_count": len(clips_a)},
            "version_b": {"id": vb["id"], "label": vb["label"], "clip_count": len(clips_b)},
            "added_clips": added,
            "removed_clips": removed,
            "modified_clips": modified,
            "aspect_changed": tl_a.get("aspect_ratio") != tl_b.get("aspect_ratio"),
        }

    def restore_version(self, project_id: str, version_id: str) -> Dict[str, Any]:
        ver = self.db.get_project_version(version_id)
        if not ver or ver["project_id"] != project_id:
            raise FileNotFoundError("Version snapshot not found for this project")
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError("Project not found")
        # Never overwrite active project timeline without saving an automatic safety backup first!
        self.create_snapshot(project_id, f"Auto-backup before restoring '{ver['label']}'", trigger_type="auto_backup")
        restored_tl = ver["snapshot"]["timeline"]
        undo = (list(proj.get("undo_stack") or []) + [proj["timeline"]])[-25:]
        self.db.update_project_timeline(project_id, restored_tl, undo, [], status="restored")
        return {"restored": True, "version_id": version_id, "timeline": restored_tl}

    def export_portable_bundle(self, project_id: str) -> Dict[str, Any]:
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError("Project not found")
        return {
            "format": "creator_studio_portable_v3",
            "exported_at": utc_now_iso(),
            "project": proj,
            "versions": self.db.list_project_versions(project_id),
            "creative_direction": self.db.get_creative_direction(project_id),
            "director_plan": self.db.get_latest_director_plan(project_id),
        }

    def import_portable_bundle(self, bundle: Dict[str, Any]) -> Dict[str, Any]:
        proj_in = bundle.get("project")
        if not isinstance(proj_in, dict) or "timeline" not in proj_in:
            raise ValueError("Invalid portable project bundle")
        new_pid = f"proj_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        tl = TimelineState.model_validate(proj_in["timeline"]).model_dump()
        self.db.create_project({
            "id": new_pid,
            "name": f"{proj_in.get('name', 'Imported Project')} (Portable)",
            "mode": proj_in.get("mode", "manual"),
            "source_video_id": proj_in.get("source_video_id"),
            "style_profile_id": proj_in.get("style_profile_id"),
            "timeline": tl,
            "width": tl.get("width", 1920),
            "height": tl.get("height", 1080),
            "fps": tl.get("fps", 30.0),
            "status": "imported",
            "created_at": now,
            "updated_at": now,
        })
        return {"project_id": new_pid, "name": f"{proj_in.get('name', 'Imported Project')} (Portable)"}


class BrandKitManager:
    """Module 14: Reusable multi-profile Brand Kit application cleanly updating project styling & logo/intro/outro."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def apply_to_project(self, project_id: str, kit_id: str) -> Dict[str, Any]:
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        kit = self.db.get_brand_kit(kit_id)
        if not kit:
            raise FileNotFoundError(f"Brand Kit '{kit_id}' not found")

        ProjectVersionService(self.db).create_snapshot(project_id, f"Pre-BrandKit ({kit['name']})", trigger_type="auto_brand")
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]

        track_ids = {t.id for t in tl.tracks}
        for pt in build_pro_director_tracks():
            if pt.id not in track_ids:
                tl.tracks.append(pt)

        tl.subtitle_style = kit.get("subtitle_template") or tl.subtitle_style
        tl.brand_kit_id = kit["id"]

        # Remove prior BrandKit applied logo clips idempotently
        tl.clips = [c for c in tl.clips if not c.id.startswith("bk_")]

        total_dur = max([c.timeline_start + c.duration for c in tl.clips if c.track_id == "v1"] or [10.0])
        logo_p = kit.get("logo_path") or ""
        if kit.get("watermark_enabled") and logo_p and Path(logo_p).exists():
            pos = kit.get("watermark_position", "top_right")
            coords = {
                "top_left": (0.04, 0.05),
                "top_right": (0.82, 0.05),
                "bottom_left": (0.04, 0.78),
                "bottom_right": (0.82, 0.78),
            }.get(pos, (0.82, 0.05))
            tl.clips.append(
                TimelineClip(
                    id=f"bk_logo_{uuid.uuid4().hex[:6]}",
                    track_id="v5_stickers",
                    source_path=logo_p,
                    label=f"Brand: {kit['name']}",
                    clip_type="logo",
                    source_start=0.0,
                    source_end=round(total_dur, 2),
                    timeline_start=0.0,
                    overlay_style={
                        "x": coords[0],
                        "y": coords[1],
                        "scale": 0.14,
                        "opacity": 0.88,
                        "pip_layout": "corner",
                        "animation_in": "fade",
                        "animation_out": "fade",
                        "fade_in": 0.3,
                        "fade_out": 0.3,
                    },
                )
            )

        if kit.get("cta_text"):
            cta_start = max(0.0, total_dur - 4.0)
            tl.clips.append(
                TimelineClip(
                    id=f"bk_cta_{uuid.uuid4().hex[:6]}",
                    track_id="s2_ovr",
                    source_path="",
                    label=f"CTA: {kit['cta_text'][:22]}",
                    clip_type="text",
                    source_start=0.0,
                    source_end=min(3.5, total_dur),
                    timeline_start=round(cta_start, 2),
                    text_overlay={
                        "text": kit["cta_text"],
                        "color": kit.get("secondary_color") or "#F59E0B",
                        "y": "h*0.14",
                        "font_size": 46,
                    },
                )
            )

        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        self.db.update_project_timeline(project_id, tl.model_dump(), undo, [])
        return {"project_id": project_id, "brand_kit_id": kit["id"], "timeline": tl.model_dump()}


class MultiPlatformAdapter:
    """Module 12: Adapt a project into 16:9, 9:16 Reels/Shorts, 4:5 Feed, and 1:1 Square preserving subjects & captions."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def adapt_project(
        self,
        project_id: str,
        platforms: List[str],
        create_child_projects: bool = True,
        render_exports: bool = False,
    ) -> Dict[str, Any]:
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        src_vid = self.db.get_video(proj.get("source_video_id") or "")
        base_tl = TimelineState.model_validate(proj["timeline"])

        face_info = {"center_x_norm": 0.5, "center_y_norm": 0.42}
        if src_vid and Path(src_vid["file_path"]).exists():
            try:
                face_info = compute_face_crop_center(Path(src_vid["file_path"]), sample_interval_sec=1.5)
            except Exception:
                pass

        adapted_outputs: List[Dict[str, Any]] = []
        now = utc_now_iso()
        for plat in platforms:
            spec = PLATFORM_SPECS.get(plat)
            if not spec:
                continue
            tl_copy = TimelineState.model_validate(copy.deepcopy(base_tl.model_dump()))
            tl_copy.aspect_ratio = spec["aspect"]
            tl_copy.width = spec["width"]
            tl_copy.height = spec["height"]

            # Safely reposition PIP overlays & stickers inside each platform's safe area so nothing clips off-frame
            for clip in tl_copy.clips:
                if clip.overlay_style:
                    os_dict = dict(clip.overlay_style)
                    os_dict["x"] = min(float(spec["pip_x"]), max(0.04, float(os_dict.get("x", spec["pip_x"]))))
                    os_dict["y"] = min(0.72, max(0.06, float(os_dict.get("y", spec["pip_y"]))))
                    if spec["aspect"] == "9:16":
                        os_dict["scale"] = min(0.45, max(0.18, float(os_dict.get("scale", 0.3)) * 1.15))
                    clip.overlay_style = os_dict
                elif clip.clip_type == "video" and src_vid and src_vid.get("width") and src_vid.get("height"):
                    sw, sh = int(src_vid["width"]), int(src_vid["height"])
                    target_ar = spec["width"] / spec["height"]
                    src_ar = sw / max(sh, 1)
                    # Smart subject-centered crop when converting landscape <-> vertical/square
                    if abs(src_ar - target_ar) > 0.25 and src_ar > target_ar:
                        cw = max(120, int(round(sh * target_ar)) // 2 * 2)
                        cx = int(max(0, min(sw - cw, round(face_info["center_x_norm"] * sw - cw * 0.5))))
                        clip.crop = {"x": cx, "y": 0, "w": cw, "h": sh}

            child_id = None
            render_job = None
            if create_child_projects:
                child_id = f"proj_{uuid.uuid4().hex[:10]}"
                self.db.create_project({
                    "id": child_id,
                    "name": f"{proj['name']} — {spec['label']}",
                    "mode": proj.get("mode", "ai_assisted"),
                    "source_video_id": proj.get("source_video_id"),
                    "style_profile_id": proj.get("style_profile_id"),
                    "timeline": tl_copy.model_dump(),
                    "width": spec["width"],
                    "height": spec["height"],
                    "fps": tl_copy.fps,
                    "status": f"adapted_{plat}",
                    "created_at": now,
                    "updated_at": now,
                })
                if render_exports:
                    from .orchestrator import get_orchestrator
                    render_job = get_orchestrator().dispatch_render(
                        RenderRequest(
                            project_id=child_id,
                            resolution=spec["res"],
                            codec="h264",
                            quality="balanced",
                            burn_subtitles=True,
                            output_name=f"{proj['name']}_{plat}",
                        )
                    )

            adapted_outputs.append({
                "platform": plat,
                "label": spec["label"],
                "aspect_ratio": spec["aspect"],
                "dimensions": f"{spec['width']}x{spec['height']}",
                "face_anchor_x": face_info["center_x_norm"],
                "child_project_id": child_id,
                "render_job_id": render_job["id"] if render_job else None,
                "platform_metadata": {
                    "title": f"{proj['name']} ({spec['label']})",
                    "hashtags": ["#Shorts", "#YouTubeShorts"] if "shorts" in plat else (["#Reels", "#Instagram"] if "reels" in plat else ["#Video"]),
                    "safe_area": spec["sub_pos"],
                },
            })

        return {"source_project_id": project_id, "adaptations": adapted_outputs}


class CreativeDirectorEngine:
    """Module 1: Central AI Creative Director orchestrating Storyboard, Speech, Voice, Graphics, Style & QC."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def _interpret_prompt(self, prompt: str, prefer_gemini: bool = True) -> _PromptIntentSpec:
        low = (prompt or "").lower()
        fallback_decisions: List[str] = []
        pacing = "fast" if any(k in low for k in ("fast", "punchy", "viral", "reels", "shorts", "dynamic")) else ("cinematic_slow" if "slow" in low or "docu" in low else "balanced")
        color_intent = "teal_orange" if "teal" in low or "cinematic" in low else ("cinematic_warm" if "warm" in low or "studio" in low else "vibrant_creator")
        cap_style = "word_pop" if "pop" in low else ("studio" if "minimal" in low or "clean" in low else "fintalks_glow")
        fallback_decisions.append(f"Selected {pacing} pacing and {color_intent} color profile matching creative brief.")
        fallback_decisions.append("Coordinated Storyboard, Speech Cleanup, Voice Studio, Graphics, and Smart QC passes cleanly.")

        fallback = _PromptIntentSpec(
            target_audience="YouTube & Reels Viewers",
            content_category="Creator / Educational",
            pacing=pacing,
            tone="Engaging Cinematic Authority" if "cinematic" in low else "Energetic Creator",
            color_intent=color_intent,
            caption_style=cap_style,
            enable_broll=("no broll" not in low and "no b-roll" not in low),
            enable_sfx=("no sfx" not in low),
            enable_zoom_effects=("no zoom" not in low),
            enable_graphics=("no graphic" not in low),
            enable_voice_polish=("no audio" not in low),
            enable_face_tracking=("portrait" in low or "face" in low or "blur" in low or "reels" in low),
            decisions_explained=fallback_decisions,
        )

        if prefer_gemini:
            try:
                gem = GeminiService(self.db)
                if gem.is_ready()[0]:
                    return gem.generate_structured(
                        prompt=f"Parse this creator's video direction brief into structured editing parameters and 3 clear editorial decisions:\n'{prompt}'",
                        schema_model=_PromptIntentSpec,
                        task_type="creative_director_brief",
                    )
            except Exception:
                pass
        try:
            ol = OllamaService(self.db)
            st = ol.get_status()
            if st.get("running") and st.get("selected_model"):
                return ol.generate_structured(
                    prompt=f"Convert this video editing brief into structured creative parameters:\n'{prompt}'",
                    schema_model=_PromptIntentSpec,
                )
        except Exception:
            pass
        return fallback

    def direct_project(
        self,
        req: CreativeDirectorRunRequest,
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> Dict[str, Any]:
        proj = self.db.get_project(req.project_id)
        vid = self.db.get_video(req.video_id)
        if not proj or not vid:
            raise FileNotFoundError("Project or video not found")
        vpath = Path(vid["file_path"])
        if not vpath.exists():
            raise FileNotFoundError(f"Video file missing: {vpath}")

        if progress_cb:
            progress_cb(12.0, "Interpreting creative prompt & analyzing video story")
        intent = self._interpret_prompt(req.prompt, prefer_gemini=req.prefer_gemini)
        profile = req.profile_override or CreativeDirectorProfile(
            target_audience=intent.target_audience,
            content_category=intent.content_category,
            pacing=intent.pacing if intent.pacing in ("fast", "balanced", "cinematic_slow") else "balanced",
            tone=intent.tone,
            color_intent=intent.color_intent,
            caption_style=intent.caption_style,
            enable_broll=intent.enable_broll,
            enable_sfx=intent.enable_sfx,
            enable_zoom_effects=intent.enable_zoom_effects,
            enable_graphics=intent.enable_graphics,
            enable_voice_polish=intent.enable_voice_polish,
            enable_face_tracking=intent.enable_face_tracking,
            style_profile_id=proj.get("style_profile_id"),
        )

        if progress_cb:
            progress_cb(34.0, "Building Storyboard & Transcript narrative breakdown")
        storyboard = StoryboardService(self.db).build_storyboard(req.project_id, req.video_id)

        if progress_cb:
            progress_cb(56.0, "Scanning face trajectory & suggesting explainer graphics")
        face_traj = track_subject_trajectory(vpath, sample_interval_sec=1.2)
        tr_segs: List[Dict[str, Any]] = []
        if vid.get("transcript_path") and Path(vid["transcript_path"]).exists():
            try:
                import json
                tr_segs = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8")).get("segments", [])
            except Exception:
                tr_segs = []
        gfx_suggestions = suggest_explainer_graphics_from_transcript(tr_segs) if profile.enable_graphics else []

        # Build coordinated Editing Blueprint
        blueprint = {
            "prompt": req.prompt,
            "decisions_explained": intent.decisions_explained,
            "coordinated_agents": [
                {"agent": "Storyboard Agent", "action": f"Mapped {storyboard['scene_count']} scene(s), hook check & missing context notes"},
                {"agent": "Voice Studio Agent", "action": "Configured studio EQ, de-ess, compression & -14 LUFS leveling" if profile.enable_voice_polish else "Skipped per brief"},
                {"agent": "Face Tracking Agent", "action": f"Tracked {face_traj['faces_found']} face anchors (cx={face_traj['median_box']['cx']:.2f})" if face_traj["faces_found"] else "Wide framing"},
                {"agent": "Explainer Graphics Agent", "action": f"Proposed {len(gfx_suggestions)} transcript-grounded chart/card graphic(s)"},
                {"agent": "Color & Rhythm Agent", "action": f"Targeting {profile.color_intent} LUT + {profile.pacing} zoom rhythm"},
            ],
            "recommended_graphics": gfx_suggestions,
            "face_trajectory_summary": face_traj["median_box"],
        }

        if progress_cb:
            progress_cb(78.0, "Running Independent Final Quality Inspection & Creative Review")
        qc_report = QualityControlService(self.db).run_video_qc(video_id=req.video_id, project_id=req.project_id)
        review = FinalCreativeReviewService(self.db).run_review(req.project_id, req.video_id, qc_report=qc_report, storyboard=storyboard)

        if req.auto_apply:
            if progress_cb:
                progress_cb(90.0, "Saving snapshot backup & applying Creative Direction to timeline")
            self.apply_profile_to_project(req.project_id, profile, gfx_suggestions if profile.enable_graphics else [])

        existing = self.db.get_creative_direction(req.project_id)
        cd_rec = {
            "id": existing["id"] if existing else f"cd_{uuid.uuid4().hex[:10]}",
            "project_id": req.project_id,
            "video_id": req.video_id,
            "prompt": req.prompt,
            "audience": profile.target_audience,
            "category": profile.content_category,
            "profile": profile.model_dump(),
            "blueprint": blueprint,
            "storyboard": storyboard,
            "multicam": existing.get("multicam", {}) if existing else {},
            "review": review,
            "status": "applied" if req.auto_apply else "planned",
            "created_at": existing["created_at"] if existing else utc_now_iso(),
            "updated_at": utc_now_iso(),
        }
        self.db.save_creative_direction(cd_rec)
        return cd_rec

    def apply_profile_to_project(
        self,
        project_id: str,
        profile: CreativeDirectorProfile,
        graphics_to_render: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError("Project not found")
        ProjectVersionService(self.db).create_snapshot(project_id, "Pre-Creative Director Pass", trigger_type="auto_pre_ai")

        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]

        track_ids = {t.id for t in tl.tracks}
        for pt in build_pro_director_tracks():
            if pt.id not in track_ids:
                tl.tracks.append(pt)

        tl.subtitle_style = profile.caption_style
        tl.face_tracking_enabled = profile.enable_face_tracking
        tl.background_blur = profile.background_blur
        if profile.enable_voice_polish:
            tl.voice_fx = VOICE_PRESETS["studio_podcast"]
            tl.noise_reduction = True
            tl.normalize_audio = True

        for idx, clip in enumerate(tl.clips):
            if clip.clip_type == "video":
                if profile.color_intent in ("cinematic_warm", "teal_orange", "vibrant_creator", "bw_dramatic"):
                    clip.lut_preset = profile.color_intent  # type: ignore[assignment]
                if profile.enable_zoom_effects and clip.zoom_effect == "none":
                    clip.zoom_effect = "punch_in" if (profile.pacing == "fast" and idx % 2 == 0) else "subtle"

        if graphics_to_render:
            from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout
            paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
            gfx_dir = paths["Projects"] / "explainer_gfx"
            tl.clips = [c for c in tl.clips if not c.id.startswith("gfx_")]
            for g in graphics_to_render[:4]:
                spec = ExplainerGraphicSpec(**g)
                gid = f"gfx_{uuid.uuid4().hex[:8]}"
                out_png = gfx_dir / f"{project_id}_{gid}.png"
                render_explainer_graphic(spec, out_png)
                tl.clips.append(
                    TimelineClip(
                        id=gid,
                        track_id="v4_gfx",
                        source_path=str(out_png),
                        label=f"GFX: {spec.title[:22]}",
                        clip_type="motion_gfx",
                        source_start=0.0,
                        source_end=round(spec.duration, 2),
                        timeline_start=round(spec.start_time, 2),
                        overlay_style={
                            "x": spec.x,
                            "y": spec.y,
                            "scale": spec.scale,
                            "opacity": 0.96,
                            "pip_layout": "card",
                            "animation_in": "pop",
                            "animation_out": "fade",
                            "fade_in": 0.25,
                            "fade_out": 0.25,
                        },
                    )
                )

        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        self.db.update_project_timeline(project_id, tl.model_dump(), undo, [])
        if profile.brand_kit_id:
            BrandKitManager(self.db).apply_to_project(project_id, profile.brand_kit_id)
        return {"project_id": project_id, "timeline": self.db.get_project(project_id)["timeline"]}


class FinalCreativeReviewService:
    """Module 16: Objective Technical Audit (never fabricated) + AI Editorial Recommendations with timestamps & fixes."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def run_review(
        self,
        project_id: str,
        video_id: str,
        qc_report: Optional[Dict[str, Any]] = None,
        storyboard: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        qc = qc_report or QualityControlService(self.db).run_video_qc(video_id=video_id, project_id=project_id)
        proj = self.db.get_project(project_id)
        tl = TimelineState.model_validate(proj["timeline"]) if proj else TimelineState()

        v1_clips = [c for c in tl.clips if c.clip_type == "video"]
        broll_clips = [c for c in tl.clips if c.clip_type in ("broll", "pip", "motion_gfx")]
        audio_clips = [c for c in tl.clips if c.clip_type in ("audio", "voiceover")]
        total_dur = max([c.timeline_start + c.duration for c in v1_clips] or [1.0])
        cuts_per_min = round(len(v1_clips) / max(total_dur / 60.0, 0.25), 1)

        timestamped_issues: List[Dict[str, Any]] = []
        for fix in qc.get("proposed_fixes", []):
            timestamped_issues.append({
                "id": fix["id"],
                "time": fix.get("timestamp", 0.0),
                "category": fix.get("check", "technical"),
                "observation": fix["title"],
                "safe_action": fix["safe_action"],
                "payload": fix.get("payload", {}),
            })

        if cuts_per_min < 2.5 and total_dur > 20.0:
            timestamped_issues.append({
                "id": "rev_add_rhythm",
                "time": round(min(4.0, total_dur * 0.25), 1),
                "category": "editing_rhythm",
                "observation": f"Editing pace is {cuts_per_min} cuts/min — adding subtle zoom punches & mid-video B-Roll raises retention.",
                "safe_action": "enable_subtle_zoom",
                "payload": {},
            })
        if not tl.voice_fx:
            timestamped_issues.append({
                "id": "rev_voice_fx",
                "time": 0.0,
                "category": "audio_quality",
                "observation": "Voice Studio EQ/Compression preset not yet enabled on dialogue.",
                "safe_action": "enable_voice_studio",
                "payload": {},
            })

        return {
            "project_id": project_id,
            "technical_metrics": {
                "technical_score": qc.get("technical_score", 100),
                "passed": qc.get("passed", True),
                "issues_count": len(qc.get("issues", [])),
                "cuts_per_minute": cuts_per_min,
                "visual_overlays_count": len(broll_clips),
                "sfx_and_bgm_count": len(audio_clips),
                "checks": qc.get("checks", {}),
            },
            "editorial_assessment": {
                "story_scenes": storyboard.get("scene_count", 0) if storyboard else 0,
                "rhythm_note": "Strong dynamic pacing" if cuts_per_min >= 4.0 else "Calm / talking-head pacing",
                "sound_design_note": "BGM & SFX layered" if audio_clips else "No SFX or BGM layer added yet",
                "subtitle_note": f"Template '{tl.subtitle_style}' active",
            },
            "timestamped_recommendations": timestamped_issues,
            "qc_report": qc,
        }
