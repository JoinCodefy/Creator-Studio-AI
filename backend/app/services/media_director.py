from __future__ import annotations

import copy
import math
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np
from pydantic import BaseModel, Field

from ..db.database import Database, get_db, utc_now_iso
from ..db.models import (
    DirectorControls,
    DirectorPlacement,
    TimelineClip,
    TimelineState,
    build_pro_director_tracks,
)
from .asset_intelligence import CATEGORY_VALID_KINDS
from .ffmpeg_engine import detect_audio_clipping_and_silence
from .gemini_service import GeminiService
from .ollama_service import OllamaService
from .scene_service import detect_scenes
from .storage import probe_media
from .transcription import transcribe_video
from .vision_cv import _create_yunet, _haar_cascade, detect_faces_in_frame


class _SemanticPlacementHint(BaseModel):
    placement_notes: List[str] = Field(default_factory=list)
    overall_tone: str = ""
    topic_keywords: List[str] = Field(default_factory=list)


def _tokenize(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-zA-Z0-9]+", (text or "").lower()) if len(t) >= 2}


def _jaccard_and_overlap(a: set[str], b: set[str]) -> Tuple[float, int]:
    if not a or not b:
        return 0.0, 0
    inter = len(a & b)
    if inter == 0:
        return 0.0, 0
    union = len(a | b)
    return inter / max(union, 1), inter


