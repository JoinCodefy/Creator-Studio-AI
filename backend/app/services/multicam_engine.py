from __future__ import annotations

import tempfile
import uuid
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from ..db.database import Database, get_db, utc_now_iso
from ..db.models import TimelineClip, TimelineTrack, TimelineState
from .ffmpeg_engine import extract_audio_wav
from .storage import probe_media
from .vision_cv import _create_yunet, _haar_cascade, detect_faces_in_frame


def _extract_energy_envelope(video_path: Path, hop_hz: int = 50) -> tuple[np.ndarray, float]:
    """Compute 50Hz RMS audio amplitude envelope via FFmpeg WAV extraction."""
    with tempfile.TemporaryDirectory(prefix="mc_aud_") as td:
        wav = Path(td) / "cam.wav"
        extract_audio_wav(video_path, wav, sample_rate=8000)
        with wave.open(str(wav), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
            sr = wf.getframerate() or 8000
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        hop = max(1, int(sr // hop_hz))
        n = len(pcm) // hop
        if n < 5:
            return np.zeros(50, dtype=np.float32), 0.0
        env = np.sqrt(np.mean(pcm[: n * hop].reshape(n, hop) ** 2, axis=1))
        return env, float(len(pcm) / sr)


def _fft_cross_correlation_offset(master_env: np.ndarray, cam_env: np.ndarray, hop_hz: int = 50) -> tuple[float, float]:
    """Return (offset_sec, correlation_confidence) aligning cam_env to master_env."""
    m = master_env - np.mean(master_env)
    c = cam_env - np.mean(cam_env)
    m_std = float(np.std(m))
    c_std = float(np.std(c))
    if m_std < 1e-5 or c_std < 1e-5:
        return 0.0, 0.25

    n = int(2 ** np.ceil(np.log2(len(m) + len(c))))
    M = np.fft.rfft(m, n=n)
    C = np.fft.rfft(c, n=n)
    cc = np.fft.irfft(M * np.conj(C), n=n)
    # Shift circular correlation to center (-len(c)..+len(m))
    max_shift = min(len(m) // 2, hop_hz * 15)
    idx_pos = np.arange(0, max_shift + 1)
    idx_neg = np.arange(n - max_shift, n)
    cand_indices = np.concatenate([idx_neg, idx_pos])
    peak_i = int(cand_indices[int(np.argmax(cc[cand_indices]))])
    lag_samples = peak_i if peak_i <= max_shift else (peak_i - n)
    offset_sec = round(float(lag_samples / hop_hz), 3)

    peak_val = float(cc[peak_i])
    denom = max(1e-6, m_std * c_std * min(len(m), len(c)))
    conf = round(max(0.15, min(0.99, peak_val / denom)), 3)
    return offset_sec, conf


class MultiCamService:
    """Multi-camera audio FFT sync, speaker/face activity angle selection, and multi-track editing timeline builder."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def analyze_cameras(
        self,
        project_id: str,
        camera_video_ids: List[str],
        min_switch_sec: float = 4.5,
    ) -> Dict[str, Any]:
        if len(camera_video_ids) < 2:
            raise ValueError("Select at least 2 camera recordings for multi-cam sync.")

        cams: List[Dict[str, Any]] = []
        envs: List[np.ndarray] = []
        for idx, vid_id in enumerate(camera_video_ids):
            rec = self.db.get_video(vid_id)
            if not rec:
                raise FileNotFoundError(f"Camera video '{vid_id}' not found")
            vp = Path(rec["file_path"])
            if not vp.exists():
                raise FileNotFoundError(f"Camera file missing: {vp}")
            probe = probe_media(vp)
            env, _ = _extract_energy_envelope(vp) if probe.get("has_audio", True) else (np.zeros(100, dtype=np.float32), 0.0)
            envs.append(env)
            cams.append({
                "cam_index": idx + 1,
                "cam_label": f"Cam {idx + 1}",
                "video_id": vid_id,
                "title": rec["title"],
                "file_path": rec["file_path"],
                "duration": round(float(probe.get("duration") or rec.get("duration") or 0.0), 2),
                "has_audio": bool(probe.get("has_audio")),
                "offset_sec": 0.0,
                "sync_confidence": 1.0 if idx == 0 else 0.0,
            })

        # Compute real FFT audio offset relative to Camera 1 (master)
        master_env = envs[0]
        for idx in range(1, len(cams)):
            off, conf = _fft_cross_correlation_offset(master_env, envs[idx])
            cams[idx]["offset_sec"] = off
            cams[idx]["sync_confidence"] = conf

        # Sample face area/presence per camera across windows to pick natural active angle without excessive switching
        master_dur = max(2.0, float(cams[0]["duration"]))
        win_sec = max(3.5, float(min_switch_sec))
        num_windows = max(1, int(master_dur // win_sec))
        face_scores: Dict[int, List[float]] = {idx: [] for idx in range(len(cams))}

        for c_idx, cam in enumerate(cams):
            cap = cv2.VideoCapture(str(cam["file_path"]))
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 360)
            dw = min(w, 480)
            dh = max(64, int(round(h * (dw / max(w, 1)))))
            yunet = _create_yunet(dw, dh)
            haar = _haar_cascade()
            try:
                for wi in range(num_windows):
                    ts = wi * win_sec + win_sec * 0.5 + float(cam["offset_sec"])
                    if ts < 0 or ts > cam["duration"]:
                        face_scores[c_idx].append(0.0)
                        continue
                    cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
                    ok, fr = cap.read()
                    if not ok or fr is None:
                        face_scores[c_idx].append(0.0)
                        continue
                    small = cv2.resize(fr, (dw, dh))
                    faces = detect_faces_in_frame(small, yunet=yunet, haar=haar)
                    area = max([f[2] * f[3] for f in faces], default=0) / max(dw * dh, 1)
                    face_scores[c_idx].append(round(float(area), 4))
            finally:
                cap.release()

        # Build conservative switch plan (never ping-pong rapidly!)
        switches: List[Dict[str, Any]] = []
        last_cam = 0
        for wi in range(num_windows):
            t0 = round(wi * win_sec, 2)
            t1 = round(master_dur if wi == num_windows - 1 else (wi + 1) * win_sec, 2)
            # Pick camera with strongest face prominence, defaulting to alternating cadence if tied
            best_c = max(range(len(cams)), key=lambda ci: (face_scores[ci][wi] if wi < len(face_scores[ci]) else 0.0) + (0.015 if ci != last_cam else 0.0))
            if wi > 0 and face_scores[best_c][wi] == 0.0 and face_scores[last_cam][wi] == 0.0:
                best_c = (last_cam + 1) % len(cams) if (wi % 2 == 0) else last_cam
            last_cam = best_c
            switches.append({
                "id": f"sw_{wi + 1:02d}",
                "start": t0,
                "end": t1,
                "cam_index": best_c + 1,
                "video_id": cams[best_c]["video_id"],
                "cam_label": cams[best_c]["cam_label"],
                "reason": f"Selected {cams[best_c]['cam_label']} (face framing score {face_scores[best_c][wi]:.3f})",
            })

        return {
            "project_id": project_id,
            "master_duration": master_dur,
            "min_switch_sec": win_sec,
            "cameras": cams,
            "switches": switches,
            "updated_at": utc_now_iso(),
        }

    def apply_multicam_to_timeline(
        self,
        project_id: str,
        cameras: List[Dict[str, Any]],
        switches: List[Dict[str, Any]],
        manual_offsets_sec: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        proj = self.db.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"Project '{project_id}' not found")
        tl = TimelineState.model_validate(proj["timeline"])
        old_tl = proj["timeline"]

        cam_by_vid = {c["video_id"]: c for c in cameras}
        offsets = manual_offsets_sec or {}

        # Compile switched multi-cam cuts on v1 with smooth sync offset preserved per camera!
        v1_cuts: List[TimelineClip] = []
        for idx, sw in enumerate(switches):
            vid_id = sw["video_id"]
            cam = cam_by_vid.get(vid_id)
            if not cam:
                continue
            off = float(offsets.get(vid_id, cam.get("offset_sec", 0.0)))
            t0 = float(sw["start"])
            t1 = float(sw["end"])
            s0 = max(0.0, t0 + off)
            s1 = min(float(cam["duration"]), max(s0 + 0.25, t1 + off))
            if s1 - s0 < 0.25:
                continue
            v1_cuts.append(
                TimelineClip(
                    id=f"mc_{idx + 1}_{uuid.uuid4().hex[:5]}",
                    track_id="v1",
                    source_path=cam["file_path"],
                    video_id=vid_id,
                    label=f"{cam['cam_label']}: {cam['title'][:18]}",
                    clip_type="video",
                    source_start=round(s0, 3),
                    source_end=round(s1, 3),
                    timeline_start=round(t0, 3),
                    transition_in="none",
                )
            )

        # Ensure synced master audio from Cam 1 stays continuous on a1 if multi-cam switched cameras have different mics
        track_ids = {t.id for t in tl.tracks}
        for ci in range(2, len(cameras) + 1):
            tid = f"v_cam{ci}"
            if tid not in track_ids:
                tl.tracks.append(TimelineTrack(id=tid, name=f"Cam {ci} Angle (Sync)", kind="video", muted=True))

        if v1_cuts:
            other = [c for c in tl.clips if c.track_id != "v1"]
            tl.clips = v1_cuts + other

        undo = (list(proj.get("undo_stack") or []) + [old_tl])[-25:]
        self.db.update_project_timeline(project_id, tl.model_dump(), undo, [])
        return {"project_id": project_id, "cuts_applied": len(v1_cuts), "timeline": tl.model_dump()}
