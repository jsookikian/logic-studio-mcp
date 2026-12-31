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


def section_map(stats: list[dict[str, Any]], sec_per_bar: float, vocal_names: list[str] | None = None) -> dict[str, Any]:
    live = [s for s in stats if not s["silent"]]
    if not live:
        return {"sections": [], "bars": 0}
    sr = live[0]["sr"]
    voc = [s for s in live if (s["name"] in vocal_names if vocal_names else re.search(r"voc|vox|voice|sing", s["name"], re.I))]
    full = None
    for s in live:
        p = 10 ** (bar_levels(s["_x"], s["sr"], sec_per_bar) / 10)
        full = p if full is None else full[: len(p)] + p[: len(full)] if len(p) != len(full) else full + p
    full_db = 10 * np.log10(full + 1e-12)
    M = len(full_db)
    if voc:
        V = np.max([bar_levels(s["_x"], s["sr"], sec_per_bar, (250.0, 4000.0))[:M] for s in voc], axis=0)
    else:
        V = np.full(M, -120.0)
    # trim trailing silent bars
    active = np.nonzero(full_db > -50)[0]
    last_bar = int(active[-1]) + 1 if len(active) else M
    full_db, V = full_db[:last_bar], V[:last_bar]
    M = last_bar
    band_on = full_db > (np.percentile(full_db, 90) - 25)
    first_band = int(np.argmax(band_on)) if band_on.any() else 0
    if voc:
        hi = float(np.percentile(V, 95))
        thr = max(hi - 15.0, -45.0)
        vocal_on = V > thr
    else:
        hi, thr = -120.0, -45.0
        vocal_on = np.zeros(M, dtype=bool)
    labels = []
    for i in range(M):
        if not band_on[i]:
            labels.append("intro" if i < first_band else "break")
        elif vocal_on[i]:
            labels.append("vocal")
        else:
            labels.append("instrumental")
    labels = _smooth_labels(labels, 3)
    # chorus = louder vocal runs: run median within 6 dB of the loudest vocal run
    runs = []
    s = 0
    for i in range(1, M + 1):
        if i == M or labels[i] != labels[s]:
            runs.append([s, i, labels[s]])
            s = i
    vruns = [(k, float(np.median(V[a:b]))) for k, (a, b, l) in enumerate(runs) if l == "vocal"]
    top = max((v for _, v in vruns), default=-120.0)
    last_vocal_run = max((k for k, _ in vruns), default=-1)
    first_vocal_run = min((k for k, _ in vruns), default=10**9)
    counters: dict[str, int] = {}
    sections = []
    for k, (a, b, l) in enumerate(runs):
        if l == "vocal":
            med = float(np.median(V[a:b]))
            kind = "chorus" if med >= top - 6.0 else "verse"
            if k == last_vocal_run and kind == "chorus" and len(vruns) > 1:
                kind = "chorus"
        elif l == "instrumental":
            if k < first_vocal_run and a <= first_band + 1:
                kind = "intro"
            elif k > last_vocal_run:
                kind = "outro" if b >= M - 1 or all(r[2] != "vocal" for r in runs[k:]) else "instrumental"
            else:
                kind = "solo"
        elif l == "intro":
            kind = "intro"
        else:
            kind = "break"
        counters[kind] = counters.get(kind, 0) + 1
        sections.append({
            "name": f"{kind.capitalize()} {counters[kind]}",
            "kind": kind,
            "start_bar": a + 1,
            "end_bar": b + 1,  # exclusive, like bounce end_bar
            "vocal_db": round(float(np.median(V[a:b])), 1) if voc else None,
            "full_db": round(float(np.median(full_db[a:b])), 1),
        })
    # merge neighbours with the same kind
    merged: list[dict[str, Any]] = []
    for sct in sections:
        if merged and merged[-1]["kind"] == sct["kind"]:
            merged[-1]["end_bar"] = sct["end_bar"]
        else:
            merged.append(sct)
    counters = {}
    for sct in merged:
        counters[sct["kind"]] = counters.get(sct["kind"], 0) + 1
        sct["name"] = f"{sct['kind'].capitalize()} {counters[sct['kind']]}"
    loud = sorted([s for s in voc], key=lambda s: s["name"])
    loudest = sorted(range(M), key=lambda i: -V[i])[:8]
    return {
        "bars": M,
        "vocal_tracks": [s["name"] for s in loud],
        "vocal_threshold_db": round(thr, 1),
        "sections": merged,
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
            # rename is flaky: retry by bar for markers that kept their default name
            from .marker_edit import rename_marker

            rename_retries = []
            for it in items:
                cur = next((m for m in back if int(m["bar"]) == it["bar"]), None)
                if cur is None or str(cur.get("name")) == it["name"]:
                    continue
                for _ in range(2):
                    try:
                        rename_marker(int(cur["index"]), it["name"])
                    except Exception as exc:
                        rename_retries.append({"bar": it["bar"], "error": str(exc)})
                    back = list(list_markers().get("markers") or [])
                    cur = next((m for m in back if int(m["bar"]) == it["bar"]), cur)
                    if str(cur.get("name")) == it["name"]:
                        break
                rename_retries.append({"bar": it["bar"], "name": it["name"], "now": cur.get("name")})
            got = {(int(m["bar"]), str(m.get("name"))) for m in back}
            missing = [it for it in items if (it["bar"], it["name"]) not in got]
            lost = sorted(before_all - got)
            wanted = {it["name"]: it["bar"] for it in items}
            wrong_bar = [{"name": m.get("name"), "bar": int(m["bar"]), "expected_bar": wanted[str(m.get("name"))]}
                         for m in back if str(m.get("name")) in wanted and int(m["bar"]) != wanted[str(m.get("name"))]]
            marker_write = {
                "written": not missing and not lost and not wrong_bar,
                "names_on_wrong_bar": wrong_bar,
                "requested": items,
                "read_back": [{"name": m.get("name"), "bar": m.get("bar")} for m in back],
                "missing": missing,
                "preexisting_markers_lost": lost,
                "rename_retries": rename_retries,
                "misnamed": [{"bar": int(m["bar"]), "name": m.get("name")} for m in back
                             if any(int(m["bar"]) == it["bar"] and str(m.get("name")) != it["name"] for it in items)],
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
        """Audit a session's audio files: empty/silent tracks, clipped sources (peak >= -0.1 dBFS, clipped runs), paired-mic polarity and offset (40-150 Hz cross-correlation, with recommended set_region_delay ticks and set_polarity), a section map (existing Logic markers when present, otherwise an audio guess), and the last audio with a recommended full-bounce end_bar. Read-only unless write_markers=True, which writes the audio section guess as named markers only when the project has none, then reads them back."""
        from . import audio_audit

        return audio_audit.audit_session_audio(
            project=project, audio_dir=audio_dir, pairs=pairs, use_logic=use_logic, bpm=bpm,
            beats_per_bar=beats_per_bar, tail_s=tail_s, vocal_tracks=vocal_tracks,
            write_markers=write_markers, check_plugins=check_plugins,
        )
