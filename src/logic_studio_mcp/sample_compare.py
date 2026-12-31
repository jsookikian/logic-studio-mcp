"""Compare two bounced audio samples: aligned difference signal and 1/3-octave levels."""
from __future__ import annotations

import math
import os
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np

BROAD_BANDS = [("sub", 20, 60), ("low", 60, 150), ("low-mid", 150, 400), ("mid", 400, 2000),
               ("high-mid", 2000, 6000), ("air", 6000, 16000)]


def _db(power: float) -> float:
    return float(10.0 * math.log10(power)) if power > 1e-20 else -200.0


def load_sample(path: str | os.PathLike[str]) -> tuple[np.ndarray, int]:
    """Load stereo/mono audio without downmixing, so stereo changes remain visible."""
    p = Path(path).expanduser()
    if p.suffix.lower() not in (".wav", ".wave"):
        import shutil

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "decoded.wav"
            if shutil.which("afconvert"):
                cmd = ["afconvert", "-f", "WAVE", "-d", "LEI24", str(p), str(out)]
            elif shutil.which("ffmpeg"):
                cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(p), "-c:a", "pcm_s24le", str(out)]
            else:
                raise RuntimeError("Decoding compressed audio requires afconvert or ffmpeg")
            subprocess.run(cmd, check=True, capture_output=True)
            return load_sample(out)
    with wave.open(str(p), "rb") as w:
        sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if sw == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        u = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        x = np.where(u >= 0x800000, u - 0x1000000, u).astype(np.float32) / 8388608.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported sample width {sw} in {p}")
    return x.reshape(-1, ch), sr


