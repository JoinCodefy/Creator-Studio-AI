from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import AutoEditRequest, EditingPlan, GeminiEditingInstruction, TimelineClip, TimelineState
from .ffmpeg_engine import (
    create_contact_sheet,
    detect_audio_clipping_and_silence,
    emit_progress,
    extract_preview_frame,
    publish_live_frame_file,
)
from .gemini_service import GeminiConsentRequiredError, GeminiQuotaExhaustedError, GeminiService
from .media_fetcher import prepare_broll_overlay_cards
from .ollama_service import OllamaService
from .scene_service import analyze_audio_energy_timeline, detect_active_segments_auto_editor, detect_scenes
from .sfx_engine import ensure_sfx_pack
from .storage import probe_media
from .transcription import build_animated_ass, transcribe_video


PRO_TRANSITION_CYCLE = [
    "zoom",
    "whip_left",
    "flash_white",
    "whip_right",
    "motion_blur",
    "slide_up",
    "radial",
    "dissolve",
]

_TRANSITION_ALIAS = {
    "none": "none",
    "crossfade": "crossfade",
    "fade_in": "fade",
    "fade_out": "fade",
    "zoom_in": "zoom",
    "zoom_out": "radial",
    "whip_left": "whip_left",
    "whip_right": "whip_right",
    "slide_up": "slide_up",
    "flash_white": "flash_white",
    "radial": "radial",
    "motion_blur": "motion_blur",
    "pixelize": "pixelize",
    "dissolve": "dissolve",
}


def remap_transcript_to_timeline(segments: List[Dict[str, Any]], v1_clips: List[TimelineClip]) -> List[Dict[str, Any]]:
    """Remap source-relative Whisper segments & word timings to the edited multi-clip timeline clock."""
    if not segments or not v1_clips:
        return segments
    remapped: List[Dict[str, Any]] = []
    idx = 0
    min_tl_cursor = 0.0
    for clip in sorted(v1_clips, key=lambda c: c.timeline_start):
        spd = max(clip.speed or 1.0, 0.25)
        for seg in segments:
            s0 = float(seg.get("start", 0.0))
            s1 = float(seg.get("end", 0.0))
            ov0 = max(clip.source_start, s0)
            ov1 = min(clip.source_end, s1)
            if ov1 - ov0 < 0.08:
                continue
            tl0 = max(min_tl_cursor, round(clip.timeline_start + (ov0 - clip.source_start) / spd, 3))
            tl1 = round(clip.timeline_start + (ov1 - clip.source_start) / spd, 3)
            if tl1 - tl0 < 0.06:
                continue
            new_words: List[Dict[str, Any]] = []
            for w in seg.get("words") or []:
                ws = float(w.get("start", 0.0))
                we = float(w.get("end", 0.0))
                if we < ov0 or ws > ov1:
                    continue
                w0 = max(ov0, ws)
                w1 = min(ov1, max(w0 + 0.04, we))
                wtl0 = round(clip.timeline_start + (w0 - clip.source_start) / spd, 3)
                wtl1 = round(clip.timeline_start + (w1 - clip.source_start) / spd, 3)
                if wtl1 <= min_tl_cursor - 0.02:
                    continue
                new_words.append(
                    {
                        **w,
                        "start": max(min_tl_cursor, wtl0),
                        "end": max(min_tl_cursor + 0.04, wtl1),
                    }
                )
            text = (
                " ".join(w["word"] for w in new_words).strip()
                if new_words
                else str(seg.get("text", "")).strip()
            )
            if text:
                remapped.append({"id": idx, "start": tl0, "end": tl1, "text": text, "words": new_words})
                min_tl_cursor = max(min_tl_cursor, tl1 - 0.02)
                idx += 1
    return remapped


def _extract_hook_phrase(segments: List[Dict[str, Any]], fallback_title: str) -> str:
    hook_words = ("how", "why", "secret", "best", "mistake", "stop", "watch", "never", "important", "truth")
    for seg in segments[:12]:
        txt = str(seg.get("text") or "").strip()
        if any(hw in txt.lower() for hw in hook_words) and len(txt.split()) >= 2:
            words = txt.split()[:6]
            return " ".join(words).upper()[:42]
    if segments:
        words = str(segments[0].get("text") or "").strip().split()[:6]
        if words:
            return " ".join(words).upper()[:42]
    clean = " ".join((fallback_title or "WATCH THIS").replace("_", " ").split()[:5]).upper()
    return clean[:42] or "KEY HIGHLIGHT"


