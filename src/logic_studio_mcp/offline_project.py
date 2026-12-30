"""Read-only offline inspection of a saved Logic Pro .logicx package.

Reads only the plist metadata and directory layout. Never writes, never opens
Logic. The binary ProjectData file is not parsed: track names, regions, MIDI,
automation, markers and plugin settings live there in an undocumented format.
"""
from __future__ import annotations

import datetime as _dt
import plistlib
import wave
from pathlib import Path
from typing import Any

AUDIO_EXTS = {".wav", ".aif", ".aiff", ".caf", ".mp3", ".m4a", ".sd2"}

PARSEABLE = [
    "Project tempo (BeatsPerMinute), sample rate, time signature, key and mode from Alternatives/*/MetaData.plist",
    "Track count as saved (NumberOfTracks)",
    "Referenced and unused audio file paths from MetaData.plist",
    "Audio files on disk under Media/ and Audio/, with WAV duration/channels/sample rate when readable",
    "Alternatives and their names (Resources/ProjectInformation.plist VariantNames)",
    "Project file backups and autosaves (names, sizes, modification times)",
    "Last saved Logic version (LastSavedFrom)",
]
NOT_PARSEABLE = [
    "Track names, order, colors, routing: stored in binary ProjectData (not parsed)",
    "Regions, takes, MIDI notes, automation, markers, tempo changes: binary ProjectData (not parsed)",
    "Plugin chains and plugin settings: binary ProjectData (not parsed)",
    "Unsaved changes: only exist inside the running Logic",
]


def _plist(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as fh:
            data = plistlib.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _mtime(path: Path) -> str | None:
    try:
        return _dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    except OSError:
        return None


def _wav_info(path: Path) -> dict[str, Any]:
    try:
        with wave.open(str(path), "rb") as w:
            frames = w.getnframes()
            rate = w.getframerate()
            return {
                "duration_sec": round(frames / rate, 3) if rate else None,
                "sample_rate": rate,
                "channels": w.getnchannels(),
                "sample_width_bits": w.getsampwidth() * 8,
            }
    except Exception:
        return {}


def _audio_entry(path_str: str, bundle: Path) -> dict[str, Any]:
    p = Path(path_str)
    resolved = p if p.is_absolute() else bundle / "Media" / p
    if not resolved.exists() and not p.is_absolute():
        alt = bundle / p
        if alt.exists():
            resolved = alt
    entry: dict[str, Any] = {
        "path": path_str,
        "name": Path(path_str).name,
        "external": p.is_absolute() and bundle not in resolved.parents,
        "exists": resolved.exists(),
    }
    if resolved.exists():
        try:
            entry["size_bytes"] = resolved.stat().st_size
        except OSError:
            pass
        if resolved.suffix.lower() == ".wav":
            entry.update(_wav_info(resolved))
    return entry


def _variant_name(variant_names: Any, aid: str) -> str | None:
    if not isinstance(variant_names, dict) or not aid.isdigit():
        return None
    name = variant_names.get(str(int(aid)), variant_names.get(aid))
    if name == "{PROJECT_NAME}":
        return None
    return name


def offline_read_project(path: str, alternative: str | None = None) -> dict[str, Any]:
    """Inspect a saved .logicx package on disk without opening Logic. Read-only."""
    bundle = Path(path).expanduser()
    if bundle.suffix != ".logicx" and bundle.is_dir() and (bundle / "Alternatives").is_dir():
        pass
    if not bundle.exists():
        return {"ok": False, "error": f"Project not found: {bundle}", "read_only": True}
    if not bundle.is_dir():
        return {"ok": False, "error": f"Not a .logicx package directory: {bundle}", "read_only": True}

    info = _plist(bundle / "Resources" / "ProjectInformation.plist") or {}
    variant_names = info.get("VariantNamesV2") or info.get("VariantNames") or {}
    alt_root = bundle / "Alternatives"
    alt_ids = sorted(d.name for d in alt_root.iterdir() if d.is_dir()) if alt_root.is_dir() else []
    chosen = alternative if alternative in alt_ids else (alt_ids[0] if alt_ids else None)

    alternatives = []
    for aid in alt_ids:
        adir = alt_root / aid
        backups_dir = adir / "Project File Backups"
        backups = []
        if backups_dir.is_dir():
            for b in sorted(backups_dir.iterdir()):
                if b.is_dir() or b.is_file():
                    backups.append({"name": b.name, "modified": _mtime(b),
                                    "size_bytes": sum(f.stat().st_size for f in b.rglob("*") if f.is_file()) if b.is_dir() else b.stat().st_size})
        autosave_dir = adir / "Autosave"
        autosaves = []
        if autosave_dir.is_dir():
            for a in sorted(autosave_dir.iterdir()):
                if a.name.startswith("."):
                    continue
                autosaves.append({"name": a.name, "modified": _mtime(a), "size_bytes": a.stat().st_size})
        alternatives.append({
            "id": aid,
            "name": _variant_name(variant_names, aid),
            "has_project_data": (adir / "ProjectData").is_file(),
            "project_data_bytes": (adir / "ProjectData").stat().st_size if (adir / "ProjectData").is_file() else None,
            "backups": backups,
            "autosaves": autosaves,
        })

    meta: dict[str, Any] = {}
    if chosen is not None:
        meta = _plist(alt_root / chosen / "MetaData.plist") or {}

    audio_refs = [_audio_entry(str(p), bundle) for p in (meta.get("AudioFiles") or [])]
    unused_refs = [_audio_entry(str(p), bundle) for p in (meta.get("UnusedAudioFiles") or [])]
    on_disk = []
    for sub in ("Media", "Audio", "Audio Files"):
        root = bundle / sub
        if root.is_dir():
            for f in sorted(root.rglob("*")):
                if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                    e = {"path": str(f.relative_to(bundle)), "name": f.name, "size_bytes": f.stat().st_size}
                    if f.suffix.lower() == ".wav":
                        e.update(_wav_info(f))
                    on_disk.append(e)

    num = meta.get("SongSignatureNumerator")
    den = meta.get("SongSignatureDenominator")
    return {
        "ok": True,
        "read_only": True,
        "path": str(bundle),
        "name": bundle.stem,
        "last_saved_from": info.get("LastSavedFrom"),
        "bundle_version": info.get("BundleVersion"),
        "alternative_read": chosen,
        "alternatives": alternatives,
        "alternative_count": len(alternatives),
        "tempo_bpm": meta.get("BeatsPerMinute"),
        "sample_rate": meta.get("SampleRate"),
        "time_signature": f"{num}/{den}" if num and den else None,
        "key": meta.get("SongKey"),
        "key_mode": meta.get("SongGenderKey"),
        "track_count": meta.get("NumberOfTracks"),
        "audio_files": audio_refs,
        "audio_file_count": len(audio_refs),
        "unused_audio_files": unused_refs,
        "audio_files_on_disk": on_disk,
        "missing_audio_files": [a["path"] for a in audio_refs if not a["exists"]],
        "parseable": PARSEABLE,
        "not_parseable": NOT_PARSEABLE,
    }
