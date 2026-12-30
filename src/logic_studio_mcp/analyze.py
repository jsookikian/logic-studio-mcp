"""Post-FX WAV mix analyzer: BS.1770-4 LUFS, true peak, stereo image, 7-band tonal balance, A/B diff."""
from __future__ import annotations

import math
import wave
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal
from scipy.io import wavfile

BANDS: list[tuple[str, float, float]] = [
    ("sub", 20.0, 60.0),
    ("bass", 60.0, 120.0),
    ("low_mid_mud", 120.0, 350.0),
    ("mids", 350.0, 1000.0),
    ("upper_mid_vocal", 1000.0, 3500.0),
    ("presence_harsh", 3500.0, 8000.0),
    ("air", 8000.0, 16000.0),
]


def _read_wav_float64(path: Path) -> tuple[np.ndarray, int, int]:
    """Read PCM (16/24/32-bit) or IEEE float WAV into (samples[N, C] in [-1, 1], sr, bit_depth)."""
    try:
        with wave.open(str(path), "rb") as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)

        if sw == 2:
            data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
        elif sw == 3:
            # Unpack 24-bit signed little-endian PCM
            b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
            u = (
                b[:, 0].astype(np.int32)
                | (b[:, 1].astype(np.int32) << 8)
                | (b[:, 2].astype(np.int32) << 16)
            )
            u = np.where(u >= 0x800000, u - 0x1000000, u)
            data = u.astype(np.float64) / 8388608.0
        elif sw == 4:
            data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
        else:
            raise ValueError(f"Unsupported PCM sample width: {sw}")

        audio = data.reshape(-1, ch)
        return audio, sr, sw * 8
    except wave.Error:
        # Fallback for IEEE float WAV (format tag 3)
        sr, arr = wavfile.read(str(path))
        if arr.ndim == 1:
            arr = arr[:, None]
        bit_depth = arr.dtype.itemsize * 8
        if np.issubdtype(arr.dtype, np.floating):
            audio = arr.astype(np.float64)
        else:
            max_val = float(2 ** (bit_depth - 1))
            audio = arr.astype(np.float64) / max_val
        return audio, int(sr), bit_depth


def _db(val: float, floor: float = -120.0) -> float:
    if val <= 0.0:
        return floor
    return max(floor, 20.0 * math.log10(val))


def _k_weight_filter(audio: np.ndarray, sr: int) -> np.ndarray:
    """ITU-R BS.1770-4 K-weighting filter (Stage 1 pre-filter shelf + Stage 2 RLB high-pass)."""
    # Exact analog prototypes from ITU-R BS.1770-4 / pyloudnorm
    # Stage 1: High-shelf (+3.999843853973347 dB, Q=0.7071752369554196, f0=1681.974450955533 Hz)
    f0 = 1681.974450955533
    G = 3.999843853973347
    Q = 0.7071752369554196
    K = math.tan(math.pi * f0 / sr)
    Vh = 10.0 ** (G / 20.0)
    Vb = Vh ** 0.4996667741545416
    a0 = 1.0 + K / Q + K * K
    b_hs = np.array([
        (Vh + Vb * K / Q + K * K) / a0,
        2.0 * (K * K - Vh) / a0,
        (Vh - Vb * K / Q + K * K) / a0,
    ])
    a_hs = np.array([
        1.0,
        2.0 * (K * K - 1.0) / a0,
        (1.0 - K / Q + K * K) / a0,
    ])

    # Stage 2: Revised Low-frequency B-weighting high-pass (f0=38.13547087602444 Hz, Q=0.5003270373238773)
    f0_hp = 38.13547087602444
    Q_hp = 0.5003270373238773
    K_hp = math.tan(math.pi * f0_hp / sr)
    a0_hp = 1.0 + K_hp / Q_hp + K_hp * K_hp
    b_hp = np.array([1.0, -2.0, 1.0]) / a0_hp
    a_hp = np.array([
        1.0,
        2.0 * (K_hp * K_hp - 1.0) / a0_hp,
        (1.0 - K_hp / Q_hp + K_hp * K_hp) / a0_hp,
    ])

    y = signal.lfilter(b_hs, a_hs, audio, axis=0)
    y = signal.lfilter(b_hp, a_hp, y, axis=0)
    return y


