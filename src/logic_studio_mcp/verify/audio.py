"""Generated test audio and measurable audio proxies."""
from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Any


def write_tone(path: str | Path, seconds: float = 4.0, freq: float = 440.0, sample_rate: int = 48000,
               amplitude: float = 0.25, channels: int = 2, silence_tail_s: float = 0.0) -> Path:
    """Write a 16-bit PCM sine tone WAV (optionally followed by silence)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    n = int(seconds * sample_rate)
    tail = int(silence_tail_s * sample_rate)
    frames = bytearray()
    for i in range(n + tail):
        v = 0 if i >= n else int(amplitude * 32767 * math.sin(2 * math.pi * freq * i / sample_rate))
        frames += struct.pack("<" + "h" * channels, *([v] * channels))
    with wave.open(str(p), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(bytes(frames))
    return p


def audio_stats(path: str | Path) -> dict[str, Any]:
    """Duration, channels, sample rate and peak of an audio file (WAV via stdlib, others via numpy/scipy)."""
    p = Path(path)
    out: dict[str, Any] = {"path": str(p), "exists": p.is_file(), "bytes": p.stat().st_size if p.is_file() else 0}
    if not p.is_file():
        out["readable"] = False
        return out
    try:
        with wave.open(str(p), "rb") as w:
            ch, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(n)
        peak = 0.0
        if sw == 2:
            cnt = len(raw) // 2
            if cnt:
                peak = max(abs(v) for v in struct.unpack("<" + "h" * cnt, raw[: cnt * 2])) / 32767.0
        elif sw == 3:
            for i in range(0, len(raw) - 2, 3):
                peak = max(peak, abs(int.from_bytes(raw[i:i + 3], "little", signed=True)) / 8388607.0)
        elif sw == 4:
            cnt = len(raw) // 4
            if cnt:
                peak = max(abs(v) for v in struct.unpack("<" + "i" * cnt, raw[: cnt * 4])) / 2147483647.0
        elif sw == 1:
            peak = max((abs(b - 128) for b in raw), default=0) / 127.0
        out.update({
            "readable": True, "channels": ch, "sample_rate": sr,
            "duration_s": round(n / sr, 3) if sr else 0.0,
            "peak": round(peak, 5),
            "peak_dbfs": round(20 * math.log10(peak), 2) if peak > 0 else None,
            "silent": peak < 1e-4,
        })
        return out
    except Exception as exc:
        out["wav_error"] = str(exc)
    try:
        import numpy as np
        from scipy.io import wavfile

        sr, data = wavfile.read(str(p))
        arr = np.asarray(data)
        peak = float(np.max(np.abs(arr.astype("float64")))) if arr.size else 0.0
        if np.issubdtype(arr.dtype, np.integer):
            peak /= float(np.iinfo(arr.dtype).max)
        n = arr.shape[0] if arr.ndim else 0
        out.update({"readable": True, "sample_rate": int(sr), "channels": int(arr.shape[1]) if arr.ndim > 1 else 1,
                    "duration_s": round(n / sr, 3), "peak": round(peak, 5), "silent": peak < 1e-4})
    except Exception as exc:
        out["readable"] = False
        out["decode_error"] = str(exc)
    return out
