from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np
from faster_whisper import WhisperModel

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout
from .ffmpeg_engine import extract_audio_wav

_MODEL_LOCK = threading.Lock()
_LOADED_MODELS: Dict[tuple[str, str, str], WhisperModel] = {}


def _get_whisper_model(model_size: str = "small", device: str = "cpu", compute_type: str = "int8") -> WhisperModel:
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    cache_dir = paths["Models"] / "whisper"
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = (model_size, device, compute_type)
    with _MODEL_LOCK:
        if key not in _LOADED_MODELS:
            cpu_threads = min(8, max(2, (os.cpu_count() or 4) // 2))
            _LOADED_MODELS[key] = WhisperModel(
                model_size,
                device=device,
                compute_type=compute_type,
                cpu_threads=cpu_threads,
                download_root=str(cache_dir),
            )
        return _LOADED_MODELS[key]


def _load_wav_float32(wav_path: Path) -> tuple[np.ndarray, float]:
    """Load 16kHz PCM WAV via stdlib wave (avoids PyAV metadata_errors incompatibility)."""
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        sr = float(wf.getframerate() or 16000)
        ch = wf.getnchannels() or 1
        arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if ch > 1:
            arr = arr.reshape(-1, ch).mean(axis=1)
        dur = len(arr) / max(sr, 1.0)
        return arr, dur


import re

_CORRUPT_SCRIPT_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\u0B80-\u0BFF\u0C00-\u0C7F\u0C80-\u0CFF\u0D00-\u0D7F]")


def _has_corrupt_mixed_script(text: str) -> bool:
    """Detect Urdu/Arabic/Dravidian hallucination artifacts produced by Whisper on Hinglish audio."""
    return bool(_CORRUPT_SCRIPT_RE.search(text or ""))


def _realign_text_into_segments(original_segs: List[Dict[str, Any]], rewritten_texts: List[str]) -> List[Dict[str, Any]]:
    updated: List[Dict[str, Any]] = []
    for seg, new_txt in zip(original_segs, rewritten_texts):
        clean_txt = " ".join(str(new_txt or "").split()).strip()
        if not clean_txt:
            clean_txt = str(seg.get("text") or "").strip()
        s0 = float(seg["start"])
        e0 = max(s0 + 0.1, float(seg["end"]))
        toks = clean_txt.split()
        words = []
        if toks:
            step = (e0 - s0) / len(toks)
            for i, tok in enumerate(toks):
                words.append({"word": tok, "start": round(s0 + i * step, 3), "end": round(s0 + (i + 1) * step, 3), "probability": 0.95})
        updated.append({**seg, "text": clean_txt, "words": words})
    return updated


def _transliterate_hinglish_with_gemini(segments: List[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    """Use configured Gemini text model to convert Hindi/English speech cleanly into crisp Roman Hinglish."""
    if not segments:
        return None
    try:
        from pydantic import BaseModel, Field
        from .gemini_service import GeminiService

        svc = GeminiService()
        ready, _ = svc.is_ready()
        if not ready:
            return None

        class _HinglishBatch(BaseModel):
            lines: List[str] = Field(default_factory=list)

        out_segs: List[Dict[str, Any]] = []
        batch_size = 24
        for start_idx in range(0, len(segments), batch_size):
            batch = segments[start_idx : start_idx + batch_size]
            src_lines = [str(s.get("text") or "").strip() for s in batch]
            prompt = (
                "Convert each spoken caption line below into natural, crisp Roman Hinglish (Hindi+English written in clean A-Z English letters, preserving technical terms like AI, Python, SIP, Mutual Fund, Google).\n"
                f"Return EXACTLY {len(src_lines)} strings in the `lines` JSON array matching the input order 1-to-1.\n"
                f"Input lines: {json.dumps(src_lines, ensure_ascii=False)}"
            )
            res = svc.generate_structured(prompt=prompt, schema_model=_HinglishBatch, task_type="hinglish_translit")
            if len(res.lines) != len(batch):
                return None
            out_segs.extend(_realign_text_into_segments(batch, res.lines))
        return out_segs
    except Exception:
        return None


def transcribe_video(
    video_path: Path,
    model_size: str = "base",
    language: Optional[str] = None,
    device: str = "cpu",
    compute_type: str = "int8",
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    prefer_gemini_hinglish: bool = True,
    clip_start: Optional[float] = None,
    clip_end: Optional[float] = None,
) -> Dict[str, Any]:
    """Run local Faster-Whisper ASR with word timestamps, Hinglish/English cleanup, and disk cache."""
    paths = ensure_storage_layout(DEFAULT_STORAGE_ROOT)
    stat = video_path.stat()
    has_win = clip_start is not None and clip_end is not None and clip_end > clip_start
    base_ts = max(0.0, float(clip_start)) if has_win else 0.0
    sig_extra = f"|{base_ts:.2f}|{float(clip_end):.2f}" if has_win else ""
    file_sig = hashlib.sha1(f"{video_path.resolve()}|{stat.st_size}|{int(stat.st_mtime)}{sig_extra}".encode("utf-8")).hexdigest()[:12]
    lang_mode = (language or "auto").strip().lower() or "auto"

    # On CPU-only long (>4 min) media, automatically prefer 'tiny' over 'small'/'medium' so transcription finishes smoothly
    effective_model = model_size
    wav_path = paths["Audio"] / f"{file_sig}_16k.wav"
    if not wav_path.exists():
        extract_audio_wav(
            video_path,
            wav_path,
            start_sec=base_ts if has_win else None,
            end_sec=float(clip_end) if has_win else None,
        )

    audio_np, wav_dur = _load_wav_float32(wav_path)
    if device == "cpu" and wav_dur > 240.0 and effective_model in ("small", "medium", "large-v2", "large-v3"):
        effective_model = "tiny"

    transcript_json = paths["Subtitles"] / f"{file_sig}_{effective_model}_{lang_mode}.transcript.json"
    srt_path = paths["Subtitles"] / f"{file_sig}_{effective_model}_{lang_mode}.srt"
    if transcript_json.exists() and srt_path.exists():
        try:
            cached = json.loads(transcript_json.read_text(encoding="utf-8"))
            if isinstance(cached.get("segments"), list) and not _has_corrupt_mixed_script(cached.get("text", "")):
                if progress_cb:
                    progress_cb(100.0, f"Loaded cached Whisper '{effective_model}' transcript")
                return cached
        except Exception:
            pass

    if progress_cb:
        progress_cb(5.0, f"Loading Whisper '{effective_model}' model")
    model = _get_whisper_model(model_size=effective_model, device=device, compute_type=compute_type)

    sr = 16000
    chunk_sec = 90.0
    total_dur = max(wav_dur, 1.0)

    def _run_chunks(task_name: str, whisper_lang: Optional[str], initial_prompt: Optional[str] = None) -> tuple[List[Dict[str, Any]], List[str], str, float]:
        segs_out: List[Dict[str, Any]] = []
        txt_parts: List[str] = []
        det_lang = whisper_lang or "en"
        det_prob = 1.0
        seg_idx = 0
        offset_s = 0.0
        while offset_s < wav_dur:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Transcription cancelled by user")
            s_idx = int(offset_s * sr)
            e_idx = min(len(audio_np), int((offset_s + chunk_sec) * sr))
            chunk_arr = audio_np[s_idx:e_idx]
            if len(chunk_arr) < int(0.4 * sr):
                break
            kw: Dict[str, Any] = {
                "task": task_name,
                "word_timestamps": True,
                "vad_filter": True,
                "vad_parameters": {"min_silence_duration_ms": 380},
                "condition_on_previous_text": False,
                "repetition_penalty": 1.18,
                "no_repeat_ngram_size": 3,
            }
            if whisper_lang:
                kw["language"] = whisper_lang
            elif offset_s > 0.0 and task_name == "transcribe":
                kw["language"] = det_lang
            if initial_prompt and offset_s == 0.0:
                kw["initial_prompt"] = initial_prompt

            segments_gen, info = model.transcribe(chunk_arr, **kw)
            if offset_s == 0.0:
                det_lang = getattr(info, "language", det_lang) or det_lang
                det_prob = round(float(getattr(info, "language_probability", 1.0)), 3)

            for seg in segments_gen:
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Transcription cancelled by user")
                words = []
                if seg.words:
                    for w in seg.words:
                        words.append(
                            {
                                "word": w.word.strip(),
                                "start": round(float(w.start) + offset_s + base_ts, 3),
                                "end": round(float(w.end) + offset_s + base_ts, 3),
                                "probability": round(float(w.probability), 3),
                            }
                        )
                text = seg.text.strip()
                if not text:
                    continue
                txt_parts.append(text)
                segs_out.append(
                    {
                        "id": seg_idx,
                        "start": round(float(seg.start) + offset_s + base_ts, 3),
                        "end": round(float(seg.end) + offset_s + base_ts, 3),
                        "text": text,
                        "words": words,
                    }
                )
                seg_idx += 1

            chunk_done_sec = min(total_dur, offset_s + (e_idx - s_idx) / sr)
            if progress_cb:
                pct = min(98.0, max(8.0, (chunk_done_sec / total_dur) * 100.0))
                progress_cb(pct, f"Transcribing speech ({int(chunk_done_sec)}s / {int(total_dur)}s)")
            offset_s += chunk_sec
            time.sleep(0.01)
        return segs_out, txt_parts, det_lang, det_prob

    # Pick clean transcription/translation pipeline preventing Urdu/Tamil script corruption on Hinglish audio
    probe_chunk = audio_np[: min(len(audio_np), int(25 * sr))]
    if lang_mode in ("auto", "en", "hinglish") and len(probe_chunk) >= int(0.8 * sr):
        probe_gen, p_info = model.transcribe(
            probe_chunk,
            vad_filter=True,
            condition_on_previous_text=False,
            repetition_penalty=1.18,
            no_repeat_ngram_size=3,
        )
        p_txt = " ".join(s.text.strip() for s in probe_gen)
        p_lang = getattr(p_info, "language", "en") or "en"
        p_prob = float(getattr(p_info, "language_probability", 1.0))
    else:
        p_txt, p_lang, p_prob = "", lang_mode, 1.0

    out_lang = lang_mode
    if lang_mode == "hi":
        segments, full_text_parts, detected_lang, lang_prob = _run_chunks(
            "transcribe",
            "hi",
            initial_prompt="नमस्ते दोस्तों, आज हम AI, Python, SIP और business के बारे में बात करेंगे।",
        )
        if _has_corrupt_mixed_script(" ".join(full_text_parts)):
            segments, full_text_parts, detected_lang, lang_prob = _run_chunks("translate", None)
            out_lang = "en"
        else:
            out_lang = "hi"
    elif lang_mode == "hinglish":
        if p_lang == "en" and p_prob >= 0.72 and not _has_corrupt_mixed_script(p_txt):
            segments, full_text_parts, detected_lang, lang_prob = _run_chunks("transcribe", "en")
            out_lang = "hinglish"
        else:
            # Best Hinglish quality: clean English/Hindi pass -> Gemini Roman Hinglish transliteration if ready, else Roman phonetic prompt
            gem_ok = False
            if prefer_gemini_hinglish:
                try:
                    from .gemini_service import GeminiService
                    gem_ok = GeminiService().is_ready()[0]
                except Exception:
                    gem_ok = False
            if gem_ok:
                raw_segs, _, detected_lang, lang_prob = _run_chunks(
                    "transcribe",
                    "hi",
                    initial_prompt="नमस्ते दोस्तों, आज हम AI, Python, SIP और business के बारे में बात करेंगे।",
                )
                translit = _transliterate_hinglish_with_gemini(raw_segs)
                if translit and not _has_corrupt_mixed_script(" ".join(s["text"] for s in translit)):
                    segments = translit
                    full_text_parts = [s["text"] for s in segments]
                    out_lang = "hinglish"
                else:
                    segments, full_text_parts, detected_lang, lang_prob = _run_chunks(
                        "transcribe",
                        "en",
                        initial_prompt="Dosto kya haal hai, aaj ek nayi video ke saath maine 7 day challenge start kiya hai, Python aur AI.",
                    )
                    out_lang = "hinglish"
            else:
                segments, full_text_parts, detected_lang, lang_prob = _run_chunks(
                    "transcribe",
                    "en",
                    initial_prompt="Dosto kya haal hai, aaj ek nayi video ke saath maine 7 day challenge start kiya hai, Python aur AI, SIP aur business.",
                )
                out_lang = "hinglish"
    elif lang_mode == "en":
        if p_lang == "en" and p_prob >= 0.68 and not _has_corrupt_mixed_script(p_txt):
            segments, full_text_parts, detected_lang, lang_prob = _run_chunks("transcribe", "en")
        else:
            segments, full_text_parts, detected_lang, lang_prob = _run_chunks("translate", None)
        out_lang = "en"
    else:
        # 'auto' mode: pure English when speech is English; clean translated English when Hindi/Hinglish/regional (never Urdu/Tamil gibberish!)
        if p_lang == "en" and p_prob >= 0.72 and not _has_corrupt_mixed_script(p_txt):
            segments, full_text_parts, detected_lang, lang_prob = _run_chunks("transcribe", "en")
            out_lang = "en"
        else:
            segments, full_text_parts, detected_lang, lang_prob = _run_chunks("translate", None)
            out_lang = "en"

    result = {
        "language": out_lang or detected_lang or "en",
        "source_language": detected_lang or "en",
        "language_probability": lang_prob,
        "duration": round(total_dur, 3),
        "model_used": effective_model,
        "text": " ".join(full_text_parts).strip(),
        "segments": segments,
    }

    write_srt(segments, srt_path)
    result["transcript_path"] = str(transcript_json)
    result["srt_path"] = str(srt_path)
    transcript_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    if progress_cb:
        progress_cb(100.0, f"Transcribed {len(segments)} speech segment(s)")
    return result


def _fmt_srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms_rem = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms_rem:03d}"


def _fmt_ass_time(seconds: float) -> str:
    cs = int(round(max(0.0, seconds) * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs_rem = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs_rem:02d}"


def write_srt(segments: List[Dict[str, Any]], srt_out: Path) -> Path:
    lines: List[str] = []
    for idx, seg in enumerate(segments, start=1):
        lines.append(str(idx))
        lines.append(f"{_fmt_srt_time(seg['start'])} --> {_fmt_srt_time(seg['end'])}")
        lines.append(seg["text"])
        lines.append("")
    srt_out.parent.mkdir(parents=True, exist_ok=True)
    srt_out.write_text("\n".join(lines), encoding="utf-8")
    return srt_out


def _fmt_vtt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms_rem = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms_rem:03d}"


def write_vtt(segments: List[Dict[str, Any]], vtt_out: Path) -> Path:
    lines: List[str] = ["WEBVTT", ""]
    for idx, seg in enumerate(segments, start=1):
        lines.append(str(idx))
        lines.append(f"{_fmt_vtt_time(seg['start'])} --> {_fmt_vtt_time(seg['end'])}")
        lines.append(str(seg.get("text") or "").strip())
        lines.append("")
    vtt_out.parent.mkdir(parents=True, exist_ok=True)
    vtt_out.write_text("\n".join(lines), encoding="utf-8")
    return vtt_out


_CUE_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{3})"
)


