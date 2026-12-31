"""Session audio audit from the project's audio files on disk (plus optional read-only Logic calls).

Reports silent/missing tracks, clipped sources, paired-mic polarity and timing,
a per-bar section map, and the end of the last audio with a recommended
full-bounce end bar. Never changes the mix. The only write is optional marker
creation (write_markers=True), which only happens when the project has no markers.
"""
from __future__ import annotations

import math
import os
import plistlib
import re
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

AUDIO_EXTS = {".wav", ".aif", ".aiff"}
CLIP_DBFS = -0.1
SILENT_PEAK_DBFS = -60.0
TAIL_S = 4.0
PPQ = 960  # Logic ticks per quarter note


def _db(v: float) -> float:
    return 20.0 * math.log10(v) if v > 0 else -120.0


def read_audio(path: Path) -> tuple[np.ndarray, int]:
    """Return mono float32 samples in [-1, 1] and the sample rate. WAV via wave; AIFF via afconvert."""
    p = Path(path)
    tmp = None
    if p.suffix.lower() in (".aif", ".aiff"):
        import subprocess
        import tempfile

        tmp = Path(tempfile.mkdtemp()) / (p.stem + ".wav")
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI24", str(p), str(tmp)], check=True, capture_output=True)
        p = tmp
    try:
        with wave.open(str(p), "rb") as w:
            sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
            raw = w.readframes(n)
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
                tmp.parent.rmdir()
            except OSError:
                pass
    if sw == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        u = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        x = np.where(u >= 0x800000, u - 0x1000000, u).astype(np.float32) / 8388608.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported sample width {sw} in {path}")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


def _project_bundle(project: str | None, use_logic: bool) -> Path | None:
    if project:
        p = Path(project).expanduser()
        if p.exists():
            return p
        cand = Path.home() / "Music" / "Logic" / (project if project.endswith(".logicx") else project + ".logicx")
        if cand.exists():
            return cand
        hits = [c for c in (Path.home() / "Music" / "Logic").glob("*.logicx") if c.stem.lower() == project.lower().removesuffix(".logicx")]
        return hits[0] if hits else None
    if use_logic:
        try:
            from .save import get_open_project

            info = get_open_project(timeout_s=3.0)
            if info.get("project_path"):
                return Path(info["project_path"]).expanduser()
        except Exception:
            pass
    return None


def _meta(bundle: Path | None) -> dict[str, Any]:
    if bundle is None:
        return {}
    for mp in sorted((bundle / "Alternatives").glob("*/MetaData.plist")):
        try:
            return plistlib.loads(mp.read_bytes())
        except Exception:
            continue
    return {}


