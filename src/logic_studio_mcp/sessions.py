"""Multi-tune rehearsal detection and sequential batch bouncing + musical live-band mix comparison."""
from __future__ import annotations

import math
import plistlib
import re
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

import AppKit
import ApplicationServices as AS
import numpy as np

from .analyze import analyze_mix
from .bounce import bounce_section

TAKE_RE = re.compile(r"^(.*)#(\d+)\.wav$", re.IGNORECASE)


def resolve_active_project_path(project_path: str | None = None) -> Path:
    """Resolve explicit project_path or auto-detect the open Logic Pro .logicx bundle in ~/Music/Logic/."""
    if project_path:
        p = Path(project_path).expanduser()
        if p.exists():
            return p
        raise FileNotFoundError(f"Project bundle not found: {p}")

    try:
        from .save import get_open_project
        info = get_open_project(timeout_s=2.5)
        if info.get("project_path"):
            p = Path(info["project_path"]).expanduser()
            if p.exists():
                return p
    except Exception:
        pass

    logic_dir = Path.home() / "Music" / "Logic"
    candidates = sorted(logic_dir.glob("*.logicx"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError(f"No .logicx projects found in {logic_dir}")

    try:
        from .logic_app import find_running_logic_app
        _a = find_running_logic_app()
        apps = [_a] if _a is not None else []
        if apps:
            app_el = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
            try:
                AS.AXUIElementSetMessagingTimeout(app_el, 2.5)
            except Exception:
                pass
            err, wins = AS.AXUIElementCopyAttributeValue(app_el, "AXWindows", None)
            if err == 0 and wins:
                for w in wins:
                    e2, sr = AS.AXUIElementCopyAttributeValue(w, "AXSubrole", None)
                    if e2 == 0 and sr == "AXStandardWindow":
                        e3, title = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
                        if e3 == 0 and title:
                            norm_title = str(title).replace("/", ":").lower()
                            for c in candidates:
                                if c.stem.lower() in norm_title:
                                    return c
    except Exception:
        pass

    return candidates[0]


def _read_wav_rms_envelope(path: Path, frame_sec: float = 0.5) -> tuple[np.ndarray, float, float, int]:
    """Stream a WAV file in chunks and compute per-frame RMS (linear) + overall peak dBFS, using minimal RAM.

    Falls back to macOS afconvert (LEI16 RIFF WAV) for RF64, float WAV, CAF, or AIFF files that stdlib wave cannot parse.
    """
    import os as _os, subprocess as _sp, tempfile as _tf
    tmp_wav: Path | None = None
    open_path = path
    try:
        with wave.open(str(open_path), "rb"):
            pass
    except wave.Error:
        fd, tmp_name = _tf.mkstemp(suffix=".wav", prefix="lsm_detect_")
        _os.close(fd)
        tmp_wav = Path(tmp_name)
        proc = _sp.run(
            ["afconvert", "-f", "WAVE", "-d", "LEI16", str(path), str(tmp_wav)],
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            tmp_wav.unlink(missing_ok=True)
            raise
        open_path = tmp_wav
    try:
        return _read_wav_rms_envelope_riff(open_path, frame_sec=frame_sec)
    finally:
        if tmp_wav is not None:
            tmp_wav.unlink(missing_ok=True)


def _read_wav_rms_envelope_riff(path: Path, frame_sec: float = 0.5) -> tuple[np.ndarray, float, float, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n_frames = wf.getnframes()
        duration_s = n_frames / sr if sr else 0.0

        hop = max(1, int(round(frame_sec * sr)))
        chunk_frames = hop * 20
        rms_list: list[float] = []
        peak_lin = 0.0

        while True:
            raw = wf.readframes(chunk_frames)
            if not raw:
                break
            if sw == 2:
                arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            elif sw == 3:
                b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
                u = (
                    b[:, 0].astype(np.int32)
                    | (b[:, 1].astype(np.int32) << 8)
                    | (b[:, 2].astype(np.int32) << 16)
                )
                u = np.where(u >= 0x800000, u - 0x1000000, u)
                arr = u.astype(np.float32) / 8388608.0
            elif sw == 4:
                arr = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
            else:
                break

            arr = arr.reshape(-1, ch)
            mono = np.mean(arr, axis=1) if ch > 1 else arr[:, 0]

            c_peak = float(np.max(np.abs(mono))) if mono.size else 0.0
            if c_peak > peak_lin:
                peak_lin = c_peak

            n_blocks = mono.size // hop
            if n_blocks > 0:
                trimmed = mono[: n_blocks * hop].reshape(n_blocks, hop)
                rms_blocks = np.sqrt(np.mean(trimmed * trimmed, axis=1))
                rms_list.extend(rms_blocks.tolist())

        peak_db = round(20.0 * math.log10(peak_lin), 2) if peak_lin > 0 else -120.0
        return np.array(rms_list, dtype=np.float32), duration_s, peak_db, sr


def _match_reference_stem(files: list[Path], query: str) -> Path | None:
    """Match a user-selected audio file by filename, full stem, name without take number, or substring."""
    q = query.strip().lower()
    if not q:
        return None
    for f in files:
        m = TAKE_RE.match(f.name)
        names = {f.name.lower(), f.stem.lower()}
        if m:
            names.add(m.group(1).strip().lower())
        if q in names:
            return f
    return next((f for f in files if q in f.name.lower()), None)


def _auto_rank_stems(files: list[Path]) -> list[Path]:
    """Rank audio files by whether they contain sound, then duration, then loudness, regardless of name."""
    from .track_mapping import fast_wav_rms_envelope_10hz

    ranked: list[tuple[tuple[int, float, float], int, Path]] = []
    for i, f in enumerate(files):
        try:
            env, dur = fast_wav_rms_envelope_10hz(f, hz=10.0)
            rms = float(np.sqrt(np.mean(env.astype(np.float64) ** 2))) if env.size else 0.0
            score = (1 if rms > 1e-7 else 0, round(float(dur), 1), rms)
        except Exception:
            score = (-1, 0.0, float(f.stat().st_size))
        ranked.append((score, i, f))
    ranked.sort(key=lambda x: (-x[0][0], -x[0][1], -x[0][2], x[1]))
    return [f for _, _, f in ranked]


def detect_tunes(
    project_path: str | None = None,
    silence_thresh_db: float = -45.0,
    min_silence_sec: float = 8.0,
    min_tune_sec: float = 45.0,
    bpm: float | None = None,
    reference_stems: list[str] | None = None,
    max_stems: int = 3,
) -> dict[str, Any]:
    """Scan a .logicx project's Media/Audio Files to detect distinct tunes/takes separated by silence.

    reference_stems optionally names the audio files to use (track name without take number works).
    Otherwise auto-picks up to max_stems non-silent files per take, preferring the longest, then the loudest.
    """
    if isinstance(reference_stems, str):
        raise ValueError("reference_stems must be a list of names, not a string.")
    if reference_stems is not None and (not reference_stems or any(not str(q).strip() for q in reference_stems)):
        raise ValueError("reference_stems must contain at least one non-empty name.")
    if max_stems < 1:
        raise ValueError("max_stems must be at least 1.")
    proj = resolve_active_project_path(project_path)
    audio_dir = proj / "Media" / "Audio Files"
    if not audio_dir.is_dir():
        raise FileNotFoundError(f"Audio Files directory not found inside {proj}")

    meta_path = proj / "Alternatives" / "000" / "MetaData.plist"
    detected_bpm: float | None = None
    sample_rate = 48000
    sig_num = 4
    unused_names: set[str] = set()

    if meta_path.is_file():
        meta = plistlib.loads(meta_path.read_bytes())
        if meta.get("BeatsPerMinute"):
            detected_bpm = float(meta["BeatsPerMinute"])
        if meta.get("SampleRate"):
            sample_rate = int(meta["SampleRate"])
        if meta.get("SongSignatureNumerator"):
            sig_num = int(meta["SongSignatureNumerator"])
        for u in meta.get("UnusedAudioFiles") or []:
            unused_names.add(Path(str(u)).name)

    if bpm is not None:
        eff_bpm = float(bpm)
        bpm_source = "user_specified"
    elif detected_bpm is not None:
        eff_bpm = detected_bpm
        bpm_source = "detected_from_MetaData.plist"
    else:
        eff_bpm = 120.0
        bpm_source = "assumed_default_120"

    sec_per_bar = (60.0 / eff_bpm) * sig_num

    takes: dict[str, list[Path]] = {}
    for p in sorted(audio_dir.glob("*.wav")):
        if p.name.startswith("._"):
            continue
        if p.name in unused_names:
            continue
        m = TAKE_RE.match(p.name)
        take_id = f"#{m.group(2)}" if m else p.stem
        takes.setdefault(take_id, []).append(p)

    if reference_stems is not None:
        all_files = [f for fs in takes.values() for f in fs]
        missing = [q for q in reference_stems if _match_reference_stem(all_files, q) is None]
        if missing:
            raise ValueError(f"No audio files match reference_stems: {missing}")

    frame_sec = 0.5
    thresh_lin = 10.0 ** (silence_thresh_db / 20.0)
    min_sil_frames = max(1, int(round(min_silence_sec / frame_sec)))
    min_tune_frames = max(1, int(round(min_tune_sec / frame_sec)))

    detected: list[dict[str, Any]] = []
    takes_scanned = 0
    skipped_short = 0

    for take_id in sorted(takes.keys()):
        files = takes[take_id]
        max_size = max(f.stat().st_size for f in files)
        if max_size < int(min_tune_sec * 100_000):
            skipped_short += 1
            continue

        takes_scanned += 1
        chosen: list[Path] = []
        if reference_stems is not None:
            for q in reference_stems:
                match = _match_reference_stem(files, q)
                if match is not None and match not in chosen:
                    chosen.append(match)
        else:
            chosen = _auto_rank_stems(files)[:max_stems]
        if not chosen:
            continue

        envelopes: list[np.ndarray] = []
        durations: list[float] = []
        peaks: list[float] = []
        for f in chosen:
            env, dur, pk, _ = _read_wav_rms_envelope(f, frame_sec=frame_sec)
            if env.size > 0:
                envelopes.append(env)
                durations.append(dur)
                peaks.append(pk)
        if not envelopes:
            continue

        span_len = max(e.size for e in envelopes)
        combined = np.zeros(span_len, dtype=np.float32)
        for e in envelopes:
            combined[: e.size] = np.maximum(combined[: e.size], e)
        active = combined >= thresh_lin

        n = active.size
        segments: list[tuple[int, int]] = []
        i = 0
        while i < n:
            if not active[i]:
                i += 1
                continue
            start = i
            end = i
            while i < n:
                if active[i]:
                    end = i + 1
                    i += 1
                else:
                    sil_start = i
                    while i < n and not active[i]:
                        i += 1
                    if (i - sil_start) >= min_sil_frames:
                        break
            if (end - start) >= min_tune_frames:
                segments.append((start, end))

        mtime_str = datetime.fromtimestamp(chosen[0].stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        for seg_idx, (s_fr, e_fr) in enumerate(segments, 1):
            start_s = round(s_fr * frame_sec, 1)
            end_s = round(e_fr * frame_sec, 1)
            dur_s = round(end_s - start_s, 1)
            seg_rms = float(np.sqrt(np.mean(combined[s_fr:e_fr] ** 2)))
            seg_rms_db = round(20.0 * math.log10(seg_rms), 2) if seg_rms > 0 else -120.0
            est_bars = round(dur_s / sec_per_bar, 1)
            detected.append(
                {
                    "index": len(detected) + 1,
                    "take_id": take_id,
                    "segment_in_take": seg_idx,
                    "recorded_at": mtime_str,
                    "take_duration_sec": round(max(durations), 1),
                    "start_sec_in_take": start_s,
                    "end_sec_in_take": end_s,
                    "duration_sec": dur_s,
                    "estimated_bars": est_bars,
                    "estimated_bar_range_in_take": [
                        int(round(start_s / sec_per_bar)) + 1,
                        int(round(end_s / sec_per_bar)) + 1,
                    ],
                    "rms_dbfs": seg_rms_db,
                    "take_peak_dbfs": round(max(peaks), 2),
                    "stem_count_in_take": len(files),
                    "scanned_stems": [f.name for f in chosen],
                }
            )

    return {
        "project_path": str(proj),
        "bpm": eff_bpm,
        "bpm_source": bpm_source,
        "time_signature": f"{sig_num}/4",
        "sample_rate": sample_rate,
        "silence_thresh_db": silence_thresh_db,
        "min_silence_sec": min_silence_sec,
        "min_tune_sec": min_tune_sec,
        "takes_total": len(takes),
        "takes_scanned": takes_scanned,
        "takes_skipped_short": skipped_short,
        "tunes_found": len(detected),
        "tunes": detected,
    }


def _sanitize_name(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("_")
    return s or "tune"


def _normalize_opt(val: str) -> str:
    v = val.strip().lower()
    if v in ("off", "none", "false", "0"):
        return "Off"
    if v in ("on", "true", "1"):
        return "On"
    if "overload" in v:
        return "Overload Protection Only"
    return val


def _batch_bounce_state_check(expected_project: str | None, *, allow_solo: bool = False) -> dict[str, Any]:
    """Verify Logic state before each range in a batch bounce (open project, dialogs, solos, transport)."""
    from .bounce import find_soloed_tracks
    from .plugins import _get_logic_app
    from .dialogs import find_blocking_dialogs, format_blocking_dialog
    from .preconditions import ensure_transport_stopped_or_raise
    from .save import get_open_project

    pinfo = get_open_project(timeout_s=2.0)
    if not isinstance(pinfo, dict) or pinfo.get("running") is False:
        raise RuntimeError("Batch bounce aborted: Logic Pro is not running.")
    if pinfo.get("open") is False:
        raise RuntimeError("Batch bounce aborted: no Logic Pro project is open.")
    cur_proj = pinfo.get("project_path") or pinfo.get("title")
    if expected_project and cur_proj and str(cur_proj) != str(expected_project):
        raise RuntimeError(
            f"Batch bounce aborted: open project changed from {expected_project!r} to {cur_proj!r}."
        )
    dlgs = find_blocking_dialogs()
    if dlgs:
        raise RuntimeError(f"Batch bounce aborted: blocking dialog open ({format_blocking_dialog(dlgs[0])}).")
    _, app_el = _get_logic_app(activate=False)
    stopped = ensure_transport_stopped_or_raise(app_el)
    soloed = find_soloed_tracks(app_el)
    if soloed and not allow_solo:
        raise ValueError(
            f"Batch bounce aborted: soloed track(s) detected: {soloed}. Unsolo them or pass allow_solo=True."
        )
    return {"project": cur_proj, "soloed_tracks": soloed, "stopped_playback": stopped}


def batch_bounce(
    tunes: list[dict[str, Any]],
    output_dir: str,
    format: str = "wav",
    mp3: bool = False,
    normalize: str = "off",
    include_tail: bool = False,
    analyze: bool = True,
    allow_solo: bool = False,
) -> dict[str, Any]:
    """Sequentially bounce multiple named bar sections with a state check before each one."""
    if not tunes:
        raise ValueError("tunes list cannot be empty")

    out_dir = Path(output_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt = format.lower().lstrip(".")
    norm = _normalize_opt(normalize)

    initial_proj: str | None = None
    try:
        from .save import get_open_project
        _p0 = get_open_project(timeout_s=2.0)
        if isinstance(_p0, dict):
            initial_proj = _p0.get("project_path") or _p0.get("title")
    except Exception:
        initial_proj = None

    results: list[dict[str, Any]] = []
    for idx, t in enumerate(tunes, 1):
        name = str(t["name"])
        start_bar = int(t["start_bar"])
        end_bar = int(t["end_bar"])
        start_beat = int(t.get("start_beat", 1))
        end_beat = int(t.get("end_beat", 1))

        state_chk = _batch_bounce_state_check(initial_proj, allow_solo=allow_solo)
        if initial_proj is None and state_chk.get("project"):
            initial_proj = str(state_chk["project"])

        stem = f"{idx:02d}_{_sanitize_name(name)}"
        out_file = out_dir / f"{stem}.{fmt}"

        b_res = bounce_section(
            start_bar=start_bar,
            end_bar=end_bar,
            output_path=str(out_file),
            file_format=fmt,
            mode="Offline",
            normalize=norm,
            include_audio_tail=include_tail,
            start_beat=start_beat,
            end_beat=end_beat,
            allow_solo=allow_solo,
        )

        mp3_path = None
        if mp3 and fmt != "mp3":
            mp3_file = out_dir / f"{stem}.mp3"
            mp3_res = bounce_section(
                start_bar=start_bar,
                end_bar=end_bar,
                output_path=str(mp3_file),
                file_format="mp3",
                mode="Offline",
                normalize=norm,
                include_audio_tail=include_tail,
                start_beat=start_beat,
                end_beat=end_beat,
            )
            mp3_path = mp3_res["path"]

        analysis = None
        if analyze and fmt == "wav":
            analysis = analyze_mix(b_res["path"])

        results.append(
            {
                "index": idx,
                "name": name,
                "state_check": state_chk,
                "bounce": b_res,
                "mp3_path": mp3_path,
                "analysis": analysis,
            }
        )

    comparison: dict[str, Any] | None = None
    analyzed = [r for r in results if r["analysis"] is not None]
    if analyzed:
        rows = []
        for r in analyzed:
            a = r["analysis"]
            tb = a["tonal_balance"]
            sub = tb["sub"]["relative_db"]
            bass = tb["bass"]["relative_db"]
            mud = tb["low_mid_mud"]["relative_db"]
            mids = tb["mids"]["relative_db"]
            voc = tb["upper_mid_vocal"]["relative_db"]
            pres = tb["presence_harsh"]["relative_db"]
            rows.append(
                {
                    "name": r["name"],
                    "path": r["bounce"]["path"],
                    "duration_s": a["duration_s"],
                    "integrated_lufs": a["integrated_lufs"],
                    "max_short_term_lufs": a["max_short_term_lufs"],
                    "true_peak_dbtp": a["true_peak_dbtp"],
                    "crest_factor_db": a["crest_factor_db"],
                    "stereo_correlation": a["stereo"]["correlation"],
                    "side_minus_mid_db": a["stereo"]["side_minus_mid_db"],
                    "sub_minus_bass_db": round(sub - bass, 2),
                    "bass_rel_db": bass,
                    "low_mid_mud_rel_db": mud,
                    "mids_rel_db": mids,
                    "upper_mid_rel_db": voc,
                    "vocal_rel_db": voc,  # deprecated compatibility key
                    "presence_rel_db": pres,
                    "upper_mid_minus_mud_db": round(voc - mud, 2),
                    "vocal_minus_mud_db": round(voc - mud, 2),  # deprecated compatibility key
                    "flags": a["flags"],
                }
            )
        loudest = max(rows, key=lambda x: x["integrated_lufs"])
        quietest = min(rows, key=lambda x: x["integrated_lufs"])
        hottest = max(rows, key=lambda x: x["true_peak_dbtp"])
        muddiest = max(rows, key=lambda x: x["low_mid_mud_rel_db"])
        clearest_vocal = max(rows, key=lambda x: x["vocal_minus_mud_db"])
        widest = min(rows, key=lambda x: x["stereo_correlation"])
        most_dynamic = max(rows, key=lambda x: x["crest_factor_db"])

        lufs_spread = round(loudest["integrated_lufs"] - quietest["integrated_lufs"], 2)
        mud_spread = round(max(x["low_mid_mud_rel_db"] for x in rows) - min(x["low_mid_mud_rel_db"] for x in rows), 2)
        voc_spread = round(max(x["vocal_rel_db"] for x in rows) - min(x["vocal_rel_db"] for x in rows), 2)
        bass_spread = round(max(x["bass_rel_db"] for x in rows) - min(x["bass_rel_db"] for x in rows), 2)

        consistency_notes: list[str] = []
        if len(rows) >= 2:
            if lufs_spread > 2.0:
                consistency_notes.append(
                    f"Song-to-song loudness jump ({lufs_spread:.1f} LU): '{loudest['name']}' ({loudest['integrated_lufs']} LUFS) vs '{quietest['name']}' ({quietest['integrated_lufs']} LUFS) — trim/automate bus or clip gain so the rehearsal flows evenly."
                )
            else:
                consistency_notes.append(
                    f"Cohesive song-to-song loudness (within {lufs_spread:.1f} LU across bounced sections)."
                )
            if mud_spread > 2.0:
                consistency_notes.append(
                    f"Low-mid shift ({mud_spread:.1f} dB spread in 120-350 Hz): '{muddiest['name']}' carries more low-mid weight — consider a dynamic EQ dip around 180-300 Hz on the sources contributing most in that range."
                )
            if voc_spread > 2.0:
                consistency_notes.append(
                    f"Upper-mid presence shifts ({voc_spread:.1f} dB spread in 1-3.5 kHz): '{clearest_vocal['name']}' cuts through cleanest (upper-mid vs low-mid {clearest_vocal['vocal_minus_mud_db']:+.1f} dB)."
                )
            if bass_spread > 2.5:
                consistency_notes.append(
                    f"Low-end foundation varies ({bass_spread:.1f} dB spread in 60-120 Hz) — check low-frequency level consistency between tunes."
                )

        comparison = {
            "summary_rows": rows,
            "highlights": {
                "loudest_tune": f"{loudest['name']} ({loudest['integrated_lufs']} LUFS)",
                "quietest_tune": f"{quietest['name']} ({quietest['integrated_lufs']} LUFS)",
                "lufs_spread_db": lufs_spread,
                "hottest_peak_tune": f"{hottest['name']} ({hottest['true_peak_dbtp']} dBTP)",
                "muddiest_tune": f"{muddiest['name']} (120-350 Hz at {muddiest['low_mid_mud_rel_db']:+.2f} dB rel)",
                "clearest_upper_mid_cut": f"{clearest_vocal['name']} (1-3.5 kHz vs 120-350 Hz: {clearest_vocal['vocal_minus_mud_db']:+.2f} dB)",
                "clearest_vocal_cut": f"{clearest_vocal['name']} (1-3.5 kHz vs 120-350 Hz: {clearest_vocal['vocal_minus_mud_db']:+.2f} dB)",
                "widest_stereo": f"{widest['name']} (corr {widest['stereo_correlation']}, Side-Mid {widest['side_minus_mid_db']} dB)",
                "most_dynamic_tune": f"{most_dynamic['name']} ({most_dynamic['crest_factor_db']} dB crest)",
            },
            "consistency_notes": consistency_notes,
        }

    return {
        "output_dir": str(out_dir),
        "count": len(results),
        "results": results,
        "comparison": comparison,
    }

