from __future__ import annotations

import ipaddress
import json
import re
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

import yt_dlp
from pydantic import BaseModel, Field

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout, get_ffmpeg_exe
from ..db.database import Database, get_db
from ..db.models import ShortAdjustRenderRequest, TimelineClip, YouTubeToShortsRequest
from .auto_editor_ai import remap_transcript_to_timeline
from .ffmpeg_engine import (
    LUT_FILTERS,
    XFADE_TRANSITION_MAP,
    _escape_drawtext,
    _run_ffmpeg_with_progress,
    _select_video_encoder,
    emit_progress,
    escape_ffmpeg_filter_path,
    extract_preview_frame,
    get_default_fontfile_escaped,
    get_default_fontsdir_escaped,
)
from .gemini_service import GeminiQuotaExhaustedError, GeminiService
from .media_fetcher import prepare_broll_overlay_cards
from .motion_graphics import ensure_fintalks_motion_pack
from .ollama_service import OllamaService
from .scene_service import analyze_audio_energy_timeline, detect_scenes
from .sfx_engine import ensure_sfx_pack
from .storage import StorageService, probe_media
from .transcription import build_animated_ass, transcribe_video
from .vision_cv import compute_face_crop_center


YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
}

FINTALKS_ZOOM_CADENCE = [
    (1.00, "push_subtle"),
    (1.28, "zoom_in"),
    (1.00, "zoom_out"),
    (1.18, "zoom_in"),
    (1.32, "tight_in"),
    (1.02, "zoom_out"),
    (1.26, "zoom_in"),
]
FINTALKS_TRANS_CADENCE = [
    ("zoom", 0.22, "pop"),
    ("whip_left", 0.26, "whip"),
    ("flash_white", 0.22, "flash_riser"),
    ("none", 0.0, "pop"),
    ("slide_up", 0.26, "whoosh"),
    ("whip_right", 0.26, "whip"),
]


def _is_finance_topic(title: str, hook: Optional[str], segments: List[Dict[str, Any]]) -> bool:
    blob = " ".join([title or "", hook or ""] + [str(sg.get("text") or "") for sg in segments[:25]]).lower()
    fin_kws = ("sip", "mutual fund", "stock", "invest", "rupee", "₹", "money", "wealth", "finance", "saving", "bank", "nifty", "sensex", "tax", "crore", "lakh", "fintalks", "trading")
    return any(k in blob for k in fin_kws)


def _plan_shorts_beat_cuts(
    s: float,
    e: float,
    segments: List[Dict[str, Any]],
    enable_zoom: bool = True,
    zoom_pat: str = "none",
) -> List[Dict[str, Any]]:
    """Subdivide a Short highlight window into pro Reels-paced zoom-in/zoom-out & transition beats synced to speech pauses."""
    seg_dur = round(max(0.5, e - s), 3)
    if (not enable_zoom and zoom_pat == "none") or seg_dur < 5.0:
        return [
            {
                "bs": round(s, 3),
                "be": round(e, 3),
                "dur": seg_dur,
                "zoom": 1.0,
                "zoom_mode": "push_subtle" if enable_zoom else "none",
                "trans": "none",
                "td": 0.0,
                "sfx": None,
                "tl_start": 0.0,
            }
        ]

    n_beats = 2 if seg_dur < 8.5 else min(7, max(3, int(round(seg_dur / 3.8))))
    cuts: List[float] = [round(s, 3)]
    prev = s
    for j in range(1, n_beats):
        raw_c = s + (j * seg_dur / n_beats)
        if segments:
            best_snap = min(
                (float(sg["end"]) for sg in segments if prev + 2.0 <= float(sg["end"]) <= e - 1.8),
                key=lambda x: abs(x - raw_c),
                default=raw_c,
            )
            if abs(best_snap - raw_c) <= 1.5:
                raw_c = best_snap
        raw_c = round(max(prev + 1.8, min(e - 1.6, raw_c)), 3)
        cuts.append(raw_c)
        prev = raw_c
    cuts.append(round(e, 3))
    if len(cuts) > 2 and (cuts[-1] - cuts[-2]) < 1.2:
        cuts.pop(-2)

    beats: List[Dict[str, Any]] = []
    acc_dur = 0.0
    for idx in range(len(cuts) - 1):
        c0, c1 = cuts[idx], cuts[idx + 1]
        zoom_f, zoom_mode = FINTALKS_ZOOM_CADENCE[idx % len(FINTALKS_ZOOM_CADENCE)]
        if idx == 0:
            dur_i = round(max(0.4, c1 - c0), 3)
            beats.append(
                {
                    "bs": c0,
                    "be": c1,
                    "dur": dur_i,
                    "zoom": zoom_f,
                    "zoom_mode": zoom_mode,
                    "trans": "none",
                    "td": 0.0,
                    "sfx": None,
                    "tl_start": 0.0,
                }
            )
            acc_dur = dur_i
        else:
            if len(cuts) == 3:
                tr, raw_td, sfx = ("whip_left", 0.26, "whip")
            else:
                tr, raw_td, sfx = FINTALKS_TRANS_CADENCE[(idx - 1) % len(FINTALKS_TRANS_CADENCE)]
            prev_raw_dur = cuts[idx] - cuts[idx - 1]
            cur_raw_dur = c1 - c0
            td = round(min(raw_td, max(0.0, min(prev_raw_dur, cur_raw_dur) * 0.35)), 2)
            if tr != "none" and td >= 0.14:
                bs_i = round(max(s, c0 - td), 3)
                dur_i = round(max(0.4, c1 - bs_i), 3)
                tl_start = round(max(0.0, acc_dur - td), 3)
                acc_dur = round(acc_dur + dur_i - td, 3)
            else:
                tr, td = "none", 0.0
                bs_i = c0
                dur_i = round(max(0.4, c1 - bs_i), 3)
                tl_start = round(acc_dur, 3)
                acc_dur = round(acc_dur + dur_i, 3)
            beats.append(
                {
                    "bs": bs_i,
                    "be": c1,
                    "dur": dur_i,
                    "zoom": zoom_f,
                    "zoom_mode": zoom_mode,
                    "trans": tr,
                    "td": td,
                    "sfx": sfx,
                    "tl_start": tl_start,
                }
            )
    return beats


class UnsafeURLError(ValueError):
    """Raised when URL validation fails SSRF or domain checks."""