def find_audio_dir(bundle: Path | None, audio_dir: str | None) -> tuple[Path | None, list[Path]]:
    """Locate the audio files: explicit dir, bundle Media/Audio Files, or folders referenced by metadata."""
    if audio_dir:
        d = Path(audio_dir).expanduser()
        return d, sorted(f for f in d.iterdir() if f.suffix.lower() in AUDIO_EXTS) if d.is_dir() else []
    if bundle is None:
        return None, []
    for sub in ("Media/Audio Files", "Audio Files", "Audio", "Media"):
        d = bundle / sub
        if d.is_dir():
            files = sorted(f for f in d.rglob("*") if f.suffix.lower() in AUDIO_EXTS)
            if files:
                return d, files
    refs = [Path(p) for p in (_meta(bundle).get("AudioFiles") or [])]
    refs = [p for p in refs if p.is_file()]
    if refs:
        parents = {}
        for p in refs:
            parents[p.parent] = parents.get(p.parent, 0) + 1
        d = max(parents, key=parents.get)
        return d, sorted(refs)
    # sibling folder named like the bundle with an Audio subfolder
    return None, []


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def file_stats(path: Path) -> dict[str, Any]:
    x, sr = read_audio(path)
    ax = np.abs(x)
    peak = float(ax.max()) if len(x) else 0.0
    thr = 10 ** (CLIP_DBFS / 20)
    clip = ax >= thr
    runs = int(np.count_nonzero(clip[1:] & ~clip[:-1]) + (1 if len(clip) and clip[0] else 0))
    rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
    blk = max(1, sr // 10)
    m = len(x) // blk
    if m:
        e = np.sqrt(np.mean(x[: m * blk].reshape(m, blk) ** 2, axis=1))
        act = np.nonzero(e > 10 ** (-60 / 20))[0]
    else:
        act = np.array([], dtype=int)
    last = float((act[-1] + 1) * blk / sr) if len(act) else 0.0
    first = float(act[0] * blk / sr) if len(act) else None
    return {
        "name": path.stem,
        "path": str(path),
        "sr": sr,
        "duration_s": round(len(x) / sr, 3),
        "peak_dbfs": round(_db(peak), 2),
        "rms_dbfs": round(_db(rms), 2),
        "clipped_samples": int(np.count_nonzero(clip)),
        "clipped_runs": runs,
        "silent": _db(peak) < SILENT_PEAK_DBFS,
        "first_audio_s": first,
        "last_audio_s": round(last, 2),
        "_x": x,
    }


PAIR_ROLES = [
    ("sub", "main"),
    ("in", "out"),
    ("top", "bottom"),
    ("top", "btm"),
    ("up", "down"),
    ("inside", "outside"),
    ("close", "far"),
    ("l", "r"),
    ("left", "right"),
]


def detect_pairs(names: list[str], user_pairs: list[Any] | None = None) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    by_norm = {_norm(n): n for n in names}

    def add(a: str, b: str) -> None:
        if a != b and (a, b) not in pairs and (b, a) not in pairs:
            pairs.append((a, b))

    for p in user_pairs or []:
        if isinstance(p, str):
            parts = [s.strip() for s in re.split(r"[,/|]", p) if s.strip()]
        else:
            parts = [str(s) for s in p]
        if len(parts) == 2:
            a = by_norm.get(_norm(parts[0]), parts[0])
            b = by_norm.get(_norm(parts[1]), parts[1])
            add(a, b)
    if user_pairs:
        return pairs
    # Sub-X paired with X (e.g. Kick / Sub-Kick)
    for n in names:
        nn = _norm(n)
        if nn.startswith("sub") and len(nn) > 3 and nn[3:] in by_norm:
            add(by_norm[nn[3:]], n)
        elif nn.endswith("sub") and len(nn) > 3 and nn[:-3] in by_norm:
            add(by_norm[nn[:-3]], n)
    for ra, rb in PAIR_ROLES:
        for n in names:
            nn = _norm(n)
            for pre in (True, False):
                if pre and nn.endswith(ra) and len(nn) > len(ra):
                    base, other = nn[: -len(ra)], nn[: -len(ra)] + rb
                elif not pre and nn.startswith(ra) and len(nn) > len(ra):
                    base, other = nn[len(ra):], rb + nn[len(ra):]
                else:
                    continue
                if other in by_norm and not (ra in ("l", "r") and len(base) < 2):
                    a, b = n, by_norm[other]
                    # keep a consistent order: role a first
                    add(a, b)
    return pairs


def pair_alignment(a: np.ndarray, b: np.ndarray, sr: int, bpm: float, beats_per_bar: int = 4) -> dict[str, Any]:
    """Band-limited (40-150 Hz) normalized cross-correlation of b against a.

    offset_ms > 0 means b arrives AFTER a. recommended delay is for b's region.
    """
    from scipy.signal import butter, sosfiltfilt

    sos = butter(4, [40, 150], btype="band", fs=sr, output="sos")
    A = sosfiltfilt(sos, a.astype(np.float64))
    B = sosfiltfilt(sos, b.astype(np.float64))
    n = min(len(A), len(B))
    A, B = A[:n], B[:n]
    max_lag = int(0.030 * sr)

    def best(A2: np.ndarray, B2: np.ndarray) -> tuple[float, float]:
        nfft = 1 << int(math.ceil(math.log2(2 * len(A2))))
        c = np.fft.irfft(np.fft.rfft(B2, nfft) * np.conj(np.fft.rfft(A2, nfft)), nfft)
        lags = np.arange(-max_lag, max_lag + 1)
        r = np.where(lags >= 0, c[lags % nfft], c[(nfft + lags) % nfft])
        den = math.sqrt(float(np.sum(A2 * A2)) * float(np.sum(B2 * B2)))
        r = r / den if den > 0 else r
        i = int(np.argmax(np.abs(r)))
        frac = 0.0
        if 0 < i < len(r) - 1:
            y0, y1, y2 = abs(r[i - 1]), abs(r[i]), abs(r[i + 1])
            d = y0 - 2 * y1 + y2
            frac = 0.5 * (y0 - y2) / d if d else 0.0
        return float(lags[i] + frac), float(r[i])

    lag, corr = best(A, B)
    # windowed agreement
    win = 60 * sr
    wl = []
    for s0 in range(0, n - win // 2, win):
        if np.sqrt(np.mean(A[s0 : s0 + win] ** 2)) < 10 ** (-50 / 20):
            continue
        L, c = best(A[s0 : s0 + win], B[s0 : s0 + win])
        if abs(c) >= 0.25:
            wl.append(L)
    med = float(np.median(wl)) if wl else lag
    agree = int(sum(1 for L in wl if abs(L - med) <= 0.0015 * sr))
    use = med if len(wl) >= 3 else lag
    ms = use / sr * 1000.0
    ticks_per_s = PPQ * bpm / 60.0
    delay_ticks = int(round(-use / sr * ticks_per_s))
    inverted = corr < 0
    return {
        "offset_samples": int(round(use)),
        "offset_ms": round(ms, 2),
        "b_relative_to_a": "early" if use < -0.5 else ("late" if use > 0.5 else "aligned"),
        "correlation": round(corr, 3),
        "polarity": "inverted" if inverted else "same",
        "windows": len(wl),
        "windows_agreeing": agree,
        "whole_file_offset_samples": int(round(lag)),
        "recommend": {
            "set_region_delay": {"track": "b", "delay_ticks": delay_ticks} if abs(delay_ticks) >= 1 else None,
            "set_polarity": {"track": "b", "inverted": True} if inverted else None,
        },
    }


def bar_levels(x: np.ndarray, sr: int, sec_per_bar: float, band: tuple[float, float] | None = None) -> np.ndarray:
    if band is not None:
        from scipy.signal import butter, sosfilt

        sos = butter(4, list(band), btype="band", fs=sr, output="sos")
        x = sosfilt(sos, x)
    n = int(round(sec_per_bar * sr))
    m = int(math.ceil(len(x) / n))
    pad = np.zeros(m * n, dtype=np.float64)
    pad[: len(x)] = x
    p = np.mean(pad.reshape(m, n) ** 2, axis=1)
    return 10 * np.log10(p + 1e-12)


def _smooth_labels(labels: list[str], min_len: int = 3) -> list[str]:
    labels = list(labels)
    changed = True
    while changed and len(labels) > 1:
        changed = False
        runs = []
        s = 0
        for i in range(1, len(labels) + 1):
            if i == len(labels) or labels[i] != labels[s]:
                runs.append((s, i))
                s = i
        for k, (s, e) in enumerate(runs):
            if e - s < min_len and len(runs) > 1:
                if k == 0:
                    repl = labels[runs[1][0]]
                elif k == len(runs) - 1:
                    repl = labels[runs[k - 1][0]]
                else:
                    lp, rp = runs[k - 1], runs[k + 1]
                    repl = labels[lp[0]] if (lp[1] - lp[0]) >= (rp[1] - rp[0]) else labels[rp[0]]
                for i in range(s, e):
                    labels[i] = repl
                changed = True
                break
    return labels


def _runs(labels: list[Any]) -> list[list[Any]]:
    out: list[list[Any]] = []
    for i, label in enumerate(labels):
        if out and out[-1][2] == label:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1, label])
    return out


