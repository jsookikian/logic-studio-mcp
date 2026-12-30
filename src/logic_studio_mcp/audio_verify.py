"""Streaming verification of exported audio files."""
from __future__ import annotations

from . import log as _log

import math
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

FORMATS: dict[str, dict[str, Any]] = {
    "wav": {"ext": ".wav", "aliases": (".wav", ".wave"), "logic": "WAVE", "container": "wav"},
    "aiff": {"ext": ".aiff", "aliases": (".aif", ".aiff"), "logic": "AIFF", "container": "aiff"},
    "caf": {"ext": ".caf", "aliases": (".caf",), "logic": "CAF", "container": "caf"},
    "mp3": {"ext": ".mp3", "aliases": (".mp3",), "logic": "MP3", "container": "mp3"},
    "m4a": {"ext": ".m4a", "aliases": (".m4a",), "logic": "M4A", "container": "m4a"},
    "flac": {"ext": ".flac", "aliases": (".flac",), "logic": "FLAC", "container": "flac"},
}


def container(path: Path) -> str | None:
    with open(path, "rb") as f:
        h = f.read(12)
    if h[:4] in (b"RIFF", b"RF64") and h[8:12] == b"WAVE":
        return "wav"
    if h[:4] == b"FORM" and h[8:12] in (b"AIFF", b"AIFC"):
        return "aiff"
    if h[:4] == b"caff":
        return "caf"
    if h[:4] == b"fLaC":
        return "flac"
    if h[4:8] == b"ftyp":
        return "m4a"
    if h[:3] == b"ID3" or (len(h) >= 2 and h[0] == 255 and (h[1] & 0xE0) == 0xE0):
        return "mp3"
    return None


def _extended(b: bytes) -> float:
    exp = int.from_bytes(b[:2], "big")
    mant = int.from_bytes(b[2:], "big")
    sign = -1 if exp & 0x8000 else 1
    exp &= 0x7FFF
    if exp == 0 and mant == 0:
        return 0.0
    return sign * mant * (2.0 ** (exp - 16383 - 63))


