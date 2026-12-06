from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from ..config import YUNET_MODEL_PATH


def _create_yunet(width: int, height: int) -> Optional[Any]:
    if not YUNET_MODEL_PATH.exists():
        return None
    try:
        return cv2.FaceDetectorYN.create(str(YUNET_MODEL_PATH), "", (width, height), 0.72, 0.3, 50)
    except Exception:
        return None


def _haar_cascade() -> Optional[cv2.CascadeClassifier]:
    try:
        xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if xml.exists():
            return cv2.CascadeClassifier(str(xml))
    except Exception:
        pass
    return None


def detect_faces_in_frame(frame: np.ndarray, yunet: Optional[Any] = None, haar: Optional[Any] = None) -> List[Tuple[int, int, int, int, float]]:
    """Return [(x, y, w, h, confidence)] using OpenCV YuNet (MIT) with Haar fallback."""
    h, w = frame.shape[:2]
    faces: List[Tuple[int, int, int, int, float]] = []
    if yunet is not None:
        try:
            yunet.setInputSize((w, h))
            _, raw = yunet.detect(frame)
            if raw is not None:
                for row in raw:
                    x, y, fw, fh = int(row[0]), int(row[1]), int(row[2]), int(row[3])
                    score = float(row[-1])
                    if fw > 10 and fh > 10:
                        faces.append((x, y, fw, fh, score))
                return faces
        except Exception:
            pass

    if haar is not None:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        rects = haar.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(36, 36))
        for x, y, fw, fh in rects:
            faces.append((int(x), int(y), int(fw), int(fh), 0.8))
    return faces


