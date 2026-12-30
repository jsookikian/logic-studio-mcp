"""Stable track targets: inspect_session and target_ref resolution.

A track index is an ordinal, not an identity. inspect_session returns each
track with a target_ref that records its index, name, occurrence among tracks
with the same name, and a channel-strip fingerprint (plugin chain). Mutating
tools accept target_ref or an expected_name guard (see outcome.py).

target_ref format: trk1:<index>:<occurrence>:<fingerprint>:<urlencoded name>
"""
from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import quote, unquote

from .outcome import Refusal

PREFIX = "trk1"


def strip_fingerprint(track: dict[str, Any]) -> str:
    plugins = track.get("plugins") or []
    raw = "|".join(str(p) for p in plugins)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


def make_ref(index: int, name: str, occurrence: int, fingerprint: str) -> str:
    return f"{PREFIX}:{int(index)}:{int(occurrence)}:{fingerprint}:{quote(str(name), safe='')}"


def parse_ref(ref: str) -> dict[str, Any]:
    if not isinstance(ref, str):
        raise Refusal("invalid_target_ref", "target_ref must be a string from inspect_session.")
    parts = ref.split(":", 4)
    if len(parts) != 5 or parts[0] != PREFIX:
        raise Refusal("invalid_target_ref", f"Malformed target_ref {ref!r}; use a target_ref from inspect_session.")
    try:
        index = int(parts[1])
        occ = int(parts[2])
    except ValueError:
        raise Refusal("invalid_target_ref", f"Malformed target_ref {ref!r}.")
    return {"index": index, "occurrence": occ, "fingerprint": parts[3], "name": unquote(parts[4])}


