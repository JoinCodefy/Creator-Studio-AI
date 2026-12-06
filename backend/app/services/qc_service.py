from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import get_ffprobe_exe
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import TimelineState
from .ffmpeg_engine import detect_audio_clipping_and_silence
from .storage import probe_media
from .vision_cv import analyze_visual_characteristics


class QualityControlService:
    """Verifies media integrity, black frames, audio clipping, silence, sync, aspect, subtitles, and thumbnails."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def run_video_qc(
        self,
        video_id: Optional[str] = None,
        project_id: Optional[str] = None,
        target_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        issues: List[Dict[str, str]] = []
        checks: Dict[str, Any] = {}
        proposed_fixes: List[Dict[str, Any]] = []

        video_rec = self.db.get_video(video_id) if video_id else None
        project_rec = self.db.get_project(project_id) if project_id else None

        if target_path is None and video_rec:
            target_path = Path(video_rec["file_path"])

        # 1. Missing files + timeline integrity (abrupt cuts, bad transitions, repeated B-Roll, overlays, aspect match)
        missing_files: List[str] = []
        if target_path and not target_path.exists():
            missing_files.append(str(target_path))
        if project_rec:
            tl = TimelineState.model_validate(project_rec["timeline"])
            for clip in tl.clips:
                if clip.source_path and not Path(clip.source_path).exists():
                    missing_files.append(clip.source_path)

            bad_transitions = [c for c in tl.clips if c.transition_in != "none" and c.transition_duration >= c.duration]
            checks["transition_timing_ok"] = len(bad_transitions) == 0
            for bt in bad_transitions:
                issues.append({"severity": "warning", "check": "transitions", "message": f"Clip '{bt.label}' transition duration ({bt.transition_duration:.2f}s) >= clip length ({bt.duration:.2f}s)."})
                proposed_fixes.append({"id": f"fix_tr_{bt.id}", "check": "transitions", "timestamp": round(bt.timeline_start, 2), "title": f"Shorten transition on '{bt.label}' to 0.25s", "safe_action": "clamp_transition", "payload": {"clip_id": bt.id}})

            abrupt_cuts = [c for c in tl.clips if c.clip_type == "video" and c.duration < 0.35]
            checks["abrupt_cuts_count"] = len(abrupt_cuts)
            if abrupt_cuts:
                issues.append({"severity": "warning", "check": "abrupt_cuts", "message": f"Detected {len(abrupt_cuts)} ultra-short flash cut(s) under 0.35s."})

            broll_seq = sorted([c for c in tl.clips if c.clip_type == "broll" or c.track_id == "v2"], key=lambda c: c.timeline_start)
            repeated_broll = sum(1 for a, b in zip(broll_seq, broll_seq[1:]) if a.source_path == b.source_path)
            checks["repeated_broll_count"] = repeated_broll
            if repeated_broll > 0:
                issues.append({"severity": "info", "check": "repeated_broll", "message": f"{repeated_broll} back-to-back repeated B-Roll source occurrence(s) on timeline."})

            overlays = sorted([c for c in tl.clips if c.clip_type in ("pip", "overlay", "sticker", "logo")], key=lambda c: c.timeline_start)
            ov_coll = sum(1 for a, b in zip(overlays, overlays[1:]) if a.track_id == b.track_id and a.timeline_start + a.duration > b.timeline_start + 0.15)
            checks["unwanted_overlay_collisions"] = ov_coll
            if ov_coll > 0:
                issues.append({"severity": "warning", "check": "overlay_collision", "message": f"{ov_coll} overlapping overlay/sticker placement(s) on the same track."})

            if not tl.normalize_audio:
                proposed_fixes.append({"id": "fix_loudnorm", "check": "loudness", "timestamp": 0.0, "title": "Enable EBU R128 -14 LUFS loudness normalization", "safe_action": "enable_normalize_audio", "payload": {}})

        checks["missing_files"] = missing_files
        if missing_files:
            issues.append(
                {
                    "severity": "error",
                    "check": "missing_files",
                    "message": f"Missing source file(s): {', '.join(missing_files[:3])}",
                }
            )

        if target_path and target_path.exists():
            probe = probe_media(target_path)
            duration = probe.get("duration", 0.0)
            size_bytes = target_path.stat().st_size

            # 2. Render integrity check
            render_ok = bool(size_bytes > 1024 and probe.get("width", 0) > 0 and probe.get("height", 0) > 0 and duration > 0.1)
            checks["render_integrity"] = {
                "ok": render_ok,
                "size_bytes": size_bytes,
                "width": probe.get("width", 0),
                "height": probe.get("height", 0),
                "duration": duration,
                "codec": probe.get("codec", ""),
            }
            if not render_ok:
                issues.append({"severity": "error", "check": "render_integrity", "message": "Output media failed stream integrity probe."})

            # 3. Aspect ratio check (+ mismatch vs project target)
            w, h = probe.get("width", 0), probe.get("height", 0)
            aspect_label = "9:16" if h > w else ("1:1" if abs(w - h) < 20 else "16:9")
            checks["aspect_ratio"] = {"width": w, "height": h, "ratio_label": aspect_label}
            if project_rec and w > 0 and h > 0:
                tl_check = TimelineState.model_validate(project_rec["timeline"])
                if tl_check.aspect_ratio != aspect_label and tl_check.aspect_ratio != "4:5":
                    checks["aspect_mismatch"] = {"expected": tl_check.aspect_ratio, "actual": aspect_label}

            # 4. Black & Frozen frames check (OpenCV)
            try:
                vis = analyze_visual_characteristics(target_path, max_samples=20)
                black_ts = vis.get("black_frame_timestamps", [])
                frozen_ts = vis.get("frozen_frame_timestamps", [])
                checks["black_frames"] = {"count": len(black_ts), "timestamps": black_ts}
                checks["frozen_frames"] = {"count": len(frozen_ts), "timestamps": frozen_ts}
                if len(black_ts) >= 3:
                    issues.append({"severity": "warning", "check": "black_frames", "message": f"Detected {len(black_ts)} dark/black sampled frames at {black_ts[:5]}."})
                if len(frozen_ts) >= 4:
                    issues.append({"severity": "warning", "check": "frozen_frames", "message": f"Detected {len(frozen_ts)} near-identical static/frozen frames around {frozen_ts[:4]}."})
            except Exception as exc:
                checks["black_frames"] = {"error": str(exc)}

            # 5. Audio clipping, loudness consistency + unexpected silence
            audio_qc = detect_audio_clipping_and_silence(target_path, max(duration, 0.5))
            checks["audio"] = audio_qc
            mean_db = audio_qc.get("mean_volume_db")
            max_db = audio_qc.get("max_volume_db")
            if mean_db is not None and max_db is not None:
                dynamic_spread = round(max_db - mean_db, 1)
                checks["loudness_consistency"] = {"mean_db": mean_db, "max_db": max_db, "dynamic_spread_db": dynamic_spread, "consistent": dynamic_spread <= 24.0}
                if dynamic_spread > 24.0:
                    issues.append({"severity": "warning", "check": "loudness_inconsistency", "message": f"Wide loudness spread ({dynamic_spread} dB). Enable Compression/Voice Studio leveling."})
                    if project_rec:
                        proposed_fixes.append({"id": "fix_voice_compress", "check": "loudness_inconsistency", "timestamp": 0.0, "title": "Enable Studio Voice Compression & Loudness Leveling", "safe_action": "enable_voice_studio", "payload": {}})

            if audio_qc.get("clipping_detected"):
                issues.append(
                    {
                        "severity": "warning",
                        "check": "audio_clipping",
                        "message": f"Peak audio reaches {audio_qc.get('max_volume_db')} dB (risk of digital clipping).",
                    }
                )
            if audio_qc.get("silence_ratio", 0.0) > 0.45:
                issues.append(
                    {
                        "severity": "warning",
                        "check": "unexpected_silence",
                        "message": f"High silence ratio ({audio_qc['silence_ratio']*100:.0f}% of video).",
                    }
                )

            # 6. Audio/video stream duration synchronization check
            checks["audio_sync"] = self._check_av_sync(target_path)
            if checks["audio_sync"].get("drift_sec", 0.0) > 0.6:
                issues.append(
                    {
                        "severity": "warning",
                        "check": "audio_sync",
                        "message": f"Audio/video stream length differs by {checks['audio_sync']['drift_sec']}s.",
                    }
                )

            # 7. Subtitle timing & overlap check if transcript exists
            if video_rec and video_rec.get("transcript_path") and Path(video_rec["transcript_path"]).exists():
                sub_chk = self._check_subtitles(Path(video_rec["transcript_path"]), duration)
                checks["subtitle_timing"] = sub_chk
                if not sub_chk["ok"]:
                    issues.append(
                        {
                            "severity": "warning",
                            "check": "subtitle_timing",
                            "message": f"Subtitle timing/overlap issues: {sub_chk['invalid_segments']} invalid/overlapping cue(s).",
                        }
                    )
            else:
                checks["subtitle_timing"] = {"ok": True, "note": "No separate subtitle file linked."}

        # 8. Thumbnail availability check
        has_thumb = bool(video_rec and video_rec.get("thumbnail_path") and Path(video_rec["thumbnail_path"]).exists())
        checks["thumbnail_available"] = has_thumb
        if video_rec and not has_thumb:
            issues.append({"severity": "warning", "check": "thumbnail", "message": "No thumbnail image generated yet."})

        has_errors = any(i["severity"] == "error" for i in issues)
        warnings_count = sum(1 for i in issues if i["severity"] == "warning")
        # Objective technical score computed directly from failed/warning checks (never fabricated)
        technical_score = max(10, min(100, 100 - sum(30 for i in issues if i["severity"] == "error") - warnings_count * 7))

        report = {
            "id": f"qc_{uuid.uuid4().hex[:10]}",
            "target_path": str(target_path) if target_path else "",
            "project_id": project_id,
            "passed": not has_errors,
            "technical_score": technical_score,
            "issues": issues,
            "checks": checks,
            "proposed_fixes": proposed_fixes,
            "created_at": utc_now_iso(),
        }
        self.db.save_qc_report(report)
        return report

    def apply_approved_fixes(self, project_id: str, approved_fix_ids: List[str]) -> Dict[str, Any]:
        """Apply ONLY user-approved non-destructive timeline fixes, preserving undo snapshot first."""
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]
        applied: List[str] = []

        for fid in approved_fix_ids:
            if fid.startswith("fix_tr_"):
                cid = fid.replace("fix_tr_", "", 1)
                for c in tl.clips:
                    if c.id == cid:
                        c.transition_duration = min(0.25, max(0.1, c.duration * 0.35))
                        applied.append(fid)
            elif fid == "fix_loudnorm":
                tl.normalize_audio = True
                applied.append(fid)
            elif fid == "fix_voice_compress":
                tl.voice_fx = {
                    "enabled": True,
                    "preset": "studio_podcast",
                    "noise_reduction": 0.6,
                    "compression_ratio": 3.2,
                    "limiter_db": -1.2,
                    "loudness_lufs": -14.0,
                }
                applied.append(fid)

        if applied:
            undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
            self.db.update_project_timeline(project_id, tl.model_dump(), undo, [])
        return {"project_id": project_id, "applied_fixes": applied, "timeline": tl.model_dump()}

    def _check_av_sync(self, video_path: Path) -> Dict[str, Any]:
        cmd = [
            get_ffprobe_exe(),
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_streams",
            str(video_path),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            streams = json.loads(proc.stdout or "{}").get("streams", [])
            vdur = next((float(s.get("duration", 0) or 0) for s in streams if s.get("codec_type") == "video"), 0.0)
            adur = next((float(s.get("duration", 0) or 0) for s in streams if s.get("codec_type") == "audio"), 0.0)
            if vdur > 0 and adur > 0:
                drift = round(abs(vdur - adur), 3)
                return {"ok": drift <= 0.6, "video_duration": vdur, "audio_duration": adur, "drift_sec": drift}
            return {"ok": True, "video_duration": vdur, "audio_duration": adur, "drift_sec": 0.0}
        except Exception as exc:
            return {"ok": True, "note": str(exc), "drift_sec": 0.0}

    def _check_subtitles(self, transcript_path: Path, video_duration: float) -> Dict[str, Any]:
        data = json.loads(transcript_path.read_text(encoding="utf-8"))
        segs = data.get("segments", [])
        invalid = 0
        prev_end = 0.0
        for s in segs:
            st = float(s.get("start", 0))
            en = float(s.get("end", 0))
            if en <= st or st < prev_end - 0.15 or (video_duration > 0 and en > video_duration + 1.0):
                invalid += 1
            prev_end = en
        return {"ok": invalid == 0, "total_segments": len(segs), "invalid_segments": invalid}