def _activity_contour(v: np.ndarray, floor: float) -> np.ndarray:
    return np.maximum(np.asarray(v, dtype=float), floor)


def _contour_similarity(x: np.ndarray, y: np.ndarray) -> float:
    """Similarity of two aligned-from-start vocal energy contours, allowing a one-bar pickup."""
    if len(x) < 3 or len(y) < 3:
        return 0.0
    best = 0.0
    for lag in (-1, 0, 1):
        a = x[lag:] if lag > 0 else x
        b = y[-lag:] if lag < 0 else y
        n = min(len(a), len(b))
        if n < 3:
            continue
        a, b = a[:n], b[:n]
        distance = float(np.mean(np.abs(a - b)))
        level_score = math.exp(-distance / 5.0)
        if np.std(a) > 0.1 and np.std(b) > 0.1:
            corr = float(np.corrcoef(a, b)[0, 1])
        else:
            corr = 0.0 if abs(float(np.mean(a) - np.mean(b))) > 2 else 1.0
        score = 0.7 * level_score + 0.3 * max(0.0, corr)
        if lag:
            score *= 0.96
        # strongly different lengths are less likely to be the same section
        score *= min(1.0, (min(len(x), len(y)) / max(len(x), len(y))) ** 0.35)
        best = max(best, score)
    return float(best)


def _vocal_intensity_split(V: np.ndarray, vocal_on: np.ndarray) -> float | None:
    """Find a separation between moderate and strong sung bars, if the song has both."""
    x = np.asarray(V[vocal_on], dtype=float)
    if len(x) < 12:
        return None
    c1, c2 = float(np.percentile(x, 30)), float(np.percentile(x, 85))
    for _ in range(20):
        cut = (c1 + c2) / 2.0
        lo, hi = x[x < cut], x[x >= cut]
        if not len(lo) or not len(hi):
            return None
        c1, c2 = float(lo.mean()), float(hi.mean())
    if c2 - c1 < 4.5:
        return None
    return (c1 + c2) / 2.0


def _split_vocal_run(a: int, b: int, V: np.ndarray, B: np.ndarray, Z: np.ndarray, floor: float,
                     cut: float | None = None) -> list[tuple[int, int]]:
    """Split adjoining moderate and strong vocal passages within one continuous sung run."""
    if cut is None or b - a < 10:
        # Fallback for passages whose two halves have clearly different sustained levels.
        return [(a, b)]
    state: list[str | None] = []
    for i in range(a, b):
        state.append(None if V[i] <= floor + 7.0 else ("high" if V[i] >= cut else "low"))
    known = [i for i, v in enumerate(state) if v is not None]
    if not known:
        return [(a, b)]
    # Breathing gaps inherit the surrounding phrase.
    for i in range(len(state)):
        if state[i] is None:
            prev = next((state[j] for j in range(i - 1, -1, -1) if state[j] is not None), None)
            nxt = next((state[j] for j in range(i + 1, len(state)) if state[j] is not None), None)
            state[i] = prev if prev is not None else nxt
    labels = _smooth_labels([str(v) for v in state], 3)
    spans = [[a + x, a + y, label] for x, y, label in _runs(labels)]
    # Merge fragments too short to be independent song sections into a neighbor.
    while len(spans) > 1:
        short = next((i for i, (x, y, _) in enumerate(spans) if y - x < 5), None)
        if short is None:
            break
        if short == 0:
            target = 1
        elif short == len(spans) - 1:
            target = short - 1
        else:
            target = short - 1 if spans[short - 1][1] - spans[short - 1][0] >= spans[short + 1][1] - spans[short + 1][0] else short + 1
        lo, hi = sorted((short, target))
        # Use the longer fragment's label for the combined span when it absorbs a short one.
        keep_label = spans[target][2]
        spans[lo:hi + 1] = [[spans[lo][0], spans[hi][1], keep_label]]
        j = 0
        while j < len(spans) - 1:
            if spans[j][2] == spans[j + 1][2]:
                spans[j][1] = spans[j + 1][1]
                del spans[j + 1]
            else:
                j += 1

    # Move a boundary to a nearby breath when the next high-intensity phrase
    # started just before the sustained change was detected.
    for j in range(len(spans) - 1):
        k = spans[j][1]
        if spans[j + 1][2] == "high":
            for candidate in range(k - 1, max(spans[j][0] + 4, k - 4), -1):
                if V[candidate - 1] <= floor + 7.0 and V[candidate - 2] <= floor + 7.0:
                    # Only absorb the pickup if strong singing begins immediately there.
                    if any(V[i] >= cut for i in range(candidate, min(b, candidate + 2))):
                        spans[j][1] = spans[j + 1][0] = candidate
                    break
    return [(int(x), int(y)) for x, y, _ in spans]


_DRUM_RE = re.compile(r"kick|snare|tom|overhead|oh\b|hat|hi.?hat|cymbal|ride|crash|drum|room|perc|sub.?kick", re.I)
_RHYTHM_RE = re.compile(r"\bbass\b|\bdi bass", re.I)


def _solo_leader(a: int, b: int, melodic: list[tuple[str, np.ndarray]], B: np.ndarray) -> tuple[str | None, float]:
    """Return a melodic instrument only if it clearly rises above other melodic instruments and its own baseline."""
    if not melodic:
        return None, 0.0
    levels = [float(np.median(x[a:b])) for _, x in melodic]
    order = np.argsort(levels)[::-1]
    i = int(order[0])
    name, x = melodic[i]
    prominence = levels[i] - float(np.median(B[a:b]))
    baseline = float(np.percentile(x[x > -55], 50)) if np.any(x > -55) else levels[i]
    rise = levels[i] - baseline
    if len(melodic) > 1:
        other = levels[int(order[1])]
        gap = levels[i] - other
        # Relative to the other melodic instruments throughout the song.
        other_x = melodic[int(order[1])][1]
        active = (x > -55) & (other_x > -55)
        normal_gap = float(np.median(x[active] - other_x[active])) if np.any(active) else 0.0
        clear = gap >= 6.0 and rise >= 3.0 and (gap - normal_gap >= 1.5 or len(melodic) == 1)
    else:
        clear = rise >= 5.0 and prominence >= -12.0
        gap = 0.0
    return (name, float(gap)) if clear else (None, float(gap))


