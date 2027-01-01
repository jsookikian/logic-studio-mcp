"""Extract one take (bar range) from a Logic project into a new project built from a template copy.

NOT YET LIVE-VERIFIED. Dry run by default (confirm=False).

Tools:
- extract_take_audio(...): phase 1 only. Writes one WAV per track for the padded bar range
  (start_bar - pre_roll_bars .. end_bar + post_roll_bars). Every file starts at the same sample
  and has the same length, and the source format (sample rate, bit depth, channels) is kept.
- extract_take_to_new_project(...): phases 1-3. Copies the template package to new_project_path
  (the template itself is never modified), writes the take WAVs into the new project's folder,
  opens the new project, imports each WAV at bar 1 onto the matching track, checks that track
  inputs did not change, and optionally saves the new project (save_new=True).

Phase 1 routes (method="auto" picks the first that applies):
- "files": WAVs that were already exported (exported_dir), for example by export_all_tracks.
- "slice": slice the source audio files on disk. Only when every used audio file belongs to one
  track, each track has exactly one file, and that file starts at bar 1 (checked from the WAV
  bext time reference when present). Offsets come from the tempo and time signature, assuming a
  constant tempo. Region edits, fades and region gain are NOT applied by this route.
- "export": Logic's own File > Export > All Tracks as Audio Files... limited to the cycle range
  (export_all_tracks). This renders region offsets, edits, fades and tempo changes correctly, but
  it drives the open Logic project, so it only runs with confirm=True.

Validation: identical length and format across tracks, per-track RMS, non-silence, and a
phase-alignment check (windowed cross-correlation of each track against the others) that flags
tracks shifted relative to the rest.

Zero keystrokes. The source project is never saved. It is closed without saving only when it has
no unsaved changes or allow_closing_dirty=True.
"""
from __future__ import annotations

import difflib
import math
import plistlib
import re
import shutil
import struct
import time
from pathlib import Path
from typing import Any, Sequence

import numpy as np

LIVE_VERIFIED = False
AUDIO_EXTS = {".wav", ".wave", ".aif", ".aiff"}
EXTRACT_SUBDIR = Path("Media") / "Extracted Take"
SILENCE_DBFS = -60.0
ALIGN_MAX_LAG_MS = 250  # search window for relative shifts between tracks
ALIGN_MIN_CORR = 0.45  # envelope correlation needed to treat a pair as sharing signal
ALIGN_TOLERANCE_MS = 20.0  # offsets above this are flagged (mic spacing stays well below it)

# Generic source-name -> template-name aliases (normalized keys and values).
DEFAULT_NAME_MAP: dict[str, str] = {
    "lead vocals": "lead vocal",
    "vox": "lead vocal",
    "piano": "keys",
    "piano mono": "keys",
    "keyboard": "keys",
    "gtr 1": "guitar 1",
    "gtr 2": "guitar 2",
    "gtr1": "guitar 1",
    "gtr2": "guitar 2",
    "oh": "overhead",
    "overheads": "overhead",
    "sub kick": "sub-kick",
    "subkick": "sub-kick",
}

_SKIP_TRACKS = {"master", "stereo out", "output 1-2", "output"}


# ---------------------------------------------------------------------------
# WAV reading / writing (PCM, keeps bit depth)
# ---------------------------------------------------------------------------