def _compute_lufs(audio: np.ndarray, sr: int) -> tuple[float, float]:
    """Compute ITU-R BS.1770-4 integrated LUFS and max 3-second short-term LUFS."""
    kw = _k_weight_filter(audio, sr)
    n = kw.shape[0]
    # 400 ms blocks, 75% overlap (100 ms hop)
    win_400 = int(round(0.4 * sr))
    hop_100 = int(round(0.1 * sr))
    if n < win_400:
        z = np.mean(kw ** 2, axis=0)
        total = float(np.sum(z))
        val = -0.691 + 10.0 * math.log10(total) if total > 0 else -120.0
        return round(val, 2), round(val, 2)

    # Prefix sum for fast sliding-window power
    sq_sum_ch = np.sum(kw ** 2, axis=1)  # equal weight 1.0 for L/R (and mono)
    csum = np.concatenate(([0.0], np.cumsum(sq_sum_ch)))

    starts = np.arange(0, n - win_400 + 1, hop_100)
    block_power = (csum[starts + win_400] - csum[starts]) / win_400
    block_lufs = np.where(block_power > 0, -0.691 + 10.0 * np.log10(np.maximum(block_power, 1e-30)), -120.0)

    # Absolute gate: -70 LUFS
    abs_mask = block_lufs > -70.0
    if not np.any(abs_mask):
        integrated = -120.0
    else:
        gamma_a = -0.691 + 10.0 * math.log10(float(np.mean(block_power[abs_mask])))
        rel_mask = abs_mask & (block_lufs > (gamma_a - 10.0))
        if not np.any(rel_mask):
            integrated = gamma_a
        else:
            integrated = -0.691 + 10.0 * math.log10(float(np.mean(block_power[rel_mask])))

    # Short-term LUFS: 3.0 s window, 100 ms hop
    win_3s = int(round(3.0 * sr))
    if n >= win_3s:
        st_starts = np.arange(0, n - win_3s + 1, hop_100)
        st_power = (csum[st_starts + win_3s] - csum[st_starts]) / win_3s
        max_st_power = float(np.max(st_power))
        max_short_term = -0.691 + 10.0 * math.log10(max_st_power) if max_st_power > 0 else -120.0
    else:
        max_short_term = integrated

    return round(integrated, 2), round(max_short_term, 2)


