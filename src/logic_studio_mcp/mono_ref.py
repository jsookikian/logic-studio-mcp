"""Offline mono-compatibility check and LUFS-matched reference A/B.

Pure offline DSP (numpy/scipy only, both already in logic-studio-mcp .venv).
Never touches Logic Pro, MIDI, Accessibility or AppleScript.
Conventions follow analyze.py: BS.1770-4 K-weighted gated integrated LUFS,
4x polyphase-oversampled true peak, 4th-order Butterworth band filters,
Mid = (L+R)/2, Side = (L-R)/2.
"""
from __future__ import annotations

from . import log as _log

import math
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal
from scipy.io import wavfile

# 7-band breakdown requested for mono / reference checks
BANDS_7: list[tuple[str, str, float, float]] = [
    ("sub", "Sub 20-60 Hz", 20.0, 60.0),
    ("bass", "Bass 60-120 Hz", 60.0, 120.0),
    ("low_mid", "Low-Mid 120-300 Hz", 120.0, 300.0),
    ("mid", "Mid 300-1k Hz", 300.0, 1000.0),
    ("upper_mid", "Upper-Mid 1k-3k Hz", 1000.0, 3000.0),
    ("presence", "Presence 3k-8k Hz", 3000.0, 8000.0),
    ("air", "Air 8k-20k Hz", 8000.0, 20000.0),
]


def db_amp(v: float, floor: float = -120.0) -> float:
    if v <= 0.0 or not math.isfinite(v):
        return floor
    return max(floor, 20.0 * math.log10(v))


def db_pow(v: float, floor: float = -240.0) -> float:
    if v <= 0.0 or not math.isfinite(v):
        return floor
    return max(floor, 10.0 * math.log10(v))


def _pcm_from_wave(path: str) -> tuple[np.ndarray, int]:
    with wave.open(path, "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        u = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        u = np.where(u >= 0x800000, u - 0x1000000, u)
        data = u.astype(np.float64) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"Unsupported PCM sample width: {sw}")
    return data.reshape(-1, ch), int(sr)


def _scipy_wav(path: str) -> tuple[np.ndarray, int]:
    sr, arr = wavfile.read(path)
    if arr.ndim == 1:
        arr = arr[:, None]
    if np.issubdtype(arr.dtype, np.floating):
        audio = arr.astype(np.float64)
    elif arr.dtype == np.uint8:
        audio = (arr.astype(np.float64) - 128.0) / 128.0
    else:
        audio = arr.astype(np.float64) / float(2 ** (arr.dtype.itemsize * 8 - 1))
    return audio, int(sr)


def _read_aiff(path: str) -> tuple[np.ndarray, int]:
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        import aifc  # stdlib on Python 3.12

        with aifc.open(path, "rb") as af:
            sr = af.getframerate()
            ch = af.getnchannels()
            sw = af.getsampwidth()
            raw = af.readframes(af.getnframes())
            comptype = af.getcomptype()
    if comptype not in (b"NONE", "NONE"):
        raise ValueError("compressed AIFF")
    if sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        u = (b[:, 0].astype(np.int32) << 16) | (b[:, 1].astype(np.int32) << 8) | b[:, 2].astype(np.int32)
        u = np.where(u >= 0x800000, u - 0x1000000, u)
        data = u.astype(np.float64) / 8388608.0
    elif sw in (1, 2, 4):
        dt = {1: ">i1", 2: ">i2", 4: ">i4"}[sw]
        data = np.frombuffer(raw, dtype=dt).astype(np.float64) / float(2 ** (sw * 8 - 1))
    else:
        raise ValueError(f"Unsupported AIFF sample width {sw}")
    return data.reshape(-1, ch), int(sr)