def apply_pro_retention_polish(
    timeline: TimelineState,
    transcript_segments: Optional[List[Dict[str, Any]]] = None,
    style_profile: Optional[Dict[str, Any]] = None,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
    fallback_title: str = "Creator Cut",
    include_bgm: bool = True,
    enable_internet_broll: bool = True,
) -> TimelineState:
    """Transform a raw/plain timeline into an 8-9 yr pro retention cut: rhythmic beats, varied xfade, SFX & BGM ducking, hooks, and cinema grade."""
    segs = transcript_segments or []
    sfx_pack = ensure_sfx_pack(storage_root)

    ap = (style_profile or {}).get("ai_profile") or {}
    ct = ((style_profile or {}).get("metrics") or {}).get("color_targets") or {}
    style_lut = str(ap.get("color_mood") or "")
    default_lut = style_lut if style_lut in ("cinematic_warm", "teal_orange", "vibrant_creator", "bw_dramatic") else "vibrant_creator"

    v1_orig = sorted([c for c in timeline.clips if c.clip_type == "video" and c.track_id == "v1"], key=lambda c: c.timeline_start)
    if not v1_orig:
        v1_orig = sorted([c for c in timeline.clips if c.clip_type == "video"], key=lambda c: c.timeline_start)
    if not v1_orig:
        return timeline

    other_clips = [c for c in timeline.clips if not (c.clip_type == "video" and c in v1_orig)]

    # 1. Sanitize consecutive v1 clips (never repeat dialogue backwards) & subdivide overly long clips cleanly
    sanitized_v1: List[TimelineClip] = []
    prev_src_end: Dict[str, float] = {}
    for c in v1_orig:
        sp = str(c.source_path or "")
        s0 = float(c.source_start)
        e0 = float(c.source_end)
        if sp in prev_src_end and s0 < prev_src_end[sp] - 0.05:
            # Clamp overlap safely so cuts never rewind and echo previous spoken words
            s0 = prev_src_end[sp]
        if e0 - s0 < 0.25:
            continue
        prev_src_end[sp] = e0
        sanitized_v1.append(c.model_copy(update={"source_start": round(s0, 3), "source_end": round(e0, 3)}))

    if not sanitized_v1:
        sanitized_v1 = v1_orig

    # Merge tiny contiguous runs if long video was fragmented into > 18 scenes before adding rhythmic beats
    total_v1_span = sum(max(0.2, c.source_end - c.source_start) for c in sanitized_v1)
    if len(sanitized_v1) > 16:
        merged_v1: List[TimelineClip] = [sanitized_v1[0]]
        max_merged_clip = max(20.0, total_v1_span / 14.0)
        for nxt in sanitized_v1[1:]:
            prev = merged_v1[-1]
            same_src = prev.source_path == nxt.source_path
            small_gap = abs(nxt.source_start - prev.source_end) <= 0.75
            if same_src and small_gap and (nxt.source_end - prev.source_start) <= max_merged_clip:
                merged_v1[-1] = prev.model_copy(update={"source_end": nxt.source_end})
            else:
                merged_v1.append(nxt)
        sanitized_v1 = merged_v1

    beats: List[TimelineClip] = []
    max_total_beats = 14 if total_v1_span > 90.0 else 18
    for c in sanitized_v1:
        span = max(0.2, c.source_end - c.source_start)
        split_threshold = 22.0 if total_v1_span > 90.0 else 7.5
        if span > split_threshold and len(beats) < max_total_beats - 1:
            room = max(2, max_total_beats - len(beats))
            ideal_len = max(6.0, total_v1_span / 12.0) if total_v1_span > 90.0 else 4.8
            num_splits = min(room, max(2, min(7, int(round(span / ideal_len)))))
            cur_cursor = c.source_start
            # Advance cur_cursor monotonically so transcript-snapped cuts NEVER overlap or repeat words!
            for j in range(num_splits):
                if cur_cursor >= c.source_end - 0.35:
                    break
                rem_splits = max(1, num_splits - j)
                target_be = c.source_end if j == num_splits - 1 else (cur_cursor + (c.source_end - cur_cursor) / rem_splits)
                if j < num_splits - 1 and segs:
                    best_snap = min(
                        (float(sg["end"]) for sg in segs if cur_cursor + 2.5 <= float(sg["end"]) <= c.source_end - 1.5),
                        key=lambda x: abs(x - target_be),
                        default=target_be,
                    )
                    if abs(best_snap - target_be) <= 2.2:
                        target_be = best_snap
                be = min(c.source_end, max(cur_cursor + 0.5, target_be))
                if be - cur_cursor >= 0.4:
                    beats.append(
                        c.model_copy(
                            update={
                                "id": f"clip_{uuid.uuid4().hex[:8]}",
                                "source_start": round(cur_cursor, 3),
                                "source_end": round(be, 3),
                            }
                        )
                    )
                    cur_cursor = be
                if len(beats) >= max_total_beats:
                    break
            if beats and beats[-1].source_end < c.source_end - 0.3:
                beats[-1] = beats[-1].model_copy(update={"source_end": round(c.source_end, 3)})
        else:
            beats.append(c)

    # 2. Apply alternating retention pattern-interrupts, varied xfade transitions, cinema look & synced SFX
    polished_v1: List[TimelineClip] = []
    new_audio: List[TimelineClip] = []
    new_texts: List[TimelineClip] = []
    acc_dur = 0.0
    trans_cycle_idx = 0

    for idx, c in enumerate(beats):
        col = dict(c.color or {})
        col.setdefault("brightness", float(ct.get("brightness", 0.0)))
        if float(col.get("contrast", 1.0)) == 1.0:
            col["contrast"] = float(ct.get("contrast", 1.07))
        if float(col.get("saturation", 1.0)) == 1.0:
            col["saturation"] = float(ct.get("saturation", 1.12))
        col.setdefault("gamma", 1.0)
        col.setdefault("blur", 0.0)
        col.setdefault("glow", 0.0)
        col["sharpen"] = max(float(col.get("sharpen", 0.0)), 0.42)
        col["vignette"] = max(float(col.get("vignette", 0.0)), 0.28)
        col["grain"] = max(float(col.get("grain", 0.0)), 2.5)
        col["shake"] = 0.25 if idx == 0 else float(col.get("shake", 0.0))

        lut_use = c.lut_preset if c.lut_preset != "none" else default_lut
        dur = max(0.2, (c.source_end - c.source_start) / max(c.speed or 1.0, 0.25))

        if idx == 0:
            tr_in = "none"
            tr_dur = 0.0
            zoom_eff = "punch_in"
        elif len(beats) > 8 and idx % 6 == 0:
            # Keep batched 6-clip boundaries sample-locked for SFX sync
            tr_in = "none"
            tr_dur = 0.0
            zoom_eff = "punch_in"
            pop_s = sfx_pack.get("pop")
            if pop_s and len(new_audio) < 16:
                new_audio.append(
                    TimelineClip(
                        id=f"sfx_{uuid.uuid4().hex[:8]}",
                        track_id="a2",
                        source_path=pop_s["path"],
                        label=pop_s["label"],
                        clip_type="audio",
                        source_start=0.0,
                        source_end=0.14,
                        timeline_start=round(acc_dur, 3),
                        volume=0.80,
                    )
                )
        elif beats[idx - 1].source_path == c.source_path and abs(c.source_start - beats[idx - 1].source_end) < 0.35:
            # Continuous speech cut: keep rhythmic jump-cuts crisp without long dialogue overlap; accent selected beats cleanly
            use_pro_accent = (len(beats) <= 8 and idx == 1) or (idx % 3 == 0) or (c.transition_in not in ("none", "crossfade"))
            if use_pro_accent and dur >= 1.2:
                tr_in = c.transition_in if c.transition_in not in ("none", "crossfade") else PRO_TRANSITION_CYCLE[trans_cycle_idx % len(PRO_TRANSITION_CYCLE)]
                trans_cycle_idx += 1
                tr_dur = 0.12
            else:
                tr_in = "none"
                tr_dur = 0.0
            zoom_eff = ("punch_in" if idx % 3 == 1 else ("zoom_out" if idx % 3 == 2 else "slow_push"))
            sfx_key_c = "pop" if idx % 2 == 1 else "whoosh"
            sfx_c = sfx_pack.get(sfx_key_c)
            if sfx_c and len(new_audio) < 16:
                sfx_len_c = 0.14 if sfx_key_c == "pop" else 0.38
                sfx_t_c = max(0.0, acc_dur - (0.06 if sfx_key_c == "whoosh" else 0.0))
                new_audio.append(
                    TimelineClip(
                        id=f"sfx_{uuid.uuid4().hex[:8]}",
                        track_id="a2",
                        source_path=sfx_c["path"],
                        label=sfx_c["label"],
                        clip_type="audio",
                        source_start=0.0,
                        source_end=sfx_len_c,
                        timeline_start=round(sfx_t_c, 3),
                        volume=0.82 if sfx_key_c == "pop" else 0.85,
                    )
                )
        elif idx % 2 == 1 and len(beats) > 2:
            # Pattern-interrupt whip/zoom cut alternating snappy Zoom-In and Slow-Push + kinetic SFX
            tr_in = c.transition_in if c.transition_in not in ("none", "crossfade") else ("zoom" if idx % 4 == 1 else "none")
            tr_dur = round(min(0.26, max(0.16, dur * 0.2)), 2) if tr_in != "none" else 0.0
            zoom_eff = "punch_in" if (idx % 4 == 1) else "slow_push"
            pop_s = sfx_pack.get("pop")
            if pop_s:
                new_audio.append(
                    TimelineClip(
                        id=f"sfx_{uuid.uuid4().hex[:8]}",
                        track_id="a2",
                        source_path=pop_s["path"],
                        label=pop_s["label"],
                        clip_type="audio",
                        source_start=0.0,
                        source_end=0.14,
                        timeline_start=round(acc_dur, 3),
                        volume=0.82,
                    )
                )
        else:
            # Pro directional/impact transition + Zoom-Out release on real scene jumps
            tr_in = c.transition_in if c.transition_in not in ("none", "crossfade") else PRO_TRANSITION_CYCLE[trans_cycle_idx % len(PRO_TRANSITION_CYCLE)]
            trans_cycle_idx += 1
            tr_dur = round(min(0.35, max(0.22, dur * 0.25)), 2)
            zoom_eff = "zoom_out"

            sfx_key = "flash_riser" if tr_in in ("flash_white", "zoom", "radial") else ("whip" if tr_in in ("whip_left", "whip_right", "slide_up", "motion_blur") else "whoosh")
            sfx_item = sfx_pack.get(sfx_key)
            if sfx_item:
                sfx_t = max(0.0, acc_dur - tr_dur * 0.6)
                sfx_len = 0.42 if sfx_key == "flash_riser" else (0.24 if sfx_key == "whip" else 0.38)
                new_audio.append(
                    TimelineClip(
                        id=f"sfx_{uuid.uuid4().hex[:8]}",
                        track_id="a2",
                        source_path=sfx_item["path"],
                        label=sfx_item["label"],
                        clip_type="audio",
                        source_start=0.0,
                        source_end=sfx_len,
                        timeline_start=round(sfx_t, 3),
                        volume=0.88,
                    )
                )

        if idx > 0 and tr_in != "none":
            tl_start = max(0.0, acc_dur - tr_dur)
            acc_dur = acc_dur + dur - tr_dur
        else:
            tl_start = acc_dur
            acc_dur += dur

        polished_v1.append(
            c.model_copy(
                update={
                    "timeline_start": round(tl_start, 3),
                    "transition_in": tr_in,
                    "transition_duration": tr_dur,
                    "zoom_effect": zoom_eff,
                    "lut_preset": lut_use,
                    "color": col,
                }
            )
        )

    # 3. Opening Impact Boom SFX + Animated Hook Banner + Remapped Keyword Callout Cards
    existing_texts = [x for x in other_clips if x.clip_type == "text"]
    existing_audio = [x for x in other_clips if x.clip_type == "audio"]
    other_rest = [x for x in other_clips if x.clip_type not in ("text", "audio")]

    boom_s = sfx_pack.get("boom_hit")
    if boom_s and not any("boom" in (a.label or "").lower() for a in existing_audio):
        new_audio.append(
            TimelineClip(
                id=f"sfx_{uuid.uuid4().hex[:8]}",
                track_id="a2",
                source_path=boom_s["path"],
                label=boom_s["label"],
                clip_type="audio",
                source_start=0.0,
                source_end=0.60,
                timeline_start=0.0,
                volume=0.90,
            )
        )

    tl_segs = remap_transcript_to_timeline(segs, polished_v1)
    if not existing_texts and polished_v1:
        hook_txt = _extract_hook_phrase(tl_segs, fallback_title)
        new_texts.append(
            TimelineClip(
                id=f"txt_{uuid.uuid4().hex[:8]}",
                track_id="s1",
                source_path="",
                label=hook_txt,
                clip_type="text",
                source_start=0.0,
                source_end=min(2.7, max(1.2, acc_dur * 0.7)),
                timeline_start=0.15,
                text_overlay={"text": hook_txt, "font_size": 56, "color": "#FACC15", "y": "h*0.14"},
            )
        )
        # Add up to 3 kinetic insight callout cards spaced cleanly along video
        last_callout_t = 4.0
        for sg in tl_segs:
            st = float(sg["start"])
            if st < last_callout_t or st + 2.5 > acc_dur:
                continue
            txt_line = " ".join(str(sg["text"]).split()[:5]).upper()
            if len(txt_line) < 6:
                continue
            new_texts.append(
                TimelineClip(
                    id=f"txt_{uuid.uuid4().hex[:8]}",
                    track_id="s1",
                    source_path="",
                    label=txt_line,
                    clip_type="text",
                    source_start=0.0,
                    source_end=2.2,
                    timeline_start=round(st, 2),
                    text_overlay={"text": txt_line, "font_size": 44, "color": "#FFFFFF", "y": "h*0.76"},
                )
            )
            pop_s = sfx_pack.get("pop")
            if pop_s:
                new_audio.append(
                    TimelineClip(
                        id=f"sfx_{uuid.uuid4().hex[:8]}",
                        track_id="a2",
                        source_path=pop_s["path"],
                        label=pop_s["label"],
                        clip_type="audio",
                        source_start=0.0,
                        source_end=0.14,
                        timeline_start=round(st, 2),
                        volume=0.76,
                    )
                )
            last_callout_t = st + max(8.0, acc_dur / 4.5)
            if len(new_texts) >= 4:
                break

    # 3b. Contextual Internet Logos & B-Roll Photo Cards on v2 (positioned clearly away from face/subs)
    existing_brolls = [x for x in other_rest if x.clip_type == "broll"]
    new_brolls: List[TimelineClip] = []
    if enable_internet_broll and not existing_brolls and acc_dur >= 3.2:
        try:
            from .secrets import SecretStore
            px_key = SecretStore(storage_root).get_secret("pexels_api_key")
            cards = prepare_broll_overlay_cards(
                segments=tl_segs or segs,
                fallback_title=fallback_title,
                storage_root=storage_root,
                clip_start=0.0,
                clip_end=round(acc_dur, 2) if tl_segs else None,
                target_w=timeline.width,
                target_h=timeline.height,
                max_cues=4,
                allow_network=True,
                pexels_api_key=px_key,
            )
        except Exception:
            cards = []
        is_landscape = timeline.width >= timeline.height
        for bc in cards:
            at_t = max(0.5, min(acc_dur - 1.2, float(bc["at_sec"])))
            is_logo = bc["kind"] == "logo"
            dur_b = min(2.6 if is_logo else 3.0, max(1.4, acc_dur - at_t - 0.15))
            if dur_b < 1.0:
                continue
            ov_w_ratio = (0.14 if is_landscape else 0.27) if is_logo else (0.36 if is_landscape else 0.66)
            ov_x = "round(W-w-W*0.035)" if is_logo else ("round(W-w-W*0.04)" if is_landscape else "(W-w)/2")
            ov_y = "round(H*0.08)" if is_logo else "round(H*0.14)"
            new_brolls.append(
                TimelineClip(
                    id=f"broll_{uuid.uuid4().hex[:8]}",
                    track_id="v2",
                    source_path=bc["card_path"],
                    label=f"{bc['kind'].title()}: {bc['label']}",
                    clip_type="broll",
                    source_start=0.0,
                    source_end=round(dur_b, 2),
                    timeline_start=round(at_t, 2),
                    text_overlay={
                        "broll_kind": bc["kind"],
                        "label": bc["label"],
                        "overlay_w_ratio": ov_w_ratio,
                        "overlay_x": ov_x,
                        "overlay_y": ov_y,
                    },
                )
            )
            sfx_key_b = "pop" if is_logo else "whoosh"
            is_whoosh = sfx_key_b != "pop"
            sfx_b = sfx_pack.get("whoosh" if is_whoosh else "pop")
            if sfx_b:
                new_audio.append(
                    TimelineClip(
                        id=f"sfx_{uuid.uuid4().hex[:8]}",
                        track_id="a2",
                        source_path=sfx_b["path"],
                        label=sfx_b["label"],
                        clip_type="audio",
                        source_start=0.0,
                        source_end=0.14 if sfx_key_b == "pop" else 0.38,
                        timeline_start=round(max(0.05, at_t - (0.0 if is_logo else 0.06)), 2),
                        volume=0.72,
                    )
                )

    # 4. Auto-ducked studio ambient BGM pad if no music track is already placed
    pad_s = sfx_pack.get("ambient_pad")
    has_bgm = any((a.source_end - a.source_start) >= 2.5 or "bgm" in (a.label or "").lower() or "music" in (a.label or "").lower() for a in existing_audio)
    if include_bgm and pad_s and not has_bgm and acc_dur >= 2.0:
        new_audio.append(
            TimelineClip(
                id=f"bgm_{uuid.uuid4().hex[:8]}",
                track_id="a2",
                source_path=pad_s["path"],
                label="Studio Ambient BGM",
                clip_type="audio",
                source_start=0.0,
                source_end=min(8.0, round(acc_dur, 2)),
                timeline_start=0.0,
                volume=0.22,
            )
        )

    # Keep only non-duplicated existing SFX/audio + new SFX (capped so FFmpeg mix graph stays light)
    non_sfx_old_audio = [a for a in existing_audio if not str(a.id).startswith("sfx_")]
    combined_audio = (non_sfx_old_audio + new_audio)[:18]

    return timeline.model_copy(
        update={
            "clips": polished_v1 + other_rest + new_brolls + existing_texts + new_texts + combined_audio,
        }
    )