def _compute_single(path: Path) -> dict[str, Any]:
    audio, sr, bit_depth = _read_wav_float64(path)
    n_samples, n_ch = audio.shape
    duration_s = round(n_samples / sr, 3)

    # Sample peaks & clipping
    ch_peaks = [float(np.max(np.abs(audio[:, i]))) for i in range(n_ch)]
    overall_peak = max(ch_peaks)
    clipped_samples = int(np.sum(np.abs(audio) >= 0.9999))

    # 4x oversampled approximate true peak
    os_audio = signal.resample_poly(audio, 4, 1, axis=0)
    true_peak_lin = float(np.max(np.abs(os_audio)))
    true_peak_dbtp = round(_db(true_peak_lin), 2)

    # Overall RMS & crest factor
    overall_rms = float(np.sqrt(np.mean(audio ** 2)))
    rms_dbfs = round(_db(overall_rms), 2)
    sample_peak_dbfs = round(_db(overall_peak), 2)
    crest_factor_db = round(sample_peak_dbfs - rms_dbfs, 2)

    # LUFS
    integrated_lufs, max_short_term_lufs = _compute_lufs(audio, sr)

    # Stereo correlation & Mid/Side balance
    if n_ch >= 2:
        L, R = audio[:, 0], audio[:, 1]
        denom = float(np.sqrt(np.sum(L * L) * np.sum(R * R)))
        corr = float(np.sum(L * R) / denom) if denom > 0 else 0.0
        mid = 0.5 * (L + R)
        side = 0.5 * (L - R)
        mid_rms_db = round(_db(float(np.sqrt(np.mean(mid ** 2)))), 2)
        side_rms_db = round(_db(float(np.sqrt(np.mean(side ** 2)))), 2)
        side_minus_mid_db = round(side_rms_db - mid_rms_db, 2)
    else:
        corr = 1.0
        mid_rms_db = rms_dbfs
        side_rms_db = -120.0
        side_minus_mid_db = -120.0

    # 7-band tonal balance (4th-order Butterworth bandpass)
    nyq = sr / 2.0
    bands_out: dict[str, dict[str, Any]] = {}
    for name, lo, hi in BANDS:
        hi_clamped = min(hi, nyq * 0.95)
        sos = signal.butter(4, [lo / nyq, hi_clamped / nyq], btype="bandpass", output="sos")
        filtered = signal.sosfilt(sos, audio, axis=0)
        b_rms = float(np.sqrt(np.mean(filtered ** 2)))
        b_db = round(_db(b_rms), 2)
        bands_out[name] = {
            "range_hz": f"{int(lo)}-{int(hi)}",
            "rms_dbfs": b_db,
            "relative_db": round(b_db - rms_dbfs, 2),
        }

    # Generic name for the 1-3.5 kHz band; keep the old key for compatibility.
    bands_out["upper_mid"] = dict(bands_out["upper_mid_vocal"])

    # Generic mix diagnostics applicable to any source or genre.
    flags: list[str] = []
    if clipped_samples > 0 or true_peak_dbtp > -0.1:
        flags.append(f"Clipping/intersample peak risk: true peak {true_peak_dbtp} dBTP ({clipped_samples} clipped samples) — pull Stereo Out/limiter ceiling to -1.0 dBTP.")
    elif true_peak_dbtp > -1.0:
        flags.append(f"Tight headroom: true peak {true_peak_dbtp} dBTP (under 1 dB below 0 dBFS; fine if limited, watch MP3 conversion).")
    elif true_peak_dbtp < -6.0:
        flags.append(f"Conservative peak level ({true_peak_dbtp} dBTP) — plenty of headroom for tape drive or bus compression.")

    if crest_factor_db < 8.5:
        flags.append(f"Over-compressed/squashed dynamics (crest factor {crest_factor_db} dB) — back off bus compression/limiting to restore punch and transients.")
    elif crest_factor_db > 15.0:
        flags.append(f"Raw/unglued transients (crest factor {crest_factor_db} dB) — transient peaks poke out; 2-3 dB of gentle mix-bus compression or tape glue can pull the mix together without flattening it.")
    else:
        flags.append(f"Healthy balance of transient punch and bus glue (crest factor {crest_factor_db} dB).")

    if corr < 0.0:
        flags.append(f"Phase cancellation risk: negative stereo correlation ({corr:.2f}) — check polarity and alignment between related sources and microphones.")
    elif n_ch >= 2 and (corr > 0.85 or side_minus_mid_db < -11.0):
        flags.append(f"Narrow stereo spread (correlation {corr:.2f}, Side {side_minus_mid_db} dB vs Mid) — check panning, mono bleed and stereo placement; wider panning or a stereo effect can open up the mix.")

    sub_rel = bands_out["sub"]["relative_db"]
    bass_rel = bands_out["bass"]["relative_db"]
    mud_rel = bands_out["low_mid_mud"]["relative_db"]
    mids_rel = bands_out["mids"]["relative_db"]
    vocal_rel = bands_out["upper_mid_vocal"]["relative_db"]
    harsh_rel = bands_out["presence_harsh"]["relative_db"]
    air_rel = bands_out["air"]["relative_db"]

    if mud_rel > -6.5:
        flags.append(f"Low-mid buildup across sources (120-350 Hz at {mud_rel:+.1f} dB rel) — try gentle 180-300 Hz cuts on the sources that overlap in this range to clear space.")
    if (vocal_rel - mud_rel) < -3.0 or (vocal_rel - mids_rel) < -4.0:
        flags.append(f"Upper-mid masking (1-3.5 kHz at {vocal_rel:+.1f} dB rel, {vocal_rel - mud_rel:+.1f} dB vs 120-350 Hz) — foreground sources may sit behind the rest; cut 1.5-2.5 kHz on background sources or reduce overlapping low mids.")
    if harsh_rel > vocal_rel + 1.0:
        flags.append(f"Upper-presence harshness tilt (3.5-8 kHz at {harsh_rel:+.1f} dB rel exceeds 1-3.5 kHz) — check bright or saturated sources for harshness.")
    if sub_rel > bass_rel - 2.0:
        flags.append(f"Loose sub-lows (20-60 Hz at {sub_rel:+.1f} dB vs 60-120 Hz at {bass_rel:+.1f} dB) — tighten the low end with a 35-45 Hz high-pass filter on sources that do not need sub content.")
    elif bass_rel < -10.5:
        flags.append(f"Lean low-end foundation (60-120 Hz at {bass_rel:+.1f} dB rel) — low-frequency sources could carry more weight.")
    if air_rel < -18.5:
        flags.append(f"Dark top end (8-16 kHz at {air_rel:+.1f} dB rel) — tape or room roll-off may be heavy; a light high shelf on an appropriate source or bus could restore air.")

    return {
        "path": str(path),
        "duration_s": duration_s,
        "sample_rate": sr,
        "bit_depth": bit_depth,
        "channels": n_ch,
        "sample_peak_dbfs": {
            "overall": sample_peak_dbfs,
            "left": round(_db(ch_peaks[0]), 2),
            "right": round(_db(ch_peaks[1]), 2) if n_ch >= 2 else None,
        },
        "true_peak_dbtp": true_peak_dbtp,
        "clipped_samples": clipped_samples,
        "integrated_lufs": integrated_lufs,
        "max_short_term_lufs": max_short_term_lufs,
        "rms_dbfs": rms_dbfs,
        "crest_factor_db": crest_factor_db,
        "stereo": {
            "correlation": round(corr, 3),
            "mid_rms_dbfs": mid_rms_db,
            "side_rms_dbfs": side_rms_db,
            "side_minus_mid_db": side_minus_mid_db,
        },
        "tonal_balance": bands_out,
        "flags": flags,
    }


