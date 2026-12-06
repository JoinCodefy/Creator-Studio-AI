from __future__ import annotations

import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout, get_ffmpeg_exe
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import TimelineClip, TimelineState, VoiceFxSettings, build_pro_director_tracks
from .ffmpeg_engine import build_voice_fx_filters
from .storage import probe_media

VOICE_PRESETS: Dict[str, Dict[str, Any]] = {
    "studio_podcast": {
        "enabled": True,
        "preset": "studio_podcast",
        "noise_reduction": 0.65,
        "echo_reduction": 0.4,
        "highpass_hz": 85,
        "eq_warmth_db": 2.2,
        "eq_presence_db": 2.6,
        "de_ess_strength": 0.45,
        "compression_ratio": 3.2,
        "limiter_db": -1.2,
        "breath_gate": 0.25,
        "loudness_lufs": -14.0,
    },
    "crisp_creator": {
        "enabled": True,
        "preset": "crisp_creator",
        "noise_reduction": 0.5,
        "echo_reduction": 0.25,
        "highpass_hz": 95,
        "eq_warmth_db": 1.0,
        "eq_presence_db": 3.5,
        "de_ess_strength": 0.55,
        "compression_ratio": 3.6,
        "limiter_db": -1.0,
        "breath_gate": 0.3,
        "loudness_lufs": -14.0,
    },
    "broadcast_warm": {
        "enabled": True,
        "preset": "broadcast_warm",
        "noise_reduction": 0.7,
        "echo_reduction": 0.5,
        "highpass_hz": 75,
        "eq_warmth_db": 3.2,
        "eq_presence_db": 1.8,
        "de_ess_strength": 0.4,
        "compression_ratio": 2.8,
        "limiter_db": -1.5,
        "breath_gate": 0.2,
        "loudness_lufs": -15.0,
    },
    "clean_minimal": {
        "enabled": True,
        "preset": "clean_minimal",
        "noise_reduction": 0.35,
        "echo_reduction": 0.15,
        "highpass_hz": 70,
        "eq_warmth_db": 0.5,
        "eq_presence_db": 1.0,
        "de_ess_strength": 0.2,
        "compression_ratio": 2.0,
        "limiter_db": -1.0,
        "breath_gate": 0.1,
        "loudness_lufs": -16.0,
    },
}


class VoiceStudioService:
    """Dedicated vocal post-production: NR, echo/de-ess/EQ/comp/limiter/loudnorm + real A/B preview & VO track sync."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()
        self.storage_root = self.db.db_path.parent.parent if db is not None else DEFAULT_STORAGE_ROOT

    def apply_voice_fx_to_project(self, project_id: str, settings: VoiceFxSettings) -> Dict[str, Any]:
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]
        tl.voice_fx = settings.model_dump()
        tl.noise_reduction = bool(settings.enabled and settings.noise_reduction > 0.1)
        tl.normalize_audio = bool(settings.enabled)
        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        self.db.update_project_timeline(project_id, tl.model_dump(), undo, [])
        return {"project_id": project_id, "voice_fx": tl.voice_fx, "timeline": tl.model_dump()}

    def render_ab_preview(
        self,
        video_id: str,
        settings: VoiceFxSettings,
        start_sec: float = 0.0,
        duration_sec: float = 8.0,
    ) -> Dict[str, Any]:
        """Extract genuine Before (raw WAV) & After (FFmpeg Voice FX processed WAV) snippets for A/B listening."""
        vid = self.db.get_video(video_id)
        if not vid:
            raise FileNotFoundError(f"Video '{video_id}' not found")
        src = Path(vid["file_path"])
        if not src.exists():
            raise FileNotFoundError(f"Source file missing: {src}")

        probe = probe_media(src)
        if not probe.get("has_audio", False):
            raise ValueError("Selected video has no audio stream to process.")

        paths = ensure_storage_layout(self.storage_root)
        out_dir = paths["Audio"] / "voice_preview"
        out_dir.mkdir(parents=True, exist_ok=True)
        uid = uuid.uuid4().hex[:8]
        before_wav = out_dir / f"{video_id}_{uid}_before.wav"
        after_wav = out_dir / f"{video_id}_{uid}_after.wav"

        clip_len = max(1.0, min(12.0, duration_sec, float(probe.get("duration") or duration_sec)))
        st = max(0.0, min(max(0.0, float(probe.get("duration") or 10.0) - clip_len), start_sec))
        ffmpeg = get_ffmpeg_exe()

        subprocess.run(
            [
                ffmpeg, "-y", "-ss", f"{st:.2f}", "-t", f"{clip_len:.2f}", "-i", str(src),
                "-vn", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(before_wav),
            ],
            check=True,
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        fx_filters = build_voice_fx_filters(settings.model_dump(), include_loudnorm=True)
        af_str = ",".join(fx_filters) if fx_filters else "anull"
        subprocess.run(
            [
                ffmpeg, "-y", "-i", str(before_wav),
                "-af", af_str,
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(after_wav),
            ],
            check=True,
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        return {
            "video_id": video_id,
            "start_sec": round(st, 2),
            "duration_sec": round(clip_len, 2),
            "before_url": f"/api/studio/voice/preview-file/{before_wav.name}",
            "after_url": f"/api/studio/voice/preview-file/{after_wav.name}",
            "before_path": str(before_wav),
            "after_path": str(after_wav),
            "filters_applied": fx_filters,
        }

    def attach_voiceover_to_project(
        self,
        project_id: str,
        vo_temp_path: Path,
        original_filename: str,
        timeline_start: float = 0.0,
        volume: float = 1.0,
    ) -> Dict[str, Any]:
        """Store uploaded/recorded voiceover safely and mount on a4_vo timeline track."""
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        paths = ensure_storage_layout(self.storage_root)
        vo_dir = paths["Audio"] / "voiceovers"
        vo_dir.mkdir(parents=True, exist_ok=True)
        ext = Path(original_filename).suffix.lower() or ".wav"
        dest = vo_dir / f"vo_{project_id}_{uuid.uuid4().hex[:6]}{ext}"
        shutil.copy2(vo_temp_path, dest)

        probe = probe_media(dest)
        dur = max(0.3, float(probe.get("duration") or 2.0))
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]

        track_ids = {t.id for t in tl.tracks}
        for pt in build_pro_director_tracks():
            if pt.id not in track_ids:
                tl.tracks.append(pt)

        clip = TimelineClip(
            id=f"vo_{uuid.uuid4().hex[:8]}",
            track_id="a4_vo",
            source_path=str(dest),
            label=f"Voiceover ({Path(original_filename).stem[:24]})",
            clip_type="voiceover",
            source_start=0.0,
            source_end=round(dur, 3),
            timeline_start=max(0.0, round(timeline_start, 3)),
            volume=max(0.0, min(2.0, volume)),
            audio_fx={"fade_in": 0.05, "fade_out": 0.12, "pan": 0.0, "duck_dialogue": False},
        )
        tl.clips.append(clip)
        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        self.db.update_project_timeline(project_id, tl.model_dump(), undo, [])
        return {"project_id": project_id, "clip": clip.model_dump(), "timeline": tl.model_dump()}