_SHORT_HOOK_WORDS = {
    "how", "why", "secret", "stop", "mistake", "never", "best", "top", "biggest",
    "truth", "kya", "kaise", "kyu", "galti", "wait", "watch", "actually",
}


def select_best_short_window(
    total_duration: float,
    target_sec: float = 30.0,
    transcript_segments: Optional[List[Dict[str, Any]]] = None,
    active_segments: Optional[List[Dict[str, float]]] = None,
    scenes: Optional[List[Dict[str, Any]]] = None,
    energy_curve: Optional[List[Dict[str, float]]] = None,
) -> tuple[float, float]:
    """Pick the highest-retention <=60s highlight window from a longer raw video using speech, audio peaks & visual cuts."""
    short_len = max(5.0, min(60.0, float(target_sec)))
    if total_duration <= short_len + 0.5:
        return (0.0, round(total_duration, 3))

    max_start = max(0.0, total_duration - short_len)
    candidates: List[float] = []
    step = max(2.0, min(6.0, short_len * 0.25))
    pos = 0.0
    while pos <= max_start + 0.01:
        candidates.append(round(min(max_start, pos), 2))
        pos += step
    if max_start >= 2.0:
        candidates.append(min(2.0, max_start))
    if transcript_segments:
        for seg in transcript_segments[:150]:
            s0 = float(seg.get("start") or 0.0)
            if 0.0 <= s0 <= max_start:
                candidates.append(round(s0, 2))
    if active_segments:
        for seg in active_segments[:120]:
            s0 = float(seg.get("start") or 0.0)
            if 0.0 <= s0 <= max_start:
                candidates.append(round(s0, 2))
    if scenes:
        for sc in scenes[:120]:
            s0 = float(sc.get("start") or 0.0)
            if 0.0 <= s0 <= max_start:
                candidates.append(round(s0, 2))

    # Deduplicate while preserving full-timeline coverage
    uniq = sorted({round(max(0.0, min(max_start, c)), 2) for c in candidates})
    best_s = uniq[0]
    best_score = -1.0

    for ws in uniq:
        we = min(total_duration, ws + short_len)
        score = 0.0
        if transcript_segments:
            for seg in transcript_segments:
                s0 = float(seg.get("start") or 0.0)
                s1 = float(seg.get("end") or s0)
                ov = min(we, s1) - max(ws, s0)
                if ov <= 0.0:
                    continue
                txt = str(seg.get("text") or "").lower()
                words = txt.split()
                score += ov * 1.4 + len(words) * 0.8
                if "?" in txt:
                    score += 5.0
                if any(k in words for k in _SHORT_HOOK_WORDS):
                    score += 4.0
                if abs(s0 - ws) <= 1.2:
                    score += 3.0
        elif active_segments:
            active_ov = 0.0
            for seg in active_segments:
                s0 = float(seg.get("start") or 0.0)
                s1 = float(seg.get("end") or s0)
                ov = min(we, s1) - max(ws, s0)
                if ov > 0.0:
                    active_ov += ov
                    score += ov * 2.0
                    if abs(s0 - ws) <= 1.0:
                        score += 2.5
            # Heavily reward windows starting cleanly on active speech rather than quiet intros
            if active_segments and any(float(sg["start"]) <= ws + 0.6 and float(sg["end"]) >= ws + 2.0 for sg in active_segments):
                score += 6.0
        else:
            # Prefer engaging early-mid portion over dead tail or opening setup
            center_bias = 1.0 - abs(((ws + we) * 0.5) / max(total_duration, 1.0) - 0.38)
            score = max(0.1, center_bias * 8.0)

        # Real FFmpeg audio RMS energy boost: picks loudest talking/action peaks over quiet intros
        if energy_curve:
            in_win = [e for e in energy_curve if float(e["end"]) > ws and float(e["start"]) < we]
            if in_win:
                avg_db = sum(float(e["rms_db"]) for e in in_win) / len(in_win)
                peak_db = max(float(e["rms_db"]) for e in in_win)
                # Map -45dB..0dB cleanly into positive 0..45 energy score
                score += max(0.0, avg_db + 45.0) * 0.85 + max(0.0, peak_db + 45.0) * 0.35

        # Visual cut dynamism bonus (active scene edits score higher than static dead cam)
        if scenes:
            cut_hits = sum(1 for sc in scenes if ws < float(sc.get("start") or 0.0) < we)
            score += min(12.0, cut_hits * 2.2)

        # Slightly penalize dead 0.0 intro unless it genuinely dominates energy/speech
        if ws > 1.5 and score > 0:
            score += 1.2
        if score > best_score:
            best_score = score
            best_s = ws

    return (round(best_s, 3), round(min(total_duration, best_s + short_len), 3))