def compute_face_crop_center(
    video_path: Path,
    start_time: float = 0.0,
    end_time: Optional[float] = None,
    sample_interval_sec: float = 1.0,
) -> Dict[str, Any]:
    """Compute smoothed horizontal focus center (0.0..1.0) for 9:16 vertical reframing."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {"center_x_norm": 0.5, "faces_detected_frames": 0, "sampled_frames": 0, "layout": "center"}

    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = total_frames / max(fps, 1.0)
        end_t = min(end_time if end_time else duration, duration)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)

        # Downscale 2K/4K frames before YuNet for ~8x faster CPU face detection with identical center normalization
        det_w = min(w, 640)
        det_h = max(64, int(round(h * (det_w / max(w, 1)))))
        yunet = _create_yunet(det_w, det_h)
        haar = _haar_cascade()

        centers_x: List[float] = []
        centers_y: List[float] = []
        multi_face_frames = 0
        sampled = 0

        t = max(0.0, start_time)
        while t <= end_t:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            sampled += 1
            det_frame = cv2.resize(frame, (det_w, det_h)) if w > det_w else frame
            faces = detect_faces_in_frame(det_frame, yunet=yunet, haar=haar)
            if len(faces) >= 2:
                multi_face_frames += 1
            if faces:
                best = max(faces, key=lambda f: (f[2] * f[3]) * f[4])
                cx = (best[0] + best[2] * 0.5) / max(det_w, 1)
                cy = (best[1] + best[3] * 0.48) / max(det_h, 1)
                centers_x.append(float(np.clip(cx, 0.15, 0.85)))
                centers_y.append(float(np.clip(cy, 0.25, 0.72)))
            t += sample_interval_sec

        avg_cx = float(np.median(centers_x)) if centers_x else 0.5
        avg_cy = float(np.median(centers_y)) if centers_y else 0.44
        layout = "split_or_wide" if multi_face_frames > max(2, sampled * 0.4) else ("face_tracked" if centers_x else "center")
        return {
            "center_x_norm": round(avg_cx, 4),
            "center_y_norm": round(avg_cy, 4),
            "faces_detected_frames": len(centers_x),
            "sampled_frames": sampled,
            "layout": layout,
            "source_width": w,
            "source_height": h,
        }
    finally:
        cap.release()


def analyze_visual_characteristics(video_path: Path, max_samples: int = 24) -> Dict[str, Any]:
    """Measure real visual style & QC signals (brightness, contrast, saturation, motion, sharpness, black frames)."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video with OpenCV: {video_path}")

    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        duration = frame_count / max(fps, 1.0)

        step = max(1, frame_count // max_samples) if frame_count > 0 else 1
        brightness_vals: List[float] = []
        contrast_vals: List[float] = []
        saturation_vals: List[float] = []
        sharpness_vals: List[float] = []
        motion_vals: List[float] = []
        black_timestamps: List[float] = []
        frozen_timestamps: List[float] = []
        face_presence = 0
        warmth_vals: List[float] = []
        skin_vals: List[float] = []

        yunet = _create_yunet(min(width or 640, 640), min(height or 360, 360))
        haar = _haar_cascade()

        prev_gray: Optional[np.ndarray] = None
        idx = 0
        sampled = 0
        while sampled < max_samples:
            if frame_count > 0:
                target_frame = min(idx * step, max(0, frame_count - 1))
                cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            small = cv2.resize(frame, (320, 180)) if frame.shape[1] > 320 else frame
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

            mean_v = float(np.mean(hsv[:, :, 2])) / 255.0
            mean_s = float(np.mean(hsv[:, :, 1])) / 255.0
            std_luma = float(np.std(gray)) / 128.0
            lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

            brightness_vals.append(mean_v)
            saturation_vals.append(mean_s)
            contrast_vals.append(std_luma)
            sharpness_vals.append(lap_var)

            if mean_v < 0.04 and std_luma < 0.04:
                ts = (idx * step) / max(fps, 1.0)
                black_timestamps.append(round(ts, 2))

            if prev_gray is not None:
                diff = float(np.mean(cv2.absdiff(gray, prev_gray))) / 255.0
                motion_vals.append(diff)
                if diff < 0.0025 and mean_v > 0.05:
                    ts = (idx * step) / max(fps, 1.0)
                    frozen_timestamps.append(round(ts, 2))
            prev_gray = gray

            # Track color temperature warmth (R-B normalized delta) & natural skin tone pixel fraction
            b_ch, g_ch, r_ch = cv2.split(small)
            warmth_vals.append((float(np.mean(r_ch)) - float(np.mean(b_ch))) / 255.0)
            ycrcb = cv2.cvtColor(small, cv2.COLOR_BGR2YCrCb)
            cr = ycrcb[:, :, 1]
            cb = ycrcb[:, :, 2]
            skin_mask = (cr >= 133) & (cr <= 173) & (cb >= 77) & (cb <= 127)
            skin_vals.append(float(np.mean(skin_mask)))

            if detect_faces_in_frame(small, yunet=yunet, haar=haar):
                face_presence += 1

            idx += 1
            sampled += 1

        aspect = "9:16" if height > width else ("1:1" if abs(width - height) < 20 else "16:9")
        return {
            "duration": round(duration, 2),
            "resolution": f"{width}x{height}",
            "aspect_ratio": aspect,
            "avg_brightness": round(float(np.mean(brightness_vals)) if brightness_vals else 0.5, 3),
            "avg_contrast": round(float(np.mean(contrast_vals)) if contrast_vals else 0.5, 3),
            "avg_saturation": round(float(np.mean(saturation_vals)) if saturation_vals else 0.4, 3),
            "avg_sharpness": round(float(np.mean(sharpness_vals)) if sharpness_vals else 0.0, 2),
            "avg_motion": round(float(np.mean(motion_vals)) if motion_vals else 0.0, 4),
            "face_presence_ratio": round(face_presence / max(sampled, 1), 3),
            "black_frame_timestamps": black_timestamps,
            "frozen_frame_timestamps": frozen_timestamps,
            "wb_warmth_rb": round(float(np.mean(warmth_vals)) if warmth_vals else 0.0, 4),
            "color_temp_kelvin_est": int(round(6500 - (float(np.mean(warmth_vals)) if warmth_vals else 0.0) * 6500)),
            "skin_tone_ratio": round(float(np.mean(skin_vals)) if skin_vals else 0.0, 3),
            "sampled_frames": sampled,
        }
    finally:
        cap.release()


def track_subject_trajectory(
    video_path: Path,
    start_time: float = 0.0,
    end_time: Optional[float] = None,
    sample_interval_sec: float = 0.75,
) -> Dict[str, Any]:
    """Track face/subject normalized bounding box trajectory over time for reframing, face-aware zoom & callouts."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {"points": [], "median_box": {"cx": 0.5, "cy": 0.42, "w": 0.2, "h": 0.25}, "faces_found": 0}
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = total_frames / max(fps, 1.0)
        end_t = min(end_time if end_time else duration, duration)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
        det_w = min(w, 640)
        det_h = max(64, int(round(h * (det_w / max(w, 1)))))
        yunet = _create_yunet(det_w, det_h)
        haar = _haar_cascade()

        raw_pts: List[Dict[str, float]] = []
        t = max(0.0, start_time)
        while t <= max(0.2, end_t):
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            det_frame = cv2.resize(frame, (det_w, det_h)) if w > det_w else frame
            faces = detect_faces_in_frame(det_frame, yunet=yunet, haar=haar)
            if faces:
                best = max(faces, key=lambda f: (f[2] * f[3]) * f[4])
                raw_pts.append({
                    "t": round(t, 2),
                    "cx": round(float(np.clip((best[0] + best[2] * 0.5) / det_w, 0.1, 0.9)), 3),
                    "cy": round(float(np.clip((best[1] + best[3] * 0.45) / det_h, 0.12, 0.85)), 3),
                    "w": round(float(best[2] / det_w), 3),
                    "h": round(float(best[3] / det_h), 3),
                })
            t += sample_interval_sec

        # Temporal smoothing (3-tap moving average) so reframing/callouts never jitter
        smoothed: List[Dict[str, float]] = []
        for i, p in enumerate(raw_pts):
            win = raw_pts[max(0, i - 1) : min(len(raw_pts), i + 2)]
            smoothed.append({
                "t": p["t"],
                "cx": round(sum(x["cx"] for x in win) / len(win), 3),
                "cy": round(sum(x["cy"] for x in win) / len(win), 3),
                "w": round(sum(x["w"] for x in win) / len(win), 3),
                "h": round(sum(x["h"] for x in win) / len(win), 3),
            })

        if smoothed:
            med_box = {
                "cx": round(float(np.median([p["cx"] for p in smoothed])), 3),
                "cy": round(float(np.median([p["cy"] for p in smoothed])), 3),
                "w": round(float(np.median([p["w"] for p in smoothed])), 3),
                "h": round(float(np.median([p["h"] for p in smoothed])), 3),
            }
        else:
            med_box = {"cx": 0.5, "cy": 0.42, "w": 0.2, "h": 0.25}

        return {
            "points": smoothed,
            "median_box": med_box,
            "faces_found": len(smoothed),
            "source_width": w,
            "source_height": h,
        }
    finally:
        cap.release()