def annotate_tracks(tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for t in tracks:
        n = str(t.get("name") or "")
        counts[n] = counts.get(n, 0) + 1
    seen: dict[str, int] = {}
    out = []
    for i, t in enumerate(tracks, 1):
        idx = i  # position in the current track list; a stored index may be stale
        name = str(t.get("name") or "")
        seen[name] = seen.get(name, 0) + 1
        fp = strip_fingerprint(t)
        row = dict(t)
        row.update({
            "index": idx,
            "name": name,
            "occurrence": seen[name],
            "name_unique": counts[name] == 1,
            "strip_fingerprint": fp,
            "target_ref": make_ref(idx, name, seen[name], fp),
        })
        out.append(row)
    return out


def read_tracks() -> list[dict[str, Any]]:
    from .regions import list_tracks_and_regions

    data = list_tracks_and_regions()
    return annotate_tracks(list(data.get("tracks") or []))


def resolve_ref(ref: str, tracks: list[dict[str, Any]]) -> dict[str, Any]:
    """Resolve a target_ref against a fresh track list. Fails closed."""
    parsed = parse_ref(ref)
    rows = tracks if tracks and "target_ref" in tracks[0] else annotate_tracks(tracks)
    name = parsed["name"]
    same_name = [r for r in rows if r["name"] == name]
    if not same_name:
        raise Refusal("target_not_found", f"No track named {name!r} exists now; re-run inspect_session.",
                      retry_safe=False)
    at_index = [r for r in rows if r["index"] == parsed["index"]]
    moved = False
    if (at_index and at_index[0]["name"] == name and at_index[0]["occurrence"] == parsed["occurrence"]
            and at_index[0]["strip_fingerprint"] == parsed["fingerprint"]):
        chosen = at_index[0]
    elif len(same_name) == 1:
        chosen = same_name[0]
        moved = True
    else:
        by_fp = [r for r in same_name if r["strip_fingerprint"] == parsed["fingerprint"]]
        by_occ = [r for r in same_name if r["occurrence"] == parsed["occurrence"]]
        if len(by_fp) == 1:
            chosen = by_fp[0]
            moved = True
        elif len(by_occ) == 1 and parsed["fingerprint"] == by_occ[0]["strip_fingerprint"]:
            chosen = by_occ[0]
            moved = True
        else:
            raise Refusal(
                "ambiguous_target",
                f"target_ref for {name!r} no longer matches one track (index shifted and the name is not unique).",
                retry_safe=False,
                candidates=[r["index"] for r in same_name],
            )
    return {
        "target_ref": chosen["target_ref"],
        "requested_ref": ref,
        "index": chosen["index"],
        "name": chosen["name"],
        "occurrence": chosen["occurrence"],
        "name_unique": chosen["name_unique"],
        "strip_fingerprint": chosen["strip_fingerprint"],
        "moved_since_ref": moved,
        "kind": "track",
    }


def check_expected_name(current: Any, expected_name: Any, tracks: list[dict[str, Any]]) -> dict[str, Any]:
    rows = tracks if tracks and "target_ref" in tracks[0] else annotate_tracks(tracks)
    if current in (None, ""):
        raise Refusal("invalid_params", "expected_name needs the track name argument to be given as well.")
    cur = str(current)
    if cur != str(expected_name):
        raise Refusal("target_identity_mismatch",
                      f"Track argument {cur!r} does not equal expected_name {expected_name!r}.", retry_safe=True)
    matches = [r for r in rows if r["name"] == cur]
    if not matches:
        matches = [r for r in rows if r["name"].lower() == cur.lower()]
    if not matches:
        raise Refusal("target_not_found", f"No track named {cur!r}.", retry_safe=False)
    if len(matches) > 1:
        raise Refusal("ambiguous_target", f"{len(matches)} tracks are named {cur!r}; use target_ref.",
                      retry_safe=False, ambiguous_track_indices=[r["index"] for r in matches])
    m = matches[0]
    return {"target_ref": m["target_ref"], "index": m["index"], "name": m["name"],
            "name_unique": True, "guard": "expected_name", "kind": "track"}


def read_mcu_bank() -> list[dict[str, Any]]:
    from . import server

    st = server._mcu.get_mixer_state(wait_s=0.6)
    return list(st.get("channels") or [])


def _lcd_matches(full: str, lcd: str) -> bool:
    a = "".join(ch for ch in full.lower() if ch.isalnum())
    b = "".join(ch for ch in lcd.lower() if ch.isalnum())
    if not b:
        return False
    if a == b:
        return True
    # Logic abbreviates long names on the MCU LCD; accept an ordered subsequence
    # only when it starts with the same character.
    if a[:1] != b[:1]:
        return False
    it = iter(a)
    return all(c in it for c in b)


def mcu_channel_for_track(resolved: dict[str, Any], tracks: list[dict[str, Any]], bank: list[dict[str, Any]]) -> int:
    name = resolved["name"]
    hits = [c for c in bank if _lcd_matches(name, str(c.get("name") or ""))]
    if not hits:
        raise Refusal("target_not_visible",
                      f"Track {name!r} is not on the current MCU bank; bank to it first.", retry_safe=True)
    if len(hits) > 1 or not resolved.get("name_unique", True):
        raise Refusal("ambiguous_target", f"Track {name!r} cannot be matched uniquely on the MCU bank.",
                      retry_safe=False)
    return int(hits[0]["channel"])


def check_mcu_expected_name(channel: Any, expected_name: Any, bank: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        ch = int(channel)
    except (TypeError, ValueError):
        raise Refusal("invalid_params", "channel must be 1..8 when expected_name is used.")
    row = next((c for c in bank if int(c.get("channel", -1)) == ch), None)
    if row is None:
        raise Refusal("target_not_found", f"MCU channel {ch} is not available.", retry_safe=False)
    lcd = str(row.get("name") or "")
    if not _lcd_matches(str(expected_name), lcd):
        raise Refusal("target_identity_mismatch",
                      f"MCU channel {ch} shows {lcd!r}, not {expected_name!r}; the bank may have shifted.",
                      retry_safe=False)
    return {"kind": "mcu_channel", "mcu_channel": ch, "lcd_name": lcd, "expected_name": expected_name,
            "guard": "expected_name"}


def inspect_session(include_markers: bool = True) -> dict[str, Any]:
    """Read the open session: project, tracks with stable target_refs, MCU bank, markers."""
    from . import outcome

    out: dict[str, Any] = {"read_only": True}
    try:
        from .save import get_open_project

        out["project"] = get_open_project(timeout_s=3.0)
    except Exception as exc:
        out["project"] = {"error": str(exc)}
    tracks_ok = False
    try:
        from .regions import list_tracks_and_regions

        data = list_tracks_and_regions()
        tracks = annotate_tracks(list(data.get("tracks") or []))
        out["tracks"] = tracks
        out["track_count"] = len(tracks)
        out["project_metadata"] = data.get("project")
        out["playhead"] = data.get("playhead")
        tracks_ok = True
    except Exception as exc:
        out["tracks"] = []
        out["tracks_error"] = str(exc)
    try:
        bank = read_mcu_bank()
        out["mcu_bank"] = [{"channel": c.get("channel"), "lcd_name": c.get("name"), "mute": c.get("mute"),
                            "solo": c.get("solo"), "selected": c.get("selected")} for c in bank]
    except Exception as exc:
        out["mcu_bank_error"] = str(exc)
    if include_markers:
        try:
            from .markers import list_markers

            out["markers"] = list_markers()
        except Exception as exc:
            out["markers_error"] = str(exc)
    out["duplicate_track_names"] = sorted({t["name"] for t in out.get("tracks", []) if not t.get("name_unique", True)})
    out["target_ref_format"] = f"{PREFIX}:<index>:<occurrence>:<strip_fingerprint>:<urlencoded name>"
    if tracks_ok and outcome.guard_status().get("unknown"):
        outcome.clear_state_unknown("inspect_session")
    out["session_guard"] = outcome.guard_status()
    return out