def read_wav_info(path: str | Path) -> dict[str, Any]:
    """Read a RIFF/RF64 WAVE header: format, channels, rate, bits, data location, bext time reference."""
    p = Path(path)
    with p.open("rb") as f:
        riff = f.read(12)
        if len(riff) < 12 or riff[:4] not in (b"RIFF", b"RF64") or riff[8:12] != b"WAVE":
            raise ValueError(f"Not a WAV file: {p}")
        info: dict[str, Any] = {"path": str(p), "bext_time_reference": None, "chunks": []}
        fmt_seen = False
        data_offset = data_size = None
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            cid, csize = struct.unpack("<4sI", hdr)
            info["chunks"].append(cid.decode("latin1").strip())
            body_start = f.tell()
            if cid == b"fmt ":
                fmt = f.read(min(csize, 40))
                tag, ch, sr, _, align, bits = struct.unpack("<HHIIHH", fmt[:16])
                if tag == 0xFFFE and len(fmt) >= 26:
                    tag = struct.unpack("<H", fmt[24:26])[0]
                info.update(format_tag=tag, channels=ch, sample_rate=sr, bits=bits, block_align=align)
                fmt_seen = True
            elif cid == b"bext" and csize >= 346:
                b = f.read(346)
                lo, hi = struct.unpack("<II", b[338:346])
                info["bext_time_reference"] = lo + (hi << 32)
            elif cid == b"data":
                data_offset = body_start
                data_size = csize
                break
            f.seek(body_start + csize + (csize & 1))
        if not fmt_seen or data_offset is None:
            raise ValueError(f"WAV missing fmt or data chunk: {p}")
        avail = max(0, p.stat().st_size - data_offset)
        if data_size in (0, 0xFFFFFFFF) or data_size > avail:
            data_size = avail
        fb = info["channels"] * max(1, info["bits"] // 8)
        info["data_offset"] = data_offset
        info["data_size"] = data_size
        info["n_frames"] = data_size // fb if fb else 0
        info["duration_sec"] = info["n_frames"] / info["sample_rate"] if info["sample_rate"] else 0.0
        if info["format_tag"] != 1:
            raise ValueError(f"Only integer PCM WAV is supported (format {info['format_tag']}): {p}")
        if info["bits"] not in (16, 24, 32):
            raise ValueError(f"Unsupported bit depth {info['bits']}: {p}")
        return info


def read_frames(info: dict[str, Any], start: int, count: int) -> bytes:
    """Raw interleaved PCM bytes for frames [start, start+count), zero-padded outside the file."""
    fb = info["channels"] * (info["bits"] // 8)
    n = info["n_frames"]
    out = bytearray()
    if start < 0:
        pad = min(count, -start)
        out += b"\x00" * (pad * fb)
        count -= pad
        start = 0
    if count <= 0:
        return bytes(out)
    avail = max(0, min(count, n - start))
    if avail > 0:
        with open(info["path"], "rb") as f:
            f.seek(info["data_offset"] + start * fb)
            out += f.read(avail * fb)
    if avail < count:
        out += b"\x00" * ((count - avail) * fb)
    return bytes(out)


def write_wav(path: str | Path, pcm: bytes, channels: int, sample_rate: int, bits: int) -> None:
    """Write a plain PCM WAV (fmt + data) with the given format."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", 1, channels, sample_rate, sample_rate * align, align, bits)
    with p.open("wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(pcm)) + b"WAVE")
        f.write(b"fmt " + struct.pack("<I", len(fmt)) + fmt)
        f.write(b"data" + struct.pack("<I", len(pcm)) + pcm)


def pcm_to_float(pcm: bytes, bits: int, channels: int) -> np.ndarray:
    """Decode interleaved PCM to float in [-1, 1], shape (frames, channels)."""
    if bits == 16:
        a = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768.0
    elif bits == 32:
        a = np.frombuffer(pcm, dtype="<i4").astype(np.float64) / 2147483648.0
    elif bits == 24:
        b = np.frombuffer(pcm, dtype=np.uint8)
        b = b[: (len(b) // 3) * 3].reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v >= 1 << 23, v - (1 << 24), v)
        a = v.astype(np.float64) / 8388608.0
    else:
        raise ValueError(f"Unsupported bit depth {bits}")
    return a.reshape(-1, channels) if channels else a.reshape(-1, 1)


def rms_dbfs(x: np.ndarray) -> float:
    if x.size == 0:
        return -120.0
    r = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    return round(20.0 * math.log10(r), 2) if r > 1e-9 else -120.0


# ---------------------------------------------------------------------------
# Bar / sample math
# ---------------------------------------------------------------------------

def read_project_timing(project: str | Path | None) -> dict[str, Any]:
    """Tempo, time signature and sample rate from Alternatives/000/MetaData.plist (defaults 120, 4/4, 48000)."""
    out = {"bpm": 120.0, "numerator": 4, "denominator": 4, "sample_rate": 48000, "source": "defaults"}
    if not project:
        return out
    mp = Path(project).expanduser() / "Alternatives" / "000" / "MetaData.plist"
    if mp.is_file():
        try:
            m = plistlib.loads(mp.read_bytes())
            out["bpm"] = float(m.get("BeatsPerMinute") or 120.0)
            out["numerator"] = int(m.get("SongSignatureNumerator") or 4)
            out["denominator"] = int(m.get("SongSignatureDenominator") or 4)
            out["sample_rate"] = int(m.get("SampleRate") or 48000)
            out["source"] = str(mp)
        except Exception as exc:  # pragma: no cover - corrupt plist
            out["error"] = str(exc)
    return out


def samples_per_bar(bpm: float, sample_rate: int, numerator: int = 4, denominator: int = 4) -> float:
    if bpm <= 0 or sample_rate <= 0 or numerator <= 0 or denominator <= 0:
        raise ValueError("bpm, sample_rate and time signature must be positive")
    beats_as_quarters = numerator * (4.0 / denominator)
    return beats_as_quarters * 60.0 / bpm * sample_rate


def bar_to_sample(bar: float, bpm: float, sample_rate: int, numerator: int = 4, denominator: int = 4) -> int:
    """Sample index of the start of a (1-based) bar, assuming bar 1 starts at sample 0 and constant tempo."""
    if bar < 1:
        raise ValueError("bar must be >= 1")
    return int(round((bar - 1) * samples_per_bar(bpm, sample_rate, numerator, denominator)))


def compute_range(start_bar: int, end_bar: int, pre_roll_bars: int = 1, post_roll_bars: int = 1) -> dict[str, int]:
    """Padded extraction range. start_bar is inclusive, end_bar is exclusive (the cycle end), like Logic's locators."""
    start_bar, end_bar = int(start_bar), int(end_bar)
    pre_roll_bars, post_roll_bars = int(pre_roll_bars), int(post_roll_bars)
    if start_bar < 1:
        raise ValueError("start_bar must be >= 1")
    if end_bar <= start_bar:
        raise ValueError("end_bar must be greater than start_bar (end_bar is exclusive)")
    if pre_roll_bars < 0 or post_roll_bars < 0:
        raise ValueError("pre_roll_bars and post_roll_bars must be >= 0")
    ext_start = max(1, start_bar - pre_roll_bars)
    ext_end = end_bar + post_roll_bars
    return {
        "start_bar": start_bar,
        "end_bar": end_bar,
        "extract_start_bar": ext_start,
        "extract_end_bar": ext_end,
        "pre_roll_bars_requested": pre_roll_bars,
        "pre_roll_bars_actual": start_bar - ext_start,
        "post_roll_bars": post_roll_bars,
        "length_bars": ext_end - ext_start,
        "take_start_bar_in_new_project": 1 + (start_bar - ext_start),
    }


# ---------------------------------------------------------------------------
# Names and mapping
# ---------------------------------------------------------------------------

def norm_name(s: Any) -> str:
    s = str(s or "").lower().strip()
    s = re.sub(r"\.(wav|wave|aif|aiff)$", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def audio_stem_track(filename: str) -> str:
    """Track name guess from an audio file name: 'Kick#05.wav' -> 'Kick', '03_Guitar 1.wav' -> 'Guitar 1'."""
    s = Path(str(filename)).stem
    s = re.sub(r"#\d+$", "", s)
    s = re.sub(r"^\d+[ _-]+", "", s)
    return s.strip()


def _compact(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s)


def config_track_aliases() -> dict[str, str]:
    """Optional per-user aliases from [track_aliases] in ~/.config/logic-studio-mcp/config.toml (or config.json).

    Keys are source track names and values are target track names. Missing or invalid config gives {}.
    """
    try:
        from .save import _read_user_config

        table = _read_user_config().get("track_aliases")
    except Exception:
        return {}
    if not isinstance(table, dict):
        return {}
    return {str(k): str(v) for k, v in table.items() if isinstance(k, str) and isinstance(v, str)}


def map_tracks(
    source_names: Sequence[str],
    target_names: Sequence[str],
    name_map: dict[str, str] | None = None,
    fuzzy_cutoff: float = 0.75,
) -> list[dict[str, Any]]:
    """Map each source track/file name to a target track.

    Order: alias table (generic defaults, then [track_aliases] from local config, then name_map), exact normalized match, compact match (ignore spaces and
    punctuation), then fuzzy match (difflib ratio >= fuzzy_cutoff, numbers must agree). Each target is
    used at most once; unmatched sources get action 'create_track'.
    """
    aliases = dict(DEFAULT_NAME_MAP)
    for k, v in config_track_aliases().items():
        aliases[norm_name(k)] = norm_name(v)
    for k, v in (name_map or {}).items():
        aliases[norm_name(k)] = norm_name(v)
    targets = [t for t in target_names if norm_name(t) not in _SKIP_TRACKS]
    used: set[str] = set()
    result: list[dict[str, Any]] = []
    pending: list[int] = []

    def free(cands: list[str]) -> list[str]:
        return [t for t in cands if t not in used]

    # pass 1: alias / exact / compact
    for i, src in enumerate(source_names):
        ns = norm_name(src)
        # an identical name always wins over an alias
        same = next((t for t in free(targets) if norm_name(t) == ns), None)
        if same is not None:
            used.add(same)
            result.append({"source": src, "target": same, "match": "exact", "action": "import"})
            continue
        want = aliases.get(ns, ns)
        how = "alias" if ns in aliases else "exact"
        hit = next((t for t in free(targets) if norm_name(t) == want), None)
        if hit is None:
            hit = next((t for t in free(targets) if _compact(norm_name(t)) == _compact(want)), None)
            how = "compact" if hit is not None else how
        if hit is not None:
            used.add(hit)
            result.append({"source": src, "target": hit, "match": how, "action": "import"})
        else:
            result.append({"source": src, "target": None, "match": None, "action": None})
            pending.append(i)

    # pass 2: fuzzy
    for i in pending:
        src = source_names[i]
        want = aliases.get(norm_name(src), norm_name(src))
        nums = re.findall(r"\d+", want)
        best, score = None, 0.0
        for t in free(targets):
            nt = norm_name(t)
            if re.findall(r"\d+", nt) != nums:
                continue
            r = difflib.SequenceMatcher(None, _compact(want), _compact(nt)).ratio()
            if r > score:
                best, score = t, r
        if best is not None and score >= fuzzy_cutoff:
            used.add(best)
            result[i].update(target=best, match=f"fuzzy:{score:.2f}", action="import")
        else:
            result[i].update(target=src, match="none", action="create_track")
    return result


# ---------------------------------------------------------------------------
# Path guards
# ---------------------------------------------------------------------------

def _resolve(p: str | Path) -> Path:
    return Path(str(p)).expanduser().resolve()


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return child != parent
    except ValueError:
        return False


def guard_paths(new_project_path: str | Path, template: str | Path | None,
                source_project_path: str | Path | None) -> dict[str, Any]:
    """Validate the destination. Never write into the template or the source project; never overwrite."""
    new = _resolve(new_project_path)
    problems: list[str] = []
    if new.suffix.lower() != ".logicx":
        problems.append("new_project_path must end in .logicx")
    if new.exists():
        problems.append(f"new_project_path already exists: {new}")
    tpl = _resolve(template) if template else None
    src = _resolve(source_project_path) if source_project_path else None
    for label, other in (("template", tpl), ("source project", src)):
        if other is None:
            continue
        if new == other:
            problems.append(f"new_project_path is the {label}")
        elif _inside(new, other) or _inside(other, new):
            problems.append(f"new_project_path is inside the {label} (or contains it)")
    if tpl is not None and not tpl.is_dir():
        problems.append(f"template not found: {tpl}")
    if src is not None and not src.is_dir():
        problems.append(f"source project not found: {src}")
    return {"new_project_path": str(new), "template": str(tpl) if tpl else None,
            "source_project_path": str(src) if src else None, "problems": problems, "ok": not problems}


# ---------------------------------------------------------------------------
# Source project audio inventory (read-only)
# ---------------------------------------------------------------------------

def project_audio_inventory(project: str | Path) -> dict[str, Any]:
    """List used audio files of a .logicx package from MetaData.plist (read-only)."""
    proj = _resolve(project)
    mp = proj / "Alternatives" / "000" / "MetaData.plist"
    used: list[Path] = []
    unused: list[str] = []
    if mp.is_file():
        m = plistlib.loads(mp.read_bytes())
        for ref in m.get("AudioFiles") or []:
            p = Path(ref)
            if not p.is_absolute():
                p = proj / "Media" / ref
            used.append(p)
        unused = list(m.get("UnusedAudioFiles") or [])
    if not used:
        media = proj / "Media" / "Audio Files"
        if media.is_dir():
            used = sorted(p for p in media.iterdir() if p.suffix.lower() in AUDIO_EXTS)
    files = []
    for p in used:
        entry: dict[str, Any] = {"path": str(p), "name": p.name, "track_guess": audio_stem_track(p.name),
                                 "exists": p.is_file()}
        if p.is_file() and p.suffix.lower() in (".wav", ".wave"):
            try:
                info = read_wav_info(p)
                entry.update({k: info[k] for k in ("channels", "sample_rate", "bits", "n_frames", "bext_time_reference")})
            except Exception as exc:
                entry["error"] = str(exc)
        files.append(entry)
    by_track: dict[str, list[dict[str, Any]]] = {}
    for e in files:
        by_track.setdefault(e["track_guess"], []).append(e)
    return {"project": str(proj), "files": files, "unused_count": len(unused),
            "tracks": {k: len(v) for k, v in by_track.items()}}


def slice_eligibility(inventory: dict[str, Any], tracks: Sequence[str] | None = None) -> dict[str, Any]:
    """Decide whether on-disk slicing is valid: one file per track, each starting at bar 1."""
    reasons: list[str] = []
    chosen: dict[str, dict[str, Any]] = {}
    want = {norm_name(t) for t in tracks} if tracks else None
    groups: dict[str, list[dict[str, Any]]] = {}
    for e in inventory["files"]:
        if want is not None and norm_name(e["track_guess"]) not in want:
            continue
        groups.setdefault(e["track_guess"], []).append(e)
    if not groups:
        reasons.append("no audio files found for the requested tracks")
    refs = set()
    for track, items in groups.items():
        if len(items) != 1:
            reasons.append(f"{track}: {len(items)} audio files (slicing needs exactly one region per track)")
            continue
        e = items[0]
        if not e.get("exists") or "n_frames" not in e:
            reasons.append(f"{track}: audio file missing or unreadable ({e['name']})")
            continue
        chosen[track] = e
        refs.add(e.get("bext_time_reference"))
    if len(refs) > 1:
        reasons.append("audio files have different bext time references (they do not all start at the same time)")
    lengths = {e["n_frames"] for e in chosen.values()}
    if len(lengths) > 1:
        reasons.append("audio files have different lengths (tracks are not one aligned recording each)")
    return {"eligible": not reasons, "reasons": reasons, "files": chosen,
            "bext_time_references": sorted(r for r in refs if r is not None)}


# ---------------------------------------------------------------------------
# Alignment / level validation
# ---------------------------------------------------------------------------

def _log_envelope(x: np.ndarray, hop: int) -> np.ndarray:
    n = len(x) // hop
    if n == 0:
        return np.zeros(0)
    rms = np.sqrt(np.mean(np.square(x[: n * hop].reshape(n, hop)), axis=1))
    return np.log1p(100.0 * rms)


def _env_peak(a: np.ndarray, b: np.ndarray, max_lag: int) -> tuple[int, float]:
    """Lag of b relative to a (envelope frames) at the highest normalized correlation, and that value."""
    n = min(len(a), len(b))
    a = a[:n] - np.mean(a[:n])
    b = b[:n] - np.mean(b[:n])
    size = 1 << int(math.ceil(math.log2(max(2, 2 * n))))
    c = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b)) or 1.0
    c = c / denom
    max_lag = min(max_lag, max(0, n - 1))
    lags = np.concatenate([np.arange(0, max_lag + 1), np.arange(-max_lag, 0)]) if max_lag else np.array([0])
    vals = np.concatenate([c[: max_lag + 1], c[size - max_lag:]]) if max_lag else c[:1]
    k = int(np.argmax(vals))
    return int(lags[k]), float(vals[k])


def check_alignment(signals: dict[str, np.ndarray], sample_rate: int, active: Sequence[str]) -> dict[str, Any]:
    """Relative alignment between tracks from log-RMS envelope cross-correlation (robust to bleed polarity).

    Every pair of active tracks is correlated within +/- ALIGN_MAX_LAG_MS. A pair counts as linked when
    its peak correlation is >= ALIGN_MIN_CORR. Linked pairs are joined into groups; within each group the
    pairwise lags are fitted to one offset per track (least squares). A track whose offset differs from
    its group by more than ALIGN_TOLERANCE_MS is flagged. Tracks with no linked partner are reported as
    inconclusive rather than failed.
    """
    hop = max(1, int(round(sample_rate / 1000.0)))  # 1 ms envelope frames
    out: dict[str, Any] = {"checked": False, "tracks": {}, "misaligned": [], "groups": [],
                           "tolerance_ms": ALIGN_TOLERANCE_MS, "min_correlation": ALIGN_MIN_CORR}
    active = list(active)
    if len(active) < 2:
        return out
    out["checked"] = True
    envs = {n: _log_envelope(signals[n], hop) for n in active}
    max_lag = int(ALIGN_MAX_LAG_MS)
    pairs: dict[tuple[str, str], tuple[int, float]] = {}
    links: dict[str, set[str]] = {n: set() for n in active}
    for i, a in enumerate(active):
        for b in active[i + 1:]:
            lag, corr = _env_peak(envs[a], envs[b], max_lag)
            pairs[(a, b)] = (lag, corr)
            if corr >= ALIGN_MIN_CORR:
                links[a].add(b)
                links[b].add(a)
    seen: set[str] = set()
    for n in active:
        if n in seen or not links[n]:
            continue
        comp, stack = [], [n]
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            comp.append(x)
            stack.extend(links[x] - seen)
        comp.sort(key=active.index)
        out["groups"].append(comp)
        idx = {t: k for k, t in enumerate(comp)}
        rows, rhs, wts = [], [], []
        for (a, b), (lag, corr) in pairs.items():
            if a in idx and b in idx and corr >= ALIGN_MIN_CORR:
                row = np.zeros(len(comp))
                row[idx[b]] += 1
                row[idx[a]] -= 1
                rows.append(row)
                rhs.append(lag)
                wts.append(corr)
        A = np.array(rows)
        y = np.array(rhs, dtype=float)
        w = np.sqrt(np.array(wts))
        # fix the first track at offset 0
        A2 = np.vstack([A[:, 1:] * w[:, None], np.zeros((0, max(0, len(comp) - 1)))])
        sol, *_ = np.linalg.lstsq(A2, y * w, rcond=None) if len(comp) > 1 else (np.zeros(0),)
        offs = np.concatenate([[0.0], np.atleast_1d(sol)])
        offs = offs - np.median(offs)
        for t in comp:
            best = max((pairs[tuple(sorted((t, o), key=active.index))][1] for o in links[t]), default=0.0)
            off_ms = float(offs[idx[t]]) * hop * 1000.0 / sample_rate
            out["tracks"][t] = {"offset_ms": round(off_ms, 2), "best_correlation": round(best, 3),
                                "linked_to": sorted(links[t])}
            if abs(off_ms) > ALIGN_TOLERANCE_MS:
                out["misaligned"].append(t)
    for n in signals:
        if n not in out["tracks"]:
            out["tracks"][n] = {"offset_ms": None,
                                "note": "silent" if n not in active else "no other track shares enough signal to judge"}
    return out


def validate_outputs(paths: dict[str, Path], expected_frames: int | None = None) -> dict[str, Any]:
    """Check equal length/format, measure RMS, flag silence, and check relative alignment between tracks."""
    per: dict[str, dict[str, Any]] = {}
    signals: dict[str, np.ndarray] = {}
    problems: list[str] = []
    for name, p in paths.items():
        try:
            info = read_wav_info(p)
        except Exception as exc:
            problems.append(f"{name}: {exc}")
            continue
        x = pcm_to_float(read_frames(info, 0, info["n_frames"]), info["bits"], info["channels"]).mean(axis=1)
        signals[name] = x
        r = rms_dbfs(x)
        per[name] = {"file": str(p), "frames": info["n_frames"], "sample_rate": info["sample_rate"],
                     "bits": info["bits"], "channels": info["channels"], "rms_dbfs": r,
                     "silent": r < SILENCE_DBFS}
    frames = {v["frames"] for v in per.values()}
    formats = {(v["sample_rate"], v["bits"]) for v in per.values()}
    if len(frames) > 1:
        problems.append(f"output files have different lengths: {sorted(frames)}")
    if len(formats) > 1:
        problems.append(f"output files have different formats: {sorted(formats)}")
    if expected_frames is not None and frames and frames != {expected_frames}:
        problems.append(f"output length {sorted(frames)} differs from expected {expected_frames} frames")
    active = [n for n in signals if not per[n]["silent"]]
    sr = per[active[0]]["sample_rate"] if active else 48000
    alignment = check_alignment(signals, sr, active)
    silent = [n for n, v in per.items() if v["silent"]]
    return {"per_track": per, "problems": problems, "silent_tracks": silent, "alignment": alignment,
            "ok": not problems and not alignment["misaligned"]}


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

def _default_template() -> str:
    from .save import resolve_default_template
    return resolve_default_template()


def _exported_files(exported_dir: str | Path, tracks: Sequence[str] | None) -> dict[str, Path]:
    d = _resolve(exported_dir)
    if not d.is_dir():
        raise FileNotFoundError(f"exported_dir not found: {d}")
    out: dict[str, Path] = {}
    want = {norm_name(t) for t in tracks} if tracks else None
    for p in sorted(d.iterdir()):
        if p.suffix.lower() not in (".wav", ".wave"):
            continue
        t = audio_stem_track(p.name)
        if norm_name(t) in _SKIP_TRACKS:
            continue
        if want is not None and norm_name(t) not in want:
            continue
        out[t] = p
    return out


def plan_extract_audio(
    start_bar: int,
    end_bar: int,
    output_dir: str | Path,
    source_project_path: str | Path | None = None,
    pre_roll_bars: int = 1,
    post_roll_bars: int = 1,
    tracks: Sequence[str] | None = None,
    method: str = "auto",
    exported_dir: str | Path | None = None,
    exported_start_bar: int = 1,
    bpm: float | None = None,
) -> dict[str, Any]:
    if method not in ("auto", "files", "slice", "export"):
        raise ValueError("method must be one of auto, files, slice, export")
    rng = compute_range(start_bar, end_bar, pre_roll_bars, post_roll_bars)
    timing = read_project_timing(source_project_path)
    if bpm is not None:
        timing["bpm"] = float(bpm)
        timing["source"] = "bpm argument"
    sr = int(timing["sample_rate"])
    spb = samples_per_bar(timing["bpm"], sr, timing["numerator"], timing["denominator"])
    s0 = bar_to_sample(rng["extract_start_bar"], timing["bpm"], sr, timing["numerator"], timing["denominator"])
    s1 = bar_to_sample(rng["extract_end_bar"], timing["bpm"], sr, timing["numerator"], timing["denominator"])
    plan: dict[str, Any] = {
        "range": rng,
        "timing": timing,
        "samples_per_bar": round(spb, 3),
        "source_start_sample": s0,
        "source_end_sample": s1,
        "expected_frames": s1 - s0,
        "output_dir": str(_resolve(output_dir)),
        "warnings": [],
        "blockers": [],
    }
    inventory = None
    if source_project_path:
        try:
            inventory = project_audio_inventory(source_project_path)
        except Exception as exc:
            plan["warnings"].append(f"could not read source audio inventory: {exc}")
    plan["source_inventory"] = None if inventory is None else {
        "tracks": inventory["tracks"], "file_count": len(inventory["files"])}

    chosen = None
    slice_info = slice_eligibility(inventory, tracks) if inventory else {"eligible": False, "reasons": ["no source project"]}
    plan["slice_check"] = {"eligible": slice_info["eligible"], "reasons": slice_info["reasons"]}

    if method in ("auto", "files") and exported_dir:
        files = _exported_files(exported_dir, tracks)
        if not files:
            plan["blockers"].append("exported_dir contains no matching WAV files")
        infos = {t: read_wav_info(p) for t, p in files.items()}
        lens = {i["n_frames"] for i in infos.values()}
        exp_start = bar_to_sample(exported_start_bar, timing["bpm"], sr, timing["numerator"], timing["denominator"]) \
            if exported_start_bar > 1 else 0
        if len(lens) == 1 and abs(next(iter(lens)) - (s1 - s0)) <= 2:
            # already the padded range (for example exported with the cycle range)
            mode = "copy"
            off = 0
        else:
            mode = "slice"
            off = s0 - exp_start
            if lens and min(lens) < off + (s1 - s0):
                plan["warnings"].append("exported files are shorter than the padded range; missing tail is filled with silence")
        chosen = "files"
        plan["files"] = {t: str(p) for t, p in files.items()}
        plan["files_mode"] = mode
        plan["files_offset_samples"] = off
        if mode == "slice" and off < 0:
            plan["blockers"].append("exported files start after the requested padded range")
    elif method == "files":
        plan["blockers"].append("method='files' needs exported_dir")

    if chosen is None and method in ("auto", "slice"):
        if slice_info["eligible"]:
            chosen = "slice"
            plan["files"] = {t: e["path"] for t, e in slice_info["files"].items()}
            plan["files_mode"] = "slice"
            plan["files_offset_samples"] = s0
            plan["warnings"].append("slice route assumes constant tempo and does not apply region edits, fades or region gain")
        elif method == "slice":
            plan["blockers"].append("slice route not valid: " + "; ".join(slice_info["reasons"]))

    if chosen is None and method in ("auto", "export"):
        chosen = "export"
        plan["export"] = {
            "tool": "export_all_tracks",
            "cycle_start_bar": rng["extract_start_bar"],
            "cycle_end_bar": rng["extract_end_bar"],
            "requires": "the source project open in Logic Pro",
            "drives_logic": True,
        }
    plan["method"] = chosen
    plan["outputs"] = {t: str(_resolve(output_dir) / f"{t}.wav") for t in (plan.get("files") or {})}
    plan["steps"] = _phase1_steps(plan)
    return plan


def _phase1_steps(plan: dict[str, Any]) -> list[str]:
    r = plan["range"]
    steps = [f"Range: bars {r['extract_start_bar']} to {r['extract_end_bar']} "
             f"(take {r['start_bar']}..{r['end_bar']}, pre-roll {r['pre_roll_bars_actual']} bar(s), post-roll {r['post_roll_bars']} bar(s))"]
    if plan["method"] == "export":
        steps.append(f"Set cycle to bars {r['extract_start_bar']}..{r['extract_end_bar']} and export all tracks as audio files")
        steps.append("Match exported files to tracks and write one WAV per track into the output folder")
    elif plan["method"] in ("files", "slice"):
        steps.append(f"Read {len(plan.get('files') or {})} source WAV(s) and {plan.get('files_mode')} "
                     f"from sample offset {plan.get('files_offset_samples')} for {plan['expected_frames']} frames, keeping format")
    steps.append(f"Write per-track WAVs to {plan['output_dir']}")
    steps.append("Validate equal length/format, measure per-track RMS, flag silence, check alignment by cross-correlation")
    return steps


def _write_slice(src: Path, dst: Path, offset: int, frames: int) -> dict[str, Any]:
    info = read_wav_info(src)
    pcm = read_frames(info, offset, frames)
    write_wav(dst, pcm, info["channels"], info["sample_rate"], info["bits"])
    return {"source": str(src), "offset_samples": offset, "frames": frames,
            "padded_head": max(0, -offset), "padded_tail": max(0, offset + frames - info["n_frames"])}


def run_phase1(plan: dict[str, Any], tracks: Sequence[str] | None = None) -> dict[str, Any]:
    """Execute a phase-1 plan (writes files). Export route drives Logic."""
    out_dir = Path(plan["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    res: dict[str, Any] = {"method": plan["method"], "files": {}}
    outputs: dict[str, Path] = {}
    if plan["method"] in ("files", "slice"):
        for t, src in plan["files"].items():
            dst = out_dir / f"{t}.wav"
            if plan.get("files_mode") == "copy":
                shutil.copy2(src, dst)
                res["files"][t] = {"source": src, "copied": True}
            else:
                res["files"][t] = _write_slice(Path(src), dst, int(plan["files_offset_samples"]), int(plan["expected_frames"]))
            outputs[t] = dst
    elif plan["method"] == "export":
        from .file_ops import export_all_tracks
        import tempfile
        staging = Path(tempfile.mkdtemp(prefix="lsm-take-export-"))
        r = plan["range"]
        exp = export_all_tracks(str(staging), start_bar=r["extract_start_bar"], end_bar=r["extract_end_bar"], confirm=True)
        res["export"] = {k: exp.get(k) for k in ("ok", "new_files", "cycle", "cycle_only_checkbox", "verified")}
        found = _exported_files(staging, tracks)
        expected = int(plan["expected_frames"])
        for t, src in found.items():
            dst = out_dir / f"{t}.wav"
            info = read_wav_info(src)
            if info["n_frames"] == expected:
                shutil.copy2(src, dst)
                res["files"][t] = {"source": str(src), "copied": True}
            else:
                # normalize to the expected length (trim or pad tail) and report it
                pcm = read_frames(info, 0, expected)
                write_wav(dst, pcm, info["channels"], info["sample_rate"], info["bits"])
                res["files"][t] = {"source": str(src), "normalized_from_frames": info["n_frames"], "frames": expected}
            outputs[t] = dst
        res["export_staging_dir"] = str(staging)
    res["outputs"] = {t: str(p) for t, p in outputs.items()}
    res["validation"] = validate_outputs(outputs, int(plan["expected_frames"])) if outputs else {
        "ok": False, "problems": ["no output files"]}
    return res


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def extract_take_audio(
    start_bar: int,
    end_bar: int,
    output_dir: str,
    source_project_path: str | None = None,
    pre_roll_bars: int = 1,
    post_roll_bars: int = 1,
    tracks: list[str] | None = None,
    method: str = "auto",
    exported_dir: str | None = None,
    exported_start_bar: int = 1,
    bpm: float | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Phase 1: write one WAV per track for a take's padded bar range. Dry run unless confirm=True.

    start_bar is inclusive and end_bar exclusive (cycle end). The range is padded by pre_roll_bars
    before (clamped at bar 1) and post_roll_bars after. method: auto | files | slice | export.
    The export route drives the open Logic project. Not yet live-verified.
    """
    plan = plan_extract_audio(start_bar, end_bar, output_dir, source_project_path, pre_roll_bars, post_roll_bars,
                              tracks, method, exported_dir, exported_start_bar, bpm)
    if not confirm or plan["blockers"]:
        return {"ok": not plan["blockers"], "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    res = run_phase1(plan, tracks)
    return {"ok": bool(res["validation"].get("ok")), "dry_run": False, "plan": plan, "result": res,
            "live_verified": LIVE_VERIFIED}


def plan_extract_take(
    start_bar: int,
    end_bar: int,
    new_project_path: str,
    template: str | None = None,
    pre_roll_bars: int = 1,
    post_roll_bars: int = 1,
    source_project_path: str | None = None,
    tracks: Sequence[str] | None = None,
    keep_inputs: bool = True,
    method: str = "auto",
    exported_dir: str | None = None,
    exported_start_bar: int = 1,
    bpm: float | None = None,
    name_map: dict[str, str] | None = None,
    target_track_names: Sequence[str] | None = None,
    save_new: bool = False,
    allow_closing_dirty: bool = False,
) -> dict[str, Any]:
    tpl = template or _default_template()
    guards = guard_paths(new_project_path, tpl, source_project_path)
    new = Path(guards["new_project_path"])
    audio_dir = new.parent / f"{new.stem}_extracted_audio"
    p1 = plan_extract_audio(start_bar, end_bar, audio_dir, source_project_path, pre_roll_bars, post_roll_bars,
                            tracks, method, exported_dir, exported_start_bar, bpm)
    sources = list((p1.get("files") or {}).keys())
    if not sources and tracks:
        sources = list(tracks)
    mapping = map_tracks(sources, list(target_track_names), name_map) if target_track_names else None
    steps = [
        f"Copy template {guards['template']} to {new} (template is never modified)",
        "Phase 1: " + "; ".join(p1["steps"][1:3]),
    ]
    if p1["method"] == "export":
        steps.append("Close the source project without saving, only if it has no unsaved changes or allow_closing_dirty=True")
    elif source_project_path:
        steps.append("If the source project is open: close it without saving only if it has no unsaved changes or allow_closing_dirty=True")
    steps += [
        "Open the new project",
        "List its tracks and map each extracted WAV to a track (alias table, exact, compact, fuzzy); create a track only when nothing matches",
        "Record every target track's input with get_track_io" if keep_inputs else "Skip input recording (keep_inputs=False)",
        "Import each WAV onto its track at bar 1 (File > Import > Audio File...)",
        "Re-read inputs with get_track_io; restore any input that changed and verify" if keep_inputs else "Skip input verification",
        "Verify each target track gained a region",
        "Save the new project" if save_new else "Leave the new project unsaved (save_new=False)",
    ]
    blockers = list(guards["problems"]) + list(p1["blockers"])
    return {
        "guards": guards,
        "template": guards["template"],
        "new_project_path": str(new),
        "audio_dir": str(audio_dir),
        "phase1": p1,
        "mapping_preview": mapping,
        "mapping_note": None if mapping else "target track names are read from the new project when it is open; pass target_track_names to preview the mapping",
        "keep_inputs": keep_inputs,
        "save_new": save_new,
        "allow_closing_dirty": allow_closing_dirty,
        "offsets": {
            "pre_roll_bars": p1["range"]["pre_roll_bars_actual"],
            "take_start_bar_in_new_project": p1["range"]["take_start_bar_in_new_project"],
        },
        "steps": steps,
        "blockers": blockers,
    }


def _live_track_names() -> list[str]:
    from .regions import list_tracks_and_regions
    data = list_tracks_and_regions()
    return [str(t.get("name") or "") for t in data.get("tracks", []) if t.get("name")]


def _read_inputs(names: Sequence[str]) -> dict[str, Any]:
    from .track_io import get_track_io
    out = {}
    for n in names:
        try:
            io = get_track_io(n)
            out[n] = io.get("input_path") or io.get("input")
        except Exception as exc:
            out[n] = {"error": str(exc)}
    return out


def _close_open_if_allowed(allow_dirty: bool, dirty_before: bool | None = None) -> dict[str, Any]:
    from .save import close_project_without_saving, get_open_project
    cur = get_open_project(timeout_s=3.0)
    if not cur.get("open"):
        return {"closed": False, "reason": "no project open", "open_project": cur}
    # dirty_before: unsaved-changes state recorded before this tool changed anything (the export route
    # moves the cycle range, which marks the project edited). Only changes made earlier count.
    dirty = cur.get("dirty")
    if dirty_before is False and dirty:
        dirty = False
    if dirty and not allow_dirty:
        return {"closed": False, "blocked": True,
                "reason": "open project has unsaved changes; pass allow_closing_dirty=True to close it without saving",
                "open_project": cur}
    if dirty is None and not allow_dirty:
        return {"closed": False, "blocked": True,
                "reason": "could not tell whether the open project has unsaved changes; pass allow_closing_dirty=True",
                "open_project": cur}
    res = close_project_without_saving()
    return {"closed": bool(res.get("ok")), "close_result": res}


def extract_take_to_new_project(
    start_bar: int,
    end_bar: int,
    new_project_path: str,
    template: str | None = None,
    pre_roll_bars: int = 1,
    post_roll_bars: int = 1,
    source_project_path: str | None = None,
    tracks: list[str] | None = None,
    keep_inputs: bool = True,
    confirm: bool = False,
    method: str = "auto",
    exported_dir: str | None = None,
    exported_start_bar: int = 1,
    bpm: float | None = None,
    name_map: dict[str, str] | None = None,
    target_track_names: list[str] | None = None,
    save_new: bool = False,
    allow_closing_dirty: bool = False,
) -> dict[str, Any]:
    """Move one take (bar range, padded) into a new project created from a copy of a template.

    Phase 1 writes one aligned WAV per track for bars start_bar-pre_roll_bars .. end_bar+post_roll_bars
    (start inclusive, end exclusive). Phase 2 copies the template (default from local config) to
    new_project_path, opens it, imports each WAV at bar 1 onto the matching track and verifies inputs.
    Phase 3 saves the new project only when save_new=True. Dry run unless confirm=True.
    The template and the source project are never modified or saved. Not yet live-verified.
    """
    plan = plan_extract_take(start_bar, end_bar, new_project_path, template, pre_roll_bars, post_roll_bars,
                             source_project_path, tracks, keep_inputs, method, exported_dir, exported_start_bar,
                             bpm, name_map, target_track_names, save_new, allow_closing_dirty)
    if not confirm or plan["blockers"]:
        return {"ok": not plan["blockers"], "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}

    from .file_ops import import_audio_file
    from .save import get_open_project, open_project, save_project

    result: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED, "steps": []}
    dirty_before = get_open_project(timeout_s=3.0).get("dirty")
    new = Path(plan["new_project_path"])
    tpl = Path(plan["template"])

    # Export route needs the source project open; do it before copying/closing anything.
    phase1 = None
    if plan["phase1"]["method"] == "export":
        phase1 = run_phase1(plan["phase1"], tracks)
        result["phase1"] = phase1

    shutil.copytree(tpl, new, symlinks=True)
    result["steps"].append({"copy_template": str(new), "template_untouched": True})

    if phase1 is None:
        phase1 = run_phase1(plan["phase1"], tracks)
        result["phase1"] = phase1
    outputs = {t: Path(p) for t, p in phase1.get("outputs", {}).items()}
    if not outputs:
        result.update(ok=False, error="phase 1 produced no audio files; new project folder left in place for inspection")
        return result

    close = _close_open_if_allowed(allow_closing_dirty, dirty_before)
    result["steps"].append({"close_previous": close})
    if close.get("blocked"):
        result.update(ok=False, error=close["reason"])
        return result

    opened = open_project(str(new))
    result["steps"].append({"open_new": {k: opened.get(k) for k in ("ok", "error")}})
    if not opened.get("ok"):
        result.update(ok=False, error="could not open the new project")
        return result

    target_names = _live_track_names()
    mapping = map_tracks(list(outputs.keys()), target_names, name_map)
    result["mapping"] = mapping

    created = []
    for m in mapping:
        if m["action"] == "create_track":
            from .architecture import create_audio_track
            try:
                c = create_audio_track(name=m["source"])
                created.append({"source": m["source"], "result": {k: c.get(k) for k in ("ok", "name", "after")}})
                m["target"] = m["source"]
            except Exception as exc:
                created.append({"source": m["source"], "error": str(exc)})
    if created:
        result["created_tracks"] = created

    targets = [m["target"] for m in mapping if m.get("target")]
    before = _read_inputs(targets) if keep_inputs else None

    # The new project is a fresh copy of the template. If its sample rate differs from the
    # extracted audio, set the project to the audio's rate instead of letting Logic offer to
    # convert the files (import never presses 'Convert File' without asking).
    try:
        file_rates = {int(read_wav_info(p)["sample_rate"]) for p in outputs.values() if Path(p).is_file()}
        proj_rate = int(read_project_timing(new).get("sample_rate") or 0)
        if len(file_rates) == 1 and proj_rate and proj_rate not in file_rates:
            from .project_files import set_project_sample_rate
            want = next(iter(file_rates))
            sr = set_project_sample_rate(want, confirm=True)
            result["sample_rate"] = {"project_before": proj_rate, "audio": want,
                                     "ok": bool(sr.get("ok")), "after": sr.get("sample_rate")}
    except Exception as exc:
        result["sample_rate"] = {"error": str(exc)}

    imports = []
    for m in mapping:
        src = outputs.get(m["source"])
        if src is None or not m.get("target"):
            continue
        try:
            r = import_audio_file(str(src), track_name=m["target"], bar=1, confirm=True)
            imports.append({"source": m["source"], "target": m["target"], "ok": r.get("ok"), "verified": r.get("verified")})
        except Exception as exc:
            imports.append({"source": m["source"], "target": m["target"], "ok": False, "error": str(exc)})
    result["imports"] = imports

    def _same_or_stereo_promoted(b_val: Any, a_val: Any) -> bool:
        if b_val == a_val:
            return True
        if isinstance(b_val, list) and isinstance(a_val, list) and b_val and a_val:
            import re as _re
            mb = _re.fullmatch(r"Input\s+(\d+)", str(b_val[-1]).strip())
            ma = _re.fullmatch(r"Input\s+(\d+)-(\d+)", str(a_val[-1]).strip())
            if mb and ma:
                n, lo, hi = int(mb.group(1)), int(ma.group(1)), int(ma.group(2))
                if lo <= n <= hi:
                    return True
        return False

    inputs_ok = None
    if keep_inputs:
        after = _read_inputs(targets)
        restored = []
        for t in targets:
            if not _same_or_stereo_promoted(before.get(t), after.get(t)) and isinstance(before.get(t), list):
                from .track_io import set_track_input
                try:
                    rr = set_track_input(t, before[t], confirm=True)
                    restored.append({"track": t, "ok": rr.get("ok")})
                except Exception as exc:
                    restored.append({"track": t, "error": str(exc)})
        final = _read_inputs(targets) if restored else after
        inputs_ok = all(_same_or_stereo_promoted(before.get(t), final.get(t)) for t in targets)
        result["inputs"] = {"before": before, "after_import": after, "restored": restored, "final": final,
                            "unchanged": inputs_ok}

    media_dir = new / "Media" / "Audio Files"
    media_dir.mkdir(parents=True, exist_ok=True)
    existing_stems = {p.stem.lower() for p in media_dir.iterdir() if p.is_file()}
    for src_p in outputs.values():
        if src_p.is_file() and not any(s.startswith(src_p.stem.lower()) for s in existing_stems):
            shutil.copy2(src_p, media_dir / src_p.name)

    if save_new:
        sv = save_project()
        result["save"] = {k: sv.get(k) for k in ("project_path", "project_data_updated", "save_menu_was_enabled")}
    else:
        result["save"] = {"saved": False, "note": "save_new=False; the new project is left open and unsaved"}

    result["open_project"] = get_open_project(timeout_s=3.0)
    result["offsets"] = plan["offsets"]
    result["files"] = {t: str(p) for t, p in outputs.items()}
    result["per_track_rms_dbfs"] = {t: v["rms_dbfs"] for t, v in phase1["validation"].get("per_track", {}).items()}
    result["ok"] = (all(i.get("ok") for i in imports) and bool(imports)
                    and bool(phase1["validation"].get("ok")) and (inputs_ok is not False))
    return result
