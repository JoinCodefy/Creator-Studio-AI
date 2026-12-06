from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import yt_dlp
from pydantic import BaseModel, Field

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout, get_ffmpeg_exe
from ..db.database import Database, get_db, utc_now_iso
from .ffmpeg_engine import (
    create_contact_sheet,
    detect_audio_clipping_and_silence,
    emit_progress,
    publish_live_frame_file,
)
from .gemini_service import GeminiConsentRequiredError, GeminiQuotaExhaustedError, GeminiService
from .ollama_service import OllamaService
from .scene_service import detect_scenes
from .shorts_engine import validate_public_youtube_url
from .storage import StorageService, probe_media
from .vision_cv import analyze_visual_characteristics


class AIStyleProfileSpec(BaseModel):
    pacing_label: str = Field(default="balanced")
    cutting_frequency_per_min: float = Field(default=10.0)
    avg_shot_duration_sec: float = Field(default=4.5)
    preferred_transition: str = Field(default="crossfade")
    zoom_pattern: str = Field(default="subtle")
    color_mood: str = Field(default="vibrant_creator")
    subtitle_style: str = Field(default="highlight")
    caption_animation: str = Field(default="karaoke_highlight")
    caption_position: str = Field(default="bottom_center")
    audio_profile: str = Field(default="clean_voice_with_subtle_music")
    broll_frequency: str = Field(default="moderate")
    intro_style: str = Field(default="hook_first_3s")
    outro_style: str = Field(default="cta_fade")
    editing_rhythm_summary: str = Field(default="")