def parse_srt_or_vtt(raw_text: str) -> List[Dict[str, Any]]:
    """Parse SRT or WebVTT caption files into clean aligned segment & word dicts."""
    blocks = re.split(r"\r?\n\s*\r?\n", (raw_text or "").strip())
    segs: List[Dict[str, Any]] = []
    idx = 0
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines or lines[0].upper().startswith("WEBVTT"):
            continue
        time_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), -1)
        if time_idx < 0:
            continue
        m = _CUE_TIME_RE.search(lines[time_idx])
        if not m:
            continue

        def _sec(h: Optional[str], mi: str, s: str, ms: str) -> float:
            return int(h or 0) * 3600 + int(mi) * 60 + int(s) + int(ms) / 1000.0

        st = _sec(m.group(1), m.group(2), m.group(3), m.group(4))
        en = _sec(m.group(5), m.group(6), m.group(7), m.group(8))
        txt = " ".join(lines[time_idx + 1 :]).strip()
        txt = re.sub(r"<[^>]+>", "", txt).strip()
        if en > st and txt:
            toks = txt.split()
            step = (en - st) / max(len(toks), 1)
            words = [
                {"word": w, "start": round(st + i * step, 3), "end": round(st + (i + 1) * step, 3), "probability": 0.95}
                for i, w in enumerate(toks)
            ]
            segs.append({"id": idx, "start": round(st, 3), "end": round(en, 3), "text": txt, "words": words})
            idx += 1
    return segs