class AutoEditorAI:
    """Automatic & AI-assisted video editing planner and non-destructive timeline builder."""

    def __init__(self, db: Optional[Database] = None, live_frame_path: Optional[Path] = None) -> None:
        self.db = db or get_db()
        self.storage_root = self.db.db_path.parent.parent if db is not None else DEFAULT_STORAGE_ROOT
        self.gemini = GeminiService(self.db)
        self.ollama = OllamaService(self.db)
        self.live_frame_path = live_frame_path

    def build_edit_project(
        self,
        req: AutoEditRequest,
        progress_cb: Optional[Callable[..., None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        paths = ensure_storage_layout(self.storage_root)
        video = self.db.get_video(req.video_id)
        if not video:
            raise FileNotFoundError(f"Source video not found: {req.video_id}")
        vp = Path(video["file_path"])
        if not vp.exists():
            raise FileNotFoundError(f"Source video missing on disk: {vp}")

        probe = probe_media(vp)
        duration = max(probe.get("duration", video.get("duration", 1.0)), 0.5)
        w, h = (1080, 1920) if req.target_aspect == "9:16" else ((1080, 1080) if req.target_aspect == "1:1" else (1920, 1080))
        is_short_916 = req.target_aspect == "9:16"
        short_target = float(min(60, max(10, int(req.target_duration_sec or 30)))) if is_short_916 else None

        # Preload cached transcript & active speech segments so 9:16 mode picks a <=60s highlight BEFORE running ASR
        cached_tr: Optional[Dict[str, Any]] = None
        if video.get("transcript_path") and Path(video["transcript_path"]).exists():
            try:
                loaded_tr = json.loads(Path(video["transcript_path"]).read_text(encoding="utf-8"))
                if isinstance(loaded_tr.get("segments"), list):
                    cached_tr = loaded_tr
            except Exception:
                cached_tr = None

        ae_res = detect_active_segments_auto_editor(vp) if req.remove_silence else {"active_segments": [], "energy_curve": []}
        energy_curve = ae_res.get("energy_curve") or (analyze_audio_energy_timeline(vp).get("energy_curve") if probe.get("has_audio", True) else [])
        if progress_cb:
            progress_cb(12.0, "Scanning scenes & peak action moments across full video", round(max(2.0, min(10.0, duration * 0.02)), 1))
        scenes = detect_scenes(
            vp,
            threshold=27.0,
            min_scene_len_sec=1.0,
            progress_cb=(lambda p, m: progress_cb(round(12.0 + (p / 100.0) * 10.0, 1), m, 6.0)) if progress_cb else None,
        )

        win_start, win_end = 0.0, duration
        if is_short_916 and short_target is not None:
            if (
                req.short_window_start is not None
                and req.short_window_end is not None
                and req.short_window_end > req.short_window_start
            ):
                win_start = max(0.0, min(duration - 1.0, float(req.short_window_start)))
                win_end = min(duration, max(win_start + 1.0, min(win_start + 60.0, float(req.short_window_end))))
            elif duration > short_target + 0.5:
                win_start, win_end = select_best_short_window(
                    duration,
                    short_target,
                    (cached_tr or {}).get("segments"),
                    ae_res.get("active_segments"),
                    scenes=scenes,
                    energy_curve=energy_curve,
                )

        if self.live_frame_path is not None:
            extract_preview_frame(
                vp,
                self.live_frame_path,
                at_sec=min(win_end, win_start + min(2.0, (win_end - win_start) * 0.25)),
                target_w=w,
                target_h=h,
            )

        if progress_cb and is_short_916:
            progress_cb(23.0, f"Locked best {int(win_end - win_start)}s Short highlight ({win_start:.1f}s–{win_end:.1f}s)", 4.0)
        if is_short_916 and duration > (win_end - win_start) + 0.5:
            scoped_scenes = []
            for sc in scenes:
                s0 = max(win_start, float(sc["start"]))
                s1 = min(win_end, float(sc["end"]))
                if s1 - s0 >= 0.35:
                    scoped_scenes.append({**sc, "start": round(s0, 3), "end": round(s1, 3), "duration": round(s1 - s0, 3)})
            if scoped_scenes:
                scenes = scoped_scenes
            else:
                scenes = [{"scene_id": "short_01", "start": round(win_start, 3), "end": round(win_end, 3), "duration": round(win_end - win_start, 3)}]

        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Auto-edit cancelled by user")

        win_dur = max(1.0, win_end - win_start)
        est_asr = round(max(3.0, min(55.0, win_dur * 0.06)), 1)
        if progress_cb:
            progress_cb(26.0, f"Transcribing {'Short highlight' if is_short_916 else 'speech'} with Faster-Whisper", est_asr)

        last_frame_ts = {"t": time.monotonic(), "idx": 0}

        def _asr_prog(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(round(26.0 + (pct / 100.0) * 32.0, 1), msg, max(2.0, round(est_asr * (1.0 - pct / 100.0) + 6.0, 1)))
            if self.live_frame_path is not None and (time.monotonic() - last_frame_ts["t"]) >= 3.0:
                last_frame_ts["t"] = time.monotonic()
                fracs = [0.15, 0.35, 0.55, 0.75]
                ts = win_start + win_dur * fracs[last_frame_ts["idx"] % len(fracs)]
                last_frame_ts["idx"] += 1
                extract_preview_frame(vp, self.live_frame_path, at_sec=ts, target_w=w, target_h=h)

        transcript: Dict[str, Any] = {"segments": [], "text": ""}
        if req.add_subtitles and probe.get("has_audio", True):
            if cached_tr is not None:
                if is_short_916 and duration > win_dur + 0.5:
                    sub_segs = [
                        seg for seg in cached_tr.get("segments", [])
                        if float(seg.get("end", 0)) > win_start and float(seg.get("start", 0)) < win_end
                    ]
                    transcript = {**cached_tr, "segments": sub_segs, "text": " ".join(s.get("text", "") for s in sub_segs)}
                else:
                    transcript = cached_tr
            else:
                try:
                    transcript = transcribe_video(
                        vp,
                        model_size=req.whisper_model,
                        language=req.transcript_language,
                        progress_cb=_asr_prog,
                        cancel_event=cancel_event,
                        prefer_gemini_hinglish=req.prefer_gemini,
                        clip_start=win_start if (is_short_916 and duration > win_dur + 0.5) else None,
                        clip_end=win_end if (is_short_916 and duration > win_dur + 0.5) else None,
                    )
                    if not (is_short_916 and duration > win_dur + 0.5) and transcript.get("transcript_path"):
                        self.db.update_video_fields(req.video_id, transcript_path=transcript["transcript_path"])
                except InterruptedError:
                    raise
                except Exception:
                    transcript = {"segments": [], "text": ""}

        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Auto-edit cancelled by user")

        if progress_cb:
            progress_cb(62.0, "Analyzing silence & audio levels", 4.0)
        if is_short_916 and ae_res.get("active_segments"):
            ae_res["active_segments"] = [
                {"start": round(max(win_start, float(s["start"])), 3), "end": round(min(win_end, float(s["end"])), 3)}
                for s in ae_res["active_segments"]
                if min(win_end, float(s["end"])) - max(win_start, float(s["start"])) >= 0.25
            ]
        if progress_cb:
            progress_cb(70.0, "Detecting peak loudness & silent gaps", 3.0)
        audio_stats = detect_audio_clipping_and_silence(vp, duration)
        if is_short_916:
            audio_stats["silent_intervals"] = [
                si for si in audio_stats.get("silent_intervals", [])
                if min(win_end, float(si["end"])) > max(win_start, float(si["start"]))
            ]
        if progress_cb:
            progress_cb(76.0, "Designing retention cuts & transition pacing", 2.5)

        # 4. Reference style profile (optional)
        style_profile = self.db.get_style_profile(req.style_profile_id) if req.style_profile_id else None

        # 5. Representative contact sheet (only sent to Gemini if consent enabled)
        sheet_path = paths["Projects"] / f"{req.video_id}_analysis_sheet.jpg"
        create_contact_sheet(vp, sheet_path, cols=3, rows=3)

        # 6. Build structured prompt spanning the FULL 0..duration timeline evenly (never truncate long videos!)
        all_segs = transcript.get("segments", []) or []
        if len(all_segs) <= 60:
            transcript_snippets = [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in all_segs]
        else:
            step_idx = len(all_segs) / 60.0
            transcript_snippets = [
                {"start": all_segs[int(i * step_idx)]["start"], "end": all_segs[int(i * step_idx)]["end"], "text": all_segs[int(i * step_idx)]["text"]}
                for i in range(60)
            ]

        if len(scenes) <= 28:
            prompt_scenes = scenes
        else:
            # Merge scenes cleanly into <=24 contiguous intervals so full duration is represented
            group_sz = max(2, len(scenes) // 24 + 1)
            prompt_scenes = []
            for gi in range(0, len(scenes), group_sz):
                blk = scenes[gi : gi + group_sz]
                prompt_scenes.append({
                    "scene_id": f"block_{len(prompt_scenes) + 1:02d}",
                    "start": blk[0]["start"],
                    "end": blk[-1]["end"],
                    "duration": round(float(blk[-1]["end"]) - float(blk[0]["start"]), 2),
                })

        if is_short_916 and short_target is not None:
            prompt = (
                f"Generate a punchy, high-retention 9:16 VERTICAL SHORT editing plan (~{short_target:.0f}s target, STRICT MAX 60.0s).\n"
                f"Analyze ONLY the selected highlight window {win_start:.2f}s to {win_end:.2f}s | Target aspect: 9:16\n"
                f"Style profile: {json.dumps(style_profile['ai_profile'] if style_profile else 'balanced')}\n"
                f"Highlight Scenes ({win_start:.1f}s..{win_end:.1f}s): {json.dumps(prompt_scenes)}\n"
                f"Silent intervals inside highlight: {json.dumps(audio_stats.get('silent_intervals', [])[:15])}\n"
                f"Transcript segments inside highlight: {json.dumps(transcript_snippets)}\n"
                f"CRITICAL RULES: Keep EVERY instruction strictly between {win_start:.2f}s and {win_end:.2f}s. Total output MUST stay <= {min(60.0, short_target):.1f}s and never include footage outside this Short highlight window."
            )
        else:
            prompt = (
                "Generate a structured JSON video editing plan covering the COMPLETE video from 0.0s to the end.\n"
                f"Video duration: {duration:.2f}s | Target aspect: {req.target_aspect}\n"
                f"Style profile: {json.dumps(style_profile['ai_profile'] if style_profile else 'balanced')}\n"
                f"Full Scenes (0..{duration:.1f}s): {json.dumps(prompt_scenes)}\n"
                f"Silent intervals to trim if non-essential: {json.dumps(audio_stats.get('silent_intervals', [])[:20])}\n"
                f"Evenly sampled transcript segments: {json.dumps(transcript_snippets)}\n"
                f"CRITICAL RULES: You MUST generate instructions spanning 0.0s all the way to {duration:.1f}s (up to ~18 cohesive instructions). Never omit the second half of the video. "
                "Every instruction must have valid 0 <= start_time < end_time <= duration and must not overlap earlier instructions. "
                "Use action='cut' for dead silence/mistakes, 'keep' or 'highlight' for strong content, 'speed_up' for slow transitions."
            )

        engine_used = "local_rules"
        fallback_notice = None
        plan: Optional[EditingPlan] = None

        if req.prefer_gemini:
            ready, reason = self.gemini.is_ready()
            if ready:
                try:
                    use_media = self.gemini.get_settings().get("allow_cloud_media_upload", False)
                    plan = self.gemini.generate_structured(
                        prompt=prompt,
                        schema_model=EditingPlan,
                        task_type="auto_edit_plan",
                        media_paths=[sheet_path] if use_media else None,
                    )
                    engine_used = "gemini"
                except (GeminiQuotaExhaustedError, GeminiConsentRequiredError, Exception) as exc:
                    fallback_notice = f"Gemini fallback activated: {exc}"
            else:
                fallback_notice = f"Gemini unavailable ({reason}); using local AI."

        if plan is None:
            try:
                st = self.ollama.get_status()
                if st.get("running") and st.get("selected_model"):
                    plan = self.ollama.generate_structured(prompt=prompt, schema_model=EditingPlan)
                    engine_used = "ollama"
            except Exception as exc:
                fallback_notice = (fallback_notice or "") + f" | Ollama skipped: {exc}"

        if plan is None or not plan.instructions:
            # Deterministic local intelligent editing plan combining Auto-Editor + PySceneDetect + transcript
            plan = self._build_deterministic_plan(
                duration=win_end if is_short_916 else duration,
                scenes=scenes,
                active_segments=ae_res.get("active_segments", []),
                silent_intervals=audio_stats.get("silent_intervals", []),
                style_profile=style_profile,
                req=req,
                min_start=win_start if is_short_916 else 0.0,
            )
        elif not is_short_916:
            # Safety guard: if LLM truncated long 16:9 video before reaching the end, preserve remaining full-video tail cleanly
            covered_end = max((float(ins.end_time) for ins in plan.instructions), default=0.0)
            if duration > 15.0 and covered_end < duration - 4.0:
                tail_start = max(0.0, covered_end)
                tail_scenes = [sc for sc in prompt_scenes if float(sc["end"]) > tail_start + 0.5]
                if tail_scenes:
                    for idx, sc in enumerate(tail_scenes):
                        s0 = max(tail_start, float(sc["start"]))
                        e0 = min(duration, float(sc["end"]))
                        if e0 - s0 >= 0.4:
                            plan.instructions.append(
                                GeminiEditingInstruction(
                                    scene_id=str(sc.get("scene_id") or f"tail_{idx + 1}"),
                                    start_time=round(s0, 3),
                                    end_time=round(e0, 3),
                                    action="keep",
                                    transition="none",
                                    subtitle_style=req.subtitle_style,
                                    zoom="subtle" if idx % 2 == 0 else "none",
                                    reason="Preserved full-video continuation beyond initial AI window",
                                )
                            )
                elif duration - tail_start >= 0.5:
                    plan.instructions.append(
                        GeminiEditingInstruction(
                            scene_id="tail_full",
                            start_time=round(tail_start, 3),
                            end_time=round(duration, 3),
                            action="keep",
                            transition="none",
                            subtitle_style=req.subtitle_style,
                            zoom="subtle",
                            reason="Preserved remaining raw video duration cleanly",
                        )
                    )

        # 7. Compile validated instructions into non-destructive TimelineState
        if progress_cb:
            progress_cb(85.0, "Compiling styled multi-track timeline", 2.0)
        lut_preset = "none"
        color_targets = {"brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "gamma": 1.0, "blur": 0.0, "glow": 0.0}
        sub_style = req.subtitle_style
        if style_profile:
            ap = style_profile.get("ai_profile") or {}
            mood = ap.get("color_mood", "none")
            if mood in ("cinematic_warm", "teal_orange", "vibrant_creator", "bw_dramatic"):
                lut_preset = mood
            ct = (style_profile.get("metrics") or {}).get("color_targets") or {}
            color_targets["contrast"] = float(ct.get("contrast", 1.0))
            color_targets["saturation"] = float(ct.get("saturation", 1.0))
            color_targets["brightness"] = float(ct.get("brightness", 0.0))
            if ap.get("subtitle_style"):
                sub_style = str(ap["subtitle_style"])

        clips: List[TimelineClip] = []
        cursor = 0.0
        kept_idx = 0
        prev_raw_end = win_start if is_short_916 else 0.0
        max_out_sec = min(60.0, short_target) if (is_short_916 and short_target is not None) else None
        max_src_bound = win_end if is_short_916 else duration
        for ins in plan.instructions:
            if ins.action == "cut":
                continue
            if max_out_sec is not None and cursor >= max_out_sec - 0.15:
                break
            s = max(prev_raw_end, min(ins.start_time, max_src_bound - 0.1))
            e = min(max_src_bound, max(s + 0.2, ins.end_time))
            if e - s < 0.25:
                continue
            speed = ins.speed if ins.action == "speed_up" else 1.0
            if max_out_sec is not None:
                rem_out = max_out_sec - cursor
                if ((e - s) / max(0.25, speed)) > rem_out:
                    e = min(max_src_bound, round(s + rem_out * max(0.25, speed), 3))
                    if e - s < 0.25:
                        break
            prev_raw_end = e
            is_contiguous = kept_idx > 0 and abs(s - (clips[-1].source_end if clips else s)) < 0.25
            trans_in = "none" if is_contiguous else (_TRANSITION_ALIAS.get(ins.transition, "crossfade") if kept_idx > 0 else "none")
            clip = TimelineClip(
                id=f"clip_{uuid.uuid4().hex[:8]}",
                track_id="v1",
                source_path=str(vp),
                video_id=video["id"],
                label=f"{ins.scene_id} ({ins.action})",
                clip_type="video",
                source_start=round(s, 3),
                source_end=round(e, 3),
                timeline_start=round(cursor, 3),
                speed=round(speed, 2),
                transition_in=trans_in,  # type: ignore[arg-type]
                transition_duration=0.35 if trans_in != "none" else 0.0,
                color=dict(color_targets),
                lut_preset=lut_preset,
                zoom_effect=ins.zoom,
            )
            clips.append(clip)
            cursor += clip.duration
            kept_idx += 1

        if not clips:
            fb_end = min(max_src_bound, win_start + (max_out_sec or duration)) if is_short_916 else duration
            clips.append(
                TimelineClip(
                    id=f"clip_{uuid.uuid4().hex[:8]}",
                    track_id="v1",
                    source_path=str(vp),
                    video_id=video["id"],
                    label="Short Highlight" if is_short_916 else "Full Clip",
                    clip_type="video",
                    source_start=round(win_start, 3),
                    source_end=round(max(win_start + 0.5, fb_end), 3),
                    timeline_start=0.0,
                    color=dict(color_targets),
                    lut_preset=lut_preset,
                )
            )

        base_timeline = TimelineState(
            width=w,
            height=h,
            fps=probe.get("fps", 30.0) or 30.0,
            aspect_ratio=req.target_aspect,
            noise_reduction=True,
            normalize_audio=True,
            subtitle_style=sub_style,
            clips=clips,
            target_duration_sec=int(short_target) if short_target is not None else None,
        )
        timeline = apply_pro_retention_polish(
            base_timeline,
            transcript_segments=transcript.get("segments", []),
            style_profile=style_profile,
            storage_root=self.storage_root,
            fallback_title=video["title"],
            include_bgm=True,
            enable_internet_broll=req.enable_internet_broll,
        )

        proj_id = f"proj_{uuid.uuid4().hex[:10]}"
        # Generate timeline-synced ASS subtitles (remapped cleanly to cuts, transitions, and speed-ramps)
        v1_final = [c for c in timeline.clips if c.clip_type == "video" and c.track_id == "v1"]
        tl_segs = remap_transcript_to_timeline(transcript.get("segments", []), v1_final)
        ass_path = paths["Subtitles"] / f"{proj_id}_{sub_style}.ass"
        build_animated_ass(
            tl_segs,
            ass_path,
            template=sub_style,
            play_res_x=w,
            play_res_y=h,
        )

        now = utc_now_iso()
        proj_data = {
            "id": proj_id,
            "name": req.project_name or f"{video['title']} ({req.mode.replace('_', ' ').title()})",
            "mode": req.mode,
            "source_video_id": req.video_id,
            "style_profile_id": req.style_profile_id,
            "timeline": timeline.model_dump(),
            "undo_stack": [],
            "redo_stack": [],
            "width": w,
            "height": h,
            "fps": timeline.fps,
            "status": "planned",
            "created_at": now,
            "updated_at": now,
        }
        self.db.create_project(proj_data)
        emit_progress(
            progress_cb,
            94.0,
            "Applying Pro Retention beats, SFX & Hook titles",
            1.0,
            extra={
                "preview_clips": [c.model_dump() for c in timeline.clips if c.clip_type in ("video", "broll", "text")],
                "preview_aspect": req.target_aspect,
            },
        )

        if self.live_frame_path is not None:
            v1_live = [c for c in timeline.clips if c.clip_type == "video" and c.track_id == "v1"]
            if v1_live:
                c0 = v1_live[0]
                mid_t = min(c0.source_end, c0.source_start + min(0.5, max(0.0, c0.duration * 0.25)))
                extract_preview_frame(
                    Path(c0.source_path),
                    self.live_frame_path,
                    at_sec=mid_t,
                    target_w=w,
                    target_h=h,
                    color=c0.color,
                    lut_preset=c0.lut_preset,
                )

        return {
            "project": proj_data,
            "editing_plan": plan.model_dump(),
            "transcript": transcript,
            "ass_subtitle_path": str(ass_path),
            "engine_used": engine_used,
            "fallback_notice": fallback_notice,
            "broll_suggestions": [
                {"at_second": round(c.timeline_start, 1), "topic": f"Insert relevant B-roll for '{c.label}'"}
                for c in clips[:3]
            ],
        }

    def _build_deterministic_plan(
        self,
        duration: float,
        scenes: List[Dict[str, Any]],
        active_segments: List[Dict[str, float]],
        silent_intervals: List[Dict[str, float]],
        style_profile: Optional[Dict[str, Any]],
        req: AutoEditRequest,
        min_start: float = 0.0,
    ) -> EditingPlan:
        instructions: List[GeminiEditingInstruction] = []
        sub_style = req.subtitle_style
        default_zoom = "subtle"
        default_trans = "crossfade"
        if style_profile:
            ap = style_profile.get("ai_profile") or {}
            if ap.get("zoom_pattern") in ("none", "subtle", "punch_in", "slow_push"):
                default_zoom = ap["zoom_pattern"]
            if ap.get("preferred_transition") in ("none", "crossfade", "fade_in", "fade_out", "zoom_in", "zoom_out"):
                default_trans = ap["preferred_transition"]

        # Prefer active segments from Auto-Editor if clean and non-empty (merge tiny gaps <= 0.7s so long raw videos stay cohesive!)
        if req.remove_silence and active_segments:
            merged_active: List[Dict[str, float]] = []
            for seg in active_segments:
                s = max(min_start, float(seg["start"]))
                e = min(duration, float(seg["end"]))
                if e - s < 0.2:
                    continue
                if merged_active and s - merged_active[-1]["end"] <= 0.7:
                    merged_active[-1]["end"] = max(merged_active[-1]["end"], e)
                else:
                    merged_active.append({"start": s, "end": e})
            for idx, seg in enumerate(merged_active, start=1):
                s = seg["start"]
                e = seg["end"]
                if e - s < 0.35:
                    continue
                instructions.append(
                    GeminiEditingInstruction(
                        scene_id=f"seg_{idx:02d}",
                        start_time=round(s, 3),
                        end_time=round(e, 3),
                        action="keep",
                        transition=default_trans if idx > 1 else "fade_in",
                        subtitle_style=sub_style,
                        zoom=default_zoom if idx % 2 == 1 else "none",
                        reason="Active speech/action segment preserved by Auto-Editor silence removal",
                    )
                )
        else:
            # Cut silent intervals > 1.8s out of scenes
            for idx, sc in enumerate(scenes, start=1):
                s = float(sc["start"])
                e = float(sc["end"])
                is_silent = any(si["start"] <= s and si["end"] >= e for si in silent_intervals)
                instructions.append(
                    GeminiEditingInstruction(
                        scene_id=sc["scene_id"],
                        start_time=round(s, 3),
                        end_time=round(e, 3),
                        action="cut" if (req.remove_silence and is_silent) else "keep",
                        transition=default_trans if idx > 1 else "none",
                        subtitle_style=sub_style,
                        zoom=default_zoom if idx % 2 == 1 else "none",
                        reason="Silent interval trimmed" if is_silent else "Detected scene preserved",
                    )
                )

        return EditingPlan(
            summary=f"Generated local {req.mode} plan across {len(instructions)} segments.",
            target_aspect=req.target_aspect,
            instructions=instructions,
        )