def align_samples(previous: np.ndarray, current: np.ndarray, sr: int, max_lag_s: float = 0.1
                  ) -> tuple[np.ndarray, np.ndarray, int]:
    """Align current to previous. Positive lag means the current sample starts later."""
    n = min(len(previous), len(current))
    if n == 0:
        raise ValueError("cannot compare empty audio")
    maxlag = min(int(round(max_lag_s * sr)), max(0, n // 4))
    lag = 0
    if maxlag:
        # Search several windows so an initially quiet passage does not determine alignment.
        length = min(n, sr * 4)
        start = min(maxlag, max(0, n - length))
        if n > length + 2 * maxlag:
            start = min(max(maxlag, (n - length) // 2), n - length - maxlag)
        a = previous[start:start + length].astype(np.float64)
        lo = max(0, start - maxlag)
        hi = min(len(current), start + length + maxlag)
        b = current[lo:hi].astype(np.float64)
        size = 1 << (len(a) + len(b) - 1).bit_length()
        cross = np.zeros(size // 2 + 1, dtype=np.complex128)
        for c in range(a.shape[1]):
            cross += np.fft.rfft(b[:, c], size) * np.conj(np.fft.rfft(a[:, c], size))
        corr = np.fft.irfft(cross, size)
        offsets = np.arange(-maxlag, maxlag + 1)
        idx = offsets + start - lo
        valid = (idx >= 0) & (idx < len(b))
        offsets, idx = offsets[valid], idx[valid]
        # Prefer an unchanged start unless another offset gives a smaller residual.
        def residual_at(l: int) -> float:
            ia, ib = max(0, -l), max(0, l)
            count = min(len(previous) - ia, len(current) - ib)
            return float(np.sum((current[ib:ib + count] - previous[ia:ia + count]) ** 2) / max(1, count))

        candidate = int(offsets[np.argmax(np.abs(corr[idx]))]) if len(idx) else 0
        if candidate != 0 and residual_at(candidate) < residual_at(0):
            lag = candidate
    ia, ib = max(0, -lag), max(0, lag)
    count = min(len(previous) - ia, len(current) - ib)
    return previous[ia:ia + count], current[ib:ib + count], lag


def _spectra(a: np.ndarray, b: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    # 8192 points resolves low-frequency third-octave bands better than 4096.
    win = 8192 if sr >= 32000 else 2048
    hop = win // 2
    if len(a) < win:
        pad = ((0, win - len(a)), (0, 0))
        a, b = np.pad(a, pad), np.pad(b, pad)
    count = 1 + (len(a) - win) // hop
    f = np.fft.rfftfreq(win, 1.0 / sr)
    window = np.hanning(win).astype(np.float32)
    centers = 1000.0 * 2.0 ** (np.arange(-17, 13) / 3.0)
    centers = centers[centers < sr / 2]
    edges = np.concatenate(([centers[0] / 2 ** (1 / 6)], np.sqrt(centers[:-1] * centers[1:]),
                            [centers[-1] * 2 ** (1 / 6)]))
    third = np.digitize(f, edges) - 1
    third[(f < edges[0]) | (f >= edges[-1])] = -1
    valid = third >= 0

    frame_a, frame_b, frame_d = [], [], []
    mapping = _mapping(third, len(centers))
    for j in range(0, count, 64):
        ids = np.arange(j, min(count, j + 64))[:, None] * hop + np.arange(win)[None, :]
        xa = np.fft.rfft(a[ids] * window[None, :, None], axis=1)
        xb = np.fft.rfft(b[ids] * window[None, :, None], axis=1)
        for store, spec in ((frame_a, xa), (frame_b, xb), (frame_d, xb - xa)):
            power = np.sum(spec.real ** 2 + spec.imag ** 2, axis=2)
            store.append((power[:, valid] @ mapping).astype(np.float64))
    A, B, D = (np.concatenate(x, axis=0) for x in (frame_a, frame_b, frame_d))
    return centers, A, B, D, f, third


_MAP_CACHE: dict[tuple[int, int], np.ndarray] = {}


def _mapping(third: np.ndarray, n: int) -> np.ndarray:
    key = (len(third), n)
    if key not in _MAP_CACHE:
        valid = third >= 0
        m = np.zeros((int(valid.sum()), n), dtype=np.float32)
        m[np.arange(int(valid.sum())), third[valid]] = 1.0
        _MAP_CACHE[key] = m
    return _MAP_CACHE[key]


def compare_arrays(previous: np.ndarray, current: np.ndarray, sr: int) -> dict[str, Any]:
    if previous.ndim == 1:
        previous = previous[:, None]
    if current.ndim == 1:
        current = current[:, None]
    if previous.shape[1] != current.shape[1]:
        raise ValueError(f"channel counts differ: {previous.shape[1]} and {current.shape[1]}")
    a, b, lag = align_samples(previous, current, sr)
    a = a.astype(np.float64, copy=False)
    b = b.astype(np.float64, copy=False)
    ref = 0.5 * (float(np.mean(a ** 2)) + float(np.mean(b ** 2)))
    diff = float(np.mean((b - a) ** 2))
    residual = _db(diff) - _db(ref) if diff > 0 and ref > 1e-20 else -200.0

    centers, A, B, D, _, _ = _spectra(a.astype(np.float32), b.astype(np.float32), sr)
    pa, pb, pd = A.sum(axis=0), B.sum(axis=0), D.sum(axis=0)
    total_a, total_b = float(pa.sum()), float(pb.sum())
    total = max(total_a, total_b, 1e-30)

    def delta(x: float, y: float) -> float:
        return max(-120.0, min(120.0, _db(y) - _db(x)))

    broad: dict[str, float] = {}
    for name, lo, hi in BROAD_BANDS:
        # Use each third-octave center to assign the band.
        mask = (centers >= lo) & (centers < hi)
        broad[name] = round(delta(float(pa[mask].sum()), float(pb[mask].sum())), 2)

    bands = []
    for i, c in enumerate(centers):
        level = max(float(pa[i]), float(pb[i]))
        if c < 30 or level <= total * 1e-5 or level <= 1e-20:
            continue  # ignore sub-30 Hz, empty bands, and bands more than 50 dB below the total
        bands.append({
            "center_hz": int(round(float(c))),
            "delta_db": round(delta(float(pa[i]), float(pb[i])), 2),
            "residual_db": round(delta(0.5 * (float(pa[i]) + float(pb[i])), float(pd[i])), 2),
            "residual_share": float(pd[i] / max(float(pd.sum()), 1e-30)),
        })
    largest = sorted(bands, key=lambda x: -abs(x["delta_db"]))[:5]
    max_band = max((abs(x["delta_db"]) for x in bands), default=0.0)
    max_broad = max((abs(v) for v in broad.values()), default=0.0)
    total_delta = delta(total_a, total_b)

    # Time-varying per-band envelope changes. Distributed small fluctuations can
    # produce a sizeable difference waveform even when the net tone barely changes.
    hop_frames = 12
    k = len(A) // hop_frames
    main = [i for i, c in enumerate(centers) if 40 <= c <= 12000 and max(pa[i], pb[i]) > total * 1e-4]
    envelope = 0.0
    if k >= 2 and main:
        aa = A[:k * hop_frames, main].reshape(k, hop_frames, -1).sum(axis=1)
        bb = B[:k * hop_frames, main].reshape(k, hop_frames, -1).sum(axis=1)
        floor = float(np.max(np.maximum(aa, bb))) * 1e-5
        active = np.maximum(aa, bb) > max(floor, 1e-30)
        changes = np.abs(10 * np.log10((bb + 1e-30) / (aa + 1e-30)))
        if active.any():
            envelope = float(np.median(changes[active]))

    core = [x for x in bands if 40 <= x["center_hz"] <= 8000]
    widespread = sum(1 for x in core if x["residual_db"] > -22.0) / len(core) if core else 0.0

    if total <= 1e-20 and ref <= 1e-20:
        status, reason = "unchanged", "both samples are silent"
    elif max_broad >= 0.75 or max_band >= 1.0 or abs(total_delta) >= 0.5:
        status, reason = "changed", "overall level or one or more frequency bands moved"
    elif residual < -35.0:
        status, reason = "unchanged", "difference signal is at the level of bounce-to-bounce variation"
    elif (residual < -10.0 and max_band < 1.0 and max_broad < 0.5
          and widespread >= 0.65 and envelope >= 0.2):
        status, reason = "nearly_unchanged", (
            "small fluctuations are spread across the spectrum, with little net change in tone or level; "
            "combined processing may have cancelled out")
    else:
        status, reason = "changed", "aligned difference signal is above bounce-to-bounce variation"

    return {
        "status": status,
        "changed": status == "changed",
        "warning": status != "changed",
        "reason": reason,
        "residual_db": round(residual, 2),
        "lag_samples": int(lag),
        "total_delta_db": round(total_delta, 2),
        "broad_band_delta_db": broad,
        "largest_third_octave_moves": [{"center_hz": x["center_hz"], "delta_db": x["delta_db"]} for x in largest],
        "third_octave_bands": [{k2: v for k2, v in x.items() if k2 != "residual_share"} for x in bands],
        "envelope_change_db": round(envelope, 3),
        "widespread_residual_fraction": round(widespread, 3),
        "compared_seconds": round(len(a) / sr, 2),
    }


def compare_samples(previous: str | os.PathLike[str], current: str | os.PathLike[str]) -> dict[str, Any]:
    a, sa = load_sample(previous)
    b, sb = load_sample(current)
    if sa != sb:
        raise ValueError(f"sample rates differ: {sa} and {sb}")
    return compare_arrays(a, b, sa)


def format_comparison(result: dict[str, Any], previous_name: str = "") -> str:
    broad = ", ".join(f"{k} {v:+.2f} dB" for k, v in result["broad_band_delta_db"].items())
    largest = ", ".join(
        (f"{x['center_hz'] / 1000:g} kHz" if x["center_hz"] >= 1000 else f"{x['center_hz']} Hz")
        + f" {x['delta_db']:+.2f} dB"
        for x in result["largest_third_octave_moves"])
    residual = result["residual_db"]
    res = "identical" if residual <= -200 else f"{residual:.1f} dB"
    label = f"VS PREVIOUS {previous_name}" if previous_name else "VS PREVIOUS"
    lines = [
        f"{label}: {broad}, total {result['total_delta_db']:+.2f} dB",
        f"RESIDUAL {res} (aligned difference relative to sample; lag {result['lag_samples']} samples)",
        f"LARGEST 1/3-OCTAVE MOVES: {largest or 'none'}",
    ]
    if result["warning"]:
        lines.append(f"WARNING: nearly no change versus the previous sample; {result['reason']}.")
    return "\n".join(lines)


def main() -> None:
    import argparse
    import json

    p = argparse.ArgumentParser(description="Compare two audio samples (previous, current).")
    p.add_argument("previous")
    p.add_argument("current")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    r = compare_samples(args.previous, args.current)
    print(json.dumps(r, indent=2) if args.json else format_comparison(r, os.path.basename(args.previous)))


if __name__ == "__main__":
    main()