def translate_transcript_segments(
    segments: List[Dict[str, Any]],
    target_language: str,
    prefer_gemini: bool = True,
) -> tuple[List[Dict[str, Any]], str]:
    """Translate caption segments via Gemini -> Ollama -> clean passthrough, keeping exact segment timing."""
    if not segments:
        return [], "none"
    from pydantic import BaseModel, Field

    class _TranslatedLines(BaseModel):
        lines: List[str] = Field(default_factory=list)

    lang_map = {
        "en": "natural clear English",
        "hi": "natural Hindi (Devanagari script)",
        "hinglish": "conversational Roman Hinglish (A-Z letters)",
        "es": "natural Spanish",
        "fr": "natural French",
    }
    lang_desc = lang_map.get(target_language, target_language)
    out_segs: List[Dict[str, Any]] = []
    engine_used = "original_preserved"
    batch_size = 24

    for i in range(0, len(segments), batch_size):
        batch = segments[i : i + batch_size]
        src_lines = [str(s.get("text") or "").strip() for s in batch]
        prompt = (
            f"Translate each video subtitle line below into {lang_desc}. Keep phrasing punchy and subtitle-length.\n"
            f"Return EXACTLY {len(src_lines)} strings in `lines` matching order 1-to-1.\n"
            f"Lines: {json.dumps(src_lines, ensure_ascii=False)}"
        )
        translated_batch: Optional[List[str]] = None
        if prefer_gemini:
            try:
                from .gemini_service import GeminiService
                gem = GeminiService()
                if gem.is_ready()[0]:
                    res = gem.generate_structured(prompt=prompt, schema_model=_TranslatedLines, task_type="subtitle_translate")
                    if len(res.lines) == len(batch):
                        translated_batch = res.lines
                        engine_used = "gemini"
            except Exception:
                pass
        if translated_batch is None:
            try:
                from .ollama_service import OllamaService
                ol = OllamaService()
                st_o = ol.get_status()
                if st_o.get("running") and st_o.get("selected_model"):
                    res = ol.generate_structured(prompt=prompt, schema_model=_TranslatedLines)
                    if len(res.lines) == len(batch):
                        translated_batch = res.lines
                        engine_used = "ollama"
            except Exception:
                pass
        out_segs.extend(_realign_text_into_segments(batch, translated_batch or src_lines))
    return out_segs, engine_used