class ReferenceStyleAnalyzer:
    """Analyzes 1-5 reference videos or creator links (16:9 or 9:16 Shorts) using OpenCV, FFmpeg, SceneDetect & Gemini/Ollama."""

    def __init__(self, db: Optional[Database] = None, live_frame_path: Optional[Path] = None) -> None:
        self.db = db or get_db()
        self.storage_root = self.db.db_path.parent.parent if db is not None else DEFAULT_STORAGE_ROOT
        self.storage = StorageService(self.db, storage_root=self.storage_root)
        self.gemini = GeminiService(self.db)
        self.ollama = OllamaService(self.db)
        self.live_frame_path = live_frame_path

    def _download_reference_url(self, url: str, paths: Dict[str, Path]) -> Dict[str, Any]:
        """Download an authorized public reference video (16:9 or 9:16 Shorts) into Reference-Videos/ for style analysis."""
        safe_url = validate_public_youtube_url(url)
        uid = uuid.uuid4().hex[:6]
        out_tpl = str(paths["Reference-Videos"] / f"ref_{uid}_%(title).40s.%(ext)s")
        ffmpeg_dir = str(Path(get_ffmpeg_exe()).parent)
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "ffmpeg_location": ffmpeg_dir,
            "format": "bestvideo[height<=1280][width<=1280]+bestaudio/best[height<=1280][width<=1280]/best[height<=1280]/best",
            "merge_output_format": "mp4",
            "outtmpl": out_tpl,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(safe_url, download=True)
            if not info:
                raise RuntimeError(f"Could not extract reference video from {safe_url}")
        matches = list(paths["Reference-Videos"].glob(f"ref_{uid}_*"))
        if not matches:
            raise FileNotFoundError(f"Downloaded reference video not found for {safe_url}")
        clean_title = re.sub(r"\s+", " ", info.get("title") or f"Reference {uid}").strip()[:80]
        return self.storage.register_generated_video(
            matches[0],
            category="reference",
            title=clean_title,
            status="reference_url",
            metadata={"source_url": safe_url},
        )

    def analyze_references(
        self,
        name: str,
        reference_video_ids: List[str],
        prefer_gemini: bool = True,
        reference_urls: Optional[List[str]] = None,
        rights_confirmed: bool = False,
        progress_cb: Optional[Callable[..., None]] = None,
    ) -> Dict[str, Any]:
        paths = ensure_storage_layout(self.storage_root)
        all_ids = list(reference_video_ids)
        clean_urls = [u.strip() for u in (reference_urls or []) if u.strip()]

        if clean_urls and not rights_confirmed:
            raise PermissionError("Confirm lawful permission before downloading creator reference links.")

        for idx, url in enumerate(clean_urls, start=1):
            emit_progress(progress_cb, 10.0 + idx * 8.0, f"Importing reference link {idx}/{len(clean_urls)}")
            rec = self._download_reference_url(url, paths)
            all_ids.append(rec["id"])
            emit_progress(progress_cb, 24.0 + idx * 4.0, f"Loaded reference clip '{rec['title']}'", extra={"preview_video": rec})

        if not all_ids:
            raise ValueError("Provide at least 1 reference video or creator URL.")

        measured_list: List[Dict[str, Any]] = []
        contact_sheets: List[Path] = []

        for idx, vid_id in enumerate(all_ids, start=1):
            vid = self.db.get_video(vid_id)
            if not vid:
                raise FileNotFoundError(f"Reference video not found: {vid_id}")
            pct = 28.0 + ((idx - 0.5) / max(len(all_ids), 1)) * 44.0
            emit_progress(
                progress_cb,
                pct,
                f"Analyzing visual rhythm & grading ({idx}/{len(all_ids)})",
                extra={"preview_video": vid} if idx == 1 else None,
            )
            vp = Path(vid["file_path"])
            if not vp.exists():
                raise FileNotFoundError(f"Reference video file missing on disk: {vp}")

            probe = probe_media(vp)
            visual = analyze_visual_characteristics(vp, max_samples=20)
            scenes = detect_scenes(vp, threshold=25.0, min_scene_len_sec=0.5)
            dur = max(probe.get("duration", visual.get("duration", 1.0)), 0.5)
            cuts_per_min = round(max(0, len(scenes) - 1) / (dur / 60.0), 2)
            avg_shot = round(dur / max(len(scenes), 1), 2)
            audio_stats = detect_audio_clipping_and_silence(vp, dur)

            sheet_path = paths["Style-Profiles"] / f"ref_{vid_id}_sheet.jpg"
            create_contact_sheet(vp, sheet_path, cols=3, rows=2)
            contact_sheets.append(sheet_path)
            if self.live_frame_path is not None and idx == 1:
                publish_live_frame_file(sheet_path, self.live_frame_path)

            measured_list.append(
                {
                    "video_id": vid_id,
                    "title": vid["title"],
                    "duration": round(dur, 2),
                    "aspect_ratio": visual["aspect_ratio"],
                    "resolution": visual["resolution"],
                    "scene_count": len(scenes),
                    "cuts_per_minute": cuts_per_min,
                    "avg_shot_duration": avg_shot,
                    "brightness": visual["avg_brightness"],
                    "contrast": visual["avg_contrast"],
                    "saturation": visual["avg_saturation"],
                    "motion_intensity": visual["avg_motion"],
                    "face_presence_ratio": visual["face_presence_ratio"],
                    "audio_mean_db": audio_stats.get("mean_volume_db"),
                    "silence_ratio": audio_stats.get("silence_ratio", 0.0),
                }
            )

        if progress_cb:
            progress_cb(75.0, "Generating reusable JSON style DNA")

        n = len(measured_list)
        avg_cuts = round(sum(m["cuts_per_minute"] for m in measured_list) / n, 2)
        avg_shot = round(sum(m["avg_shot_duration"] for m in measured_list) / n, 2)
        avg_contrast = round(sum(m["contrast"] for m in measured_list) / n, 3)
        avg_saturation = round(sum(m["saturation"] for m in measured_list) / n, 3)
        avg_brightness = round(sum(m["brightness"] for m in measured_list) / n, 3)
        avg_motion = round(sum(m["motion_intensity"] for m in measured_list) / n, 4)

        lut_guess = "vibrant_creator" if avg_saturation > 0.45 else ("bw_dramatic" if avg_saturation < 0.08 else "cinematic_warm")
        pacing_guess = "fast_cuts" if avg_cuts >= 18 else ("relaxed" if avg_cuts <= 6 else "dynamic_balanced")
        zoom_guess = "punch_in" if avg_cuts >= 15 else ("subtle" if avg_motion > 0.03 else "slow_push")

        # Derived FFmpeg color adjustment hints compatible with TimelineClip.color
        color_targets = {
            "contrast": round(min(1.35, max(0.9, 0.95 + avg_contrast * 0.35)), 2),
            "saturation": round(min(1.45, max(0.85, 0.95 + avg_saturation * 0.4)), 2),
            "brightness": round(min(0.1, max(-0.08, (avg_brightness - 0.5) * 0.25)), 2),
        }

        aggregated_metrics = {
            "reference_count": n,
            "avg_cuts_per_minute": avg_cuts,
            "avg_shot_duration_sec": avg_shot,
            "avg_brightness": avg_brightness,
            "avg_contrast": avg_contrast,
            "avg_saturation": avg_saturation,
            "avg_motion": avg_motion,
            "primary_aspect": measured_list[0]["aspect_ratio"],
            "recommended_lut": lut_guess,
            "color_targets": color_targets,
            "per_video": measured_list,
        }

        prompt = (
            "Analyze these measured video editing metrics (and optional contact sheets) from original reference videos. "
            "Produce a reusable, original editing style profile inspired purely by rhythm, grading, pacing, subtitles, and transitions. "
            "Never include any copyrighted names, watermarks, or creator identity.\n"
            f"Measured metrics:\n{aggregated_metrics}"
        )

        ai_engine_used = "deterministic_cv"
        fallback_notice = None
        ai_profile = AIStyleProfileSpec(
            pacing_label=pacing_guess,
            cutting_frequency_per_min=avg_cuts,
            avg_shot_duration_sec=avg_shot,
            preferred_transition="crossfade" if avg_cuts < 12 else "zoom",
            zoom_pattern=zoom_guess,
            color_mood=lut_guess,
            subtitle_style="fintalks_glow" if measured_list[0]["aspect_ratio"] == "9:16" else "studio",
            caption_animation="word_pop" if avg_cuts >= 12 else "karaoke_highlight",
            caption_position="center_lower" if measured_list[0]["aspect_ratio"] == "9:16" else "bottom_center",
            audio_profile="normalized_voice_with_low_bed",
            broll_frequency="high" if avg_cuts >= 15 else "moderate",
            intro_style="fast_hook_0_3s",
            outro_style="clean_cta_fade",
            editing_rhythm_summary=(
                f"{pacing_guess.replace('_', ' ').title()} pacing (~{avg_cuts} cuts/min, {avg_shot}s avg shot), "
                f"{lut_guess.replace('_', ' ')} grading (contrast {avg_contrast}, saturation {avg_saturation})."
            ),
        )

        if prefer_gemini:
            ready, _ = self.gemini.is_ready()
            if ready:
                try:
                    use_media = self.gemini.get_settings().get("allow_cloud_media_upload", False)
                    ai_profile = self.gemini.generate_structured(
                        prompt=prompt,
                        schema_model=AIStyleProfileSpec,
                        task_type="reference_style_analysis",
                        media_paths=contact_sheets if use_media else None,
                    )
                    ai_engine_used = "gemini"
                except (GeminiQuotaExhaustedError, GeminiConsentRequiredError, Exception) as exc:
                    fallback_notice = f"Gemini fallback triggered: {exc}"

        if ai_engine_used != "gemini":
            try:
                if self.ollama.get_status().get("running") and self.ollama.get_status().get("selected_model"):
                    ai_profile = self.ollama.generate_structured(prompt=prompt, schema_model=AIStyleProfileSpec)
                    ai_engine_used = "ollama"
            except Exception as exc:
                if not fallback_notice:
                    fallback_notice = f"Used local CV/FFmpeg analyzer ({exc})"

        profile_id = f"style_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        record = {
            "id": profile_id,
            "name": name,
            "description": ai_profile.editing_rhythm_summary,
            "reference_video_ids": all_ids,
            "metrics": {**aggregated_metrics, "ai_engine_used": ai_engine_used, "fallback_notice": fallback_notice},
            "ai_profile": ai_profile.model_dump(),
            "created_at": now,
            "updated_at": now,
        }
        self.db.save_style_profile(record)

        json_file = paths["Style-Profiles"] / f"{profile_id}.json"
        json_file.write_text(json.dumps(record, indent=2), encoding="utf-8")
        return record