def analyze_mix(path: str, compare_to: str | None = None) -> dict[str, Any]:
    """Analyze a bounced WAV mix and optionally compute exact A/B deltas against a reference WAV."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"WAV file not found: {p}")

    result = _compute_single(p)

    if compare_to:
        ref_path = Path(compare_to).expanduser()
        if not ref_path.is_file():
            raise FileNotFoundError(f"Reference WAV file not found: {ref_path}")
        ref = _compute_single(ref_path)
        band_deltas = {}
        for name, _, _ in BANDS:
            band_deltas[name] = {
                "rms_dbfs_delta": round(result["tonal_balance"][name]["rms_dbfs"] - ref["tonal_balance"][name]["rms_dbfs"], 2),
                "relative_db_delta": round(result["tonal_balance"][name]["relative_db"] - ref["tonal_balance"][name]["relative_db"], 2),
            }
        result["comparison_vs"] = {
            "reference_path": str(ref_path),
            "integrated_lufs_delta": round(result["integrated_lufs"] - ref["integrated_lufs"], 2),
            "true_peak_dbtp_delta": round(result["true_peak_dbtp"] - ref["true_peak_dbtp"], 2),
            "rms_dbfs_delta": round(result["rms_dbfs"] - ref["rms_dbfs"], 2),
            "crest_factor_db_delta": round(result["crest_factor_db"] - ref["crest_factor_db"], 2),
            "stereo_correlation_delta": round(result["stereo"]["correlation"] - ref["stereo"]["correlation"], 3),
            "tonal_balance_deltas": band_deltas,
        }

    return result