SUBTITLE_TEMPLATES = {
    "fintalks_glow": {"font": "Segoe UI", "size": 74, "primary": "&H00C4E22D", "highlight": "&H00FFFFFF", "outline": "&H00082420", "back": "&H00000000", "bold": -1, "outline_w": 4, "shadow": 3, "margin_v": 470},
    "highlight": {"font": "Arial", "size": 68, "primary": "&H00FFFFFF", "highlight": "&H0000E5FF", "outline": "&H00000000", "back": "&H80000000", "bold": -1, "outline_w": 4, "shadow": 2, "margin_v": 280},
    "word_pop": {"font": "Impact", "size": 76, "primary": "&H00FFFFFF", "highlight": "&H0038BDF8", "outline": "&H00000000", "back": "&H80000000", "bold": -1, "outline_w": 4, "shadow": 2, "margin_v": 300},
    "punchy": {"font": "Segoe UI", "size": 72, "primary": "&H0000FFFF", "highlight": "&H0000FF88", "outline": "&H00111111", "back": "&H80000000", "bold": -1, "outline_w": 4, "shadow": 2, "margin_v": 260},
    "studio": {"font": "Segoe UI", "size": 56, "primary": "&H00F4F4F5", "highlight": "&H00818CF8", "outline": "&H0018181B", "back": "&H80000000", "bold": 0, "outline_w": 3, "shadow": 2, "margin_v": 160},
    "minimal": {"font": "Arial", "size": 48, "primary": "&H00FFFFFF", "highlight": "&H00E4E4E7", "outline": "&H00000000", "back": "&H00000000", "bold": 0, "outline_w": 3, "shadow": 1, "margin_v": 120},
}


