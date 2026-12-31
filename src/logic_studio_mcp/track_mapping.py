"""Fast track-mapping for live-band Logic Pro sessions (takes, active musical spans, per-instrument RMS, markers)."""
from __future__ import annotations

from .locale_strings import read_ax as _locale_ax

import math
import mmap
import plistlib
import re
import struct
import time
from pathlib import Path
from typing import Any

import numpy as np

from .sessions import resolve_active_project_path

TAKE_RE = re.compile(r"^(.*?)#(\d+)(?:\.\d+)?(?:\.wav|\.aif|\.aiff|\.caf)?$", re.IGNORECASE)
BAR_RE = re.compile(r"(?:bar\s*|start\s*|pos\w*\s*)?(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", re.IGNORECASE)

INSTRUMENT_GROUPS: dict[str, tuple[str, ...]] = {
    "drums": ("overhead", "oh", "kick", "snare", "drum", "tom", "hat", "room"),
    "bass": ("bass",),
    "guitars": ("guitar", "gtr", "gt"),
    "vocals": ("vocal", "vox", "mic", "sing"),
    "keys": ("piano", "keys", "key", "organ", "synth", "rhodes", "wurli"),
}


def _classify_instrument(stem_name: str) -> str:
    low = stem_name.lower()
    for grp, kws in INSTRUMENT_GROUPS.items():
        if any(k in low for k in kws):
            return grp
    return "other"


def _parse_take_number(name: str) -> tuple[str, int | None]:
    m = TAKE_RE.match(name.strip())
    if not m:
        return name.strip(), None
    return m.group(1).strip(), int(m.group(2))


def _sec_to_timecode(sec: float) -> str:
    s = max(0.0, float(sec))
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    rem = s % 60.0
    return f"{h:02d}:{m:02d}:{rem:05.2f}"


