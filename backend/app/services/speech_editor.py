from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..db.database import Database, get_db
from ..db.models import SpeechAnalyzeRequest, TimelineClip, TimelineState
from .ffmpeg_engine import detect_audio_clipping_and_silence
from .storage import probe_media
from .transcription import transcribe_video

FILLER_TOKENS = {
    "um", "umm", "uh", "uhh", "ah", "ahh", "er", "erm", "hmm",
    "basically", "actually", "literally", "like", "matlab", "yaar", "na",
}


class SpeechEditorService:
    """Word & sentence level pause/filler/repetition analyzer with non-destructive previewable cut application."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def analyze_dialogue(
        self,
        req: SpeechAnalyzeRequest,
        transcript_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        vid = self.db.get_video(req.video_id)
        if not vid:
            raise FileNotFoundError(f"Video '{req.video_id}' not found")
        vpath = Path(vid["file_path"])
        if not vpath.exists():
            raise FileNotFoundError(f"Video file missing: {vpath}")

        probe = probe_media(vpath)
        duration = max(0.5, float(probe.get("duration") or vid.get("duration") or 1.0))

        # Prefer supplied transcript override or cached transcript JSON when present
        tr_data: Optional[Dict[str, Any]] = transcript_override if transcript_override is not None else None
        if tr_data is None and vid.get("transcript_path") and Path(vid["transcript_path"]).exists():
            try:
                import json
                tr_data = json.loads(Path(vid["transcript_path"]).read_text(encoding="utf-8"))
            except Exception:
                tr_data = None
        if tr_data is None:
            tr_data = transcribe_video(
                vpath,
                model_size=req.whisper_model,
                language=None if req.transcript_language == "auto" else req.transcript_language,
            )

        segments = tr_data.get("segments", []) or []
        words: List[Dict[str, Any]] = []
        for s in segments:
            if s.get("words"):
                words.extend(s["words"])
            else:
                toks = str(s.get("text") or "").split()
                s0, s1 = float(s.get("start", 0)), float(s.get("end", 0))
                if toks and s1 > s0:
                    step = (s1 - s0) / len(toks)
                    for i, t in enumerate(toks):
                        words.append({"word": t, "start": round(s0 + i * step, 3), "end": round(s0 + (i + 1) * step, 3)})

        audio_stats = detect_audio_clipping_and_silence(vpath, duration)
        cuts: List[Dict[str, Any]] = []

        # 1. Pause & silence cuts (> min_pause_sec, retaining gentle natural breathing margin)
        breath_pad = round(0.14 * (1.15 - req.cut_sensitivity), 3)
        prev_end = 0.0
        for s in segments:
            st = float(s.get("start", 0.0))
            en = float(s.get("end", 0.0))
            gap = st - prev_end
            if gap >= req.min_pause_sec:
                c0 = round(prev_end + breath_pad, 3)
                c1 = round(st - breath_pad, 3)
                if c1 - c0 >= 0.25:
                    cuts.append({
                        "id": f"cut_{uuid.uuid4().hex[:8]}",
                        "kind": "long_pause",
                        "start": c0,
                        "end": c1,
                        "duration": round(c1 - c0, 2),
                        "text": f"[{gap:.1f}s silence/pause]",
                        "approved": True,
                        "reason": f"Gap {gap:.2f}s exceeds min pause {req.min_pause_sec}s while preserving {breath_pad:.2f}s natural breath",
                    })
            prev_end = max(prev_end, en)

        if duration - prev_end >= req.min_pause_sec:
            c0 = round(prev_end + breath_pad, 3)
            if duration - c0 >= 0.35:
                cuts.append({
                    "id": f"cut_{uuid.uuid4().hex[:8]}",
                    "kind": "tail_silence",
                    "start": c0,
                    "end": round(duration, 3),
                    "duration": round(duration - c0, 2),
                    "text": "[Tail silence]",
                    "approved": True,
                    "reason": "Trailing silence after final spoken word",
                })

        # 2. Filler word detection (only isolated word cues with clear duration >= 0.14s to avoid clipping real speech)
        if req.remove_fillers:
            for w in words:
                clean = re.sub(r"[^a-z]", "", str(w.get("word") or "").lower())
                ws = float(w.get("start", 0.0))
                we = float(w.get("end", 0.0))
                if clean in FILLER_TOKENS and (we - ws) >= 0.14:
                    cuts.append({
                        "id": f"cut_{uuid.uuid4().hex[:8]}",
                        "kind": "filler_word",
                        "start": round(ws, 3),
                        "end": round(we, 3),
                        "duration": round(we - ws, 2),
                        "text": str(w.get("word") or clean),
                        "approved": req.cut_sensitivity >= 0.55,
                        "reason": f"Isolated filler word '{clean}' detected cleanly at word level",
                    })

        # 3. Repeated phrase detection between consecutive transcript segments
        if req.remove_repetitions and len(segments) >= 2:
            for prev_s, cur_s in zip(segments, segments[1:]):
                p_toks = re.findall(r"[a-z0-9]+", str(prev_s.get("text") or "").lower())
                c_toks = re.findall(r"[a-z0-9]+", str(cur_s.get("text") or "").lower())
                if len(p_toks) >= 2 and len(c_toks) >= 2:
                    inter = len(set(p_toks) & set(c_toks))
                    sim = inter / max(len(set(p_toks) | set(c_toks)), 1)
                    if sim >= 0.72 and (float(cur_s["start"]) - float(prev_s["end"])) < 2.5:
                        cuts.append({
                            "id": f"cut_{uuid.uuid4().hex[:8]}",
                            "kind": "repeated_phrase",
                            "start": round(float(prev_s["start"]), 3),
                            "end": round(float(prev_s["end"]), 3),
                            "duration": round(float(prev_s["end"]) - float(prev_s["start"]), 2),
                            "text": str(prev_s.get("text") or "")[:70],
                            "approved": False,  # Preview required before deleting repeated phrase!
                            "reason": f"Repeated phrase retake ({int(sim * 100)}% similarity with next line) — preview before cutting",
                        })

        cuts.sort(key=lambda c: c["start"])
        # Merge any overlapping cuts safely
        merged_cuts: List[Dict[str, Any]] = []
        for c in cuts:
            if merged_cuts and c["start"] < merged_cuts[-1]["end"] + 0.08:
                merged_cuts[-1]["end"] = max(merged_cuts[-1]["end"], c["end"])
                merged_cuts[-1]["duration"] = round(merged_cuts[-1]["end"] - merged_cuts[-1]["start"], 2)
                merged_cuts[-1]["text"] += f" + {c['text']}"
            else:
                merged_cuts.append(c)

        # Compute resulting kept clips cleanly for preview
        keep_segments: List[Dict[str, float]] = []
        cursor = 0.0
        for c in merged_cuts:
            if c["start"] - cursor >= 0.25:
                keep_segments.append({"start": round(cursor, 3), "end": round(c["start"], 3)})
            cursor = max(cursor, c["end"])
        if duration - cursor >= 0.25:
            keep_segments.append({"start": round(cursor, 3), "end": round(duration, 3)})

        saved_sec = round(sum(c["duration"] for c in merged_cuts if c["approved"]), 2)
        return {
            "video_id": req.video_id,
            "project_id": req.project_id,
            "original_duration": round(duration, 2),
            "estimated_final_duration": round(max(0.5, duration - saved_sec), 2),
            "time_saved_sec": saved_sec,
            "cuts": merged_cuts,
            "keep_segments": keep_segments,
            "silence_ratio": audio_stats.get("silence_ratio", 0.0),
            "words_count": len(words),
            "segments": segments,
        }

    def apply_speech_cuts(
        self,
        project_id: str,
        analysis_cuts: List[Dict[str, Any]],
        approved_cut_ids: Optional[List[str]] = None,
        add_jump_cut_zoom: bool = True,
    ) -> Dict[str, Any]:
        """Compile approved dialogue cuts non-destructively onto v1 with alternating subtle zoom to mask jump cuts + Undo snapshot."""
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        src_vid = self.db.get_video(proj.get("source_video_id") or "")
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]

        src_path = src_vid["file_path"] if src_vid else (tl.clips[0].source_path if tl.clips else "")
        vid_id = src_vid["id"] if src_vid else (tl.clips[0].video_id if tl.clips else None)
        if not src_path:
            raise ValueError("Project has no source video to cut")

        total_dur = float((src_vid or {}).get("duration") or sum(c.duration for c in tl.clips if c.track_id == "v1") or 10.0)
        selected_ids = set(approved_cut_ids) if approved_cut_ids is not None else {c["id"] for c in analysis_cuts if c.get("approved", True)}
        active_cuts = sorted([c for c in analysis_cuts if c["id"] in selected_ids], key=lambda x: x["start"])

        new_v1: List[TimelineClip] = []
        cursor = 0.0
        tl_clock = 0.0
        idx = 0
        for c in active_cuts:
            c0 = max(cursor, float(c["start"]))
            c1 = max(c0, float(c["end"]))
            if c0 - cursor >= 0.3:
                dur = round(c0 - cursor, 3)
                new_v1.append(
                    TimelineClip(
                        id=f"sp_{idx}_{uuid.uuid4().hex[:5]}",
                        track_id="v1",
                        source_path=src_path,
                        video_id=vid_id,
                        label=f"Speech {idx + 1}",
                        clip_type="video",
                        source_start=round(cursor, 3),
                        source_end=round(c0, 3),
                        timeline_start=round(tl_clock, 3),
                        zoom_effect=("subtle" if (add_jump_cut_zoom and idx % 2 == 1) else "none"),
                    )
                )
                tl_clock += dur
                idx += 1
            cursor = max(cursor, c1)

        if total_dur - cursor >= 0.3:
            new_v1.append(
                TimelineClip(
                    id=f"sp_{idx}_{uuid.uuid4().hex[:5]}",
                    track_id="v1",
                    source_path=src_path,
                    video_id=vid_id,
                    label=f"Speech {idx + 1}",
                    clip_type="video",
                    source_start=round(cursor, 3),
                    source_end=round(total_dur, 3),
                    timeline_start=round(tl_clock, 3),
                    zoom_effect=("subtle" if (add_jump_cut_zoom and idx % 2 == 1) else "none"),
                )
            )
            tl_clock += total_dur - cursor

        if not new_v1:
            raise ValueError("Remaining speech clips would be empty; reduce cut aggressiveness.")

        # Preserve all non-v1 overlay/audio/subtitle clips cleanly
        other_clips = [c for c in tl.clips if c.track_id != "v1"]
        tl.clips = new_v1 + other_clips
        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        self.db.update_project_timeline(project_id, tl.model_dump(), undo, [])
        return {
            "project_id": project_id,
            "v1_clips_count": len(new_v1),
            "new_duration_sec": round(tl_clock, 2),
            "timeline": tl.model_dump(),
        }