def build_animated_ass(
    segments: List[Dict[str, Any]],
    ass_out: Path,
    template: str = "highlight",
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    clip_offset: float = 0.0,
    clip_end: Optional[float] = None,
) -> Path:
    """Generate animated ASS subtitles with word-level karaoke highlighting and Hindi/Indic support."""
    tpl = SUBTITLE_TEMPLATES.get(template, SUBTITLE_TEMPLATES["highlight"])
    joined_text = " ".join(str(s.get("text", "")) for s in segments)
    has_indic = any("\u0900" <= ch <= "\u097f" or ch == "₹" for ch in joined_text)
    font_name = "Nirmala UI" if has_indic else tpl["font"]
    header = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {play_res_x}",
            f"PlayResY: {play_res_y}",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            f"Style: Default,{font_name},{tpl['size']},{tpl['primary']},{tpl['highlight']},{tpl['outline']},{tpl.get('back', '&H80000000')},{tpl['bold']},0,0,0,100,100,0,0,1,{tpl.get('outline_w', 4)},{tpl.get('shadow', 2)},2,48,48,{tpl['margin_v']},1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )

    events: List[str] = []
    for seg in segments:
        s_t = float(seg["start"])
        e_t = float(seg["end"])
        if clip_end is not None and (e_t < clip_offset or s_t > clip_end):
            continue
        words = seg.get("words") or []
        if not words:
            rel_s = max(0.0, s_t - clip_offset)
            rel_e = max(rel_s + 0.2, (min(e_t, clip_end) if clip_end else e_t) - clip_offset)
            prefix = r"{\be2}" if template == "fintalks_glow" else ""
            events.append(f"Dialogue: 0,{_fmt_ass_time(rel_s)},{_fmt_ass_time(rel_e)},Default,,0,0,0,,{prefix}{seg['text']}")
            continue

        # Chunk into 2-3 punchy words for mobile Shorts readability
        chunk_size = 2 if (play_res_y > play_res_x and template == "fintalks_glow") else (3 if play_res_y > play_res_x else 6)
        for i in range(0, len(words), chunk_size):
            chunk = words[i : i + chunk_size]
            c_start = max(0.0, float(chunk[0]["start"]) - clip_offset)
            c_end_raw = float(chunk[-1]["end"])
            if clip_end is not None and c_start > (clip_end - clip_offset):
                continue
            c_end = max(c_start + 0.15, (min(c_end_raw, clip_end) if clip_end else c_end_raw) - clip_offset)

            karaoke_tokens: List[str] = []
            for w in chunk:
                dur_cs = max(8, int(round((float(w["end"]) - float(w["start"])) * 100)))
                clean_w = str(w["word"]).replace("{", "").replace("}", "")
                if template in ("word_pop", "fintalks_glow"):
                    karaoke_tokens.append(f"{{\\be2\\kf{dur_cs}\\fscx108\\fscy108}}{clean_w}{{\\fscx100\\fscy100}}")
                else:
                    karaoke_tokens.append(f"{{\\kf{dur_cs}}}{clean_w}")
            line_text = " ".join(karaoke_tokens)
            events.append(f"Dialogue: 0,{_fmt_ass_time(c_start)},{_fmt_ass_time(c_end)},Default,,0,0,0,,{line_text}")

    ass_out.parent.mkdir(parents=True, exist_ok=True)
    ass_out.write_text(header + "\n" + "\n".join(events) + "\n", encoding="utf-8")
    return ass_out