def ensure_fintalks_preset_style(db: Optional[Database] = None) -> Dict[str, Any]:
    """Ensure built-in FinTalks SIP/Shorts Viral Style preset exists for 1-click vertical editing."""
    gdb = db or get_db()
    existing = gdb.get_style_profile("style_fintalks_shorts")
    if existing:
        return existing
    now = utc_now_iso()
    record = {
        "id": "style_fintalks_shorts",
        "name": "FinTalks Viral 9:16 (Matched SIP Style)",
        "description": "Matched to FinTalks #shorts: crisp studio clarity, dynamic punch-in pacing, glowing white+mint captions, floating ₹ bubbles, finance chart HUD, and Subscribe CTA pill.",
        "reference_video_ids": [],
        "metrics": {
            "reference_count": 1,
            "avg_cuts_per_minute": 16.2,
            "avg_shot_duration_sec": 3.7,
            "avg_brightness": 0.455,
            "avg_contrast": 0.467,
            "avg_saturation": 0.248,
            "avg_motion": 0.1306,
            "primary_aspect": "9:16",
            "recommended_lut": "vibrant_creator",
            "color_targets": {"contrast": 1.1, "saturation": 1.12, "brightness": 0.02},
            "ai_engine_used": "measured_reference",
        },
        "ai_profile": {
            "pacing_label": "fast_cuts",
            "cutting_frequency_per_min": 16.2,
            "avg_shot_duration_sec": 3.7,
            "preferred_transition": "zoom",
            "zoom_pattern": "punch_in",
            "color_mood": "vibrant_creator",
            "subtitle_style": "fintalks_glow",
            "caption_animation": "word_pop",
            "caption_position": "center_lower",
            "audio_profile": "normalized_voice_with_sfx_hooks",
            "broll_frequency": "high",
            "intro_style": "fast_hook_chart_hud",
            "outro_style": "subscribe_pill_cta",
            "editing_rhythm_summary": "FinTalks Viral 9:16: fast punch-ins, glowing mint+white typography, floating rupee bubbles, topic cards, and Subscribe CTA pill.",
        },
        "created_at": now,
        "updated_at": now,
    }
    gdb.save_style_profile(record)
    return record