def _intervals_overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def analyze_main_video_for_director(
    video_path: Path,
    controls: DirectorControls,
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> Dict[str, Any]:
    """Extract transcript, scenes, faces, safe quadrants, dialogue gaps, and key visual moments."""
    probe = probe_media(video_path)
    duration = max(0.5, float(probe.get("duration") or 1.0))
    width = int(probe.get("width") or 1920)
    height = int(probe.get("height") or 1080)

    if progress_cb:
        progress_cb(12.0, "Analyzing video audio & dialogue pauses")
    audio_stats = detect_audio_clipping_and_silence(video_path, duration)

    if progress_cb:
        progress_cb(28.0, "Transcribing speech with word timestamps (Faster-Whisper)")
    transcript = {"text": "", "segments": [], "language": controls.transcript_language}
    if audio_stats.get("has_audio", True):
        try:
            transcript = transcribe_video(
                video_path=video_path,
                model_size=controls.whisper_model or "base",
                language=None if controls.transcript_language == "auto" else controls.transcript_language,
                prefer_gemini_hinglish=controls.prefer_gemini,
            )
        except Exception as exc:
            transcript = {"text": "", "segments": [], "error": str(exc)}

    if progress_cb:
        progress_cb(52.0, "Detecting scene boundaries and shot cuts")
    scenes = detect_scenes(video_path, threshold=27.0, min_scene_len_sec=1.2)

    if progress_cb:
        progress_cb(68.0, "Scanning visual frames, faces, and safe overlay quadrants")
    cap = cv2.VideoCapture(str(video_path))
    det_w = min(width, 640)
    det_h = max(64, int(round(height * (det_w / max(width, 1)))))
    yunet = _create_yunet(det_w, det_h)
    haar = _haar_cascade()

    face_samples: List[Dict[str, Any]] = []
    quad_face_hits = {"top_left": 0, "top_right": 0, "mid_left": 0, "mid_right": 0}
    visual_brightness: List[float] = []
    sample_count = min(18, max(6, int(duration // 4) + 2))
    try:
        for i in range(sample_count):
            ts = round(duration * (i + 0.5) / sample_count, 2)
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            resized = cv2.resize(frame, (det_w, det_h))
            gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
            visual_brightness.append(float(np.mean(gray)))
            faces = detect_faces_in_frame(resized, yunet=yunet, haar=haar)
            norm_boxes = []
            for fx, fy, fw, fh, score in faces:
                cx = (fx + fw * 0.5) / max(det_w, 1)
                cy = (fy + fh * 0.5) / max(det_h, 1)
                norm_boxes.append({
                    "x": round(fx / det_w, 3),
                    "y": round(fy / det_h, 3),
                    "w": round(fw / det_w, 3),
                    "h": round(fh / det_h, 3),
                    "score": round(score, 2),
                })
                if cy < 0.42:
                    quad_face_hits["top_left" if cx < 0.5 else "top_right"] += 1
                else:
                    quad_face_hits["mid_left" if cx < 0.5 else "mid_right"] += 1
            face_samples.append({"time": ts, "faces": norm_boxes})
    finally:
        cap.release()

    # Choose safest PIP corner away from detected faces & away from chosen subtitle band
    sub_pos = controls.subtitle_position
    if sub_pos == "top":
        candidate_corners = [
            ("mid_right", 0.72, 0.52),
            ("mid_left", 0.04, 0.52),
            ("top_right", 0.72, 0.24),
        ]
    else:
        candidate_corners = [
            ("top_right", 0.72, 0.08),
            ("top_left", 0.04, 0.08),
            ("mid_right", 0.72, 0.34),
            ("mid_left", 0.04, 0.34),
        ]
    safe_corner = min(candidate_corners, key=lambda c: quad_face_hits.get(c[0], 0))

    segments = transcript.get("segments", []) or []
    speech_windows = [
        {"start": float(s["start"]), "end": float(s["end"]), "text": str(s.get("text") or "").strip()}
        for s in segments
        if float(s.get("end", 0)) > float(s.get("start", 0))
    ]

    # Identify important moments (emphasis triggers, scene cuts, pause gaps)
    emphasis_words = {
        "important", "secret", "mistake", "warning", "stop", "best", "first", "reason",
        "percent", "profit", "loss", "growth", "laptop", "phone", "screen", "chart", "compare",
        "galti", "sabse", "jaruri", "dekho", "paisa", "invest", "sip", "logo", "brand", "step",
    }
    important_moments: List[Dict[str, Any]] = []
    for seg in speech_windows:
        toks = _tokenize(seg["text"])
        if toks & emphasis_words or any(ch.isdigit() for ch in seg["text"]):
            important_moments.append({
                "time": round(seg["start"], 2),
                "end": round(seg["end"], 2),
                "kind": "speech_emphasis",
                "text": seg["text"][:140],
                "tokens": sorted(toks),
            })

    for sc in scenes[1:]:
        important_moments.append({
            "time": round(float(sc["start"]), 2),
            "end": round(min(duration, float(sc["start"]) + 1.2), 2),
            "kind": "scene_cut",
            "text": f"Scene boundary ({sc.get('scene_id')})",
            "tokens": ["transition", "cut", "scene"],
        })

    important_moments.sort(key=lambda m: m["time"])

    # Determine topic keywords & overall tone (Gemini text -> Ollama local -> transcript tokens)
    topic_keywords = sorted(_tokenize(transcript.get("text", "")))[:24]
    overall_tone = "energetic" if len(speech_windows) / max(duration / 60.0, 0.2) >= 10 else "informative"
    ai_reasoner = "local_cv"
    txt_sample = (transcript.get("text") or "").strip()[:1800]
    if txt_sample:
        prompt = (
            "Analyze this video speech transcript briefly. Extract 10-15 concrete topic/visual keywords (nouns, objects, themes like laptop, coffee, chart, finance, coding, city) "
            "and overall_tone (one of: energetic, informative, cinematic, calm, dramatic).\n"
            f"Transcript:\n{txt_sample}"
        )
        enriched = None
        if controls.prefer_gemini:
            try:
                gem = GeminiService()
                ok_g, _ = gem.is_ready()
                if ok_g:
                    enriched = gem.generate_structured(prompt=prompt, schema_model=_SemanticPlacementHint, task_type="director_video_understand")
                    ai_reasoner = "gemini_text"
            except Exception:
                enriched = None
        if enriched is None:
            try:
                ol = OllamaService()
                st_o = ol.get_status()
                if st_o.get("running") and st_o.get("selected_model"):
                    enriched = ol.generate_structured(prompt=prompt, schema_model=_SemanticPlacementHint)
                    ai_reasoner = "ollama_local"
            except Exception:
                enriched = None
        if enriched:
            extra_toks = [t.strip().lower() for t in enriched.topic_keywords if t.strip()]
            topic_keywords = list(dict.fromkeys(extra_toks + topic_keywords))[:28]
            if enriched.overall_tone.strip():
                overall_tone = enriched.overall_tone.strip().lower()

    return {
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": float(probe.get("fps") or 30.0),
        "orientation": "vertical" if height > width else "landscape",
        "has_audio": bool(probe.get("has_audio", True)),
        "mean_brightness": round(float(np.mean(visual_brightness)) if visual_brightness else 120.0, 1),
        "audio_stats": audio_stats,
        "scenes": scenes,
        "speech_windows": speech_windows,
        "silent_intervals": audio_stats.get("silent_intervals", []),
        "important_moments": important_moments[:60],
        "face_samples": face_samples,
        "quad_face_hits": quad_face_hits,
        "safe_pip_anchor": {"zone": safe_corner[0], "x": safe_corner[1], "y": safe_corner[2]},
        "transcript_text": transcript.get("text", ""),
        "topic_keywords": topic_keywords,
        "overall_tone": overall_tone,
        "ai_reasoner": ai_reasoner,
    }


def _dialogue_overlap_ratio(start: float, end: float, speech_windows: List[Dict[str, Any]]) -> float:
    dur = max(0.05, end - start)
    ov = sum(_intervals_overlap(start, end, w["start"], w["end"]) for w in speech_windows)
    return min(1.0, ov / dur)


def _find_faces_near(time_sec: float, face_samples: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not face_samples:
        return []
    closest = min(face_samples, key=lambda s: abs(float(s.get("time", 0.0)) - time_sec))
    if abs(float(closest.get("time", 0.0)) - time_sec) <= 5.0:
        return closest.get("faces", []) or []
    return []


def _choose_face_free_box(
    time_sec: float,
    box_w: float,
    box_h: float,
    face_samples: List[Dict[str, Any]],
    subtitle_position: str,
    preferred_corner: Optional[Tuple[float, float]] = None,
) -> Tuple[float, float, float]:
    """Return (x_norm, y_norm, occlusion_risk) minimizing overlap with faces and subtitles."""
    faces = _find_faces_near(time_sec, face_samples)
    sub_box = (
        (0.05, 0.02, 0.95, 0.16)
        if subtitle_position == "top"
        else ((0.08, 0.42, 0.92, 0.58) if subtitle_position == "center" else (0.05, 0.78, 0.95, 0.98))
    )

    candidates = [
        (round(max(0.03, 1.0 - box_w - 0.04), 3), 0.06),
        (0.04, 0.06),
        (round(max(0.03, 1.0 - box_w - 0.04), 3), round(max(0.06, 0.74 - box_h), 3)),
        (0.04, round(max(0.06, 0.74 - box_h), 3)),
    ]
    if preferred_corner is not None:
        candidates.insert(0, (preferred_corner[0], preferred_corner[1]))

    best = candidates[0]
    best_penalty = 999.0
    for cx, cy in candidates:
        cx = max(0.02, min(0.98 - box_w, cx))
        cy = max(0.03, min(0.96 - box_h, cy))
        px0, py0, px1, py1 = cx, cy, cx + box_w, cy + box_h
        pen = 0.0
        for f in faces:
            ix = max(0.0, min(px1, f["x"] + f["w"]) - max(px0, f["x"]))
            iy = max(0.0, min(py1, f["y"] + f["h"]) - max(py0, f["y"]))
            pen += (ix * iy) / max(box_w * box_h, 0.01) * 3.0
        sx = max(0.0, min(px1, sub_box[2]) - max(px0, sub_box[0]))
        sy = max(0.0, min(py1, sub_box[3]) - max(py0, sub_box[1]))
        pen += (sx * sy) / max(box_w * box_h, 0.01) * 2.5
        if pen < best_penalty:
            best_penalty = pen
            best = (round(cx, 3), round(cy, 3))
    return best[0], best[1], round(min(1.0, best_penalty), 3)


def _compute_real_confidence(signals: Dict[str, float]) -> Tuple[float, Dict[str, float]]:
    weights = {
        "semantic_match": 0.34,
        "timing_fit": 0.26,
        "visual_safety": 0.22,
        "asset_quality": 0.18,
    }
    clean = {k: round(max(0.0, min(1.0, float(signals.get(k, 0.5)))), 3) for k in weights}
    score = sum(clean[k] * w for k, w in weights.items())
    return round(max(0.12, min(0.98, score)), 3), clean


class MediaDirectorEngine:
    """AI Asset Matching Engine, Non-Destructive Timeline Integrator & Smart QC."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def build_placement_plan(
        self,
        project_id: str,
        video_id: str,
        controls: DirectorControls,
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> Dict[str, Any]:
        video = self.db.get_video(video_id)
        if not video:
            raise FileNotFoundError(f"Video '{video_id}' not found")
        project = self.db.get_project(project_id)
        if not project:
            raise FileNotFoundError(f"Project '{project_id}' not found")

        video_path = Path(video["file_path"])
        if not video_path.exists():
            raise FileNotFoundError(f"Video file missing on disk: {video_path}")

        analysis = analyze_main_video_for_director(video_path, controls, progress_cb=progress_cb)
        if progress_cb:
            progress_cb(82.0, "Matching custom assets against transcript, scenes & face safe zones")

        # Gather all active project temporary assets + permanent assets relevant to project
        assets = self.db.list_custom_assets(project_id=project_id)
        placements = self._generate_placements(assets, analysis, controls)

        if progress_cb:
            progress_cb(92.0, "Running Smart Quality Control validation on planned placements")

        qc = self.validate_and_qc_placements(placements, analysis, controls)

        # Auto-approve non-conflicting placements when mode == 'full_auto'
        if controls.mode == "full_auto":
            for p in placements:
                if p.confidence >= 0.42:
                    p.approved = True

        plan_id = f"plan_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        plan_record = {
            "id": plan_id,
            "project_id": project_id,
            "video_id": video_id,
            "mode": controls.mode,
            "controls": controls.model_dump(),
            "video_analysis": analysis,
            "placements": [p.model_dump() for p in placements],
            "qc_report": qc,
            "pre_apply_timeline": None,
            "applied": False,
            "preview_output_path": "",
            "status": "planned",
            "created_at": now,
            "updated_at": now,
        }
        self.db.save_director_plan(plan_record)
        return plan_record

    def _generate_placements(
        self,
        assets: List[Dict[str, Any]],
        analysis: Dict[str, Any],
        controls: DirectorControls,
    ) -> List[DirectorPlacement]:
        if controls.mode == "manual" or not assets:
            return []

        duration = max(1.0, float(analysis["duration"]))
        scenes = analysis.get("scenes", [])
        speech_windows = analysis.get("speech_windows", [])
        moments = analysis.get("important_moments", [])
        silences = analysis.get("silent_intervals", [])
        face_samples = analysis.get("face_samples", [])
        safe_anchor = analysis.get("safe_pip_anchor", {"x": 0.72, "y": 0.08})

        placements: List[DirectorPlacement] = []
        used_visual_windows: List[Tuple[float, float]] = []
        sfx_times: List[float] = []

        by_cat: Dict[str, List[Dict[str, Any]]] = {}
        for a in assets:
            if Path(a["file_path"]).exists():
                by_cat.setdefault(a["category"], []).append(a)

        # 1. BACKGROUND MUSIC (a3_bgm): select up to 2 best tracks for whole duration or major sections with ducking
        bgm_assets = by_cat.get("bgm", [])
        if bgm_assets and controls.music_volume > 0.01:
            vid_tone = analysis.get("overall_tone", "informative")
            scored_bgm: List[Tuple[float, Dict[str, Any]]] = []
            vid_toks = set(analysis.get("topic_keywords", []))
            for bgm in bgm_assets:
                ana = bgm.get("analysis", {})
                mood = str(ana.get("mood", "uplifting"))
                energy = float(ana.get("energy", 0.5))
                mood_fit = 0.85 if ((vid_tone == "energetic" and energy >= 0.48) or (vid_tone == "informative" and 0.25 <= energy <= 0.75)) else 0.58
                kw_sim, _ = _jaccard_and_overlap(vid_toks, _tokenize(" ".join(bgm.get("tags", [])) + " " + bgm.get("name", "")))
                total_fit = 0.7 * mood_fit + 0.3 * kw_sim
                scored_bgm.append((total_fit, bgm))
            scored_bgm.sort(key=lambda x: x[0], reverse=True)

            chosen_bgm = [x[1] for x in scored_bgm[: (2 if duration >= 45.0 and len(scored_bgm) >= 2 else 1)]]
            seg_len = duration / len(chosen_bgm)
            for idx, bgm in enumerate(chosen_bgm):
                s_t = round(max(0.0, idx * seg_len - (0.8 if idx > 0 else 0.0)), 2)
                e_t = round(min(duration, (idx + 1) * seg_len + (0.8 if idx < len(chosen_bgm) - 1 else 0.0)), 2)
                b_dur = float(bgm.get("duration") or 0.0)
                conf, breakdown = _compute_real_confidence({
                    "semantic_match": 0.72,
                    "timing_fit": 0.94,
                    "visual_safety": 1.0,
                    "asset_quality": 0.88 if b_dur >= 5.0 else 0.65,
                })
                placements.append(
                    DirectorPlacement(
                        id=f"plc_{uuid.uuid4().hex[:8]}",
                        asset_id=bgm["id"],
                        asset_name=bgm["name"],
                        category="bgm",
                        asset_type="audio",
                        start_time=s_t,
                        end_time=e_t,
                        source_trim_start=0.0,
                        source_trim_end=round(min(b_dur, e_t - s_t), 2) if b_dur > 0 else None,
                        track_type="audio",
                        track_id="a3_bgm",
                        placement_type="bgm_underscore",
                        volume=round(controls.music_volume, 2),
                        fade_in=1.0,
                        fade_out=1.4,
                        duck_dialogue=True,
                        confidence=conf,
                        signal_breakdown=breakdown,
                        reason=f"Underscores section ({s_t:.1f}s-{e_t:.1f}s) with automatic dialogue ducking and smooth crossfade",
                        approved=(controls.mode == "full_auto"),
                    )
                )

        # 2. CUSTOM B-ROLL INTELLIGENCE (v2)
        broll_assets = by_cat.get("broll_video", [])
        if broll_assets and controls.broll_frequency > 0.05:
            max_broll = max(1, min(10, int(round(max(2.0, duration / 14.0) * controls.broll_frequency * (0.6 + 0.5 * controls.effect_intensity)))))
            candidate_windows: List[Dict[str, Any]] = []
            for seg in speech_windows:
                if float(seg["end"]) - float(seg["start"]) >= 2.2:
                    candidate_windows.append({"start": float(seg["start"]), "end": float(seg["end"]), "tokens": _tokenize(seg["text"]), "text": seg["text"]})
            if not candidate_windows:
                for sc in scenes:
                    candidate_windows.append({"start": float(sc["start"]), "end": float(sc["end"]), "tokens": set(analysis.get("topic_keywords", [])), "text": "scene"})

            last_broll_id = None
            broll_count = 0
            for win in candidate_windows:
                if broll_count >= max_broll:
                    break
                w_start = max(1.0 if duration > 8.0 else 0.0, win["start"])
                if any(_intervals_overlap(w_start, w_start + 3.0, us, ue) > 0.3 for us, ue in used_visual_windows):
                    continue
                best_clip = None
                best_sim = -1.0
                for b in broll_assets:
                    if b["id"] == last_broll_id and len(broll_assets) > 1:
                        continue
                    btoks = _tokenize(" ".join(b.get("tags", [])) + " " + b.get("name", "") + " " + b.get("description", ""))
                    sim, overlap_n = _jaccard_and_overlap(win["tokens"], btoks)
                    score = sim + (0.15 if overlap_n > 0 else 0.0) + (0.08 if b.get("analysis", {}).get("orientation") == analysis.get("orientation") else 0.0)
                    if score > best_sim:
                        best_sim = score
                        best_clip = b
                if not best_clip:
                    continue

                ana = best_clip.get("analysis", {})
                clip_dur = max(0.8, float(best_clip.get("duration") or 3.5))
                trim_s = float(ana.get("best_trim_start") or 0.0)
                max_seg_dur = max(2.0, min(4.8, clip_dur - trim_s, duration - w_start))
                if max_seg_dur < 1.2:
                    trim_s = 0.0
                    max_seg_dur = min(4.2, clip_dur, duration - w_start)
                if max_seg_dur < 1.0:
                    continue

                e_t = round(w_start + max_seg_dur, 2)
                aspect_ok = 1.0 if ana.get("orientation") == analysis.get("orientation") else 0.65
                semantic_sig = min(0.96, 0.38 + best_sim * 1.4)
                conf, breakdown = _compute_real_confidence({
                    "semantic_match": semantic_sig,
                    "timing_fit": 0.85,
                    "visual_safety": aspect_ok,
                    "asset_quality": min(1.0, float(ana.get("sharpness", 80.0)) / 100.0),
                })
                if conf < 0.35:
                    continue

                used_visual_windows.append((w_start, e_t))
                last_broll_id = best_clip["id"]
                broll_count += 1
                placements.append(
                    DirectorPlacement(
                        id=f"plc_{uuid.uuid4().hex[:8]}",
                        asset_id=best_clip["id"],
                        asset_name=best_clip["name"],
                        category="broll_video",
                        asset_type="video",
                        start_time=round(w_start, 2),
                        end_time=e_t,
                        source_trim_start=round(trim_s, 2),
                        source_trim_end=round(trim_s + max_seg_dur, 2),
                        track_type="video",
                        track_id="v2",
                        placement_type="broll_cutaway",
                        volume=0.0,
                        fade_in=round(0.2 + 0.15 * controls.transition_intensity, 2),
                        fade_out=round(0.2 + 0.15 * controls.transition_intensity, 2),
                        scale=1.0,
                        opacity=1.0,
                        x=0.0,
                        y=0.0,
                        pip_layout="fullscreen",
                        animation_in="zoom" if controls.effect_intensity >= 0.5 else "fade",
                        animation_out="fade",
                        confidence=conf,
                        signal_breakdown=breakdown,
                        reason=f"B-Roll cutaway matched speech context ('{win['text'][:55]}') from sharpest highlight segment",
                        approved=(controls.mode == "full_auto"),
                    )
                )

        # 3. PIP IMAGES & VIDEOS (v3_pip_img / v3_pip_vid) + OVERLAY STICKERS / LOGOS (v5_stickers / v4_gfx)
        overlay_budget = controls.max_overlay_count
        visual_candidates: List[Dict[str, Any]] = []
        for cat in ("pip_media", "overlay_sticker", "logo_brand"):
            for asset in by_cat.get(cat, []):
                visual_candidates.append(asset)

        placed_overlays = 0
        # Reserve optional tasteful corner watermark if logo_brand exists
        logos = by_cat.get("logo_brand", [])
        if logos and placed_overlays < overlay_budget:
            logo = logos[0]
            l_end = round(min(duration, max(3.0, duration * 0.85)), 2)
            lx, ly, occ = _choose_face_free_box(
                min(2.0, duration * 0.2), 0.14, 0.14, face_samples, controls.subtitle_position, preferred_corner=(0.82, 0.05)
            )
            conf, breakdown = _compute_real_confidence({
                "semantic_match": 0.78,
                "timing_fit": 0.9,
                "visual_safety": 1.0 - occ,
                "asset_quality": 0.92 if logo.get("has_alpha") else 0.75,
            })
            placements.append(
                DirectorPlacement(
                    id=f"plc_{uuid.uuid4().hex[:8]}",
                    asset_id=logo["id"],
                    asset_name=logo["name"],
                    category="logo_brand",
                    asset_type="logo",
                    start_time=round(min(1.0, duration * 0.05), 2),
                    end_time=l_end,
                    track_type="overlay",
                    track_id="v5_stickers",
                    placement_type="brand_watermark",
                    volume=0.0,
                    fade_in=0.3,
                    fade_out=0.35,
                    scale=0.14,
                    opacity=0.86,
                    x=lx,
                    y=ly,
                    border_radius=8,
                    shadow=False,
                    pip_layout="corner",
                    animation_in="fade",
                    animation_out="fade",
                    confidence=conf,
                    signal_breakdown=breakdown,
                    reason="Brand logo placed cleanly in face-free top corner watermark slot",
                    approved=(controls.mode == "full_auto"),
                )
            )
            placed_overlays += 1

        pip_and_stickers = [a for a in visual_candidates if a["category"] != "logo_brand"]
        anchor_slots = [m for m in moments if m["kind"] == "speech_emphasis"] or [
            {"time": round(float(s["start"]) + 0.5, 2), "tokens": _tokenize(s.get("text", "")), "text": s.get("text", "")}
            for s in speech_windows
        ]
        if not anchor_slots and duration > 2.0:
            step = max(3.5, duration / max(len(pip_and_stickers), 1))
            anchor_slots = [{"time": round(0.8 + i * step, 2), "tokens": set(analysis.get("topic_keywords", [])), "text": "visual emphasis"} for i in range(len(pip_and_stickers))]

        slot_idx = 0
        for asset in pip_and_stickers:
            if placed_overlays >= overlay_budget or not anchor_slots:
                break
            atoks = _tokenize(" ".join(asset.get("tags", [])) + " " + asset.get("name", "") + " " + asset.get("description", ""))
            # Find best matching moment not colliding with existing B-Roll or overlays
            best_slot = None
            best_slot_score = -1.0
            for cand in anchor_slots:
                t0 = float(cand["time"])
                if t0 >= duration - 1.0:
                    continue
                if any(_intervals_overlap(t0, t0 + 3.0, us, ue) > 0.25 for us, ue in used_visual_windows):
                    continue
                sim, ov = _jaccard_and_overlap(atoks, set(cand.get("tokens", [])))
                sc = sim + (0.25 if ov > 0 else 0.05)
                if sc > best_slot_score:
                    best_slot_score = sc
                    best_slot = cand
            if not best_slot:
                if slot_idx < len(anchor_slots):
                    best_slot = anchor_slots[slot_idx]
                    slot_idx += 1
                else:
                    continue

            t0 = round(max(0.5, min(duration - 1.5, float(best_slot["time"]))), 2)
            a_dur = float(asset.get("duration") or 0.0)
            show_dur = min(4.2, a_dur if a_dur >= 1.2 else 3.2, max(1.2, duration - t0))
            t1 = round(t0 + show_dur, 2)
            if any(_intervals_overlap(t0, t1, us, ue) > 0.5 for us, ue in used_visual_windows):
                continue

            is_sticker = asset["category"] == "overlay_sticker"
            is_vid = asset.get("analysis", {}).get("kind") == "video"
            box_scale = 0.2 if is_sticker else controls.pip_size
            px, py, occ = _choose_face_free_box(
                t0,
                box_scale,
                box_scale,
                face_samples,
                controls.subtitle_position,
                preferred_corner=(safe_anchor["x"], safe_anchor["y"]),
            )
            if occ > 0.45 and not is_sticker:
                layout = "card"
            elif is_sticker:
                layout = "corner"
            elif "before" in atoks or "after" in atoks or "compare" in atoks:
                layout = "before_after"
            elif "split" in atoks:
                layout = "split_screen"
            else:
                layout = "pip"

            semantic_sig = min(0.95, 0.44 + max(0.0, best_slot_score) * 1.1)
            conf, breakdown = _compute_real_confidence({
                "semantic_match": semantic_sig,
                "timing_fit": 0.86,
                "visual_safety": max(0.2, 1.0 - occ),
                "asset_quality": 0.9 if asset.get("has_alpha") or is_vid else 0.82,
            })
            if conf < 0.35:
                continue

            track_id = "v5_stickers" if is_sticker else ("v3_pip_vid" if is_vid else "v3_pip_img")
            used_visual_windows.append((t0, t1))
            placed_overlays += 1
            placements.append(
                DirectorPlacement(
                    id=f"plc_{uuid.uuid4().hex[:8]}",
                    asset_id=asset["id"],
                    asset_name=asset["name"],
                    category=asset["category"],
                    asset_type="sticker" if is_sticker else "pip",
                    start_time=t0,
                    end_time=t1,
                    source_trim_start=0.0,
                    source_trim_end=round(show_dur, 2) if is_vid else None,
                    track_type="overlay",
                    track_id=track_id,
                    placement_type="sticker_overlay" if is_sticker else f"pip_{layout}",
                    volume=0.0 if is_vid else 0.0,
                    fade_in=round(0.18 / controls.animation_speed, 2),
                    fade_out=round(0.22 / controls.animation_speed, 2),
                    scale=round(box_scale, 2),
                    opacity=0.98 if is_sticker else 1.0,
                    x=px,
                    y=py,
                    border_radius=0 if asset.get("has_alpha") else 18,
                    shadow=not bool(asset.get("has_alpha")),
                    pip_layout=layout,
                    animation_in="pop" if is_sticker else ("slide_left" if px > 0.5 else "slide_right"),
                    animation_out="fade",
                    confidence=conf,
                    signal_breakdown=breakdown,
                    reason=f"Placed in face-free & subtitle-safe quadrant ({px:.0%}, {py:.0%}) aligned with topic cue",
                    approved=(controls.mode == "full_auto"),
                )
            )

        # 4. CUSTOM SOUND EFFECT INTELLIGENCE (a2): place tastefully ONLY when relevant, never spam or drown dialogue
        sfx_assets = by_cat.get("sound_effect", [])
        if sfx_assets and controls.sfx_frequency > 0.05:
            min_sfx_gap = max(2.2, 8.5 - controls.sfx_frequency * 5.8)
            max_sfx = max(1, min(14, int(round(max(2.0, duration / 9.0) * controls.sfx_frequency * (0.55 + 0.6 * controls.effect_intensity)))))

            # Build candidate trigger timestamps: visual placements + scene cuts + non-dialogue gaps
            triggers: List[Dict[str, Any]] = []
            for p in placements:
                if p.category in ("broll_video", "pip_media", "overlay_sticker"):
                    triggers.append({
                        "time": p.start_time,
                        "wanted": {"whoosh", "pop", "click", "transition_sfx"} if p.category != "pip_media" else {"pop", "whoosh", "notification"},
                        "label": f"Accentuates {p.category.replace('_', ' ')} entrance ({p.asset_name})",
                    })
            for sc in scenes[1:]:
                triggers.append({
                    "time": round(float(sc["start"]), 2),
                    "wanted": {"whoosh", "impact", "transition_sfx", "cinematic_hit"},
                    "label": f"Emphasizes scene transition ({sc.get('scene_id')})",
                })
            for gap in silences:
                if float(gap["duration"]) >= 0.6:
                    triggers.append({
                        "time": round(float(gap["start"]) + 0.1, 2),
                        "wanted": {"ambient", "riser", "whoosh"},
                        "label": "Fills natural breathing gap cleanly without dialogue collision",
                    })
            triggers.sort(key=lambda t: t["time"])

            used_sfx_ids: Dict[str, int] = {}
            for trig in triggers:
                if len(sfx_times) >= max_sfx:
                    break
                t0 = max(0.0, min(duration - 0.3, float(trig["time"])))
                if any(abs(t0 - prev_t) < min_sfx_gap for prev_t in sfx_times):
                    continue

                # Pick most relevant SFX asset; skip if none fit well!
                best_sfx = None
                best_fit = 0.0
                for sfx in sfx_assets:
                    ana = sfx.get("analysis", {})
                    purpose = str(ana.get("sfx_purpose", "transition_sfx"))
                    sfx_dur = max(0.2, min(3.5, float(sfx.get("duration") or 1.0)))
                    fit = 0.88 if purpose in trig["wanted"] else 0.35
                    if used_sfx_ids.get(sfx["id"], 0) >= 3 and len(sfx_assets) > 1:
                        fit *= 0.6
                    dial_ov = _dialogue_overlap_ratio(t0, min(duration, t0 + sfx_dur), speech_windows)
                    # Penalize placing a loud impact/voice SFX mid-sentence; light whoosh/pop acceptable at gentle volume
                    dial_fit = max(0.32, 1.0 - dial_ov * 0.55)
                    score = fit * 0.65 + dial_fit * 0.35
                    if score > best_fit:
                        best_fit = score
                        best_sfx = (sfx, ana, sfx_dur, fit, dial_fit)

                if not best_sfx or best_fit < 0.45:
                    continue
                sfx, ana, sfx_dur, fit, dial_fit = best_sfx
                e_t = round(min(duration, t0 + sfx_dur), 2)
                if e_t - t0 < 0.2:
                    continue

                base_vol = float(ana.get("suggested_volume") or 0.58) * (0.65 + 0.35 * controls.effect_intensity)
                # Attenuate gently if overlapping active speech so dialogue stays crystal clear
                if dial_fit < 0.7:
                    base_vol *= 0.72
                conf, breakdown = _compute_real_confidence({
                    "semantic_match": fit,
                    "timing_fit": dial_fit,
                    "visual_safety": 0.95,
                    "asset_quality": 0.88,
                })
                sfx_times.append(t0)
                used_sfx_ids[sfx["id"]] = used_sfx_ids.get(sfx["id"], 0) + 1
                placements.append(
                    DirectorPlacement(
                        id=f"plc_{uuid.uuid4().hex[:8]}",
                        asset_id=sfx["id"],
                        asset_name=sfx["name"],
                        category="sound_effect",
                        asset_type="audio",
                        start_time=round(t0, 2),
                        end_time=e_t,
                        source_trim_start=0.0,
                        source_trim_end=round(e_t - t0, 2),
                        track_type="audio",
                        track_id="a2",
                        placement_type=str(ana.get("sfx_purpose", "sound_effect")),
                        volume=round(max(0.18, min(0.95, base_vol)), 2),
                        fade_in=round(float(ana.get("recommended_fade_in") or 0.04), 2),
                        fade_out=round(float(ana.get("recommended_fade_out") or 0.14), 2),
                        pan=round(-0.18 if (len(sfx_times) % 2 == 0) else 0.18, 2),
                        duck_dialogue=False,
                        confidence=conf,
                        signal_breakdown=breakdown,
                        reason=f"{trig['label']} ({ana.get('sfx_purpose', 'sfx')}, {round(base_vol * 100)}% mix)",
                        approved=(controls.mode == "full_auto"),
                    )
                )

        placements.sort(key=lambda p: (p.start_time, p.track_id))
        return placements

    def validate_and_qc_placements(
        self,
        placements: List[DirectorPlacement],
        analysis: Dict[str, Any],
        controls: DirectorControls,
    ) -> Dict[str, Any]:
        """Real Smart Quality Control validator across dialogue masking, face/subtitle safety, density & timing."""
        duration = max(0.5, float(analysis.get("duration") or 1.0))
        speech_windows = analysis.get("speech_windows", [])
        face_samples = analysis.get("face_samples", [])
        issues: List[Dict[str, Any]] = []

        sfx_list = [p for p in placements if p.category == "sound_effect"]
        broll_list = [p for p in placements if p.category == "broll_video"]
        bgm_list = [p for p in placements if p.category == "bgm"]
        vis_overlays = [p for p in placements if p.category in ("pip_media", "overlay_sticker", "logo_brand")]

        # 1. Excessive SFX check
        sfx_per_min = len(sfx_list) / max(duration / 60.0, 0.25)
        if sfx_per_min > 10.0:
            issues.append({"severity": "warning", "code": "EXCESSIVE_SFX", "message": f"SFX density is high ({sfx_per_min:.1f}/min). Consider lowering SFX Frequency."})

        # 2. Dialogue masking / high BGM volume check
        for m in bgm_list:
            if m.volume > 0.32 and not m.duck_dialogue:
                issues.append({"severity": "warning", "code": "DIALOGUE_MASKING", "message": f"BGM '{m.asset_name}' volume ({m.volume:.2f}) without ducking may mask speech."})
        for s in sfx_list:
            ov = _dialogue_overlap_ratio(s.start_time, s.end_time, speech_windows)
            if ov > 0.8 and s.volume > 0.82:
                issues.append({"severity": "warning", "code": "LOUD_SFX_OVER_SPEECH", "message": f"SFX '{s.asset_name}' at {s.start_time:.1f}s is loud during dialogue."})

        # 3. Repeated back-to-back B-Roll check
        for a, b in zip(broll_list, broll_list[1:]):
            if a.asset_id == b.asset_id:
                issues.append({"severity": "info", "code": "REPEATED_BROLL", "message": f"B-Roll '{a.asset_name}' appears back-to-back at {a.start_time:.1f}s and {b.start_time:.1f}s."})

        # 4. PIP / Sticker covering face or subtitle zone check
        sub_y_band = (0.02, 0.16) if controls.subtitle_position == "top" else ((0.42, 0.58) if controls.subtitle_position == "center" else (0.78, 0.98))
        for ov in vis_overlays:
            faces = _find_faces_near(ov.start_time, face_samples)
            px0, py0, px1, py1 = ov.x, ov.y, ov.x + ov.scale, ov.y + ov.scale
            for f in faces:
                ix = max(0.0, min(px1, f["x"] + f["w"]) - max(px0, f["x"]))
                iy = max(0.0, min(py1, f["y"] + f["h"]) - max(py0, f["y"]))
                if (ix * iy) / max(ov.scale * ov.scale, 0.01) > 0.25:
                    issues.append({"severity": "warning", "code": "FACE_OCCLUSION", "message": f"Overlay '{ov.asset_name}' at {ov.start_time:.1f}s may partially overlap detected speaker face."})
                    break
            if min(py1, sub_y_band[1]) > max(py0, sub_y_band[0]) and ov.pip_layout not in ("fullscreen", "split_screen"):
                issues.append({"severity": "info", "code": "SUBTITLE_PROXIMITY", "message": f"Overlay '{ov.asset_name}' at {ov.start_time:.1f}s is close to subtitle zone ({controls.subtitle_position})."})

        # 5. Timestamp & asset file integrity
        for p in placements:
            if p.end_time <= p.start_time or p.start_time > duration:
                issues.append({"severity": "error", "code": "INVALID_TIMESTAMP", "message": f"Placement '{p.asset_name}' has invalid timing {p.start_time}..{p.end_time}"})

        # 6. Visual collision on same non-fullscreen track
        for i in range(len(vis_overlays)):
            for j in range(i + 1, len(vis_overlays)):
                a, b = vis_overlays[i], vis_overlays[j]
                if a.track_id == b.track_id and _intervals_overlap(a.start_time, a.end_time, b.start_time, b.end_time) > 0.2:
                    issues.append({"severity": "warning", "code": "VISUAL_COLLISION", "message": f"Overlays '{a.asset_name}' and '{b.asset_name}' overlap on track {a.track_id}."})

        errors = sum(1 for i in issues if i["severity"] == "error")
        warnings = sum(1 for i in issues if i["severity"] == "warning")
        score = max(40, min(100, 100 - errors * 25 - warnings * 8 - (len(issues) - errors - warnings) * 2))
        passed = errors == 0 and warnings <= 2

        return {
            "passed": passed,
            "score": score,
            "summary": f"QC Score {score}/100 — {len(placements)} planned placement(s), {errors} error(s), {warnings} warning(s)",
            "checks": {
                "sfx_per_minute": round(sfx_per_min, 2),
                "bgm_ducked": all(m.duck_dialogue for m in bgm_list) if bgm_list else True,
                "broll_count": len(broll_list),
                "overlay_count": len(vis_overlays),
                "face_safe_verified": not any(i["code"] == "FACE_OCCLUSION" for i in issues),
                "subtitle_safe_verified": not any(i["code"] == "SUBTITLE_PROXIMITY" for i in issues),
            },
            "issues": issues,
        }

    def apply_plan_to_timeline(
        self,
        plan_id: str,
        apply_approved_only: bool = True,
    ) -> Dict[str, Any]:
        plan = self.db.get_director_plan(plan_id)
        if not plan:
            raise FileNotFoundError(f"Director plan '{plan_id}' not found")
        project = self.db.get_project(plan["project_id"])
        if not project:
            raise FileNotFoundError(f"Project '{plan['project_id']}' not found")

        raw_tl = copy.deepcopy(project.get("timeline") or {})
        timeline = TimelineState(**raw_tl)
        # Save undo snapshot only on first apply or refresh before re-applying non-director timeline
        if not plan.get("applied") or not plan.get("pre_apply_timeline"):
            plan["pre_apply_timeline"] = raw_tl

        # Remove previously applied AI Director clips cleanly so re-apply is idempotent
        timeline.clips = [c for c in timeline.clips if not c.id.startswith("dir_")]

        # Merge pro multi-track lanes cleanly without dropping any user custom track
        existing_track_ids = {t.id for t in timeline.tracks}
        for pro_track in build_pro_director_tracks():
            if pro_track.id not in existing_track_ids:
                timeline.tracks.append(pro_track)

        selected = [
            DirectorPlacement(**p)
            for p in plan.get("placements", [])
            if (not apply_approved_only) or bool(p.get("approved", False))
        ]

        added_clips: List[TimelineClip] = []
        for p in selected:
            asset = self.db.get_custom_asset(p.asset_id)
            if not asset:
                continue
            src_path = Path(asset["file_path"])
            if not src_path.exists():
                continue
            # Use pre-rasterized RGBA PNG for SVG overlays so FFmpeg renders transparency cleanly
            if src_path.suffix.lower() == ".svg" and asset.get("preview_path") and Path(asset["preview_path"]).exists():
                effective_source = str(Path(asset["preview_path"]))
            else:
                effective_source = str(src_path)

            clip_dur = max(0.25, p.end_time - p.start_time)
            s_start = p.source_trim_start if p.asset_type in ("video", "audio") else 0.0
            s_end = p.source_trim_end if (p.source_trim_end and p.source_trim_end > s_start) else (s_start + clip_dur)

            if p.category == "broll_video":
                ctype = "broll"
            elif p.category == "sound_effect" or p.category == "bgm":
                ctype = "audio"
            elif p.category == "logo_brand":
                ctype = "logo"
            elif p.category == "overlay_sticker":
                ctype = "sticker"
            else:
                ctype = "pip"

            added_clips.append(
                TimelineClip(
                    id=f"dir_{p.id}",
                    track_id=p.track_id,
                    source_path=effective_source,
                    label=f"AI: {p.asset_name}",
                    clip_type=ctype,
                    source_start=round(s_start, 3),
                    source_end=round(s_end, 3),
                    timeline_start=round(p.start_time, 3),
                    volume=round(p.volume, 3),
                    transition_in="zoom" if p.animation_in == "zoom" else ("fade" if p.animation_in != "none" else "none"),
                    transition_duration=round(min(1.5, max(0.1, p.fade_in)), 2),
                    overlay_style=(
                        {
                            "x": p.x,
                            "y": p.y,
                            "scale": p.scale,
                            "opacity": p.opacity,
                            "rotation": p.rotation,
                            "border_radius": p.border_radius,
                            "shadow": p.shadow,
                            "pip_layout": p.pip_layout,
                            "animation_in": p.animation_in,
                            "animation_out": p.animation_out,
                            "fade_in": p.fade_in,
                            "fade_out": p.fade_out,
                            "asset_id": p.asset_id,
                            "confidence": p.confidence,
                            "reason": p.reason,
                        }
                        if p.track_type != "audio"
                        else None
                    ),
                    audio_fx=(
                        {
                            "fade_in": p.fade_in,
                            "fade_out": p.fade_out,
                            "pan": p.pan,
                            "pitch_semitones": p.pitch_semitones,
                            "duck_dialogue": p.duck_dialogue,
                            "category": p.category,
                            "asset_id": p.asset_id,
                            "confidence": p.confidence,
                            "reason": p.reason,
                        }
                        if p.track_type == "audio"
                        else None
                    ),
                )
            )

        timeline.clips.extend(added_clips)
        undo_stack = (list(project.get("undo_stack") or []) + [raw_tl])[-25:]
        self.db.update_project_timeline(
            project["id"],
            timeline.model_dump(),
            undo_stack,
            [],
            status="director_planned",
        )

        plan["applied"] = True
        plan["status"] = "applied"
        plan["updated_at"] = utc_now_iso()
        self.db.save_director_plan(plan)

        return {
            "project_id": project["id"],
            "plan_id": plan["id"],
            "applied_clips_count": len(added_clips),
            "timeline": timeline.model_dump(),
        }

    def undo_director_apply(self, project_id: str, plan_id: Optional[str] = None) -> Dict[str, Any]:
        plan = self.db.get_director_plan(plan_id) if plan_id else self.db.get_latest_director_plan(project_id)
        if not plan:
            raise FileNotFoundError("No AI Director plan found for this project")
        project = self.db.get_project(project_id)
        if not project:
            raise FileNotFoundError(f"Project '{project_id}' not found")

        pre = plan.get("pre_apply_timeline")
        if pre:
            restored = pre
        else:
            raw_tl = copy.deepcopy(project.get("timeline") or {})
            raw_tl["clips"] = [c for c in raw_tl.get("clips", []) if not str(c.get("id", "")).startswith("dir_")]
            restored = raw_tl

        self.db.update_project_timeline(
            project["id"],
            restored,
            list(project.get("undo_stack") or []),
            list(project.get("redo_stack") or []),
            status="draft",
        )
        plan["applied"] = False
        plan["status"] = "reverted"
        plan["updated_at"] = utc_now_iso()
        self.db.save_director_plan(plan)
        return {"reverted": True, "project_id": project_id, "plan_id": plan["id"], "timeline": restored}