def _decode_via_converter(path: str) -> tuple[np.ndarray, int]:
    """Decode FLAC/MP3/M4A/etc. to a temp 32-bit float WAV under /tmp; always cleaned up."""
    tmpdir = tempfile.mkdtemp(prefix="logic_mcp_decode_", dir="/tmp")
    out = os.path.join(tmpdir, "decoded.wav")
    try:
        afconvert = shutil.which("afconvert") or ("/usr/bin/afconvert" if os.path.exists("/usr/bin/afconvert") else None)
        ffmpeg = shutil.which("ffmpeg")
        if afconvert:
            cmd = [afconvert, "-f", "WAVE", "-d", "LEF32", path, out]
        elif ffmpeg:
            cmd = [ffmpeg, "-v", "error", "-y", "-i", path, "-c:a", "pcm_f32le", out]
        else:
            raise RuntimeError(f"Cannot decode {path!r}: neither afconvert nor ffmpeg is available")
        proc = _log.subprocess_run(cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not os.path.exists(out):
            raise RuntimeError(f"Decoding {path!r} failed: {proc.stderr.strip() or proc.stdout.strip()}")
        return _scipy_wav(out)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def load_audio(path: str) -> tuple[np.ndarray, int, str]:
    """Load audio as float64 [N, C] in [-1, 1]. Returns (audio, sample_rate, decoder_used)."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"Audio file not found: {p}")
    ext = p.suffix.lower()
    if ext in (".wav", ".wave"):
        try:
            a, sr = _pcm_from_wave(str(p))
            return a, sr, "wave"
        except (wave.Error, EOFError):
            a, sr = _scipy_wav(str(p))
            return a, sr, "scipy"
    if ext in (".aif", ".aiff", ".aifc"):
        try:
            a, sr = _read_aiff(str(p))
            return a, sr, "aifc"
        except Exception:
            pass
    a, sr = _decode_via_converter(str(p))
    return a, sr, "afconvert/ffmpeg"


def to_stereo(audio: np.ndarray) -> np.ndarray:
    if audio.shape[1] == 1:
        return np.repeat(audio, 2, axis=1)
    return audio[:, :2]


def resample_to(audio: np.ndarray, sr_from: int, sr_to: int) -> np.ndarray:
    if sr_from == sr_to:
        return audio
    g = math.gcd(int(sr_from), int(sr_to))
    return signal.resample_poly(audio, sr_to // g, sr_from // g, axis=0)


def slice_time(audio: np.ndarray, sr: int, start_sec: float | None, end_sec: float | None) -> np.ndarray:
    n = audio.shape[0]
    s = 0 if start_sec is None else max(0, int(round(start_sec * sr)))
    e = n if end_sec is None else min(n, int(round(end_sec * sr)))
    if e <= s:
        raise ValueError(f"Empty analysis window: start={start_sec}, end={end_sec}")
    return audio[s:e]


def k_weight(audio: np.ndarray, sr: int) -> np.ndarray:
    """ITU-R BS.1770-4 K-weighting (same coefficients as analyze.py)."""
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = math.tan(math.pi * f0 / sr)
    Vh = 10.0 ** (G / 20.0)
    Vb = Vh ** 0.4996667741545416
    a0 = 1.0 + K / Q + K * K
    b_hs = np.array([(Vh + Vb * K / Q + K * K) / a0, 2.0 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0])
    a_hs = np.array([1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0])
    f0_hp, Q_hp = 38.13547087602444, 0.5003270373238773
    K_hp = math.tan(math.pi * f0_hp / sr)
    a0_hp = 1.0 + K_hp / Q_hp + K_hp * K_hp
    b_hp = np.array([1.0, -2.0, 1.0]) / a0_hp
    a_hp = np.array([1.0, 2.0 * (K_hp * K_hp - 1.0) / a0_hp, (1.0 - K_hp / Q_hp + K_hp * K_hp) / a0_hp])
    y = signal.lfilter(b_hs, a_hs, audio, axis=0)
    return signal.lfilter(b_hp, a_hp, y, axis=0)


def integrated_and_short_term_lufs(audio: np.ndarray, sr: int) -> tuple[float, float]:
    """BS.1770-4 integrated LUFS and max 3 s short-term LUFS (identical algorithm to analyze.py)."""
    kw = k_weight(audio, sr)
    n = kw.shape[0]
    win_400, hop = int(round(0.4 * sr)), int(round(0.1 * sr))
    if n < win_400:
        total = float(np.sum(np.mean(kw ** 2, axis=0)))
        v = -0.691 + 10.0 * math.log10(total) if total > 0 else -120.0
        return round(v, 2), round(v, 2)
    csum = np.concatenate(([0.0], np.cumsum(np.sum(kw ** 2, axis=1))))
    starts = np.arange(0, n - win_400 + 1, hop)
    bp = (csum[starts + win_400] - csum[starts]) / win_400
    bl = np.where(bp > 0, -0.691 + 10.0 * np.log10(np.maximum(bp, 1e-30)), -120.0)
    abs_mask = bl > -70.0
    if not np.any(abs_mask):
        integrated = -120.0
    else:
        gamma_a = -0.691 + 10.0 * math.log10(float(np.mean(bp[abs_mask])))
        rel = abs_mask & (bl > gamma_a - 10.0)
        integrated = -0.691 + 10.0 * math.log10(float(np.mean(bp[rel]))) if np.any(rel) else gamma_a
    win_3s = int(round(3.0 * sr))
    if n >= win_3s:
        st = np.arange(0, n - win_3s + 1, hop)
        sp = (csum[st + win_3s] - csum[st]) / win_3s
        mx = float(np.max(sp))
        max_st = -0.691 + 10.0 * math.log10(mx) if mx > 0 else -120.0
    else:
        max_st = integrated
    return round(float(integrated), 2), round(float(max_st), 2)


def true_peak_dbtp(audio: np.ndarray) -> float:
    os_audio = signal.resample_poly(audio, 4, 1, axis=0)
    return round(db_amp(float(np.max(np.abs(os_audio)))), 2)


def band_filter(x: np.ndarray, sr: int, lo: float, hi: float) -> np.ndarray:
    nyq = sr / 2.0
    hi_c = min(hi, nyq * 0.95)
    lo_c = max(lo, 1.0)
    if lo_c >= hi_c:
        return np.zeros_like(x)
    sos = signal.butter(4, [lo_c / nyq, hi_c / nyq], btype="bandpass", output="sos")
    return signal.sosfiltfilt(sos, x, axis=0)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x ** 2))) if x.size else 0.0


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    d = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
    return float(np.sum(a * b) / d) if d > 0 else 0.0


def _stereo_pair(path: str, start: float | None, end: float | None) -> tuple[np.ndarray, int, int, str]:
    audio, sr, dec = load_audio(path)
    n_ch = audio.shape[1]
    audio = slice_time(to_stereo(audio), sr, start, end)
    return audio, sr, n_ch, dec


# =============================================================== mono_check
def mono_check(audio_path: str, start_sec: float | None = None, end_sec: float | None = None) -> dict[str, Any]:
    """Check how a stereo mix survives a mono fold-down (L+R)/2.

    mono_loss_db = stereo RMS (energy-average of L and R) minus mono-sum RMS; positive = lost in mono.
    Mono LUFS is measured on the mono sum played as dual-mono, so a fully mono-compatible
    mix reads ~0 dB loss rather than the 3 dB channel-count offset of a 1-channel file.
    """
    st, sr, n_ch, dec = _stereo_pair(audio_path, start_sec, end_sec)
    L, R = st[:, 0], st[:, 1]
    M = 0.5 * (L + R)
    S = 0.5 * (L - R)
    mono_dual = np.stack([M, M], axis=1)

    st_lufs, _ = integrated_and_short_term_lufs(st, sr)
    mo_lufs, _ = integrated_and_short_term_lufs(mono_dual, sr)
    st_rms_db = db_amp(math.sqrt(0.5 * (_rms(L) ** 2 + _rms(R) ** 2)))
    mo_rms_db = db_amp(_rms(M))
    loss_rms = st_rms_db - mo_rms_db
    loss_lufs = st_lufs - mo_lufs
    corr = _corr(L, R)
    mid_db, side_db = db_amp(_rms(M)), db_amp(_rms(S))
    sm = side_db - mid_db

    bands: dict[str, Any] = {}
    warnings: list[str] = []
    low_problem = False
    for key, label, lo, hi in BANDS_7:
        Lb = band_filter(L, sr, lo, hi)
        Rb = band_filter(R, sr, lo, hi)
        Mb = 0.5 * (Lb + Rb)
        Sb = 0.5 * (Lb - Rb)
        c = _corr(Lb, Rb)
        stereo_pow = 0.5 * (float(np.mean(Lb ** 2)) + float(np.mean(Rb ** 2)))
        mono_pow = float(np.mean(Mb ** 2))
        collapse = db_pow(stereo_pow) - db_pow(mono_pow) if stereo_pow > 0 else 0.0
        bsm = db_amp(_rms(Sb)) - db_amp(_rms(Mb))
        flags = []
        if stereo_pow > 0 and db_pow(stereo_pow) > st_rms_db - 60.0:  # ignore essentially silent bands
            if c < 0.2:
                flags.append(f"correlation {c:.2f} < 0.2")
            if collapse > 3.0:
                flags.append(f"mono collapse {collapse:.1f} dB > 3 dB")
        flagged = bool(flags)
        low = hi <= 120.0
        if flagged:
            msg = f"{label}: " + ", ".join(flags)
            if low:
                msg += " -- LOW-END WIDTH WARNING: low frequencies lose level and focus on mono club/PA and phone playback; keep <120 Hz mono (narrow low-frequency sources, check polarity between related sources, watch stereo wideners/chorus on low-frequency content)."
                low_problem = True
            warnings.append(msg)
        bands[key] = {
            "label": label,
            "range_hz": f"{int(lo)}-{int(hi)}",
            "correlation": round(c, 3),
            "side_to_mid_db": round(bsm, 2),
            "mono_collapse_db": round(collapse, 2),
            "stereo_band_rms_dbfs": round(db_pow(stereo_pow), 2),
            "flagged": flagged,
        }

    if corr < 0.0:
        warnings.insert(0, f"Overall negative L/R correlation ({corr:.2f}): polarity problem somewhere; parts will disappear in mono.")
    if loss_rms > 3.0:
        warnings.insert(0, f"Whole-mix mono loss {loss_rms:.1f} dB RMS (> 3 dB): mix gets noticeably quieter/thinner folded to mono.")

    if not warnings:
        verdict = (
            f"Mono compatible: correlation {corr:.2f}, mono loss {loss_rms:.2f} dB RMS / {loss_lufs:.2f} LU, "
            f"Side {sm:.1f} dB vs Mid. Low end holds together in mono."
        )
    elif low_problem:
        verdict = (
            f"NOT mono safe in the low end: correlation {corr:.2f}, overall mono loss {loss_rms:.2f} dB. "
            "Fix low-frequency width or polarity before worrying about top-end width."
        )
    else:
        verdict = (
            f"Mostly mono compatible overall (correlation {corr:.2f}, mono loss {loss_rms:.2f} dB) but some bands "
            "lose energy in mono - see warnings; fine if that width is decorative (wide reverbs, doubles)."
        )

    return {
        "audio_path": str(Path(audio_path).expanduser()),
        "sample_rate": sr,
        "source_channels": n_ch,
        "decoder": dec,
        "duration_analyzed_sec": round(st.shape[0] / sr, 3),
        "stereo_integrated_lufs": st_lufs,
        "mono_integrated_lufs": mo_lufs,
        "stereo_rms_dbfs": round(st_rms_db, 2),
        "mono_rms_dbfs": round(mo_rms_db, 2),
        "mono_loss_db": round(loss_rms, 2),
        "mono_loss_lufs": round(loss_lufs, 2),
        "mono_loss_definition": "stereo level minus mono-sum (L+R)/2 level (mono measured as dual-mono); positive = lost when folded to mono",
        "stereo_correlation": round(corr, 3),
        "mid_rms_dbfs": round(mid_db, 2),
        "side_rms_dbfs": round(side_db, 2),
        "side_to_mid_db": round(sm, 2),
        "bands": bands,
        "warnings": warnings,
        "low_end_warning": low_problem,
        "verdict": verdict,
    }


# ============================================================== ab_reference
def _measure(path: str, start: float | None, end: float | None) -> dict[str, Any]:
    st, sr, n_ch, dec = _stereo_pair(path, start, end)
    L, R = st[:, 0], st[:, 1]
    M = 0.5 * (L + R)
    S = 0.5 * (L - R)
    lufs, st_max = integrated_and_short_term_lufs(st, sr)
    rms_db = db_amp(_rms(st))
    peak_db = db_amp(float(np.max(np.abs(st))))
    bands = {}
    for key, label, lo, hi in BANDS_7:
        fb = band_filter(st, sr, lo, hi)
        bands[key] = {"label": label, "rms_dbfs": round(db_amp(_rms(fb)), 2)}
    return {
        "path": str(Path(path).expanduser()),
        "sample_rate": sr,
        "source_channels": n_ch,
        "decoder": dec,
        "duration_analyzed_sec": round(st.shape[0] / sr, 3),
        "integrated_lufs": lufs,
        "short_term_max_lufs": st_max,
        "true_peak_dbtp": true_peak_dbtp(st),
        "sample_peak_dbfs": round(peak_db, 2),
        "rms_dbfs": round(rms_db, 2),
        "crest_factor_db": round(peak_db - rms_db, 2),
        "stereo_correlation": round(_corr(L, R), 3),
        "side_to_mid_db": round(db_amp(_rms(S)) - db_amp(_rms(M)), 2),
        "_bands": bands,
        "spectral_balance_7band": {k: v["rms_dbfs"] for k, v in bands.items()},
    }


def ab_reference(
    mix_path: str,
    reference_path: str,
    match_lufs: bool = True,
    mix_start_sec: float | None = None,
    mix_end_sec: float | None = None,
    ref_start_sec: float | None = None,
    ref_end_sec: float | None = None,
) -> dict[str, Any]:
    """Compare a mix bounce against a reference track, optionally LUFS-matched.

    gain_offset_db = ref_lufs - mix_lufs is applied to the mix before comparing bands;
    band_deltas_db = mix_matched - ref (positive = mix has more energy in that band).
    """
    mix = _measure(mix_path, mix_start_sec, mix_end_sec)
    ref = _measure(reference_path, ref_start_sec, ref_end_sec)
    for label, m in (("mix", mix), ("reference", ref)):
        if m["integrated_lufs"] <= -70.0:
            raise ValueError(
                f"The {label} analysis window is silent or below the -70 LUFS gate "
                f"({m['integrated_lufs']} LUFS); choose a start/end range that contains music."
            )
    lufs_delta = mix["integrated_lufs"] - ref["integrated_lufs"]
    gain_offset = (ref["integrated_lufs"] - mix["integrated_lufs"]) if match_lufs else 0.0

    deltas: dict[str, float] = {}
    raw: dict[str, float] = {}
    detail: dict[str, Any] = {}
    for key, label, _, _ in BANDS_7:
        m = mix["_bands"][key]["rms_dbfs"]
        r = ref["_bands"][key]["rms_dbfs"]
        raw[key] = round(m - r, 2)
        deltas[key] = round(m + gain_offset - r, 2)
        detail[key] = {
            "label": label,
            "mix_dbfs": m,
            "mix_matched_dbfs": round(m + gain_offset, 2),
            "reference_dbfs": r,
            "delta_db": deltas[key],
        }
    # tonal deltas relative to each file's own overall level (independent of loudness)
    rel = {k: round((mix["_bands"][k]["rms_dbfs"] - mix["rms_dbfs"]) - (ref["_bands"][k]["rms_dbfs"] - ref["rms_dbfs"]), 2) for k, *_ in BANDS_7}

    recs: list[str] = []
    eq_moves: list[str] = []
    labels = {k: lab for k, lab, _, _ in BANDS_7}
    for key, *_ in BANDS_7:
        d = deltas[key] if match_lufs else rel[key]
        if abs(d) >= 1.5:
            direction = "cut" if d > 0 else "boost"
            eq_moves.append(f"{labels[key]}: mix is {d:+.1f} dB vs reference -> {direction} ~{abs(d):.1f} dB")
    if eq_moves:
        recs.append("EQ / tonal balance (level-matched): " + "; ".join(eq_moves) + ". Make broad, gentle moves on buses/Stereo Out and re-check.")
    else:
        recs.append("Tonal balance is within 1.5 dB of the reference in all 7 bands (level-matched).")
    low_d = max(deltas["sub"], deltas["bass"]) if match_lufs else max(rel["sub"], rel["bass"])
    low_min = min(deltas["sub"], deltas["bass"]) if match_lufs else min(rel["sub"], rel["bass"])
    if low_d >= 1.5:
        recs.append("Low end is heavier than the reference: tighten low-frequency sources (high-pass tracks that do not need low end, control 60-120 Hz) rather than turning the master up.")
    elif low_min <= -1.5:
        recs.append("Low end is lighter than the reference: check low-frequency balance and low-end phase before adding a broad low-frequency boost.")

    crest_d = mix["crest_factor_db"] - ref["crest_factor_db"]
    if crest_d <= -2.0:
        recs.append(f"Dynamics: mix crest factor {mix['crest_factor_db']:.1f} dB is {abs(crest_d):.1f} dB lower than the reference ({ref['crest_factor_db']:.1f} dB) - more squashed; ease bus compression/limiting to preserve transient punch.")
    elif crest_d >= 2.0:
        recs.append(f"Dynamics: mix crest factor {mix['crest_factor_db']:.1f} dB is {crest_d:.1f} dB higher than the reference ({ref['crest_factor_db']:.1f} dB) - more dynamic/less glued; gentle bus compression or tape may help it sit like the reference.")
    else:
        recs.append(f"Dynamics: crest factor close to the reference ({mix['crest_factor_db']:.1f} vs {ref['crest_factor_db']:.1f} dB).")
    plr_mix = mix["true_peak_dbtp"] - mix["integrated_lufs"]
    plr_ref = ref["true_peak_dbtp"] - ref["integrated_lufs"]
    if mix["true_peak_dbtp"] > -1.0:
        recs.append(f"Peaks: mix true peak {mix['true_peak_dbtp']:.1f} dBTP exceeds -1.0 dBTP; leave at least 1 dB for lossy encoding.")

    w_d = mix["side_to_mid_db"] - ref["side_to_mid_db"]
    if w_d <= -2.0 or mix["stereo_correlation"] - ref["stereo_correlation"] >= 0.15:
        recs.append(f"Stereo width: mix is narrower than the reference (Side-Mid {mix['side_to_mid_db']:.1f} vs {ref['side_to_mid_db']:.1f} dB, corr {mix['stereo_correlation']:.2f} vs {ref['stereo_correlation']:.2f}); consider wider panning of individual sources or stereo FX returns.")
    elif w_d >= 2.0 or ref["stereo_correlation"] - mix["stereo_correlation"] >= 0.15:
        recs.append(f"Stereo width: mix is wider than the reference (Side-Mid {mix['side_to_mid_db']:.1f} vs {ref['side_to_mid_db']:.1f} dB, corr {mix['stereo_correlation']:.2f} vs {ref['stereo_correlation']:.2f}); check mono compatibility of the sides.")
    else:
        recs.append(f"Stereo width: similar to the reference (Side-Mid {mix['side_to_mid_db']:.1f} vs {ref['side_to_mid_db']:.1f} dB).")
    if mix["stereo_correlation"] < 0.2:
        recs.append(f"Mix L/R correlation is low ({mix['stereo_correlation']:.2f}) - run mono_check.")

    if abs(lufs_delta) >= 1.0:
        louder = "louder" if lufs_delta > 0 else "quieter"
        recs.append(
            f"Loudness: mix is {abs(lufs_delta):.1f} LU {louder} than the reference ({mix['integrated_lufs']:.1f} vs {ref['integrated_lufs']:.1f} LUFS). "
            f"For a fair A/B, turn the {'mix' if lufs_delta > 0 else 'reference'} down by {abs(lufs_delta):.1f} dB"
            + (f" (apply {gain_offset:+.1f} dB to the mix)." if match_lufs else ".")
        )
    else:
        recs.append(f"Loudness: mix and reference are within 1 LU ({mix['integrated_lufs']:.1f} vs {ref['integrated_lufs']:.1f} LUFS).")

    for d in (mix, ref):
        d.pop("_bands", None)
    return {
        "mix": mix,
        "reference": ref,
        "match_lufs": bool(match_lufs),
        "lufs_delta_mix_minus_ref": round(lufs_delta, 2),
        "gain_offset_db": round(gain_offset, 2),
        "gain_offset_definition": "gain_offset_db = ref_lufs - mix_lufs (added to the mix to level-match it to the reference)",
        "band_deltas_db": deltas,
        "band_deltas_raw_db": raw,
        "band_deltas_relative_db": rel,
        "band_detail": detail,
        "crest_factor_delta_db": round(crest_d, 2),
        "peak_to_loudness_ratio_db": {"mix": round(plr_mix, 2), "reference": round(plr_ref, 2)},
        "stereo_width_delta_side_to_mid_db": round(w_d, 2),
        "recommendations": recs,
    }