class NotWidescreenShortError(ValueError):
    """Raised when input video or URL is already a Short/vertical or not 16:9 widescreen."""

    def __init__(self, code: str, message: str, width: int = 0, height: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.width = width
        self.height = height

    def to_detail(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "width": self.width,
            "height": self.height,
            "is_short_already": self.code in ("ALREADY_SHORT_URL", "ALREADY_SHORT_VERTICAL"),
        }


def is_youtube_shorts_url(url: str) -> bool:
    parsed = urlparse((url or "").strip())
    path = (parsed.path or "").lower()
    return "/shorts/" in path or path.endswith("/shorts")


def validate_widescreen_for_shorts(width: int, height: int, url: str = "") -> Dict[str, Any]:
    """Ensure source video is 16:9 widescreen and reject already-Short / vertical / non-16:9 videos."""
    if url and is_youtube_shorts_url(url):
        raise NotWidescreenShortError(
            code="ALREADY_SHORT_URL",
            message=(
                "Yeh pehle se ek YouTube Short video ka link hai! Shorts sirf 16:9 widescreen videos se hi banaye ja sakte hain. "
                "(This link is already a YouTube Short (/shorts/). Please provide a 16:9 widescreen video.)"
            ),
            width=width,
            height=height,
        )

    if width <= 0 or height <= 0:
        raise NotWidescreenShortError(
            code="UNKNOWN_RESOLUTION",
            message="Video resolution detect nahi ho saki. Please provide a valid 16:9 widescreen video.",
            width=width,
            height=height,
        )

    ratio = width / height
    if height > width or abs(ratio - 1.0) <= 0.12:
        raise NotWidescreenShortError(
            code="ALREADY_SHORT_VERTICAL",
            message=(
                f"Yeh video ({width}x{height}) pehle se ek Short / vertical ya square video hai! "
                "Shorts sirf 16:9 widescreen (landscape) videos se hi ban sakte hain. "
                f"(This video is already vertical/square ({width}x{height}), not 16:9 widescreen.)"
            ),
            width=width,
            height=height,
        )

    if ratio < 1.55 or ratio > 1.95:
        raise NotWidescreenShortError(
            code="NOT_WIDESCREEN_16_9",
            message=(
                f"Video resolution {width}x{height} (aspect {ratio:.2f}:1) 16:9 widescreen nahi hai. "
                "Shorts sirf 16:9 widescreen videos (e.g. 1920x1080, 1280x720) se hi banaye ja sakte hain."
            ),
            width=width,
            height=height,
        )

    return {"valid": True, "width": width, "height": height, "aspect_ratio": round(ratio, 3)}


def validate_public_youtube_url(url: str) -> str:
    """Validate URL format, enforce HTTPS/YouTube host, and block loopback/private SSRF targets."""
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError("Only http/https YouTube URLs are permitted.")
    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        raise UnsafeURLError(f"URL host '{host}' is not a valid YouTube domain.")

    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip_str = info[4][0].split("%", 1)[0]
            addr = ipaddress.ip_address(ip_str)
            if not addr.is_global:
                raise UnsafeURLError(f"Blocked non-public address resolution for {host}")
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Could not resolve YouTube host '{host}': {exc}") from exc

    return cleaned


def _extract_dimensions_from_ydl_info(info: Dict[str, Any]) -> tuple[int, int]:
    w = int(info.get("width") or 0)
    h = int(info.get("height") or 0)
    if w > 0 and h > 0:
        return w, h
    best_w, best_h = 0, 0
    for fmt in info.get("formats") or []:
        fw = int(fmt.get("width") or 0)
        fh = int(fmt.get("height") or 0)
        if fw > 0 and fh > 0 and (fw * fh) > (best_w * best_h):
            best_w, best_h = fw, fh
    return best_w, best_h


class HighlightCandidate(BaseModel):
    start_time: float = Field(..., ge=0.0)
    end_time: float = Field(..., gt=0.0)
    score: float = Field(..., ge=0.0, le=100.0)
    title: str = Field(..., min_length=1, max_length=120)
    hook_text: str = Field(default="", max_length=80)
    reason: str = Field(default="", max_length=250)


class HighlightCandidateList(BaseModel):
    candidates: List[HighlightCandidate] = Field(default_factory=list)


class ShortsEngine:
    """YouTube Link to Shorts & Professional Vertical Shorts Generator."""

    def __init__(self, db: Optional[Database] = None, live_frame_path: Optional[Path] = None) -> None:
        self.db = db or get_db()
        storage_root = self.db.db_path.parent.parent if db is not None else DEFAULT_STORAGE_ROOT
        self.storage = StorageService(self.db, storage_root=storage_root)
        self.gemini = GeminiService(self.db)
        self.ollama = OllamaService(self.db)
        self.live_frame_path = live_frame_path

    def probe_youtube_source(self, url: str) -> Dict[str, Any]:
        """Validate URL safety, reject /shorts/ links, probe metadata via yt_dlp, and verify 16:9 widescreen."""
        safe_url = validate_public_youtube_url(url)
        if is_youtube_shorts_url(safe_url):
            validate_widescreen_for_shorts(0, 0, safe_url)

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(safe_url, download=False)
        except Exception as exc:
            raise RuntimeError(
                f"YouTube metadata could not be loaded (private, age-gated, DRM-protected, or network restricted): {str(exc)[:260]}. "
                "You can upload a local 16:9 video file instead."
            ) from exc

        if not info:
            raise RuntimeError("No metadata returned for this YouTube URL.")
        if info.get("is_live"):
            raise RuntimeError("Live streams in progress are excluded; import finished 16:9 videos or local files.")

        w, h = _extract_dimensions_from_ydl_info(info)
        aspect_check = validate_widescreen_for_shorts(w, h, safe_url)
        return {
            **aspect_check,
            "url": safe_url,
            "title": info.get("title") or "YouTube Video",
            "duration": float(info.get("duration") or 0),
            "uploader": info.get("uploader") or "",
        }

    def import_youtube_url(
        self,
        url: str,
        rights_confirmed: bool,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Validate permissions, verify 16:9 widescreen, and import a public YouTube video via in-process yt_dlp."""
        if not rights_confirmed:
            raise PermissionError(
                "You must confirm you own the video or have lawful permission to process this YouTube URL."
            )

        if progress_cb:
            progress_cb(6.0, "Validating 16:9 YouTube source...")
        meta = self.probe_youtube_source(url)
        safe_url = meta["url"]
        paths = ensure_storage_layout(self.storage.storage_root)
        raw_title = re.sub(r"[^\w\s.-]+", "_", meta["title"]).strip()[:60] or "youtube_import"
        uid = uuid.uuid4().hex[:6]
        out_template = str(paths["Videos/Raw"] / f"{raw_title}_{uid}.%(ext)s")
        ffmpeg_dir = str(Path(get_ffmpeg_exe()).parent)

        def _yt_hook(d: Dict[str, Any]) -> None:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("YouTube download cancelled by user.")
            if not progress_cb:
                return
            st = d.get("status")
            if st == "downloading":
                tot = float(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
                dl = float(d.get("downloaded_bytes") or 0)
                frac = (dl / tot) if tot > 0 else 0.35
                pct = round(12.0 + frac * 74.0, 1)
                dl_mb = round(dl / (1024 * 1024), 1)
                tot_mb = round(tot / (1024 * 1024), 1) if tot > 0 else 0.0
                msg = f"Downloading 16:9 YouTube video ({dl_mb}/{tot_mb} MB)..." if tot_mb > 0 else f"Downloading 16:9 YouTube video ({dl_mb} MB)..."
                progress_cb(pct, msg)
            elif st == "finished":
                progress_cb(88.0, "Merging video & audio streams...")

        dl_opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "ffmpeg_location": ffmpeg_dir,
            "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
            "merge_output_format": "mp4",
            "outtmpl": out_template,
            "progress_hooks": [_yt_hook],
        }
        try:
            with yt_dlp.YoutubeDL(dl_opts) as ydl:
                ydl.download([safe_url])
        except InterruptedError:
            raise
        except Exception as exc:
            raise RuntimeError(f"YouTube download failed: {str(exc)[:280]}") from exc

        prefix = f"{raw_title}_{uid}"
        matches = list(paths["Videos/Raw"].glob(f"{prefix}.*"))
        if not matches:
            raise FileNotFoundError("Downloaded YouTube media file could not be located.")

        if progress_cb:
            progress_cb(94.0, "Verifying imported 16:9 media...")
        probe = probe_media(matches[0])
        if probe.get("width") and probe.get("height"):
            validate_widescreen_for_shorts(probe["width"], probe["height"], safe_url)

        return self.storage.register_generated_video(
            matches[0],
            category="raw",
            title=meta["title"],
            status="imported_youtube",
            metadata={"source_url": safe_url, "uploader": meta["uploader"], "rights_confirmed": True},
        )

    def find_highlight_candidates(
        self,
        req: YouTubeToShortsRequest,
        progress_cb: Optional[Callable[[float, str, Optional[float]], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Analyze a 16:9 widescreen video and score highlight candidates for 15/30/45/60s Shorts."""
        style_profile = self.db.get_style_profile(req.style_profile_id) if req.style_profile_id else None
        if progress_cb:
            progress_cb(12.0, "Validating 16:9 widescreen source video", 30.0)
        if req.local_video_id:
            video = self.db.get_video(req.local_video_id)
            if not video:
                raise FileNotFoundError(f"Local video not found: {req.local_video_id}")
            vp_check = Path(video["file_path"])
            if not vp_check.exists():
                raise FileNotFoundError(f"Local video file missing: {vp_check}")
            probe_chk = probe_media(vp_check)
            validate_widescreen_for_shorts(
                probe_chk.get("width") or int(video.get("width") or 0),
                probe_chk.get("height") or int(video.get("height") or 0),
            )
        elif req.youtube_url:
            video = self.import_youtube_url(req.youtube_url, req.rights_confirmed)
        else:
            raise ValueError("Provide either youtube_url or local_video_id.")

        vp = Path(video["file_path"])
        probe = probe_media(vp)
        duration = max(probe.get("duration", video.get("duration", 1.0)), 1.0)
        if self.live_frame_path is not None:
            extract_preview_frame(vp, self.live_frame_path, at_sec=min(3.0, duration * 0.15), target_w=1080, target_h=1920)

        est_asr = round(max(4.0, min(50.0, duration * 0.06)), 1)
        if progress_cb:
            progress_cb(20.0, "Transcribing speech with Faster-Whisper", est_asr)

        last_frame_ts = {"t": time.monotonic(), "idx": 0}

        def _asr_prog(pct: float, msg: str) -> None:
            if progress_cb:
                scaled = round(20.0 + (pct / 100.0) * 26.0, 1)
                progress_cb(scaled, msg, max(2.0, round(est_asr * (1.0 - pct / 100.0) + 12.0, 1)))
            if self.live_frame_path is not None and (time.monotonic() - last_frame_ts["t"]) >= 3.0:
                last_frame_ts["t"] = time.monotonic()
                fracs = [0.18, 0.35, 0.52, 0.68, 0.84]
                ts = duration * fracs[last_frame_ts["idx"] % len(fracs)]
                last_frame_ts["idx"] += 1
                extract_preview_frame(vp, self.live_frame_path, at_sec=ts, target_w=1080, target_h=1920)

        transcript: Dict[str, Any] = {"segments": [], "text": ""}
        if probe.get("has_audio", True):
            try:
                transcript = transcribe_video(
                    vp,
                    model_size=req.whisper_model,
                    language=req.transcript_language,
                    progress_cb=_asr_prog,
                    cancel_event=cancel_event,
                    prefer_gemini_hinglish=req.prefer_gemini,
                )
                self.db.update_video_fields(video["id"], transcript_path=transcript["transcript_path"])
            except InterruptedError:
                raise
            except Exception:
                transcript = {"segments": [], "text": ""}

        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Shorts generation cancelled by user")

        if progress_cb:
            progress_cb(48.0, "Scanning scenes & visual cuts", 3.0)

        def _scene_prog(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(round(48.0 + (pct / 100.0) * 8.0, 1), msg, 6.0)

        scenes = detect_scenes(vp, threshold=27.0, min_scene_len_sec=1.5, progress_cb=_scene_prog)
        energy_info = analyze_audio_energy_timeline(vp) if probe.get("has_audio", True) else {"energy_curve": []}
        energy_curve = energy_info.get("energy_curve", [])
        if progress_cb:
            progress_cb(58.0, "Scoring top highlight moments across full video", 5.0)

        segs = transcript.get("segments", [])
        target_dur = float(req.duration_preset)
        if len(segs) <= 120:
            sampled_segs = [{'start': s['start'], 'end': s['end'], 'text': s['text']} for s in segs]
        else:
            step_s = len(segs) / 120.0
            sampled_segs = [
                {'start': segs[int(i * step_s)]['start'], 'end': segs[int(i * step_s)]['end'], 'text': segs[int(i * step_s)]['text']}
                for i in range(120)
            ]
        # Top audio energy timestamps guide Gemini away from quiet/boring intros
        top_peaks = sorted(energy_curve, key=lambda x: x.get("rms_db", -60.0), reverse=True)[:12]
        peak_hints = [round(float(p["start"]), 1) for p in top_peaks]
        style_hint = ""
        if style_profile:
            ap = style_profile.get("ai_profile") or {}
            style_hint = (
                f"Cloned Creator Style '{style_profile['name']}': pace={ap.get('editing_pace')}, "
                f"color={ap.get('color_mood')}, summary={ap.get('style_summary', '')}\n"
            )
        prompt = (
            f"Select up to {req.max_shorts} high-retention vertical Short candidates (~{target_dur}s each) from the FULL video (do NOT just pick the beginning 0..30s!).\n"
            f"Video duration: {duration:.2f}s | Title: {video['title']}\n"
            f"{style_hint}"
            f"High-energy audio peak timestamps (seconds): {json.dumps(sorted(peak_hints))}\n"
            f"Scenes across full video: {json.dumps(scenes[:45])}\n"
            f"Evenly sampled transcript across 0..{duration:.1f}s: {json.dumps(sampled_segs)}\n"
            "Ensure 0 <= start_time < end_time <= duration, spread candidates across strongest hooks/climaxes, and keep segments self-contained."
        )

        engine_used = "local_scorer"
        fallback_notice = None
        cand_list: Optional[HighlightCandidateList] = None

        if req.prefer_gemini:
            ready, reason = self.gemini.is_ready()
            if ready:
                try:
                    cand_list = self.gemini.generate_structured(
                        prompt=prompt,
                        schema_model=HighlightCandidateList,
                        task_type="shorts_highlight_selection",
                    )
                    engine_used = "gemini"
                except (GeminiQuotaExhaustedError, Exception) as exc:
                    fallback_notice = f"Gemini fallback triggered: {exc}"
            else:
                fallback_notice = f"Gemini unavailable ({reason}); using local scoring."

        if cand_list is None:
            try:
                st = self.ollama.get_status()
                if st.get("running") and st.get("selected_model"):
                    cand_list = self.ollama.generate_structured(prompt=prompt, schema_model=HighlightCandidateList)
                    engine_used = "ollama"
            except Exception:
                pass

        if cand_list is None or not cand_list.candidates:
            cand_list = self._heuristic_score_candidates(duration, segs, scenes, target_dur, req.max_shorts, energy_curve=energy_curve)

        valid_cands = []
        for idx, c in enumerate(cand_list.candidates[: req.max_shorts], start=1):
            s = max(0.0, min(c.start_time, max(0.0, duration - 3.0)))
            e = min(duration, max(s + 3.0, c.end_time))
            valid_cands.append(
                {
                    "candidate_id": f"cand_{idx:02d}",
                    "start_time": round(s, 2),
                    "end_time": round(e, 2),
                    "duration": round(e - s, 2),
                    "score": round(c.score, 1),
                    "title": c.title,
                    "hook_text": c.hook_text or c.title[:42],
                    "reason": c.reason,
                }
            )

        rendered_shorts = []
        if req.auto_render:
            ap_style = (style_profile or {}).get("ai_profile") or {}
            mood_prev = str(ap_style.get("color_mood") or "vibrant_creator")
            if mood_prev not in ("none", "cinematic_warm", "teal_orange", "vibrant_creator", "bw_dramatic"):
                mood_prev = "vibrant_creator"
            # Build playable multi-beat timeline preview clips + B-Roll cues so UI streams smooth 9:16 edited Shorts immediately
            preview_clips: List[Dict[str, Any]] = []
            t_cur = 0.0
            zoom_pat_prev = str(ap_style.get("zoom_pattern") or "none")
            for idx_p, c in enumerate(valid_cands):
                c_beats = _plan_shorts_beat_cuts(
                    float(c["start_time"]),
                    float(c["end_time"]),
                    segs,
                    enable_zoom=req.zoom_animation,
                    zoom_pat=zoom_pat_prev,
                )
                for b_idx, bt in enumerate(c_beats):
                    zm = str(bt.get("zoom_mode") or "none")
                    z_eff = "zoom_out" if zm == "zoom_out" else ("punch_in" if ("in" in zm or bt["zoom"] >= 1.15) else ("subtle" if req.zoom_animation else "none"))
                    tr_in = bt["trans"] if b_idx > 0 else ("zoom" if idx_p > 0 else "none")
                    td_in = bt["td"] if b_idx > 0 else (0.35 if idx_p > 0 else 0.0)
                    preview_clips.append(
                        {
                            "id": f"spv_{c['candidate_id']}_{b_idx}",
                            "track_id": "v1",
                            "video_id": video["id"],
                            "source_path": str(vp),
                            "label": (c["hook_text"] or c["title"]) if b_idx == 0 else f"Beat {b_idx + 1} ({bt['zoom']:.2f}x)",
                            "clip_type": "video",
                            "source_start": bt["bs"],
                            "source_end": bt["be"],
                            "timeline_start": round(t_cur + bt["tl_start"], 2),
                            "speed": 1.0,
                            "volume": 1.0,
                            "transition_in": tr_in,
                            "transition_duration": td_in,
                            "lut_preset": mood_prev,
                            "zoom_effect": z_eff,
                            "color": {"brightness": 0.0, "contrast": 1.08, "saturation": 1.12, "gamma": 1.0, "blur": 0.0, "glow": 0.0, "vignette": 0.25},
                            "text_overlay": {"text": c["hook_text"] or c["title"]},
                        }
                    )
                if req.enable_internet_broll and idx_p == 0:
                    try:
                        pv_cards = prepare_broll_overlay_cards(
                            segments=segs,
                            fallback_title=c["title"] or c["hook_text"] or "",
                            storage_root=self.storage.storage_root,
                            clip_start=float(c["start_time"]),
                            clip_end=float(c["end_time"]),
                            target_w=1080,
                            target_h=1920,
                            max_cues=3,
                            allow_network=True,
                        )
                        for bci, bc in enumerate(pv_cards):
                            c_len = 2.6 if bc["kind"] == "logo" else 3.0
                            preview_clips.append(
                                {
                                    "id": f"spv_broll_{idx_p}_{bci}",
                                    "track_id": "v2",
                                    "source_path": bc["card_path"],
                                    "label": f"{bc['kind'].title()}: {bc['label']}",
                                    "clip_type": "broll",
                                    "source_start": 0.0,
                                    "source_end": c_len,
                                    "timeline_start": round(t_cur + float(bc["at_sec"]), 2),
                                    "text_overlay": {"broll_kind": bc["kind"], "label": bc["label"]},
                                }
                            )
                    except Exception:
                        pass
                t_cur += max(1.0, float(c["end_time"]) - float(c["start_time"]))

            total_c = max(len(valid_cands), 1)
            for idx, c in enumerate(valid_cands):
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Shorts rendering cancelled by user")
                if self.live_frame_path is not None:
                    extract_preview_frame(vp, self.live_frame_path, at_sec=min(duration - 0.5, c["start_time"] + 1.0), target_w=1080, target_h=1920)
                base_p = 60.0 + (idx / total_c) * 38.0
                span_p = 38.0 / total_c
                eta_left = round(max(2.0, (total_c - idx) * 14.0), 1)
                emit_progress(
                    progress_cb,
                    round(base_p, 1),
                    f"Rendering Short {idx + 1}/{total_c} in 9:16",
                    eta_left,
                    extra={"preview_clips": preview_clips, "preview_aspect": "9:16"} if idx == 0 else None,
                )

                def _short_ff_prog(pct_sub: float, stage_sub: str, _i: int = idx) -> None:
                    emit_progress(progress_cb, pct_sub, f"Rendering Short {_i + 1}/{total_c}: {stage_sub}")

                short_rec = self.render_vertical_short(
                    ShortAdjustRenderRequest(
                        video_id=video["id"],
                        start_time=c["start_time"],
                        end_time=c["end_time"],
                        title=c["title"],
                        face_tracking=req.face_tracking,
                        subtitle_template=req.subtitle_template,
                        hook_text=req.hook_text or c["hook_text"],
                        cta_text=req.cta_text,
                        zoom_animation=req.zoom_animation,
                        enable_motion_overlays=req.enable_motion_overlays,
                        enable_internet_broll=req.enable_internet_broll,
                        transcript_language=req.transcript_language,
                        style_profile_id=req.style_profile_id,
                    ),
                    progress_cb=_short_ff_prog,
                    cancel_event=cancel_event,
                    base_pct=base_p,
                    span_pct=span_p,
                )
                rendered_shorts.append(short_rec)
                if len(rendered_shorts) == 1 and total_c > 1:
                    emit_progress(
                        progress_cb,
                        round(base_p + span_p, 1),
                        f"Short 1/{total_c} ready — rendering Short 2/{total_c}",
                        round(max(2.0, (total_c - 1) * 12.0), 1),
                        extra={"live_rendered_video": short_rec},
                    )
        elif progress_cb:
            progress_cb(95.0, "Scored highlight candidates ready", 0.5)

        return {
            "source_video": video,
            "candidates": valid_cands,
            "rendered_shorts": rendered_shorts,
            "style_profile": style_profile["name"] if style_profile else None,
            "engine_used": engine_used,
            "fallback_notice": fallback_notice,
        }

    def _heuristic_score_candidates(
        self,
        duration: float,
        segments: List[Dict[str, Any]],
        scenes: List[Dict[str, Any]],
        target_dur: float,
        max_shorts: int,
        energy_curve: Optional[List[Dict[str, float]]] = None,
    ) -> HighlightCandidateList:
        hook_words = {"how", "why", "secret", "best", "mistake", "stop", "truth", "warning", "tip", "important", "must", "kya", "kaise", "kyu", "galti"}
        windows: List[HighlightCandidate] = []

        if segments:
            step = max(1, len(segments) // 120) if len(segments) > 120 else 1
            for i in range(0, len(segments), step):
                s = float(segments[i]["start"])
                e = min(duration, s + target_dur)
                if e - s < 4.0 and duration > 5.0:
                    s = max(0.0, e - target_dur)
                window_text = " ".join(seg["text"] for seg in segments if seg["start"] >= s and seg["start"] <= e)
                word_count = len(window_text.split())
                density_score = min(40.0, (word_count / max(e - s, 1.0)) * 14.0)
                hook_bonus = 20.0 if any(hw in window_text.lower() for hw in hook_words) else 8.0
                question_bonus = 12.0 if "?" in window_text else 0.0
                en_bonus = 0.0
                if energy_curve:
                    in_e = [x for x in energy_curve if float(x["end"]) > s and float(x["start"]) < e]
                    if in_e:
                        en_bonus = max(0.0, (sum(float(x["rms_db"]) for x in in_e) / len(in_e)) + 45.0) * 0.45
                score = min(99.0, round(30.0 + density_score + hook_bonus + question_bonus + en_bonus, 1))
                snippet_title = (segments[i]["text"] or "Highlight Moment").strip()[:50]
                windows.append(
                    HighlightCandidate(
                        start_time=round(s, 2),
                        end_time=round(e, 2),
                        score=score,
                        title=snippet_title,
                        hook_text=snippet_title[:36],
                        reason=f"Speech density {word_count} words + energy + hook score {score}",
                    )
                )
        else:
            win = min(target_dur, duration)
            step = max(2.0, min(5.0, win * 0.35))
            pos = 0.0
            idx = 0
            max_s = max(0.0, duration - win)
            while pos <= max_s + 0.01:
                s = round(min(max_s, pos), 2)
                e = round(min(duration, s + win), 2)
                sc_score = 40.0 + sum(2.5 for sc in scenes if s < float(sc.get("start") or 0.0) < e)
                if energy_curve:
                    in_e = [x for x in energy_curve if float(x["end"]) > s and float(x["start"]) < e]
                    if in_e:
                        avg_db = sum(float(x["rms_db"]) for x in in_e) / len(in_e)
                        sc_score += max(0.0, avg_db + 45.0) * 1.1
                if s > 1.5:
                    sc_score += 2.0
                idx += 1
                windows.append(
                    HighlightCandidate(
                        start_time=s,
                        end_time=e,
                        score=min(98.0, round(sc_score, 1)),
                        title=f"Peak Highlight #{idx}",
                        hook_text="Watch This Moment",
                        reason="Audio peak + scene dynamism highlight candidate",
                    )
                )
                if max_s <= 0.1:
                    break
                pos += step

        windows.sort(key=lambda c: c.score, reverse=True)
        selected: List[HighlightCandidate] = []
        for cand in windows:
            if any(abs(cand.start_time - s.start_time) < max(4.0, target_dur * 0.4) for s in selected):
                continue
            selected.append(cand)
            if len(selected) >= max_shorts:
                break
        return HighlightCandidateList(candidates=selected)

    def render_vertical_short(
        self,
        req: ShortAdjustRenderRequest,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        base_pct: float = 0.0,
        span_pct: float = 99.0,
    ) -> Dict[str, Any]:
        """Render a 9:16 vertical Short from a validated 16:9 widescreen video."""
        paths = ensure_storage_layout(self.storage.storage_root)
        video = self.db.get_video(req.video_id)
        if not video:
            raise FileNotFoundError(f"Source video not found: {req.video_id}")
        vp = Path(video["file_path"])
        if not vp.exists():
            raise FileNotFoundError(f"Source video missing: {vp}")
        probe = probe_media(vp)
        src_w = probe.get("width") or int(video.get("width") or 0)
        src_h = probe.get("height") or int(video.get("height") or 0)
        validate_widescreen_for_shorts(src_w, src_h)

        dur = max(probe.get("duration", 1.0), 0.5)
        s = max(0.0, min(req.start_time, dur - 0.5))
        e = min(dur, max(s + 1.0, req.end_time))
        seg_dur = e - s

        target_w, target_h = (1440, 2560) if req.resolution == "shorts_2k" else (1080, 1920)

        focus_info = {"center_x_norm": 0.5, "center_y_norm": 0.44, "layout": "center"}
        if req.face_tracking:
            focus_info = compute_face_crop_center(vp, start_time=s, end_time=e, sample_interval_sec=0.6)

        base_crop_w = min(src_w, int(src_h * 9 / 16))
        if base_crop_w % 2 != 0:
            base_crop_w -= 1
        base_crop_h = src_h if base_crop_w < src_w else min(src_h, int(src_w * 16 / 9))
        if base_crop_h % 2 != 0:
            base_crop_h -= 1
        focus_x = float(focus_info.get("center_x_norm", 0.5))
        focus_y = float(focus_info.get("center_y_norm", 0.44))

        segments: List[Dict[str, Any]] = []
        t_path = video.get("transcript_path")
        if t_path and Path(t_path).exists():
            try:
                cached_tr = json.loads(Path(t_path).read_text(encoding="utf-8"))
                from .transcription import _has_corrupt_mixed_script
                if not _has_corrupt_mixed_script(cached_tr.get("text", "")):
                    segments = cached_tr.get("segments", [])
            except Exception:
                segments = []
        if not segments and probe.get("has_audio", False):
            try:
                tr = transcribe_video(vp, model_size="base", language=req.transcript_language)
                segments = tr.get("segments", [])
                self.db.update_video_fields(video["id"], transcript_path=tr["transcript_path"])
            except Exception:
                segments = []

        style_profile = self.db.get_style_profile(req.style_profile_id) if req.style_profile_id else None
        ap = (style_profile or {}).get("ai_profile") or {}
        ct = ((style_profile or {}).get("metrics") or {}).get("color_targets") or {}

        sub_tpl = req.subtitle_template
        if style_profile and ap.get("subtitle_style"):
            raw_sub = str(ap["subtitle_style"]).lower()
            sub_map = {
                "fintalks_glow": "fintalks_glow",
                "creator_glow": "fintalks_glow",
                "highlight": "highlight",
                "word_pop": "word_pop",
                "punchy": "punchy",
                "studio": "studio",
                "minimal": "minimal",
                "clean_minimal": "minimal",
                "bold_yellow": "punchy",
                "dynamic": "word_pop",
                "capcut_pop": "word_pop",
                "neon_creator": "fintalks_glow",
            }
            sub_tpl = sub_map.get(raw_sub, sub_tpl)

        short_id = uuid.uuid4().hex[:8]
        ass_path = paths["Subtitles"] / f"short_{short_id}.ass"
        build_animated_ass(
            segments,
            ass_path,
            template=sub_tpl,
            play_res_x=target_w,
            play_res_y=target_h,
            clip_offset=s,
            clip_end=e,
        )

        grade_parts: List[str] = []
        if ct:
            c_val = max(0.5, min(2.0, float(ct.get("contrast", 1.0))))
            s_val = max(0.0, min(2.5, float(ct.get("saturation", 1.0))))
            b_val = max(-0.4, min(0.4, float(ct.get("brightness", 0.0))))
            if abs(c_val - 1.0) > 0.02 or abs(s_val - 1.0) > 0.02 or abs(b_val) > 0.01:
                grade_parts.append(f"eq=brightness={b_val:.2f}:contrast={c_val:.2f}:saturation={s_val:.2f}")
        mood = str(ap.get("color_mood") or "vibrant_creator")
        lut_expr = LUT_FILTERS.get(mood, LUT_FILTERS["vibrant_creator"])
        if lut_expr:
            grade_parts.append(lut_expr)
        grade_parts.append("unsharp=5:5:0.50:5:5:0.0,vignette=angle=0.18")

        zoom_pat = str(ap.get("zoom_pattern") or "none")
        use_zoom = req.zoom_animation or (bool(style_profile) and zoom_pat != "none")
        beats = _plan_shorts_beat_cuts(s, e, segments, enable_zoom=use_zoom, zoom_pat=zoom_pat)

        safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", req.title).strip("_.")[:40] or "short"
        out_file = paths["Videos/Shorts"] / f"{safe_slug}_{short_id}.mp4"
        ffmpeg_exe = get_ffmpeg_exe()

        sfx_pack = ensure_sfx_pack(self.storage.storage_root)
        boom_path = Path(sfx_pack["boom_hit"]["path"])
        pop_path = Path(sfx_pack["pop"]["path"])
        bar_color = "#2DD4BF" if (sub_tpl == "fintalks_glow" or req.enable_motion_overlays) else "#F43F5E"
        has_aud = probe.get("has_audio", False)

        # Fetch contextual brand logos + stock photos from internet for spoken concepts/brands
        broll_cards: List[Dict[str, Any]] = []
        if req.enable_internet_broll and seg_dur >= 3.2:
            try:
                from .secrets import SecretStore
                px_key = SecretStore(self.storage.storage_root).get_secret("pexels_api_key")
                broll_cards = prepare_broll_overlay_cards(
                    segments=segments,
                    fallback_title=req.title or req.hook_text or "",
                    storage_root=self.storage.storage_root,
                    clip_start=s,
                    clip_end=e,
                    target_w=target_w,
                    target_h=target_h,
                    max_cues=4,
                    allow_network=True,
                    pexels_api_key=px_key,
                )
            except Exception:
                broll_cards = []

        # Demuxer-level inputs for multi-beat animated zoom-in/zoom-out cuts (ultra-fast scale:eval=frame, zero zoompan OOM)
        inputs: List[str] = []
        filter_chains: List[str] = []
        bcx_base = int(max(0, min(src_w - base_crop_w, focus_x * src_w - base_crop_w / 2)))
        bcy_base = int(max(0, min(src_h - base_crop_h, focus_y * src_h - base_crop_h * 0.45)))
        y_bias = round(max(0.24, min(0.48, focus_y * 0.85)), 2)

        for bi, bt in enumerate(beats):
            inputs.extend(["-ss", f"{bt['bs']:.3f}", "-t", f"{bt['dur']:.3f}", "-i", str(vp)])
            zm = str(bt.get("zoom_mode") or "none")
            b_dur = max(0.2, float(bt["dur"]))
            vparts: List[str] = [
                f"trim=duration={b_dur:.3f}",
                "setpts=PTS-STARTPTS",
                f"crop={base_crop_w}:{base_crop_h}:{bcx_base}:{bcy_base}",
                f"scale={target_w}:{target_h}:flags=lanczos",
            ] + grade_parts
            z_expr = ""
            if use_zoom and zm != "none":
                if zm == "zoom_in":
                    z_expr = f"1+0.26*(1-pow(max(0\\,1-t/0.24)\\,2))+0.04*min(1\\,t/{b_dur:.3f})"
                elif zm == "tight_in":
                    z_expr = f"1.08+0.22*(1-pow(max(0\\,1-t/0.22)\\,2))+0.04*min(1\\,t/{b_dur:.3f})"
                elif zm == "zoom_out":
                    z_expr = "1+0.28*pow(max(0\\,1-t/0.26)\\,2)"
                elif zm == "push_subtle":
                    z_expr = f"1+0.11*min(1\\,t/{b_dur:.3f})"
            if z_expr:
                vparts.append(
                    f"scale=w='trunc(({target_w}*({z_expr}))/2)*2':h='trunc(({target_h}*({z_expr}))/2)*2':eval=frame:flags=bilinear,"
                    f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})*{y_bias}"
                )
            vparts.append(f"setsar=1,fps=30,trim=duration={b_dur:.3f},setpts=PTS-STARTPTS,settb=AVTB,format=yuv420p")
            filter_chains.append(f"[{bi}:v]{','.join(vparts)}[vseg{bi}]")
            if has_aud:
                filter_chains.append(
                    f"[{bi}:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={b_dur:.3f},atrim=duration={b_dur:.3f},asetpts=PTS-STARTPTS[aseg{bi}]"
                )
            else:
                filter_chains.append(f"anullsrc=r=48000:cl=stereo:d={b_dur:.3f}[aseg{bi}]")

        pb_in_idx = len(beats)
        inputs.extend(["-f", "lavfi", "-i", f"color=c={bar_color}:s={target_w}x8:d={seg_dur:.3f}"])
        next_in_idx = pb_in_idx + 1

        # Stitch multi-beat jump cuts and whip/flash/zoom/slide transitions in A/V lockstep
        cur_v_lbl = "vseg0"
        cur_a_lbl = "aseg0"
        if len(beats) == 1:
            total_vid_dur = beats[0]["dur"]
        else:
            acc_dur = beats[0]["dur"]
            for bi in range(1, len(beats)):
                bt = beats[bi]
                tr = str(bt["trans"])
                td = float(bt["td"])
                out_v = f"vx{bi}"
                out_a = f"ax{bi}"
                if tr != "none" and td >= 0.12:
                    xf_name = XFADE_TRANSITION_MAP.get(tr, "fade")
                    offset = max(0.05, acc_dur - td)
                    filter_chains.append(
                        f"[{cur_v_lbl}][vseg{bi}]xfade=transition={xf_name}:duration={td:.2f}:offset={offset:.2f}[{out_v}]"
                    )
                    filter_chains.append(f"[{cur_a_lbl}][aseg{bi}]acrossfade=d={td:.2f}[{out_a}]")
                    acc_dur = acc_dur + bt["dur"] - td
                else:
                    filter_chains.append(f"[{cur_v_lbl}][vseg{bi}]concat=n=2:v=1:a=0[{out_v}]")
                    filter_chains.append(f"[{cur_a_lbl}][aseg{bi}]concat=n=2:v=0:a=1[{out_a}]")
                    acc_dur += bt["dur"]
                cur_v_lbl = out_v
                cur_a_lbl = out_a
            total_vid_dur = max(0.5, acc_dur)

        # Normalize final video timeline base before compositing HUD / B-Roll / Captions
        filter_chains.append(f"[{cur_v_lbl}]setsar=1,format=yuv420p[v_base]")
        cur_v_lbl = "v_base"

        sfx_events: List[tuple[Path, float, float]] = []
        if boom_path.exists():
            sfx_events.append((boom_path, 0.02, 0.85))
        for bi in range(1, len(beats)):
            bt = beats[bi]
            sk = bt.get("sfx")
            if sk and sk in sfx_pack:
                sp_sfx = Path(sfx_pack[sk]["path"])
                if sp_sfx.exists():
                    t_sfx = max(0.05, float(bt["tl_start"]) - float(bt["td"]) * 0.4)
                    sfx_events.append((sp_sfx, t_sfx, 0.78 if sk == "pop" else 0.86))

        t_k0 = round(total_vid_dur * 0.48, 2)
        has_internet_photos = any(bc["kind"] == "photo" for bc in broll_cards)
        is_finance = _is_finance_topic(req.title, req.hook_text, segments)
        if req.enable_motion_overlays and total_vid_dur >= 3.2:
            mpack = ensure_fintalks_motion_pack(self.storage.storage_root)

            # 1) Stock/SIP HUD Chart (ONLY on finance topics, positioned neatly near top bar above eyes)
            hud_end = round(min(4.6, total_vid_dur * 0.30), 2)
            hud_p = mpack["fin_chart_hud"]
            if is_finance and hud_p.exists() and hud_end > 0.8:
                hud_i = next_in_idx
                next_in_idx += 1
                inputs.extend(["-i", str(hud_p)])
                filter_chains.append(
                    f"[{hud_i}:v]scale={int(target_w * 0.90)}:-1,format=rgba,"
                    f"loop=loop=-1:size=1:start=0,setpts=N/(30*TB),trim=duration={total_vid_dur:.3f},"
                    f"fade=t=in:st=0.2:d=0.28:alpha=1,fade=t=out:st={max(0.3, hud_end - 0.28):.2f}:d=0.28:alpha=1[v_hud]"
                )
                filter_chains.append(
                    f"[{cur_v_lbl}][v_hud]overlay=x='(W-w)/2':y='round(H*0.03)':enable='between(t,0.20,{hud_end:.2f})':shortest=1[v_hud_out]"
                )
                cur_v_lbl = "v_hud_out"

            # 2) Floating Rupee bubbles (ONLY on finance topics, on lower chest side margins away from eyes)
            if is_finance and total_vid_dur >= 4.0:
                t_c0 = round(total_vid_dur * 0.22, 2)
                t_c1 = round(min(total_vid_dur - 0.8, total_vid_dur * 0.52), 2)
                bub_w = max(136, int(round(target_w * 0.17)))
                cl_p, cr_p = mpack["coin_bubble_left"], mpack["coin_bubble_right"]
                if cl_p.exists() and cr_p.exists() and t_c1 - t_c0 >= 1.2:
                    cl_i = next_in_idx
                    cr_i = next_in_idx + 1
                    next_in_idx += 2
                    inputs.extend(["-i", str(cl_p), "-i", str(cr_p)])
                    filter_chains.append(
                        f"[{cl_i}:v]scale={bub_w}:-1,format=rgba,"
                        f"loop=loop=-1:size=1:start=0,setpts=N/(30*TB),trim=duration={total_vid_dur:.3f},"
                        f"fade=t=in:st={t_c0:.2f}:d=0.22:alpha=1,fade=t=out:st={max(t_c0, t_c1 - 0.25):.2f}:d=0.25:alpha=1[v_cl]"
                    )
                    filter_chains.append(
                        f"[{cr_i}:v]scale={int(bub_w * 1.05)}:-1,format=rgba,"
                        f"loop=loop=-1:size=1:start=0,setpts=N/(30*TB),trim=duration={total_vid_dur:.3f},"
                        f"fade=t=in:st={t_c0 + 0.15:.2f}:d=0.22:alpha=1,fade=t=out:st={max(t_c0, t_c1 - 0.25):.2f}:d=0.25:alpha=1[v_cr]"
                    )
                    filter_chains.append(
                        f"[{cur_v_lbl}][v_cl]overlay=x='round(W*0.03)':y='round(H*0.62 - 12*sin(t*2.4))':enable='between(t,{t_c0:.2f},{t_c1:.2f})':shortest=1[v_cl_out]"
                    )
                    filter_chains.append(
                        f"[v_cl_out][v_cr]overlay=x='round(W-w-W*0.03)':y='round(H*0.58 + 12*cos(t*2.2))':enable='between(t,{t_c0:.2f},{t_c1:.2f})':shortest=1[v_cr_out]"
                    )
                    cur_v_lbl = "v_cr_out"

            # 3) Twin illustrated topic cards ONLY on finance topics without internet photo B-Roll
            t_k1 = round(min(total_vid_dur - 0.8, total_vid_dur * 0.80), 2)
            cards_p = mpack["topic_cards_pair"]
            if is_finance and not has_internet_photos and total_vid_dur >= 5.0 and cards_p.exists() and t_k1 - t_k0 >= 1.2:
                card_i = next_in_idx
                next_in_idx += 1
                inputs.extend(["-i", str(cards_p)])
                filter_chains.append(
                    f"[{card_i}:v]scale={target_w}:-1,format=rgba,"
                    f"loop=loop=-1:size=1:start=0,setpts=N/(30*TB),trim=duration={total_vid_dur:.3f},"
                    f"fade=t=in:st={t_k0:.2f}:d=0.20:alpha=1,fade=t=out:st={max(t_k0, t_k1 - 0.22):.2f}:d=0.22:alpha=1[v_cards]"
                )
                filter_chains.append(
                    f"[{cur_v_lbl}][v_cards]overlay=x=0:y='round(H*0.64 + 24*max(0,1-(t-{t_k0:.2f})/0.22))':enable='between(t,{t_k0:.2f},{t_k1:.2f})':shortest=1[v_cards_out]"
                )
                cur_v_lbl = "v_cards_out"
                if pop_path.exists():
                    sfx_events.append((pop_path, t_k0, 0.76))

            # 4) Animated white pill Subscribe CTA widget near outro (always clean below captions)
            sub_p = mpack["subscribe_cta_pill"]
            cta_pill_s = round(max(1.2, total_vid_dur - 3.6), 2)
            cta_pill_e = round(max(cta_pill_s + 0.5, total_vid_dur - 0.15), 2)
            if total_vid_dur >= 4.5 and sub_p.exists():
                sub_i = next_in_idx
                next_in_idx += 1
                pill_w = max(460, int(round(target_w * 0.74)))
                inputs.extend(["-i", str(sub_p)])
                filter_chains.append(
                    f"[{sub_i}:v]scale={pill_w}:-1,format=rgba,"
                    f"loop=loop=-1:size=1:start=0,setpts=N/(30*TB),trim=duration={total_vid_dur:.3f},"
                    f"fade=t=in:st={cta_pill_s:.2f}:d=0.22:alpha=1,fade=t=out:st={max(cta_pill_s, cta_pill_e - 0.22):.2f}:d=0.22:alpha=1[v_subpill]"
                )
                filter_chains.append(
                    f"[{cur_v_lbl}][v_subpill]overlay=x='(W-w)/2':y='round(H*0.85 + 36*max(0,1-(t-{cta_pill_s:.2f})/0.24))':enable='between(t,{cta_pill_s:.2f},{cta_pill_e:.2f})':shortest=1[v_sub_out]"
                )
                cur_v_lbl = "v_sub_out"

        # 5) Auto Internet Brand Logos (top-right corner pill) & Topic B-Roll Photos (clean upper spotlight above speaker eyes)
        min_broll_t = 2.6 if req.hook_text else 0.7
        for ci, card in enumerate(broll_cards):
            cp = Path(card["card_path"])
            if not cp.exists():
                continue
            t0_c = round(max(min_broll_t, min(total_vid_dur - 1.2, float(card["at_sec"]))), 2)
            dur_c = round(2.5 if card["kind"] == "logo" else 2.8, 2)
            t1_c = round(min(total_vid_dur - 0.15, t0_c + dur_c), 2)
            if t1_c - t0_c < 0.8:
                continue
            in_ci = next_in_idx
            next_in_idx += 1
            inputs.extend(["-i", str(cp)])
            b_lbl = f"v_bcard_{ci}"
            b_out = f"v_bout_{ci}"
            if card["kind"] == "logo":
                cw_card = max(200, int(round(target_w * 0.25)))
                x_expr = "round(W-w-W*0.04)"
                y_expr = f"round(H*0.07 + 16*max(0,1-(t-{t0_c:.2f})/0.18))"
                if pop_path.exists():
                    sfx_events.append((pop_path, t0_c, 0.76))
            else:
                cw_card = max(420, int(round(target_w * 0.56)))
                x_expr = "(W-w)/2"
                y_expr = f"round(H*0.05 + 18*max(0,1-(t-{t0_c:.2f})/0.20))"
                whoosh_p = Path(sfx_pack["whoosh"]["path"]) if "whoosh" in sfx_pack else pop_path
                if whoosh_p.exists():
                    sfx_events.append((whoosh_p, max(0.05, t0_c - 0.08), 0.78))
            filter_chains.append(
                f"[{in_ci}:v]scale={cw_card}:-1,format=rgba,"
                f"loop=loop=-1:size=1:start=0,setpts=N/(30*TB),trim=duration={total_vid_dur:.3f},"
                f"fade=t=in:st={t0_c:.2f}:d=0.18:alpha=1,fade=t=out:st={max(t0_c, t1_c - 0.18):.2f}:d=0.18:alpha=1[{b_lbl}]"
            )
            filter_chains.append(
                f"[{cur_v_lbl}][{b_lbl}]overlay=x='{x_expr}':y='{y_expr}':enable='between(t,{t0_c:.2f},{t1_c:.2f})':shortest=1[{b_out}]"
            )
            cur_v_lbl = b_out

        # Burn kinetic Hook / Outro text & glowing ASS captions cleanly without colliding with B-Roll cards
        typo_parts: List[str] = []
        all_txt_check = f"{req.hook_text or ''} {req.cta_text or ''}"
        has_indic_txt = any("\u0900" <= ch <= "\u097f" or ch == "₹" for ch in all_txt_check)
        fontfile_esc = get_default_fontfile_escaped(prefer_indic=has_indic_txt)
        fontfile_opt = f"fontfile='{fontfile_esc}':" if fontfile_esc else ""
        if req.hook_text:
            clean_hook = _escape_drawtext(req.hook_text)
            typo_parts.append(
                f"drawtext={fontfile_opt}text='{clean_hook}':fontsize=58:fontcolor=#FFFFFF:shadowcolor=#08332C@0.92:shadowx=4:shadowy=4:"
                f"x=(w-text_w)/2:y='130+18*max(0,1-t/0.22)':"
                f"alpha='if(lt(t,0.18),t/0.18,if(gt(t,2.35),max(0,(2.6-t)/0.25),1))':enable='between(t,0,2.6)'"
            )
        if req.cta_text:
            clean_cta = _escape_drawtext(req.cta_text)
            cta_start = max(0.5, total_vid_dur - 2.6)
            typo_parts.append(
                f"drawtext={fontfile_opt}text='{clean_cta}':fontsize=48:fontcolor=#2DE2C4:shadowcolor=black@0.90:shadowx=3:shadowy=3:"
                f"x=(w-text_w)/2:y='round(h*0.77)+16*max(0,1-(t-{cta_start:.2f})/0.22)':"
                f"enable='between(t,{cta_start:.2f},{total_vid_dur:.2f})'"
            )
        try:
            brand = self.db.get_setting("brand_kit", {}) or {}
            wm_handle = str(brand.get("channel_handle") or "").strip()
            if brand.get("watermark_enabled") and wm_handle:
                clean_wm = _escape_drawtext(wm_handle)
                typo_parts.append(
                    f"drawtext={fontfile_opt}text='{clean_wm}':fontsize=24:fontcolor=#FFFFFF@0.82:box=1:boxcolor=#000000@0.42:boxborderw=8:"
                    f"x='round(w*0.04)':y='round(h*0.035)':enable='gte(t,0.4)'"
                )
        except Exception:
            pass
        if ass_path.exists():
            fdir = get_default_fontsdir_escaped()
            fdir_opt = f":fontsdir='{fdir}'" if fdir else ""
            typo_parts.append(f"ass='{escape_ffmpeg_filter_path(ass_path)}'{fdir_opt}")

        if typo_parts:
            filter_chains.append(f"[{cur_v_lbl}]{','.join(typo_parts)},setsar=1,format=yuv420p[v_typo]")
            cur_v_lbl = "v_typo"
        else:
            filter_chains.append(f"[{cur_v_lbl}]setsar=1,format=yuv420p[v_typo]")
            cur_v_lbl = "v_typo"

        filter_chains.append(f"[{cur_v_lbl}][{pb_in_idx}:v]overlay=x='t/{total_vid_dur:.3f}*W-W':y=0:shortest=1[vout]")
        filter_complex = ";".join(filter_chains)

        af_parts: List[str] = [
            f"[{cur_a_lbl}]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={total_vid_dur:.3f},atrim=0:{total_vid_dur:.3f}[a_main]"
        ]
        mix_lbls: List[str] = []
        music_p: Optional[Path] = Path(req.music_video_path) if (req.music_video_path and Path(req.music_video_path).exists()) else None
        music_vol = float(req.music_volume)
        if music_p is None and total_vid_dur >= 3.0 and "ambient_pad" in sfx_pack:
            pad_cand = Path(sfx_pack["ambient_pad"]["path"])
            if pad_cand.exists():
                music_p = pad_cand
                music_vol = 0.18
        if music_p is not None:
            mus_i = next_in_idx
            next_in_idx += 1
            inputs.extend(["-stream_loop", "-1", "-i", str(music_p)])
            fo_m = min(0.8, total_vid_dur * 0.25)
            af_parts.append(
                f"[{mus_i}:a]atrim=0:{total_vid_dur:.3f},asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,"
                f"volume={min(music_vol, 0.55):.2f},afade=t=in:st=0:d=0.45,afade=t=out:st={max(0.1, total_vid_dur - fo_m):.2f}:d={fo_m:.2f}[a_mus_raw]"
            )
            if has_aud:
                af_parts.append("[a_main]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[a_voice][a_sc_key]")
                af_parts.append("[a_mus_raw][a_sc_key]sidechaincompress=threshold=0.04:ratio=5:attack=20:release=250[a_mus_duck]")
                mix_lbls.extend(["a_voice", "a_mus_duck"])
            else:
                mix_lbls.extend(["a_main", "a_mus_raw"])
        else:
            mix_lbls.append("a_main")

        for si, (sfx_p, sfx_t, sfx_vol) in enumerate(sfx_events[:12]):
            if not sfx_p.exists():
                continue
            sfx_i = next_in_idx
            next_in_idx += 1
            inputs.extend(["-i", str(sfx_p)])
            ms_d = int(max(0, round(sfx_t * 1000)))
            af_parts.append(
                f"[{sfx_i}:a]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,volume={min(max(sfx_vol, 0.1), 1.45):.2f},adelay={ms_d}:all=1[a_sfx_{si}]"
            )
            mix_lbls.append(f"a_sfx_{si}")
        if len(mix_lbls) > 1:
            joined = "".join(f"[{m}]" for m in mix_lbls)
            af_parts.append(
                f"{joined}amix=inputs={len(mix_lbls)}:duration=first:dropout_transition=0:normalize=0,"
                "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo[aout]"
            )
        else:
            af_parts.append(
                "[a_main]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo[aout]"
            )
        filter_complex += ";" + ";".join(af_parts)

        live_args: List[str] = []
        v_enc_map = "[vout]"
        if self.live_frame_path is not None:
            self.live_frame_path.parent.mkdir(parents=True, exist_ok=True)
            filter_complex += ";[vout]split=2[vout_enc][vprev_src];[vprev_src]fps=12,scale=-2:640:flags=fast_bilinear[vprev]"
            v_enc_map = "[vout_enc]"
            live_args = [
                "-map",
                "[vprev]",
                "-an",
                "-c:v",
                "mjpeg",
                "-q:v",
                "8",
                "-f",
                "image2",
                "-update",
                "1",
                str(self.live_frame_path),
            ]

        def _run_short(use_hw: bool) -> None:
            enc = _select_video_encoder("h264", use_hw=use_hw)
            cmd = (
                [ffmpeg_exe]
                + inputs
                + ["-filter_complex", filter_complex, "-map", v_enc_map, "-map", "[aout]"]
                + enc
                + ["-b:v", "6500k", "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", "-movflags", "+faststart", str(out_file)]
                + live_args
            )
            _run_ffmpeg_with_progress(
                cmd,
                total_vid_dur,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
                base_pct=base_pct,
                span_pct=span_pct,
            )

        try:
            _run_short(True)
        except Exception:
            _run_short(False)

        return self.storage.register_generated_video(
            out_file,
            category="shorts",
            title=req.title,
            status="short_ready",
            metadata={
                "source_video_id": req.video_id,
                "start_time": s,
                "end_time": e,
                "face_focus": focus_info,
                "subtitle_template": sub_tpl,
                "style_profile_id": req.style_profile_id,
                "style_profile_name": style_profile["name"] if style_profile else None,
                "ass_path": str(ass_path),
                "beats_count": len(beats),
                "broll_cards": [{"kind": bc["kind"], "label": bc["label"], "at_sec": bc["at_sec"]} for bc in broll_cards],
            },
        )