def _decode(raw: bytes, bits: int, floating: bool, endian: str) -> np.ndarray:
    width = (bits + 7) // 8
    if floating:
        if bits == 32:
            return np.frombuffer(raw, dtype=endian + "f4").astype(np.float64)
        if bits == 64:
            return np.frombuffer(raw, dtype=endian + "f8").astype(np.float64)
        raise ValueError(f"Unsupported floating-point width: {bits}")
    if width == 1:
        if endian == "<":
            return (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
        return np.frombuffer(raw, dtype=np.int8).astype(np.float64) / 128.0
    if width == 2:
        return np.frombuffer(raw, dtype=endian + "i2").astype(np.float64) / 32768.0
    if width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        if endian == ">":
            b = b[:, ::-1]
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        return v.astype(np.float64) / 8388608.0
    if width == 4:
        return np.frombuffer(raw, dtype=endian + "i4").astype(np.float64) / 2147483648.0
    raise ValueError(f"Unsupported PCM width: {bits}")


def _pcm(path: Path) -> dict[str, Any] | None:
    kind = container(path)
    if kind not in ("wav", "aiff"):
        return None
    size = path.stat().st_size
    fmt = None
    data = None
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] == b"RF64":
            return None
        pos = 12
        while pos + 8 <= size:
            f.seek(pos)
            h = f.read(8)
            cid = h[:4]
            n = struct.unpack("<I" if kind == "wav" else ">I", h[4:])[0]
            body = pos + 8
            if kind == "wav" and cid == b"fmt ":
                fmt = f.read(n)
            elif kind == "aiff" and cid == b"COMM":
                fmt = f.read(n)
            elif (kind == "wav" and cid == b"data") or (kind == "aiff" and cid == b"SSND"):
                data = (body, n)
            pos = body + n + (n % 2)
        if fmt is None or data is None:
            raise ValueError("Audio file has no format or data chunk")
        offset, length = data
        if length != 0xFFFFFFFF and offset + length > size:
            raise ValueError("Audio file is truncated")
        if length == 0xFFFFFFFF:
            length = size - offset
        if kind == "wav":
            tag, channels, sr, _, align, bits = struct.unpack("<HHIIHH", fmt[:16])
            if tag == 0xFFFE:
                tag = struct.unpack("<H", fmt[24:26])[0]
            if tag not in (1, 3):
                return None
            floating = tag == 3
            endian = "<"
        else:
            channels, frames, bits = struct.unpack(">hIh", fmt[:8])
            sr = _extended(fmt[8:18])
            compression = fmt[18:22] if head[8:12] == b"AIFC" else b"NONE"
            floating = compression in (b"fl32", b"FL32", b"fl64", b"FL64")
            endian = "<" if compression == b"sowt" else ">"
            if compression not in (b"NONE", b"none", b"twos", b"sowt", b"in24", b"in32",
                                   b"fl32", b"FL32", b"fl64", b"FL64"):
                return None
            f.seek(offset)
            start, _block = struct.unpack(">II", f.read(8))
            offset += 8 + start
            bits = 32 if compression in (b"fl32", b"FL32") else 64 if floating else bits
            align = channels * ((bits + 7) // 8)
            length = frames * align
            if offset + length > size:
                raise ValueError("Audio file is truncated")
        if channels < 1 or sr <= 0 or align < 1:
            raise ValueError("Invalid audio format header")
        if length % align:
            raise ValueError("Audio data ends inside a sample frame")
        f.seek(offset)
        remaining = length
        peak = 0.0
        while remaining:
            raw = f.read(min(remaining, align * 65536))
            if not raw:
                raise ValueError("Audio file is truncated")
            remaining -= len(raw)
            arr = _decode(raw, bits, floating, endian)
            if not np.all(np.isfinite(arr)):
                raise ValueError("Audio contains non-finite samples")
            if arr.size:
                peak = max(peak, float(np.max(np.abs(arr))))
    frames = length // align
    return {"sample_rate": int(round(sr)), "channels": int(channels), "bit_depth": int(bits),
            "frames": int(frames), "duration_s": frames / float(sr), "peak": peak}


def inspect_audio(path: Path) -> dict[str, Any]:
    result = _pcm(path)
    if result is not None:
        return result
    with tempfile.TemporaryDirectory(prefix="logic-mcp-verify-") as td:
        out = Path(td) / "decoded.wav"
        ff = shutil.which("ffmpeg")
        af = shutil.which("afconvert") or ("/usr/bin/afconvert" if Path("/usr/bin/afconvert").exists() else None)
        if ff:
            cmd = [ff, "-v", "error", "-nostdin", "-y", "-i", str(path), "-map", "0:a:0",
                   "-c:a", "pcm_f32le", str(out)]
        elif af:
            cmd = [af, "-f", "WAVE", "-d", "LEF32", str(path), str(out)]
        else:
            raise RuntimeError("ffmpeg or macOS afconvert is required to verify this audio format")
        p = _log.subprocess_run(cmd, capture_output=True, text=True, timeout=300)
        if p.returncode != 0 or not out.is_file():
            raise ValueError(f"Could not decode audio: {p.stderr.strip()[:300]}")
        result = _pcm(out)
        if result is None:
            raise ValueError("Could not read decoded audio")
        result["bit_depth"] = None
        return result


def verify_file(path: Path, expected: dict[str, Any], *, silence_allowed: bool = False) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    errors: list[str] = []
    path = Path(path)
    checks["exists"] = path.is_file() and path.stat().st_size > 0
    if not checks["exists"]:
        return {"ok": False, "checks": checks, "errors": ["File does not exist or is empty"]}
    try:
        actual_container = container(path)
        fmt = FORMATS[expected["format"]]
        checks["format"] = actual_container == fmt["container"] and path.suffix.lower() in fmt["aliases"]
        if not checks["format"]:
            errors.append(f"Expected {expected['format']} audio, found {actual_container or 'unknown'}")
        info = inspect_audio(path)
    except Exception as exc:
        errors.append(str(exc))
        return {"ok": False, "checks": checks, "errors": errors}

    duration = info["duration_s"]
    want = expected.get("duration_s")
    tol = float(expected.get("duration_tolerance_s", 0.15))
    if expected["format"] in ("mp3", "m4a"):
        tol = max(tol, 0.25)
    duration_ok = duration > 0
    if want is not None:
        if expected.get("include_audio_tail"):
            duration_ok = duration + tol >= float(want)
        else:
            duration_ok = abs(duration - float(want)) <= tol
    checks["duration"] = bool(duration_ok)
    if not duration_ok:
        errors.append(f"Duration {duration:.3f}s" + (f", expected {float(want):.3f}s" if want is not None else " is not positive"))

    peak = info.pop("peak")
    peak_db = round(20 * math.log10(peak), 2) if peak > 0 else -160.0
    threshold = float(expected.get("silence_threshold_db", -80.0))
    audible = peak > 0 and peak_db > threshold
    checks["non_silent"] = bool(audible or silence_allowed)
    if not checks["non_silent"]:
        errors.append(f"Audio is silent (peak {peak_db:g} dBFS)")
    sr = expected.get("sample_rate")
    checks["sample_rate"] = info["sample_rate"] > 0 and (sr is None or info["sample_rate"] == int(sr))
    if not checks["sample_rate"]:
        errors.append(f"Sample rate {info['sample_rate']} Hz, expected {sr} Hz")
    bits = expected.get("bit_depth")
    if bits is not None and expected["format"] in ("wav", "aiff"):
        checks["bit_depth"] = info.get("bit_depth") == int(bits)
        if not checks["bit_depth"]:
            errors.append(f"Bit depth {info.get('bit_depth')}, expected {bits}")
    return {"ok": all(checks.values()), "checks": checks, "errors": errors,
            "audio": {**info, "peak_db": peak_db, "silent": not audible}}
