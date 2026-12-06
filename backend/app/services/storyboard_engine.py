from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import TimelineClip, TimelineState
from .ffmpeg_engine import extract_preview_frame
from .scene_service import detect_scenes
from .storage import probe_media
from .transcription import transcribe_video


class StoryboardService:
    """AI Storyboard & Story Flow: scene thumbnails, transcript mapping, roles, gaps, repetition & safe reordering."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()
        self.storage_root = self.db.db_path.parent.parent if db is not None else DEFAULT_STORAGE_ROOT

    def build_storyboard(
        self,
        project_id: str,
        video_id: str,
        whisper_model: str = "base",
        start_sec: Optional[float] = None,
        end_sec: Optional[float] = None,
        transcript_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        vid = self.db.get_video(video_id)
        if not vid:
            raise FileNotFoundError(f"Video '{video_id}' not found")
        vpath = Path(vid["file_path"])
        if not vpath.exists():
            raise FileNotFoundError(f"Video missing on disk: {vpath}")

        probe = probe_media(vpath)
        duration = max(0.5, float(probe.get("duration") or vid.get("duration") or 1.0))
        scenes = detect_scenes(vpath, threshold=27.0, min_scene_len_sec=1.5)
        if start_sec is not None and end_sec is not None and end_sec > start_sec:
            win_scenes = []
            for sc in scenes:
                s0 = max(float(start_sec), float(sc["start"]))
                s1 = min(float(end_sec), float(sc["end"]))
                if s1 - s0 >= 0.4:
                    win_scenes.append({**sc, "start": round(s0, 3), "end": round(s1, 3), "duration": round(s1 - s0, 3)})
            if win_scenes:
                scenes = win_scenes

        tr_data: Dict[str, Any] = {"segments": [], "text": ""}
        if transcript_override is not None:
            tr_data = transcript_override
        elif vid.get("transcript_path") and Path(vid["transcript_path"]).exists():
            try:
                import json
                tr_data = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8"))
            except Exception:
                tr_data = {"segments": [], "text": ""}
        elif probe.get("has_audio", True):
            try:
                tr_data = transcribe_video(
                    vpath,
                    model_size=whisper_model,
                    clip_start=start_sec,
                    clip_end=end_sec,
                )
            except Exception:
                tr_data = {"segments": [], "text": ""}

        segments = tr_data.get("segments", []) or []
        paths = ensure_storage_layout(self.storage_root)
        thumb_dir = paths["Thumbnails"] / f"sb_{project_id}"
        thumb_dir.mkdir(parents=True, exist_ok=True)

        hook_kw = {"secret", "mistake", "warning", "stop", "why", "how", "biggest", "never", "best", "galti"}
        cta_kw = {"subscribe", "follow", "comment", "like", "link", "check", "share"}
        seen_signatures: List[set[str]] = []
        storyboard_scenes: List[Dict[str, Any]] = []
        missing_context_alerts: List[str] = []

        for idx, sc in enumerate(scenes):
            s0 = float(sc["start"])
            s1 = float(sc["end"])
            mid = round((s0 + s1) * 0.5, 2)
            sid = str(sc.get("scene_id") or f"scene_{idx + 1:02d}")
            thumb_file = thumb_dir / f"{sid}.jpg"
            try:
                extract_preview_frame(vpath, thumb_file, at_sec=mid, target_w=384, target_h=216)
            except Exception:
                pass

            mapped_lines = [
                str(seg.get("text") or "").strip()
                for seg in segments
                if min(float(seg.get("end", 0)), s1) > max(float(seg.get("start", 0)), s0)
            ]
            txt = " ".join(mapped_lines).strip()
            toks = set(re.findall(r"[a-z0-9]{3,}", txt.lower()))

            is_repeated = any(
                (len(toks & prev) / max(len(toks | prev), 1)) >= 0.7
                for prev in seen_signatures
                if len(toks) >= 4
            )
            if len(toks) >= 3:
                seen_signatures.append(toks)

            if idx == 0 or (toks & hook_kw and s0 < duration * 0.25):
                role = "hook"
            elif idx == len(scenes) - 1 and (toks & cta_kw or s0 > duration * 0.75):
                role = "cta"
            elif any(ch.isdigit() for ch in txt) or "percent" in toks or "step" in toks:
                role = "key_point"
            elif not txt and (s1 - s0) >= 2.0:
                role = "visual_pause"
                missing_context_alerts.append(f"{sid} ({s0:.1f}s-{s1:.1f}s) lacks dialogue — ideal for B-Roll, title card, or tightening.")
            else:
                role = "narrative"

            broll_hint = sorted(list(toks - hook_kw - cta_kw))[:3]
            storyboard_scenes.append({
                "scene_id": sid,
                "index": idx,
                "start": round(s0, 2),
                "end": round(s1, 2),
                "duration": round(s1 - s0, 2),
                "role": role,
                "transcript": txt,
                "repeated_content": is_repeated,
                "broll_suggestions": broll_hint,
                "thumbnail_path": str(thumb_file) if thumb_file.exists() else "",
                "thumbnail_url": f"/api/studio/storyboard/thumb/{project_id}/{thumb_file.name}" if thumb_file.exists() else "",
            })

        # Safe hook recommendation (never move middle dependent explanation before setup automatically; only promote hook if marked)
        suggested_order = [s["scene_id"] for s in storyboard_scenes]
        hook_candidates = [s for s in storyboard_scenes if s["role"] == "hook" and s["index"] > 0 and s["duration"] <= 8.0]
        intro_suggestion = (
            f"Strong hook moment detected at {hook_candidates[0]['start']:.1f}s: '{hook_candidates[0]['transcript'][:60]}'"
            if hook_candidates
            else "Open with crisp 2s hook title overlay + subtle zoom on Scene 1."
        )

        storyboard = {
            "project_id": project_id,
            "video_id": video_id,
            "duration": round(duration, 2),
            "scene_count": len(storyboard_scenes),
            "scenes": storyboard_scenes,
            "current_order": suggested_order,
            "missing_context_alerts": missing_context_alerts,
            "intro_suggestion": intro_suggestion,
            "outro_suggestion": "Place branded CTA card & Subscribe badge on the final scene.",
            "updated_at": utc_now_iso(),
        }
        return storyboard

    def apply_scene_order_to_timeline(
        self,
        project_id: str,
        storyboard_scenes: List[Dict[str, Any]],
        ordered_scene_ids: List[str],
    ) -> Dict[str, Any]:
        """Compile user's reordered storyboard scene list into clean non-destructive v1 timeline clips."""
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        src_vid = self.db.get_video(proj.get("source_video_id") or "")
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]

        src_path = src_vid["file_path"] if src_vid else (tl.clips[0].source_path if tl.clips else "")
        vid_id = src_vid["id"] if src_vid else (tl.clips[0].video_id if tl.clips else None)
        by_id = {s["scene_id"]: s for s in storyboard_scenes}

        reordered: List[TimelineClip] = []
        clock = 0.0
        for idx, sid in enumerate(ordered_scene_ids):
            sc = by_id.get(sid)
            if not sc:
                continue
            s0 = float(sc["start"])
            s1 = float(sc["end"])
            dur = max(0.25, s1 - s0)
            reordered.append(
                TimelineClip(
                    id=f"sb_{sid}_{uuid.uuid4().hex[:5]}",
                    track_id="v1",
                    source_path=src_path,
                    video_id=vid_id,
                    label=f"{sc['role'].upper()}: {sid}",
                    clip_type="video",
                    source_start=round(s0, 3),
                    source_end=round(s1, 3),
                    timeline_start=round(clock, 3),
                    transition_in=("crossfade" if idx > 0 else "none"),
                    transition_duration=0.25 if idx > 0 else 0.0,
                )
            )
            clock += dur

        if not reordered:
            raise ValueError("No valid storyboard scenes in ordered_scene_ids")

        other = [c for c in tl.clips if c.track_id != "v1"]
        tl.clips = reordered + other
        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        self.db.update_project_timeline(project_id, tl.model_dump(), undo, [])
        return {"project_id": project_id, "scene_count": len(reordered), "total_duration": round(clock, 2), "timeline": tl.model_dump()}
