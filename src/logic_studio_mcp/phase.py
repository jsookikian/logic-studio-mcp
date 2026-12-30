"""Offline phase / polarity alignment analysis via normalized cross-correlation.

Pure offline DSP (numpy/scipy only). Never touches Logic Pro, MIDI, or Accessibility.
Uses the audio loader from .mono_ref (WAV/AIFF native, FLAC/MP3/M4A via afconvert).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal

from .mono_ref import db_amp, load_audio, resample_to, slice_time

LOW_END_HZ = 250.0
MATERIAL = 0.1  # inverted peak must beat same-polarity peak by this much to recommend a flip
SIGN_CONVENTION = (
    "best_lag_samples/best_lag_ms > 0 means file_b arrives AFTER file_a (file_b is delayed relative "
    "to file_a). To align them, advance file_b earlier (Logic Region inspector Delay = -best_lag_ms on B) "
    "or delay file_a by best_lag_ms. best_lag < 0 means file_b arrives BEFORE file_a (delay file_b by |best_lag_ms|)."
)


def _xcorr(a: np.ndarray, b: np.ndarray, max_lag: int) -> tuple[np.ndarray, np.ndarray]:
    """Normalized cross-correlation for lags in [-max_lag, max_lag].

    r[L] = sum_n a[n] * b[n + L] over the overlap, divided by the overlap energies.
    If b is a delayed copy of a, b[n] = a[n - D] with D > 0, the peak is at L = +D.
    """
    a = a - np.mean(a)
    b = b - np.mean(b)
    n = len(a)
    nfft = 1 << int(math.ceil(math.log2(2 * n)))
    c = np.fft.irfft(np.fft.rfft(b, nfft) * np.conj(np.fft.rfft(a, nfft)), nfft)
    # c[L] = sum_n b[n + L] * a[n] for L >= 0 ; c[nfft + L] for L < 0
    lags = np.arange(-max_lag, max_lag + 1)
    raw = np.where(lags >= 0, c[lags % nfft], c[(nfft + lags) % nfft])
    ea = np.concatenate(([0.0], np.cumsum(a * a)))
    eb = np.concatenate(([0.0], np.cumsum(b * b)))
    r = np.zeros_like(raw)
    for i, L in enumerate(lags):
        n0 = max(0, -L)
        n1 = min(n, n - L)
        if n1 <= n0:
            continue
        pa = ea[n1] - ea[n0]
        pb = eb[n1 + L] - eb[n0 + L]
        if pa > 0 and pb > 0:
            r[i] = raw[i] / math.sqrt(pa * pb)
    return lags, np.clip(r, -1.0, 1.0)


def _parabolic(r: np.ndarray, idx: int) -> float:
    if idx <= 0 or idx >= len(r) - 1:
        return 0.0
    y0, y1, y2 = r[idx - 1], r[idx], r[idx + 1]
    den = y0 - 2 * y1 + y2
    if den == 0:
        return 0.0
    off = 0.5 * (y0 - y2) / den
    return float(off) if abs(off) <= 1 else 0.0


def _band(a: np.ndarray, b: np.ndarray, max_lag: int) -> dict[str, Any]:
    lags, r = _xcorr(a, b, max_lag)
    z = int(np.where(lags == 0)[0][0])
    pi_, ni = int(np.argmax(r)), int(np.argmin(r))
    return {
        "lags": lags,
        "r": r,
        "zero_lag_correlation": float(r[z]),
        "peak_correlation_same_polarity": float(r[pi_]),
        "same_polarity_lag_samples": int(lags[pi_]),
        "peak_correlation_inverted_polarity": float(-r[ni]),
        "inverted_polarity_lag_samples": int(lags[ni]),
    }


def _shift(b: np.ndarray, lag: int) -> tuple[np.ndarray, slice]:
    """Advance b by lag samples: out[n] = b[n + lag]."""
    n = len(b)
    out = np.zeros(n)
    if lag >= 0:
        out[: n - lag] = b[lag:]
        return out, slice(0, n - lag)
    out[-lag:] = b[: n + lag]
    return out, slice(-lag, n)


def _sum_level_db(a: np.ndarray, b: np.ndarray) -> float:
    """20*log10(rms(a+b) / sqrt(rms(a)^2 + rms(b)^2)): +3.01 fully coherent, 0 uncorrelated, <0 cancellation."""
    ref = math.sqrt(float(np.mean(a ** 2)) + float(np.mean(b ** 2)))
    if ref <= 0:
        return -120.0
    return db_amp(float(np.sqrt(np.mean((a + b) ** 2))) / ref)


def _lowpass(x: np.ndarray, sr: int, hz: float) -> np.ndarray:
    hz = min(hz, sr / 2 * 0.95)
    sos = signal.butter(4, hz / (sr / 2.0), btype="lowpass", output="sos")
    return signal.sosfiltfilt(sos, x)


def _sums(a: np.ndarray, b: np.ndarray, lag: int, invert: bool) -> dict[str, float]:
    before = _sum_level_db(a, b)
    bb, valid = _shift(-b if invert else b, lag)
    aa = a[valid]
    bb = bb[valid]
    aligned = _sum_level_db(aa, bb) if len(aa) else before
    return {
        "sum_gain_db_before": round(before, 2),
        "sum_gain_db_aligned": round(aligned, 2),
        "energy_recovered_db": round(aligned - before, 2),
    }


def check_phase_alignment(
    file_a: str,
    file_b: str,
    max_delay_ms: float = 25.0,
    start_sec: float | None = None,
    end_sec: float | None = None,
    lowpass_hz: float | None = None,
) -> dict[str, Any]:
    """Check polarity and time alignment between two audio files (e.g. two recordings of the same source or distant vs close microphones).

    See sign_convention in the result: positive best_lag => file_b arrives AFTER file_a.
    """
    if max_delay_ms <= 0:
        raise ValueError("max_delay_ms must be > 0")
    a_all, sr_a, _ = load_audio(file_a)
    b_all, sr_b, _ = load_audio(file_b)
    a = a_all.mean(axis=1)
    b = b_all.mean(axis=1)
    resampled = sr_b != sr_a
    if resampled:
        b = resample_to(b[:, None], sr_b, sr_a)[:, 0]
    sr = sr_a
    a = slice_time(a[:, None], sr, start_sec, end_sec)[:, 0]
    b = slice_time(b[:, None], sr, start_sec, end_sec)[:, 0]
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    max_lag = int(round(max_delay_ms * sr / 1000.0))
    if n < int(0.05 * sr) or n <= 4 * max_lag:
        raise ValueError("Analysis window too short for max_delay_ms; widen start/end or lower max_delay_ms")

    full = _band(a, b, max_lag)
    a_lo, b_lo = _lowpass(a, sr, LOW_END_HZ), _lowpass(b, sr, LOW_END_HZ)
    low = _band(a_lo, b_lo, max_lag)
    extra = _band(_lowpass(a, sr, lowpass_hz), _lowpass(b, sr, lowpass_hz), max_lag) if lowpass_hz else None

    def clarity(d: dict[str, Any]) -> float:
        return max(d["peak_correlation_same_polarity"], d["peak_correlation_inverted_polarity"])

    # polarity: judged on the optional low-passed band if given, else on whichever of
    # full-band / low-end has the clearer peak (low end decides for sources dominated by low frequencies).
    pol = extra if extra is not None else (low if clarity(low) >= clarity(full) - 0.05 else full)
    invert = bool(
        pol["peak_correlation_inverted_polarity"] > pol["peak_correlation_same_polarity"] + MATERIAL
        and pol["peak_correlation_inverted_polarity"] > 0.3
    )

    # lag: full band normally; low end only if full band correlation is weak
    lag_src = extra if extra is not None else full
    if extra is None and clarity(full) < 0.3 and clarity(low) > clarity(full):
        lag_src = low
    if invert:
        best_lag = lag_src["inverted_polarity_lag_samples"]
        curve = -lag_src["r"]
    else:
        best_lag = lag_src["same_polarity_lag_samples"]
        curve = lag_src["r"]
    bi = int(np.where(lag_src["lags"] == best_lag)[0][0])
    best_frac = best_lag + _parabolic(curve, bi)
    lag_ms = best_lag * 1000.0 / sr

    sums_full = _sums(a, b, best_lag, invert)
    sums_low = _sums(a_lo, b_lo, best_lag, invert)

    recs: list[str] = []
    if invert:
        recs.append("Flip polarity on B (Logic Gain plug-in on B, enable Phase Invert)")
    if best_lag != 0 and abs(lag_ms) >= 0.02:
        if best_lag > 0:
            recs.append(
                f"B arrives {lag_ms:.2f} ms ({best_lag} samples) after A: advance B by {lag_ms:.2f} ms "
                f"(Region Delay -{lag_ms:.2f} ms on B) or delay A by {lag_ms:.2f} ms ({best_lag} samples)"
            )
        else:
            recs.append(
                f"B arrives {-lag_ms:.2f} ms ({-best_lag} samples) before A: delay B by {-lag_ms:.2f} ms "
                f"({-best_lag} samples) or advance A by {-lag_ms:.2f} ms"
            )
    zero = full["zero_lag_correlation"]
    if not recs:
        if zero >= 0.6:
            recs.append("Already well phase-aligned")
        elif zero >= 0.2:
            recs.append(
                f"No polarity flip or delay needed, but correlation is only moderate ({zero:.2f}); some comb "
                "filtering is inherent (different mic positions/bleed) - judge by ear"
            )
        else:
            recs.append(
                f"Weak correlation between A and B (peak {clarity(full):.2f}); not enough common signal for a "
                "reliable phase judgement - check by ear with the pair soloed"
            )
    if sums_low["energy_recovered_db"] >= 1.0:
        if sums_low["sum_gain_db_before"] <= -20.0:
            recs.append(f"Low end (<{int(LOW_END_HZ)} Hz) largely cancels in the sum now and is restored (~{sums_low['energy_recovered_db']:.1f} dB) once corrected")
        else:
            recs.append(f"Low end (<{int(LOW_END_HZ)} Hz) sum gains ~{sums_low['energy_recovered_db']:.1f} dB once corrected")

    def strip(d: dict[str, Any]) -> dict[str, Any]:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items() if k not in ("lags", "r")}

    out: dict[str, Any] = {
        "file_a": str(Path(file_a).expanduser()),
        "file_b": str(Path(file_b).expanduser()),
        "sample_rate": sr,
        "file_b_resampled_from_hz": sr_b if resampled else None,
        "duration_analyzed_sec": round(n / sr, 3),
        "max_delay_ms": max_delay_ms,
        "sign_convention": SIGN_CONVENTION,
        "zero_lag_correlation": {
            "full_band": round(full["zero_lag_correlation"], 4),
            "low_end_below_250hz": round(low["zero_lag_correlation"], 4),
        },
        "best_lag_samples": int(best_lag),
        "best_lag_ms": round(lag_ms, 3),
        "best_lag_samples_fractional": round(float(best_frac), 2),
        "peak_correlation_same_polarity": round(full["peak_correlation_same_polarity"], 4),
        "peak_correlation_inverted_polarity": round(full["peak_correlation_inverted_polarity"], 4),
        "invert_b_recommended": invert,
        "sum_gain_db_before": sums_full["sum_gain_db_before"],
        "sum_gain_db_aligned": sums_full["sum_gain_db_aligned"],
        "sum_gain_reference": (
            "20*log10(rms(A+B) / sqrt(rms(A)^2 + rms(B)^2)): +3.01 dB = fully coherent, 0 dB = uncorrelated, "
            "negative = cancellation. *_aligned applies best_lag and the polarity flip if recommended."
        ),
        "sum_levels": {"full_band": sums_full, "low_end_below_250hz": sums_low},
        "bands": {"full_band": strip(full), "low_end_below_250hz": strip(low)},
        "recommendation": "; ".join(recs),
    }
    if extra is not None:
        key = f"lowpass_{lowpass_hz:g}hz"
        out["bands"][key] = strip(extra)
        out["zero_lag_correlation"][key] = round(extra["zero_lag_correlation"], 4)
    return out