def ensure_built_in_presets(db: Optional[Database] = None) -> List[Dict[str, Any]]:
    """Seed ready-made commercial creator style presets idempotently on first launch."""
    gdb = db or get_db()
    now = utc_now_iso()
    presets = [
        {
            "id": "style_hormozi_bold",
            "name": "Hormozi Punchy Bold (High Energy)",
            "description": "Rapid 2.8s punch-in & zoom-out cuts, bold yellow punchy word captions, aggressive jump SFX, and vibrant punch.",
            "metrics": {"color_targets": {"contrast": 1.14, "saturation": 1.16, "brightness": 0.02}, "primary_aspect": "9:16"},
            "ai_profile": {
                "pacing_label": "ultra_fast",
                "cutting_frequency_per_min": 21.0,
                "avg_shot_duration_sec": 2.8,
                "preferred_transition": "zoom",
                "zoom_pattern": "punch_in",
                "color_mood": "vibrant_creator",
                "subtitle_style": "punchy",
                "caption_animation": "word_pop",
                "caption_position": "center_lower",
                "audio_profile": "loud_punch_sfx",
                "broll_frequency": "high",
                "intro_style": "hook_first_3s",
                "outro_style": "subscribe_pill_cta",
                "editing_rhythm_summary": "Alex Hormozi Punchy Bold: fast punch-ins, bright yellow/green captions, kinetic pop SFX.",
            },
        },
        {
            "id": "style_ali_clean",
            "name": "Clean Apple Studio (Tech & Edu)",
            "description": "Warm natural studio LUT, crisp white word-pop captions, subtle slow zoom pushes, and smooth whip/slide transitions.",
            "metrics": {"color_targets": {"contrast": 1.06, "saturation": 1.08, "brightness": 0.01}, "primary_aspect": "16:9"},
            "ai_profile": {
                "pacing_label": "balanced_crisp",
                "cutting_frequency_per_min": 12.0,
                "avg_shot_duration_sec": 4.2,
                "preferred_transition": "slide_up",
                "zoom_pattern": "subtle",
                "color_mood": "cinematic_warm",
                "subtitle_style": "word_pop",
                "caption_animation": "word_pop",
                "caption_position": "bottom_center",
                "audio_profile": "clean_voice_with_ambient_bgm",
                "broll_frequency": "moderate",
                "intro_style": "clean_title_card",
                "outro_style": "cta_fade",
                "editing_rhythm_summary": "Clean Apple Studio: warm soft lighting, sleek white cards, calm rhythmic zooms.",
            },
        },
        {
            "id": "style_docu_cinematic",
            "name": "Docu Cinematic Deep (Storytelling)",
            "description": "Teal & Orange cinema color grade, lower-third minimal studio captions, slow emotional pushes, and atmospheric dissolves.",
            "metrics": {"color_targets": {"contrast": 1.12, "saturation": 1.15, "brightness": -0.01}, "primary_aspect": "16:9"},
            "ai_profile": {
                "pacing_label": "storytelling",
                "cutting_frequency_per_min": 8.0,
                "avg_shot_duration_sec": 5.5,
                "preferred_transition": "dissolve",
                "zoom_pattern": "slow_push",
                "color_mood": "teal_orange",
                "subtitle_style": "studio",
                "caption_animation": "fade",
                "caption_position": "bottom_center",
                "audio_profile": "cinematic_bgm_ducked",
                "broll_frequency": "high",
                "intro_style": "cinematic_hook",
                "outro_style": "cta_fade",
                "editing_rhythm_summary": "Docu Cinematic Deep: Teal & Orange grade, lower-third typography, slow push-ins.",
            },
        },
    ]
    created: List[Dict[str, Any]] = []
    for p in presets:
        if not gdb.get_style_profile(p["id"]):
            rec = {**p, "reference_video_ids": [], "created_at": now, "updated_at": now}
            gdb.save_style_profile(rec)
            created.append(rec)
    return created