def section_map(stats: list[dict[str, Any]], sec_per_bar: float, vocal_names: list[str] | None = None) -> dict[str, Any]:
    live = [s for s in stats if not s["silent"]]
    if not live:
        return {"sections": [], "bars": 0}
    voc = [s for s in live if (s["name"] in vocal_names if vocal_names else re.search(r"voc|vox|voice|sing", s["name"], re.I))]
    track_db: list[np.ndarray] = [bar_levels(s["_x"], s["sr"], sec_per_bar) for s in live]
    M = min(len(x) for x in track_db)
    track_db = [x[:M] for x in track_db]
    full = np.sum([10 ** (x / 10) for x in track_db], axis=0)
    full_db = 10 * np.log10(full + 1e-12)
    voc_ids = {id(s) for s in voc}
    vocal_levels = [bar_levels(s["_x"], s["sr"], sec_per_bar, (250.0, 4000.0))[:M] for s in voc]
    band_ids = [i for i, s in enumerate(live) if id(s) not in voc_ids]
    if band_ids:
        B = 10 * np.log10(np.sum([10 ** (track_db[i] / 10) for i in band_ids], axis=0) + 1e-12)
    else:
        B = np.full(M, -120.0)

    active = np.nonzero(full_db > -50)[0]
    M = int(active[-1]) + 1 if len(active) else M
    full_db, B = full_db[:M], B[:M]
    track_db = [x[:M] for x in track_db]
    vocal_levels = [x[:M] for x in vocal_levels]
    band_on = full_db > (np.percentile(full_db, 90) - 25)

    # Each vocal microphone has its own bleed floor. A quiet backing mic must not
    # turn loud-band bleed into a vocal section merely because its level rises.
    vocal_on = np.zeros(M, dtype=bool)
    if voc:
        max_v = np.max(vocal_levels, axis=0)
        hi = float(np.percentile(max_v, 95))
        thr = max(hi - 15.0, -45.0)
        strengths = [float(np.percentile(x, 95)) for x in vocal_levels]
        lead_ids = [i for i, s in enumerate(voc) if re.search(r"lead|main", s["name"], re.I)]
        if not lead_ids:
            top_i = int(np.argmax(strengths))
            if all(i == top_i or strengths[i] <= strengths[top_i] - 8.0 for i in range(len(voc))):
                lead_ids = [top_i]
        for i, x in enumerate(vocal_levels):
            low, high = float(np.percentile(x, 50)), strengths[i]
            own_thr = thr
            if lead_ids and i not in lead_ids:
                own_thr = max(own_thr, low + max(12.0, 0.65 * (high - low)))
            rel = x - B
            on = (x > own_thr) & ((rel >= -25.0) | (B < -45))
            vocal_on |= on
        V = np.max([vocal_levels[i] for i in lead_ids], axis=0) if lead_ids else max_v.copy()
        if lead_ids:
            missing = vocal_on & (V <= thr - 5)
            V[missing] = max_v[missing]
    else:
        hi, thr = -120.0, -45.0
        V = np.full(M, -120.0)

    labels = ["vocal" if vocal_on[i] else "instrumental" for i in range(M)]
    # Breaths between sung phrases do not end a section.
    for a, b, l in _runs(labels):
        if l == "instrumental" and a > 0 and b < M and b - a <= 2:
            labels[a:b] = ["vocal"] * (b - a)
    # Isolated short vocal phrases are pickups or shouts, not full vocal sections.
    for a, b, l in _runs(labels):
        if l == "vocal" and b - a < 3 and (a > 0 or b < M):
            labels[a:b] = ["instrumental"] * (b - a)

    band_active = band_on if band_on.any() else np.ones(M, dtype=bool)
    Z = []
    melodic: list[tuple[str, np.ndarray]] = []
    for i in band_ids:
        x = track_db[i]
        ref = float(np.percentile(x[band_active], 75))
        Z.append(np.clip(x - ref, -18.0, 10.0))
        name = live[i]["name"]
        if not _DRUM_RE.search(name) and not _RHYTHM_RE.search(name):
            melodic.append((name, x))
    Zm = np.asarray(Z, dtype=float).reshape(len(Z), M) if Z else np.zeros((0, M))
    floor = max(thr - 8.0, hi - 23.0) if voc else -120.0
    vc = _activity_contour(V, floor)

    parts: list[dict[str, Any]] = []
    intensity_cut = _vocal_intensity_split(V, vocal_on) if voc else None
    for a, b, l in _runs(labels):
        spans = _split_vocal_run(a, b, V, B, Zm, floor, intensity_cut) if l == "vocal" else [(a, b)]
        for x, y in spans:
            parts.append({"a": x, "b": y, "vocal": l == "vocal"})

    vocal_ids = [i for i, p in enumerate(parts) if p["vocal"]]
    nvoc = len(vocal_ids)
    sim = np.zeros((nvoc, nvoc))
    intensity = []
    for j, i in enumerate(vocal_ids):
        p = parts[i]
        a, b = p["a"], p["b"]
        active_mask = vocal_on[a:b]
        vv = float(np.median(V[a:b][active_mask])) if active_mask.any() else float(np.median(V[a:b]))
        bb = float(np.median(B[a:b]))
        p.update(vocal_active=vv, band=bb, ratio=vv - bb, density=float(np.mean(active_mask)))
        intensity.append((vv, bb, vv - bb))
    for j in range(nvoc):
        for k in range(nvoc):
            p, q = parts[vocal_ids[j]], parts[vocal_ids[k]]
            c = _contour_similarity(vc[p["a"]:p["b"]], vc[q["a"]:q["b"]])
            difference = abs(p["vocal_active"] - q["vocal_active"]) + 0.5 * abs(p["band"] - q["band"])
            sim[j, k] = 0.45 * c + 0.55 * math.exp(-difference / 6.0)

    def set_part(p: dict[str, Any], kind: str, confidence: str, reason: str) -> None:
        p.update(kind=kind, confidence=confidence, reason=reason)

    if nvoc:
        I = np.asarray(intensity)
        # Choruses combine strong vocals with a strong band. Use absolute vocal
        # level as well as vocal-vs-band so a quiet breakdown is not mistaken for a chorus.
        score = I[:, 0] + 0.5 * (I[:, 1] - np.median(I[:, 1]))
        if intensity_cut is not None:
            # Strong singing is the main indicator; band energy and vocal prominence support it.
            for j, i in enumerate(vocal_ids):
                p = parts[i]
                a0, b0 = p["a"], p["b"]
                mask = vocal_on[a0:b0]
                strong = float(np.mean(V[a0:b0][mask] >= intensity_cut)) if mask.any() else 0.0
                score[j] = 10.0 * strong + 0.15 * (I[j, 0] - np.median(I[:, 0])) + 0.1 * (I[j, 2] - np.median(I[:, 2]))
        spread = float(np.max(score) - np.min(score))
        kinds = ["verse"] * nvoc
        conf = ["low"] * nvoc
        reasons = [""] * nvoc
        if nvoc == 1:
            reasons[0] = "only one vocal section; treated as a verse"
        elif spread < 2.0:
            for j in range(nvoc):
                reasons[j] = "vocal sections have similar energy; verse/chorus distinction is uncertain"
        else:
            # Two-group separation of section intensity.
            c1, c2 = float(np.min(score)), float(np.max(score))
            for _ in range(12):
                groups = [float(x) >= (c1 + c2) / 2 for x in score]
                lo = [float(x) for x, g in zip(score, groups) if not g]
                high = [float(x) for x, g in zip(score, groups) if g]
                if not lo or not high:
                    break
                c1, c2 = float(np.mean(lo)), float(np.mean(high))
            cut = (c1 + c2) / 2
            for j in range(nvoc):
                repeated = max((sim[j, k] for k in range(nvoc) if k != j and score[k] >= cut), default=0.0)
                if float(score[j]) >= cut:
                    kinds[j] = "chorus"
                    conf[j] = "high" if repeated >= 0.7 and float(score[j]) - cut >= 1.0 else "medium"
                    reasons[j] = "strong vocal and band energy" + ("; vocal contour repeats another chorus" if repeated >= 0.7 else "")
                else:
                    repeated = max((sim[j, k] for k in range(nvoc) if k != j and score[k] < cut), default=0.0)
                    conf[j] = "high" if repeated >= 0.72 else "medium"
                    reasons[j] = "lower vocal and band energy than the choruses" + ("; vocal contour repeats another verse" if repeated >= 0.72 else "")

            # A distinct vocal section, usually later in the song, that matches neither
            # the repeated verses nor the repeated choruses is a bridge.
            verses = [j for j in range(nvoc) if kinds[j] == "verse"]
            for j in range(nvoc):
                if kinds[j] != "verse" or j < 2 or len(verses) < 3:
                    continue
                others = [k for k in range(nvoc) if k != j]
                nearest = max(float(sim[j, k]) for k in others)
                verse_nearest = max((float(sim[j, k]) for k in verses if k != j), default=0.0)
                distinct_ratio = abs(float(I[j, 2] - np.median([I[k, 2] for k in verses if k != j])))
                if j >= max(2, nvoc // 2) and any(kinds[k] == "chorus" for k in range(j)) and nearest < 0.65 and distinct_ratio >= 3.0:
                    kinds[j] = "bridge"
                    conf[j] = "medium" if nearest < 0.55 else "low"
                    reasons[j] = "distinct later vocal section; energy and contour match neither repeated verses nor choruses"
        for j, i in enumerate(vocal_ids):
            parts[i]["vocal_chorus_similarity"] = None
            set_part(parts[i], kinds[j], conf[j], reasons[j])
            others = [(float(sim[j, k]), vocal_ids[k]) for k in range(nvoc) if k != j]
            if others:
                value, other = max(others)
                parts[i]["similar_to_bar"] = int(parts[other]["a"] + 1)
                parts[i]["similarity"] = round(value, 2)
            parts[i].pop("vocal_chorus_similarity", None)

    first_vocal = vocal_ids[0] if vocal_ids else None
    last_vocal = vocal_ids[-1] if vocal_ids else None
    for i, p in enumerate(parts):
        if p["vocal"]:
            continue
        a, b = p["a"], p["b"]
        length = b - a
        duration = length * sec_per_bar
        leader, gap = _solo_leader(a, b, melodic, B)
        long_piece = length >= 32 or duration >= 64.0
        if first_vocal is not None and i < first_vocal:
            set_part(p, "intro", "high" if a == 0 else "medium", "instrumental opening before the first vocal")
        elif last_vocal is not None and i > last_vocal:
            set_part(p, "outro", "high", "instrumental ending after the last vocal")
        elif long_piece:
            set_part(p, "jam", "high" if not leader else "medium", "long instrumental passage" + (f"; {leader} is prominent" if leader else " played by the band"))
        elif leader and length >= 4:
            set_part(p, "solo", "medium", f"{leader} clearly leads without vocals")
            p["lead_instrument"] = leader
        elif first_vocal is None:
            kind = "jam" if len(parts) == 1 or length >= 16 else "interlude"
            set_part(p, kind, "low", "no vocal activity detected")
        elif length <= 16:
            set_part(p, "interlude", "high" if length <= 12 else "medium", "short instrumental link between vocal sections with no clearly leading instrument")
        else:
            set_part(p, "jam", "medium", "instrumental passage played by the whole band")

    # Merge adjacent parts only when their resulting labels are the same kind.
    merged: list[dict[str, Any]] = []
    for p in parts:
        if merged and merged[-1]["kind"] == p["kind"]:
            merged[-1]["b"] = p["b"]
            if p["confidence"] == "low" or merged[-1]["confidence"] == "low":
                merged[-1]["confidence"] = "low"
        else:
            merged.append(dict(p))

    totals: dict[str, int] = {}
    for p in merged:
        totals[p["kind"]] = totals.get(p["kind"], 0) + 1
    counters: dict[str, int] = {}
    sections = []
    for p in merged:
        a, b, kind = p["a"], p["b"], p["kind"]
        counters[kind] = counters.get(kind, 0) + 1
        title = kind.capitalize()
        numbered = kind in ("verse", "chorus") or (kind not in ("intro", "outro") and totals[kind] > 1)
        item: dict[str, Any] = {
            "name": f"{title} {counters[kind]}" if numbered else title,
            "kind": kind,
            "start_bar": a + 1,
            "end_bar": b + 1,  # exclusive, like bounce end_bar
            "vocal_db": round(float(np.median(V[a:b])), 1) if voc else None,
            "full_db": round(float(np.median(full_db[a:b])), 1),
            "band_db": round(float(np.median(B[a:b])), 1),
            "confidence": p["confidence"],
            "low_confidence": p["confidence"] == "low",
            "reason": p["reason"],
        }
        if p["vocal"]:
            mask = vocal_on[a:b]
            active_v = float(np.median(V[a:b][mask])) if mask.any() else float(np.median(V[a:b]))
            item["vocal_to_band_db"] = round(active_v - float(np.median(B[a:b])), 1)
        for key in ("similar_to_bar", "similarity", "lead_instrument"):
            if key in p:
                item[key] = p[key]
        sections.append(item)
    loudest = sorted(range(M), key=lambda i: -V[i])[:8]
    return {
        "bars": M,
        "vocal_tracks": sorted(s["name"] for s in voc),
        "vocal_threshold_db": round(thr, 1),
        "sections": sections,
        "low_confidence_sections": [s["name"] for s in sections if s["low_confidence"]],
        "loudest_vocal_bars": sorted(i + 1 for i in loudest),
        "per_bar_vocal_db": [round(float(v), 1) for v in V] if voc else None,
    }


def sections_from_markers(markers: list[dict[str, Any]], end_bar: int | None = None) -> list[dict[str, Any]]:
    ms = sorted(markers, key=lambda m: (int(m["bar"]), int(m.get("beat", 1))))
    out = []
    for i, m in enumerate(ms):
        nxt = int(ms[i + 1]["bar"]) if i + 1 < len(ms) else end_bar
        out.append({"name": m.get("name"), "start_bar": int(m["bar"]), "end_bar": nxt, "source": "marker"})
    return out


def recommended_end_bar(last_audio_s: float, sec_per_bar: float, tail_s: float = TAIL_S) -> int:
    """bounce_section end_bar is exclusive: bouncing 1..N covers (N-1) bars."""
    return 1 + int(math.ceil((last_audio_s + tail_s) / sec_per_bar - 1e-6))


def audit_session_audio(
    project: str | None = None,
    audio_dir: str | None = None,
    pairs: list[Any] | None = None,
    use_logic: bool = True,
    bpm: float | None = None,
    beats_per_bar: int | None = None,
    tail_s: float = TAIL_S,
    vocal_tracks: list[str] | None = None,
    write_markers: bool = False,
    check_plugins: bool = False,
) -> dict[str, Any]:
    t0 = time.time()
    notes: list[str] = []
    logic: dict[str, Any] = {}
    bundle = _project_bundle(project, use_logic)
    meta = _meta(bundle)
    bpm = float(bpm or meta.get("BeatsPerMinute") or 120.0)
    beats_per_bar = int(beats_per_bar or meta.get("SongSignatureNumerator") or 4)
    sec_per_bar = beats_per_bar * 60.0 / bpm

    tracks: list[dict[str, Any]] = []
    regions: list[dict[str, Any]] = []
    markers: list[dict[str, Any]] | None = None
    if use_logic:
        try:
            from .regions import list_tracks_and_regions

            tracks = list(list_tracks_and_regions().get("tracks") or [])
        except Exception as exc:
            notes.append(f"track list unavailable: {exc}")
        try:
            from .region_ops import list_regions

            regions = list(list_regions().get("regions") or [])
        except Exception as exc:
            notes.append(f"region list unavailable: {exc}")
        try:
            from .markers import list_markers

            markers = list(list_markers().get("markers") or [])
        except Exception as exc:
            notes.append(f"marker list unavailable: {exc}")
        logic = {"tracks": len(tracks), "regions": len(regions), "markers": None if markers is None else len(markers)}

    d, files = find_audio_dir(bundle, audio_dir)
    if not files:
        return {"ok": False, "error": f"no audio files found (audio_dir={audio_dir!r}, project={str(bundle) if bundle else project!r})"}
    with ThreadPoolExecutor(max_workers=min(8, len(files))) as ex:
        stats = list(ex.map(file_stats, files))
    t_read = time.time() - t0

    by_name = {s["name"]: s for s in stats}
    silent_files = [s["name"] for s in stats if s["silent"]]
    clipped = [
        {"file": s["name"], "peak_dbfs": s["peak_dbfs"], "clipped_runs": s["clipped_runs"], "clipped_samples": s["clipped_samples"]}
        for s in stats if s["peak_dbfs"] >= CLIP_DBFS
    ]

    # tracks with no audio region or silent/missing file
    no_audio: list[dict[str, Any]] = []
    unused_tracks: list[dict[str, Any]] = []
    stacks: list[str] = []
    track_report: list[dict[str, Any]] = []
    if tracks:
        reg_by_track: dict[str, list[dict[str, Any]]] = {}
        for r in regions:
            reg_by_track.setdefault(str(r.get("track")), []).append(r)
        region_tracks = set(reg_by_track)
        for t in tracks:
            name = str(t.get("name") or "")
            low = name.strip().lower()
            if low in ("master", "stereo out", "output") or low.startswith(("aux ", "bus ", "output ", "master")):
                continue
            entry = {"track": name, "regions": len(reg_by_track.get(name, []))}
            if regions and not reg_by_track.get(name):
                # track stacks / folders and unused muted inputs are not missing audio
                if low in ("drums", "vocals", "keys", "guitar", "bass") and t.get("mute") is not True and not name.lower().startswith("empty"):
                    entry_stack = True
                if low.startswith("empty") or t.get("mute") is True:
                    unused_tracks.append({"track": name, "muted": t.get("mute")})
                    continue
                if low in ("drums", "vocals"):
                    stacks.append(name)
                    continue
            f = by_name.get(name)
            if f is None:
                # region named after file?
                for r in reg_by_track.get(name, []):
                    rn = re.sub(r"#\d+$|\.\d+$|\*\d+$", "", str(r.get("name") or "")).strip()
                    if rn in by_name:
                        f = by_name[rn]
                        break
            entry["file"] = f["name"] if f else None
            if regions and not reg_by_track.get(name):
                entry["issue"] = "no audio region"
            elif f is None:
                entry["issue"] = "no audio file found for track"
            elif f["silent"]:
                entry["issue"] = "silent file"
            track_report.append(entry)
            if entry.get("issue"):
                no_audio.append(entry)
    for nm in silent_files:
        if not any(e.get("file") == nm for e in no_audio):
            no_audio.append({"track": None, "file": nm, "issue": "silent file"})

    # paired mics
    names = [s["name"] for s in stats if not s["silent"]]
    pair_list = detect_pairs(names, pairs)
    pair_results = []
    for a, b in pair_list:
        if a not in by_name or b not in by_name:
            pair_results.append({"a": a, "b": b, "error": "file not found"})
            continue
        res = pair_alignment(by_name[a]["_x"], by_name[b]["_x"], by_name[a]["sr"], bpm)
        rec = res["recommend"]
        for key in ("set_region_delay", "set_polarity"):
            if rec.get(key):
                rec[key]["track"] = b
        pair_results.append({"a": a, "b": b, **res})

    last_audio = max((s["last_audio_s"] for s in stats), default=0.0)
    end_bar = recommended_end_bar(last_audio, sec_per_bar, tail_s)
    smap = section_map(stats, sec_per_bar, vocal_tracks)
    section_source = "audio"
    sections = smap.get("sections", [])
    song_last_bar = int(math.ceil(last_audio / sec_per_bar))
    in_song = [m for m in (markers or []) if int(m["bar"]) <= song_last_bar + 1]
    outside = [m for m in (markers or []) if int(m["bar"]) > song_last_bar + 1]
    if outside:
        notes.append(f"{len(outside)} marker(s) lie past the end of the audio (bars "
                     + ", ".join(str(m["bar"]) for m in outside) + "); ignored for the section map and bounce end")
    if in_song:
        sections = sections_from_markers(in_song, end_bar)
        section_source = "markers"
        last_marker_bar = max(int(m["bar"]) for m in in_song)
        # a marker past the audio-based end extends the bounce end
        if last_marker_bar >= end_bar:
            end_bar = last_marker_bar + 1

    marker_write: dict[str, Any] | None = None
    if write_markers:
        if not use_logic or markers is None:
            marker_write = {"written": False, "reason": "markers could not be read (use_logic required)"}
        elif in_song:
            marker_write = {"written": False, "reason": "project already has markers in the song; not changed", "existing": len(in_song)}
        else:
            from .marker_edit import create_markers_from_map
            from .markers import list_markers

            before_all = {(int(m["bar"]), str(m.get("name"))) for m in (markers or [])}
            items = [{"bar": s["start_bar"], "name": s["name"]} for s in smap.get("sections", [])]
            res = create_markers_from_map(items, confirm=True)
            back = list(list_markers().get("markers") or [])
            from .marker_edit import rename_marker

            def at_bar(ms: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
                out: dict[int, list[dict[str, Any]]] = {}
                for m in ms:
                    out.setdefault(int(m["bar"]), []).append(m)
                return out

            rename_retries = []
            stop_retrying = False
            for result in res.get("results") or []:
                rename = result.get("rename") or {}
                if rename.get("unexpected_changes"):
                    stop_retrying = True
            for it in items:
                cur_matches = at_bar(back).get(int(it["bar"]), [])
                if len(cur_matches) != 1 or str(cur_matches[0].get("name")) == it["name"] or stop_retrying:
                    continue
                cur = cur_matches[0]
                for _ in range(2):
                    try:
                        rr = rename_marker(None, it["name"], bar=int(it["bar"]), beat=int(it.get("beat", 1)))
                    except Exception as exc:
                        rr = {"ok": False, "note": str(exc)}
                        rename_retries.append({"bar": it["bar"], "error": str(exc)})
                    back = list(list_markers().get("markers") or [])
                    cur_matches = at_bar(back).get(int(it["bar"]), [])
                    cur = cur_matches[0] if len(cur_matches) == 1 else {"bar": it["bar"], "name": None}
                    if str(cur.get("name")) == it["name"]:
                        break
                    if rr.get("unexpected_changes"):
                        stop_retrying = True
                        break
                rename_retries.append({"bar": it["bar"], "name": it["name"], "now": cur.get("name")})

            got = {(int(m["bar"]), str(m.get("name"))) for m in back}
            by_bar = at_bar(back)
            missing = [it for it in items if len(by_bar.get(int(it["bar"]), [])) != 1
                       or str(by_bar[int(it["bar"])][0].get("name")) != it["name"]]
            lost = sorted(before_all - got)
            wanted = {int(it["bar"]): it["name"] for it in items}
            existing_bars = {bar for bar, _ in before_all}
            wrong_bar = []
            misnamed = []
            for m in back:
                bar = int(m["bar"])
                if (bar, str(m.get("name"))) in before_all and bar not in wanted:
                    continue
                if bar in wanted:
                    if str(m.get("name")) != wanted[bar]:
                        misnamed.append({"bar": bar, "name": m.get("name"), "expected_name": wanted[bar]})
                elif bar not in existing_bars:
                    wrong_bar.append({"name": m.get("name"), "bar": bar,
                                      "expected_bar": next((int(it["bar"]) for it in items if it["name"] == m.get("name")), None)})
            duplicate_bars = sorted(bar for bar, ms in by_bar.items() if bar in wanted and len(ms) > 1)
            marker_write = {
                "written": not missing and not lost and not wrong_bar and not duplicate_bars,
                "names_on_wrong_bar": wrong_bar,
                "requested": items,
                "read_back": [{"name": m.get("name"), "bar": m.get("bar")} for m in back],
                "missing": missing,
                "preexisting_markers_lost": lost,
                "rename_retries": rename_retries,
                "misnamed": misnamed,
                "duplicate_bars": duplicate_bars,
                "tool_results": res.get("results"),
            }
            markers = back
            in_song = [m for m in back if int(m["bar"]) <= song_last_bar + 1]
            if in_song:
                sections = sections_from_markers(in_song, end_bar)
                section_source = "markers"

    plugins_default = None
    if check_plugins and tracks:
        plugins_default = [{"track": t.get("name"), "plugins": t.get("plugins")} for t in tracks if t.get("plugins")]

    files_out = [{k: v for k, v in s.items() if k != "_x"} for s in stats]
    summary_lines = []
    if no_audio:
        summary_lines.append("No audio: " + ", ".join(f"{e.get('track') or e.get('file')} ({e['issue']})" for e in no_audio))
    else:
        summary_lines.append("No empty or silent tracks found." if tracks else "No silent files (track regions not checked: Logic not read).")
    if clipped:
        summary_lines.append("Clipped: " + ", ".join(f"{c['file']} ({c['clipped_runs']} runs, peak {c['peak_dbfs']} dBFS)" for c in clipped))
    for p in pair_results:
        if "error" in p:
            continue
        rec = p["recommend"]
        rtxt = []
        if rec.get("set_region_delay"):
            rtxt.append(f"delay {p['b']} by {rec['set_region_delay']['delay_ticks']} ticks")
        if rec.get("set_polarity"):
            rtxt.append(f"invert polarity of {p['b']}")
        summary_lines.append(
            f"Pair {p['a']}/{p['b']}: {p['b']} {abs(p['offset_ms'])} ms {p['b_relative_to_a']}, polarity {p['polarity']} (corr {p['correlation']})"
            + ("; recommend " + ", ".join(rtxt) if rtxt else "; aligned")
        )
    summary_lines.append(f"Sections ({section_source}): " + ", ".join(f"{s['name']} {s['start_bar']}-{s['end_bar'] - 1 if s.get('end_bar') else '?'}" for s in sections))
    low_conf = smap.get("low_confidence_sections") or []
    if low_conf:
        summary_lines.append("Low-confidence audio section labels: " + ", ".join(low_conf))
    summary_lines.append(f"Last audio at {last_audio:.1f} s; recommended full-bounce end_bar {end_bar}.")
    if marker_write is not None:
        summary_lines.append("Markers: " + ("written and verified" if marker_write.get("written") else f"not written ({marker_write.get('reason') or 'read-back mismatch'})"))
    return {
        "ok": True,
        "read_only": not write_markers,
        "project": str(bundle) if bundle else None,
        "audio_dir": str(d) if d else None,
        "bpm": bpm,
        "beats_per_bar": beats_per_bar,
        "sec_per_bar": sec_per_bar,
        "logic": logic or None,
        "files": files_out,
        "no_audio_tracks": no_audio,
        "unused_or_muted_empty_tracks": unused_tracks,
        "stack_tracks_without_regions": stacks,
        "markers_outside_song": [{"name": m.get("name"), "bar": m.get("bar")} for m in outside],
        "tracks": track_report or None,
        "clipped": clipped,
        "pairs": pair_results,
        "section_source": section_source,
        "sections": sections,
        "audio_sections": smap.get("sections"),
        "low_confidence_sections": low_conf,
        "loudest_vocal_bars": smap.get("loudest_vocal_bars"),
        "markers": None if markers is None else [{"name": m.get("name"), "bar": m.get("bar"), "length": m.get("length")} for m in markers],
        "marker_write": marker_write,
        "last_audio_s": round(last_audio, 2),
        "recommended_end_bar": end_bar,
        "bus_plugins": plugins_default,
        "notes": notes,
        "timing_s": {"read": round(t_read, 2), "total": round(time.time() - t0, 2)},
        "summary": "\n".join(summary_lines),
    }


def register_mcp_tools(mcp: Any) -> None:
    if "audit_session_audio" in mcp._tool_manager._tools:
        return

    @mcp.tool()
    def audit_session_audio(
        project: str | None = None,
        audio_dir: str | None = None,
        pairs: list[Any] | None = None,
        use_logic: bool = True,
        bpm: float | None = None,
        beats_per_bar: int | None = None,
        tail_s: float = 4.0,
        vocal_tracks: list[str] | None = None,
        write_markers: bool = False,
        check_plugins: bool = False,
    ) -> dict[str, Any]:
        """Audit a session's audio files: empty/silent tracks, clipped sources (peak >= -0.1 dBFS, clipped runs), paired-mic polarity and offset (40-150 Hz cross-correlation, with recommended set_region_delay ticks and set_polarity), a section map (existing Logic markers when present, otherwise an audio guess labeled Intro, Verse, Chorus, Bridge, Interlude, Jam, Solo or Outro, with confidence and a low_confidence flag for each guess), and the last audio with a recommended full-bounce end_bar. Read-only unless write_markers=True, which writes the audio section guess as named markers only when the project has none, then reads them back."""
        from . import audio_audit

        return audio_audit.audit_session_audio(
            project=project, audio_dir=audio_dir, pairs=pairs, use_logic=use_logic, bpm=bpm,
            beats_per_bar=beats_per_bar, tail_s=tail_s, vocal_tracks=vocal_tracks,
            write_markers=write_markers, check_plugins=check_plugins,
        )
