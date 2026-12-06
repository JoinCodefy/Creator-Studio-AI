from __future__ import annotations

import wave
from pathlib import Path
from typing import Dict, List

import numpy as np

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout

SAMPLE_RATE = 48000

SFX_CATALOG: List[Dict[str, str]] = [
    {"id": "whoosh", "label": "Whoosh Transition", "filename": "whoosh.wav", "role": "sfx"},
    {"id": "whip", "label": "Whip Pan Swish", "filename": "whip.wav", "role": "sfx"},
    {"id": "pop", "label": "Kinetic Pop", "filename": "pop.wav", "role": "sfx"},
    {"id": "boom_hit", "label": "Hook Impact Boom", "filename": "boom_hit.wav", "role": "sfx"},
    {"id": "flash_riser", "label": "Flash Riser", "filename": "flash_riser.wav", "role": "sfx"},
    {"id": "ambient_pad", "label": "Subtle Studio Bed (Loop)", "filename": "lofi_pulse_bg.wav", "role": "bgm"},
]


def _write_stereo_wav(out_path: Path, left: np.ndarray, right: np.ndarray) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    l_clamped = np.clip(left, -0.95, 0.95)
    r_clamped = np.clip(right, -0.95, 0.95)
    interleaved = np.empty(l_clamped.size + r_clamped.size, dtype=np.int16)
    interleaved[0::2] = (l_clamped * 32767.0).astype(np.int16)
    interleaved[1::2] = (r_clamped * 32767.0).astype(np.int16)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(interleaved.tobytes())


def _synth_whoosh(dur: float = 0.38, freq_lo: float = 180.0, freq_hi: float = 2100.0) -> tuple[np.ndarray, np.ndarray]:
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, 1.0, n, endpoint=False)
    rng = np.random.default_rng(42)
    noise = rng.normal(0.0, 1.0, n)
    # Moving bandpass via modulated cosine carrier + smooth bell envelope
    sweep_f = freq_lo + (freq_hi - freq_lo) * np.sin(np.pi * t) ** 1.3
    phase = 2.0 * np.pi * np.cumsum(sweep_f) / SAMPLE_RATE
    body = 0.38 * noise * (np.sin(np.pi * t) ** 1.6) + 0.22 * np.sin(phase) * (np.sin(np.pi * t) ** 1.8)
    # Stereo pan sweep left -> right
    pan = 0.2 + 0.6 * t
    return body * (1.0 - pan * 0.45), body * (0.55 + pan * 0.45)


def _synth_pop() -> tuple[np.ndarray, np.ndarray]:
    dur = 0.14
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False)
    freq = 420.0 * np.exp(-t * 14.0) + 180.0
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    env = np.exp(-t * 28.0) * np.minimum(1.0, t / 0.004)
    sig = 0.55 * np.sin(phase) * env
    return sig, sig


def _synth_boom_hit() -> tuple[np.ndarray, np.ndarray]:
    dur = 0.60
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False)
    rng = np.random.default_rng(7)
    sub_f = 42.0 + 78.0 * np.exp(-t * 11.0)
    phase = 2.0 * np.pi * np.cumsum(sub_f) / SAMPLE_RATE
    sub = 0.62 * np.sin(phase) * np.exp(-t * 4.5) * np.minimum(1.0, t / 0.006)
    snap = 0.25 * rng.normal(0.0, 1.0, n) * np.exp(-t * 45.0)
    sig = sub + snap
    return sig, sig


def _synth_flash_riser() -> tuple[np.ndarray, np.ndarray]:
    dur = 0.42
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, 1.0, n, endpoint=False)
    freq = 320.0 + 1850.0 * (t ** 2.1)
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    env = (t ** 1.7) * np.where(t > 0.9, (1.0 - t) / 0.1, 1.0)
    rng = np.random.default_rng(99)
    shimmer = 0.18 * rng.normal(0.0, 1.0, n) * env
    tone = 0.26 * np.sin(phase) * env
    sig = tone + shimmer
    return sig * 0.95, sig


def _synth_ambient_pad() -> tuple[np.ndarray, np.ndarray]:
    dur = 8.0
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False)
    # Warm minor-7th soft pad chord (A3-C4-E4-G4) with gentle LFO breathing
    freqs = [220.0, 261.63, 329.63, 392.0]
    pad = np.zeros(n, dtype=np.float64)
    for idx, f in enumerate(freqs):
        pad += np.sin(2.0 * np.pi * f * t + idx * 0.7) * 0.085
    lfo = 0.78 + 0.22 * np.sin(2.0 * np.pi * (t / 4.0))
    fade_edge = np.minimum(1.0, t / 0.15) * np.minimum(1.0, (dur - t) / 0.15)
    sig = pad * lfo * fade_edge
    return sig * 0.96, sig * 1.04


def ensure_sfx_pack(storage_root: Path = DEFAULT_STORAGE_ROOT) -> Dict[str, Dict[str, str]]:
    """Ensure built-in royalty-free procedural SFX & ambient WAV assets exist on disk."""
    paths = ensure_storage_layout(storage_root)
    sfx_dir = paths["Audio"] / "SFX"
    sfx_dir.mkdir(parents=True, exist_ok=True)

    generators = {
        "whoosh": lambda: _synth_whoosh(0.38, 180.0, 2200.0),
        "whip": lambda: _synth_whoosh(0.24, 340.0, 3200.0),
        "pop": _synth_pop,
        "boom_hit": _synth_boom_hit,
        "flash_riser": _synth_flash_riser,
        "ambient_pad": _synth_ambient_pad,
    }

    catalog_out: Dict[str, Dict[str, str]] = {}
    for item in SFX_CATALOG:
        fp = sfx_dir / item["filename"]
        if not fp.exists() or fp.stat().st_size < 512:
            left, right = generators[item["id"]]()
            _write_stereo_wav(fp, left, right)
        catalog_out[item["id"]] = {
            **item,
            "path": str(fp.resolve()),
        }
    return catalog_out