def compare_and_match_shots(
    db: Database,
    project_id: str,
    reference_video_id: str,
    match_strength: float = 0.65,
    exposure_adjust: float = 1.0,
    temp_adjust: float = 1.0,
    contrast_adjust: float = 1.0,
    saturation_adjust: float = 1.0,
    protect_skin_tones: bool = True,
    apply_to_timeline: bool = True,
) -> Dict[str, Any]:
    """Compare source project video vs reference shot across exposure, WB, contrast, saturation & skin tone, outputting clamped adjustments."""
    from ..db.models import TimelineState

    proj = db.get_project(project_id)
    if not proj:
        raise FileNotFoundError(f"Project '{project_id}' not found")
    src_vid_id = proj.get("source_video_id")
    src_vid = db.get_video(src_vid_id) if src_vid_id else None
    ref_vid = db.get_video(reference_video_id)
    if not ref_vid:
        raise FileNotFoundError(f"Reference video '{reference_video_id}' not found")

    tl = TimelineState.model_validate(proj["timeline"])
    src_path = Path(src_vid["file_path"]) if src_vid else Path(tl.clips[0].source_path)
    ref_path = Path(ref_vid["file_path"])
    if not src_path.exists() or not ref_path.exists():
        raise FileNotFoundError("Source or reference video file missing on disk")

    src_m = analyze_visual_characteristics(src_path, max_samples=12)
    ref_m = analyze_visual_characteristics(ref_path, max_samples=12)

    s_strength = max(0.0, min(1.0, match_strength))
    raw_bright_delta = (float(ref_m["avg_brightness"]) - float(src_m["avg_brightness"])) * 0.45
    raw_contrast_ratio = float(ref_m["avg_contrast"]) / max(float(src_m["avg_contrast"]), 0.15)
    raw_sat_ratio = float(ref_m["avg_saturation"]) / max(float(src_m["avg_saturation"]), 0.12)
    raw_wb_delta = float(ref_m.get("wb_warmth_rb", 0.0)) - float(src_m.get("wb_warmth_rb", 0.0))

    # Skin-tone protection damps aggressive saturation/temp shifts so skin stays natural
    skin_guard = 0.65 if (protect_skin_tones and src_m.get("skin_tone_ratio", 0.0) > 0.06) else 1.0
    calc_brightness = round(max(-0.18, min(0.18, raw_bright_delta * s_strength * exposure_adjust)), 3)
    calc_contrast = round(max(0.84, min(1.25, 1.0 + (raw_contrast_ratio - 1.0) * 0.55 * s_strength * contrast_adjust)), 3)
    calc_saturation = round(max(0.75, min(1.32, 1.0 + (raw_sat_ratio - 1.0) * 0.65 * s_strength * saturation_adjust * skin_guard)), 3)
    warmth_shift = round(max(-0.08, min(0.08, raw_wb_delta * s_strength * temp_adjust * skin_guard)), 3)

    comparison = {
        "source_metrics": {
            "exposure": src_m["avg_brightness"],
            "contrast": src_m["avg_contrast"],
            "saturation": src_m["avg_saturation"],
            "color_temp_k": src_m.get("color_temp_kelvin_est", 6500),
            "skin_tone_ratio": src_m.get("skin_tone_ratio", 0.0),
        },
        "reference_metrics": {
            "exposure": ref_m["avg_brightness"],
            "contrast": ref_m["avg_contrast"],
            "saturation": ref_m["avg_saturation"],
            "color_temp_k": ref_m.get("color_temp_kelvin_est", 6500),
            "skin_tone_ratio": ref_m.get("skin_tone_ratio", 0.0),
        },
        "adjustments": {
            "brightness": calc_brightness,
            "contrast": calc_contrast,
            "saturation": calc_saturation,
            "gamma": round(max(0.88, min(1.14, 1.0 + calc_brightness * 0.25)), 3),
            "warmth_shift": warmth_shift,
            "skin_protected": bool(skin_guard < 1.0),
        },
    }

    if apply_to_timeline:
        old_tl = proj["timeline"]
        for c in tl.clips:
            if c.clip_type == "video":
                c.color["brightness"] = calc_brightness
                c.color["contrast"] = calc_contrast
                c.color["saturation"] = calc_saturation
                c.color["gamma"] = comparison["adjustments"]["gamma"]
        tl.shot_match = {"reference_video_id": reference_video_id, **comparison["adjustments"]}
        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        db.update_project_timeline(project_id, tl.model_dump(), undo, [])

    return {"project_id": project_id, "reference_video_id": reference_video_id, "comparison": comparison, "applied": apply_to_timeline}