def _read_wav_header(path: Path) -> dict[str, Any]:
    """Parse PCM/IEEE-float WAV header quickly, skipping non-audio chunks (BWF, bext, JUNK, etc.)."""
    with path.open("rb") as f:
        riff = f.read(12)
        if len(riff) < 12 or riff[:4] not in (b"RIFF", b"RF64") or riff[8:12] != b"WAVE":
            raise ValueError(f"Not a valid WAV file: {path}")
        audio_fmt = 1
        channels = 1
        sample_rate = 48000
        bits_per_sample = 24
        data_offset = None
        data_size = None
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            cid, csize = struct.unpack("<4sI", hdr)
            if cid == b"fmt ":
                fmt = f.read(min(csize, 40))
                audio_fmt, channels, sample_rate, _, _, bits_per_sample = struct.unpack("<HHIIHH", fmt[:16])
                if csize > len(fmt):
                    f.seek(csize - len(fmt), 1)
            elif cid == b"data":
                data_offset = f.tell()
                data_size = csize
                break
            else:
                f.seek(csize + (csize & 1), 1)
        if data_offset is None:
            raise ValueError(f"No data chunk found in WAV: {path}")
        file_size = path.stat().st_size
        avail = max(0, file_size - data_offset)
        if data_size is None or data_size == 0xFFFFFFFF or data_size > avail:
            data_size = avail
        sampwidth = max(1, bits_per_sample // 8)
        frame_bytes = channels * sampwidth
        n_frames = data_size // frame_bytes if frame_bytes else 0
        return {
            "audio_fmt": audio_fmt,
            "channels": channels,
            "sample_rate": sample_rate,
            "sampwidth": sampwidth,
            "data_offset": data_offset,
            "data_size": data_size,
            "n_frames": n_frames,
            "duration_sec": n_frames / sample_rate if sample_rate else 0.0,
        }


def fast_wav_rms_envelope_10hz(path: Path, hz: float = 10.0) -> tuple[np.ndarray, float]:
    """Compute a ~10 Hz RMS envelope (linear) of a WAV file via mmap + numpy striding (~15 ms per 10-min 24-bit WAV)."""
    info = _read_wav_header(path)
    sr = info["sample_rate"]
    ch = info["channels"]
    sw = info["sampwidth"]
    n_frames = info["n_frames"]
    dur = info["duration_sec"]
    if n_frames <= 0 or sr <= 0:
        return np.zeros(0, dtype=np.float32), 0.0

    # Stride down to ~1500 Hz effective sample rate (150 samples per 0.1 s bin)
    target_eff_sr = max(hz * 20.0, 500.0)
    stride = max(1, int(sr // target_eff_sr))
    eff_sr = sr / stride
    bin_samples = max(1, int(round(eff_sr / hz)))
    frame_bytes = ch * sw
    offset = info["data_offset"]
    total_bytes = n_frames * frame_bytes

    if sw == 2 and info["audio_fmt"] == 1:
        mm = np.memmap(path, dtype="<i2", mode="r", offset=offset, shape=(n_frames, ch))
        sub_copy = np.array(mm[::stride, 0], dtype=np.float32) / 32768.0
    elif sw == 3 and info["audio_fmt"] == 1:
        mm = np.memmap(path, dtype=np.uint8, mode="r", offset=offset, shape=(n_frames, ch, 3))
        b = np.array(mm[::stride, 0, :], dtype=np.uint8)
        u = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        u = np.where(u >= 0x800000, u - 0x1000000, u)
        sub_copy = u.astype(np.float32) / 8388608.0
    elif sw == 4 and info["audio_fmt"] == 3:
        mm = np.memmap(path, dtype="<f4", mode="r", offset=offset, shape=(n_frames, ch))
        sub_copy = np.array(mm[::stride, 0], dtype=np.float32)
    elif sw == 4 and info["audio_fmt"] == 1:
        mm = np.memmap(path, dtype="<i4", mode="r", offset=offset, shape=(n_frames, ch))
        sub_copy = np.array(mm[::stride, 0], dtype=np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV format fmt={info['audio_fmt']} sw={sw} in {path}")
    del mm
    n_bins = sub_copy.size // bin_samples
    if n_bins <= 0:
        rms_val = float(np.sqrt(np.mean(sub_copy * sub_copy))) if sub_copy.size else 0.0
        return np.array([rms_val], dtype=np.float32), dur
    blocks = sub_copy[: n_bins * bin_samples].reshape(n_bins, bin_samples)
    env = np.sqrt(np.mean(blocks * blocks, axis=1)).astype(np.float32)
    return env, dur


def detect_active_span(
    env_10hz: np.ndarray,
    hz: float = 10.0,
    active_thresh_db: float = -36.0,
    min_active_sec: float = 8.0,
) -> tuple[float, float, float]:
    """Find (active_start_sec, active_end_sec, active_rms_db) from a 10 Hz linear RMS envelope.

    Uses a 1-second rolling RMS window to ignore transient clicks and filters out short tuning/noodle
    bursts shorter than min_active_sec.
    """
    if env_10hz.size == 0:
        return 0.0, 0.0, -120.0
    win = max(1, int(round(hz * 1.0)))
    sq = env_10hz.astype(np.float64) ** 2
    if sq.size >= win:
        kernel = np.ones(win, dtype=np.float64) / win
        smooth = np.sqrt(np.convolve(sq, kernel, mode="same"))
    else:
        smooth = env_10hz.astype(np.float64)

    thresh_lin = 10.0 ** (active_thresh_db / 20.0)
    active = smooth >= thresh_lin
    min_bins = max(1, int(round(min_active_sec * hz)))

    # Bridge brief musical pauses up to 3.5 seconds inside a song
    gap_bins = int(round(2.0 * hz))
    if gap_bins > 0 and active.any():
        idx = np.where(active)[0]
        for a, b in zip(idx[:-1], idx[1:]):
            if 1 < (b - a) <= gap_bins:
                active[a:b] = True

    # Find contiguous active runs
    runs: list[tuple[int, int]] = []
    i = 0
    n = active.size
    while i < n:
        if active[i]:
            j = i
            while j < n and active[j]:
                j += 1
            if (j - i) >= min_bins:
                runs.append((i, j))
            i = j
        else:
            i += 1

    if not runs:
        # Fallback: take any active span above threshold, or full clip
        idx = np.where(active)[0]
        if idx.size > 0:
            s_bin, e_bin = int(idx[0]), int(idx[-1]) + 1
        else:
            s_bin, e_bin = 0, n
    else:
        s_bin = runs[0][0]
        e_bin = runs[-1][1]

    seg = env_10hz[s_bin:e_bin]
    rms_lin = float(np.sqrt(np.mean(seg.astype(np.float64) ** 2))) if seg.size else 0.0
    rms_db = round(20.0 * math.log10(rms_lin), 2) if rms_lin > 1e-7 else -120.0
    return round(s_bin / hz, 2), round(e_bin / hz, 2), rms_db


def _read_project_bpm(proj: Path, bpm_override: float | None = None) -> float:
    if bpm_override is not None:
        return float(bpm_override)
    mp = proj / "Alternatives" / "000" / "MetaData.plist"
    if mp.is_file():
        try:
            meta = plistlib.loads(mp.read_bytes())
            val = meta.get("BeatsPerMinute")
            if val:
                return float(val)
        except Exception:
            pass
    return 120.0


def _parse_bar_phrase(phrase: str) -> float | None:
    """Parse Logic AXHelp phrase like '3063 bars 2 beats 45 ticks' or '1 bar' into fractional bar number."""
    m_bar = re.search(r"(\d+)\s+bars?", phrase, re.IGNORECASE)
    if not m_bar:
        return None
    bar = int(m_bar.group(1))
    m_beat = re.search(r"(\d+)\s+beats?", phrase, re.IGNORECASE)
    m_div = re.search(r"(\d+)\s+divisions?", phrase, re.IGNORECASE)
    beat = int(m_beat.group(1)) if m_beat else 1
    div = int(m_div.group(1)) if m_div else 1
    return round(bar + (beat - 1) / 4.0 + (div - 1) / 16.0, 2)


def _parse_help_bars(help_text: str) -> tuple[float | None, float | None]:
    """Extract (start_bar, end_bar) from Logic Pro region AXHelp string."""
    if not help_text:
        return None, None
    m = re.search(r"starts\s+at\s+(.*?)\s+and\s+ends\s+at\s+(.*?)(?:,|\.|$)", help_text, re.IGNORECASE)
    if not m:
        return None, None
    return _parse_bar_phrase(m.group(1)), _parse_bar_phrase(m.group(2))


def _parse_region_ax_item(el: Any, bpm: float) -> dict[str, Any]:
    import ApplicationServices as AS

    def attr(name: str) -> Any:
        err, v = AS.AXUIElementCopyAttributeValue(el, name, None)
        return _locale_ax(el, name, v, AS) if err == 0 else None

    desc = str(attr("AXDescription") or "").strip()
    title = str(attr("AXTitle") or "").strip()
    vdesc = str(attr("AXValueDescription") or "").strip()
    hlp = str(attr("AXHelp") or "").strip()
    raw_name = title or desc.split(",")[0].strip() or desc
    stem, take_num = _parse_take_number(raw_name)

    # Primary: Logic Pro AXHelp ('Region starts at X bars ... and ends at Y bars ...')
    start_bar, end_bar = _parse_help_bars(hlp)
    if start_bar is None:
        combined = " | ".join(x for x in (desc, vdesc, hlp) if x)
        bars_found = BAR_RE.findall(combined)
        if len(bars_found) >= 1:
            b, bt, div, tk = [int(x) for x in bars_found[0]]
            start_bar = round(b + (bt - 1) / 4.0 + (div - 1) / 16.0, 2)
        if len(bars_found) >= 2:
            b, bt, div, tk = [int(x) for x in bars_found[1]]
            end_bar = round(b + (bt - 1) / 4.0 + (div - 1) / 16.0, 2)

    pos = attr("AXPosition")
    sz = attr("AXSize")
    x_px = w_px = None
    if pos is not None and sz is not None:
        ok1, pt = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
        ok2, s = AS.AXValueGetValue(sz, AS.kAXValueCGSizeType, None)
        if ok1 and ok2:
            x_px, w_px = float(pt.x), float(s.width)

    return {
        "region_name": raw_name,
        "stem": stem,
        "take": take_num,
        "start_bar": start_bar,
        "end_bar": end_bar,
        "x_px": x_px,
        "w_px": w_px,
        "raw_desc": desc,
    }


def _read_reference_track_regions_ax(reference_track: str | None, bpm: float) -> tuple[str | None, list[dict[str, Any]]]:
    """Read regions from ONE reference track lane via AX (never loops over every track's regions)."""
    try:
        from .plugins import _get_logic_app
        from .regions import _track_lanes, _lane_regions

        _, app_el = _get_logic_app(activate=False)
        lanes = _track_lanes(app_el)
        if not lanes:
            return None, []

        chosen_name = None
        chosen_lane = None
        if reference_track:
            q = reference_track.strip().lower()
            for name, la in lanes:
                if name.lower() == q or q in name.lower():
                    chosen_name, chosen_lane = name, la
                    break
        else:
            # Pick the ONE lane with the most regions (prefers non-stack audio tracks)
            best_count = -1
            for name, la in lanes:
                regs = _lane_regions(la)
                cnt = len(regs)
                if cnt > best_count:
                    best_count = cnt
                    chosen_name, chosen_lane = name, la

        if chosen_lane is None:
            return None, []

        regs = _lane_regions(chosen_lane)
        parsed = [_parse_region_ax_item(el, bpm) for el in regs]
        parsed.sort(key=lambda r: (r["start_bar"] if r["start_bar"] is not None else 1e9, r["x_px"] if r["x_px"] is not None else 1e9))
        return chosen_name, parsed
    except Exception:
        return None, []


def _index_audio_files_by_take(audio_dir: Path) -> dict[int, list[Path]]:
    by_take: dict[int, list[Path]] = {}
    if not audio_dir.is_dir():
        return by_take
    for wf in sorted(audio_dir.glob("*.wav")):
        _, tk = _parse_take_number(wf.name)
        if tk is not None:
            by_take.setdefault(tk, []).append(wf)
    return by_take


def _pick_representative_stems(files: list[Path]) -> dict[str, Path]:
    """Pick at most 1 representative WAV per instrument group: the loudest readable file (ties: longest)."""
    picked: dict[str, Path] = {}
    best: dict[str, tuple[float, float]] = {}
    for f in sorted(files, key=lambda p: p.name.lower()):
        grp = _classify_instrument(f.stem)
        try:
            env, dur = fast_wav_rms_envelope_10hz(f, hz=10.0)
        except Exception:
            continue
        # The loudest, then the longest. Independent of track names.
        score = (_envelope_rms(env), float(dur))
        if grp not in picked or score > best[grp]:
            picked[grp] = f
            best[grp] = score
    return picked


def _safe_list_markers() -> list[dict[str, Any]]:
    try:
        from .markers import list_markers
        res = list_markers()
        return list(res.get("markers") or [])
    except Exception:
        return []


def _nearby_markers(markers_list: list[dict[str, Any]], start_bar: float | None, active_start_bar: float | None, window_bars: float = 20.0) -> list[dict[str, Any]]:
    if not markers_list or (start_bar is None and active_start_bar is None):
        return []
    out: list[dict[str, Any]] = []
    for mk in markers_list:
        mb = mk.get("bar")
        if mb is None:
            pos = str(mk.get("position") or "")
            m = re.match(r"(\d+)", pos.strip())
            mb = int(m.group(1)) if m else None
        if mb is None:
            continue
        dists = [abs(float(mb) - ref) for ref in (start_bar, active_start_bar) if ref is not None]
        if dists and min(dists) <= window_bars:
            out.append({"name": mk.get("name"), "bar": mb, "position": mk.get("position")})
    return out


LEVEL_GROUPS = ("drums", "bass", "guitars", "keys", "vocals", "other")


def _check_groups(names: list[str] | tuple[str, ...], param: str) -> None:
    if isinstance(names, str):
        raise ValueError(f"{param} must be a list of group names, not a string.")
    unknown = [n for n in names if n not in LEVEL_GROUPS]
    if unknown:
        raise ValueError(f"Unknown group(s) in {param}: {unknown}. Valid groups: {', '.join(LEVEL_GROUPS)}.")


def _resolve_level_margins(
    level_margin_db: float = 12.0,
    level_margins: dict[str, float] | None = None,
    drum_low_margin_db: float | None = None,
) -> dict[str, float]:
    """Resolve each group's margin: per-group override > deprecated drums alias > default."""
    margins = {g: float(level_margin_db) for g in LEVEL_GROUPS}
    if drum_low_margin_db is not None:
        margins["drums"] = float(drum_low_margin_db)
    if level_margins:
        _check_groups(list(level_margins), "level_margins")
        for g, value in level_margins.items():
            margins[g] = float(value)
    for g, value in margins.items():
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"Level margin for {g} must be a finite number >= 0 dB.")
    return margins


def _compute_levels(
    inst_rms: dict[str, float],
    margins: dict[str, float] | None = None,
    absent_thresh_db: float = -42.0,
) -> dict[str, dict[str, Any]]:
    """Classify every measured group as absent, low or ok and report its gap to the loudest group."""
    margins = margins or {}
    present = {g: v for g, v in inst_rms.items() if v >= absent_thresh_db}
    loudest = max(present.values()) if present else (max(inst_rms.values()) if inst_rms else None)
    levels: dict[str, dict[str, Any]] = {}
    for g, v in inst_rms.items():
        if v < absent_thresh_db:
            status = "absent"
        else:
            others = [ov for og, ov in present.items() if og != g]
            margin = margins.get(g, 12.0)
            status = "low" if others and round(max(others) - v, 6) >= margin else "ok"
        levels[g] = {
            "rms_db": v,
            "gap_db": round(float(loudest) - v, 2) if loudest is not None else 0.0,
            "status": status,
        }
    return levels


def _envelope_rms(env: np.ndarray) -> float:
    return float(np.sqrt(np.mean(env.astype(np.float64) ** 2))) if env.size else 0.0


def track_mapping(
    project_path: str | None = None,
    reference_track: str | None = None,
    bpm: float | None = None,
    active_thresh_db: float = -36.0,
    min_active_sec: float = 8.0,
    drum_low_margin_db: float | None = None,
    create_markers: bool = False,
    level_margin_db: float = 12.0,
    level_margins: dict[str, float] | None = None,
    absent_thresh_db: float = -42.0,
    analysis_groups: list[str] | None = None,
) -> dict[str, Any]:
    """Map takes in a multitrack Logic Pro session and report the level of every instrument group.

    Take boundaries come from one reference track (chosen by the caller, or the track with the
    most regions), falling back to recorded WAV files. For each take, the tool combines all
    present instrument groups (or the groups listed in analysis_groups) into one loudness
    envelope and finds the active playing span: the stretch where that envelope stays above
    active_thresh_db (default -36 dBFS) for at least min_active_sec (default 8 s). Quiet
    count-ins, short tuning bursts and dead air at either end are left out.

    Over that same span it measures the average RMS level of each group (drums, bass, guitars,
    keys, vocals, other), using the loudest recorded file in each group. Each group is:
    - "absent": below absent_thresh_db (default -42 dBFS), i.e. silence or mostly bleed.
    - "low": level_margin_db (default 12 dB) or more below the loudest other present group.
      level_margins sets a different margin per group, e.g. {"bass": 8}.
    - "ok": neither of the above.
    This shows before mixing which takes need an instrument pushed up or rebuilt from other mics.

    Each take returns levels {group: {rms_db, gap_db, status}}, where gap_db is how many dB the
    group is below the loudest group, plus low_groups, absent_groups and nearby markers.
    drum_low_margin_db is a deprecated alias for the drums margin (level_margins["drums"] wins
    if both are set). drum_low is kept for compatibility and is true when drums are low or absent.
    create_markers=True also creates markers at the active starts; by default it is read-only.
    """
    t0 = time.monotonic()
    margins = _resolve_level_margins(level_margin_db, level_margins, drum_low_margin_db)
    if not math.isfinite(float(absent_thresh_db)):
        raise ValueError("absent_thresh_db must be a finite number.")
    if analysis_groups is not None:
        _check_groups(analysis_groups, "analysis_groups")
        if not analysis_groups:
            raise ValueError("analysis_groups must contain at least one group when provided.")
    proj = resolve_active_project_path(project_path)
    eff_bpm = _read_project_bpm(proj, bpm)
    sec_per_bar = 4.0 * 60.0 / eff_bpm
    audio_dir = proj / "Media" / "Audio Files"
    by_take = _index_audio_files_by_take(audio_dir)
    markers_list = _safe_list_markers()

    ref_name, ax_regions = _read_reference_track_regions_ax(reference_track, eff_bpm)
    source = "ax_reference_track" if ax_regions else "wav_fallback"

    # Build ordered take entries from reference track AX regions (or WAV fallback)
    entries: list[dict[str, Any]] = []
    if ax_regions:
        for reg in ax_regions:
            tk = reg["take"]
            files = by_take.get(tk, []) if tk is not None else []
            entries.append({
                "take": tk,
                "region_name": reg["region_name"],
                "region_start_bar": reg["start_bar"],
                "region_end_bar": reg["end_bar"],
                "files": files,
            })
    else:
        for tk in sorted(by_take):
            files = by_take[tk]
            entries.append({
                "take": tk,
                "region_name": f"Take #{tk}",
                "region_start_bar": None,
                "region_end_bar": None,
                "files": files,
            })

    takes_out: list[dict[str, Any]] = []
    created_markers: list[dict[str, Any]] = []
    pending_markers: list[dict[str, Any]] = []

    for idx, ent in enumerate(entries, 1):
        tk = ent["take"]
        files: list[Path] = ent["files"]
        # Compute 10 Hz envelopes and keep the loudest readable file in each group (ties: longest).
        envelopes: dict[str, np.ndarray] = {}
        best_scores: dict[str, tuple[float, float]] = {}
        dur_sec = 0.0
        for wf in sorted(files, key=lambda p: p.name.lower()):
            grp = _classify_instrument(wf.stem)
            try:
                env, d = fast_wav_rms_envelope_10hz(wf, hz=10.0)
            except Exception:
                continue
            if d > dur_sec:
                dur_sec = d
            score = (_envelope_rms(env), float(d))
            if grp not in envelopes or score > best_scores[grp]:
                envelopes[grp] = env
                best_scores[grp] = score
        envelopes = {g: envelopes[g] for g in LEVEL_GROUPS if g in envelopes}

        # Active span: all groups with audio, or the caller-selected groups. Silent groups are
        # excluded by default so they do not lower the combined envelope.
        if analysis_groups is not None:
            key_grps = [g for g in LEVEL_GROUPS if g in envelopes and g in analysis_groups and envelopes[g].size > 0]
        else:
            key_grps = [g for g in LEVEL_GROUPS if g in envelopes and envelopes[g].size > 0 and np.any(envelopes[g] > 0)]
            if not key_grps:
                key_grps = [g for g in LEVEL_GROUPS if g in envelopes and envelopes[g].size > 0]
        if key_grps:
            span_len = max(envelopes[g].size for g in key_grps)
            band_sq = np.zeros(span_len, dtype=np.float64)
            for g in key_grps:
                e = envelopes[g].astype(np.float64)
                band_sq[: e.size] += e ** 2
            band_env = np.sqrt(band_sq / len(key_grps)).astype(np.float32)
            act_s_off, act_e_off, band_rms_db = detect_active_span(
                band_env,
                hz=10.0,
                active_thresh_db=active_thresh_db,
                min_active_sec=min_active_sec,
            )
        else:
            act_s_off, act_e_off, band_rms_db = 0.0, dur_sec, -120.0

        # Per-instrument RMS over the active span
        s_bin = int(round(act_s_off * 10.0))
        e_bin = max(s_bin + 1, int(round(act_e_off * 10.0)))
        inst_rms: dict[str, float] = {}
        for grp, env in envelopes.items():
            seg = env[s_bin : min(e_bin, env.size)]
            if seg.size > 0:
                lin = float(np.sqrt(np.mean(seg.astype(np.float64) ** 2)))
                inst_rms[grp] = round(20.0 * math.log10(lin), 2) if lin > 1e-7 else -120.0
            else:
                inst_rms[grp] = -120.0

        levels = _compute_levels(inst_rms, margins, float(absent_thresh_db))
        low_groups = [g for g, info in levels.items() if info["status"] == "low"]
        absent_groups = [g for g, info in levels.items() if info["status"] == "absent"]
        # Deprecated compatibility flag. A take with no drums file keeps the old value (False).
        drum_low = "drums" in levels and levels["drums"]["status"] in ("low", "absent")

        reg_start_bar = ent["region_start_bar"]
        reg_end_bar = ent["region_end_bar"]
        if reg_start_bar is not None and reg_end_bar is None and dur_sec > 0:
            reg_end_bar = round(reg_start_bar + dur_sec / sec_per_bar, 2)
        if reg_start_bar is not None:
            reg_start_sec = round((reg_start_bar - 1.0) * sec_per_bar, 2)
            reg_end_sec = round(((reg_end_bar - 1.0) * sec_per_bar) if reg_end_bar is not None else (reg_start_sec + dur_sec), 2)
            act_start_bar = round(reg_start_bar + act_s_off / sec_per_bar, 2)
            act_end_bar = round(reg_start_bar + act_e_off / sec_per_bar, 2)
        else:
            reg_start_sec = 0.0
            reg_end_sec = round(dur_sec, 2)
            act_start_bar = None
            act_end_bar = None

        active_dur = round(max(0.0, act_e_off - act_s_off), 2)
        near_mk = _nearby_markers(markers_list, reg_start_bar, act_start_bar)

        take_rec: dict[str, Any] = {
            "index": idx,
            "take": tk,
            "region_name": ent["region_name"],
            "stem_count": len(files),
            "region_start_bar": reg_start_bar,
            "region_end_bar": reg_end_bar,
            "region_start_sec": reg_start_sec,
            "region_end_sec": reg_end_sec,
            "region_start_tc": _sec_to_timecode(reg_start_sec),
            "region_end_tc": _sec_to_timecode(reg_end_sec),
            "duration_sec": round(dur_sec, 2),
            "active_start_offset_sec": act_s_off,
            "active_end_offset_sec": act_e_off,
            "active_start_bar": act_start_bar,
            "active_end_bar": act_end_bar,
            "active_duration_sec": active_dur,
            "band_rms_db": band_rms_db,
            "instrument_rms_db": inst_rms,
            "levels": levels,
            "low_groups": low_groups,
            "absent_groups": absent_groups,
            "active_span_groups": key_grps,
            "drum_low": drum_low,
            "nearby_markers": near_mk,
        }
        takes_out.append(take_rec)

        if create_markers and act_start_bar is not None:
            bar_int = max(1, int(round(act_start_bar)))
            label = f"Take {tk}" if tk is not None else ent["region_name"]
            pending_markers.append({"take": tk, "bar": bar_int, "name": label})

    elapsed_sec = round(time.monotonic() - t0, 3)
    total_matched_files = sum(int(t.get("stem_count") or 0) for t in takes_out)
    out: dict[str, Any] = {
        "ok": total_matched_files > 0,
        "project_path": str(proj),
        "bpm": eff_bpm,
        "reference_track": ref_name,
        "source": source,
        "elapsed_sec": elapsed_sec,
        "take_count": len(takes_out),
        "matched_files": total_matched_files,
        "takes": takes_out,
    }
    if total_matched_files == 0:
        unmatched: list[str] = []
        if audio_dir.is_dir():
            unmatched = sorted(
                p.name for p in audio_dir.iterdir()
                if p.is_file() and p.suffix.lower() in (".wav", ".aif", ".aiff", ".caf")
            )
        out["error"] = (
            f"track_mapping matched 0 audio files in {audio_dir} "
            f"({len(unmatched)} audio file(s) present; expected Logic take naming such as '#01' or take numbers)."
        )
        out["unmatched_audio_files"] = unmatched[:20]
    if create_markers:
        try:
            from .marker_edit import create_markers_from_map

            bulk = create_markers_from_map([{"bar": m["bar"], "name": m["name"]} for m in pending_markers])
            for pm, res in zip(pending_markers, bulk.get("results") or []):
                created_markers.append({"take": pm["take"], "bar": pm["bar"], "result": res})
        except Exception as exc:
            created_markers.append({"error": str(exc)})
        out["created_markers"] = created_markers
    return out