"""Track management tools for Logic Pro 11.2.2, zero keystrokes. Not yet live-verified.

Tools (all state-changing ones default to a dry run and apply only with confirm=True):
- select_tracks(tracks): select one or more arrange tracks by name (AXSelectedChildren).
- duplicate_track(track, mode='settings'|'settings_and_content'|'same_instrument', new_name=None, confirm=False)
- delete_tracks(tracks, confirm=False, force=False): confirm-gated wrapper around delete_track.
- move_track(track, to_index=None, before=None, after=None, confirm=False): reorder by Quartz drag.
- set_track_hidden(tracks, hidden, confirm=False), list_hidden_tracks()
- set_record_enable(track, enabled, confirm=False), set_input_monitoring(track, enabled, confirm=False)
- create_tracks(track_type, count=1, channel_format=None, input=None, output=None, names=None,
  bus=None, ascending_inputs=False, confirm=False): New Tracks dialog for audio, software
  instrument and external MIDI tracks; aux/bus channel strips through the Mixer.
- create_stack(tracks, stack_type='summing', name=None, confirm=False): extends create_track_stack.
- flatten_stack(stack_track, confirm=False), set_stack_collapsed(stack_track, collapsed, confirm=False)
- get_track_group(track), assign_tracks_to_group(tracks, group, confirm=False)

Pure planning, name resolution and index logic live at the top so they can be unit-tested
without Logic. Every applied change reads the post-state back and reports "verified".
Master and Stereo Out are rejected. No keystrokes are used.
"""
from __future__ import annotations
from .preconditions import Preconditions, with_preconditions

import re
import time
from typing import Any, Sequence

LIVE_VERIFIED = False

PROTECTED = frozenset({"master", "stereo out", "stereo output", "output 1-2"})


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def norm(s: Any) -> str:
    t = str(s or "").replace("\u2026", "...").replace("\u2019", "'")
    return re.sub(r"\s+", " ", t.strip()).lower()


def header_name(desc: Any) -> str:
    """Track name from a header AXDescription such as 'Track 3 \u201cBass\u201d'."""
    d = str(desc or "")
    if "\u201c" in d:
        return d.split("\u201c", 1)[1].split("\u201d", 1)[0]
    return d


def reject_protected(track: Any) -> None:
    if norm(track) in PROTECTED:
        raise ValueError(f"{track!r} is protected (Master is read-only; Stereo Out cannot be changed here).")


def resolve_name(requested: str, names: Sequence[str]) -> str:
    """Resolve a requested track name against the current track names.

    Exact (case/space-insensitive) match wins. Otherwise a unique substring match is used.
    Ambiguous or missing names raise ValueError listing the candidates.
    """
    if requested is None or not str(requested).strip():
        raise ValueError("Track name must be a non-empty string.")
    want = norm(requested)
    exact = [n for n in names if norm(n) == want]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValueError(f"Track name {requested!r} matches {len(exact)} tracks with the same name; rename them first.")
    partial = [n for n in names if want in norm(n)]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        raise ValueError(f"Track name {requested!r} is ambiguous; matches {partial}.")
    raise ValueError(f"Track {requested!r} not found. Available: {list(names)}")


def resolve_names(requested: Sequence[str] | str, names: Sequence[str], *, allow_protected: bool = False) -> list[str]:
    if isinstance(requested, str):
        requested = [requested]
    if not requested:
        raise ValueError("Give at least one track name.")
    out: list[str] = []
    for r in requested:
        n = resolve_name(r, names)
        if not allow_protected:
            reject_protected(n)
        if n not in out:
            out.append(n)
    return out


DUPLICATE_MODES = {
    "settings": ["New Track with Duplicate Settings"],
    "settings_and_content": ["New Track with Duplicate Settings and Content"],
    "same_instrument": ["New Track with Same Instrument", "New Track with Same Channel Strip/Instrument",
                        "New Track with Same Channel Strip"],
}
_DUP_ALIASES = {
    "settings": "settings", "duplicate": "settings", "duplicate settings": "settings", "empty": "settings",
    "settings_and_content": "settings_and_content", "content": "settings_and_content",
    "with content": "settings_and_content", "settings and content": "settings_and_content",
    "same_instrument": "same_instrument", "same instrument": "same_instrument",
    "same channel strip": "same_instrument", "same": "same_instrument",
}


def canonical_duplicate_mode(mode: str) -> str:
    m = _DUP_ALIASES.get(norm(mode).replace("-", "_")) or _DUP_ALIASES.get(norm(mode))
    if m is None:
        raise ValueError(f"mode must be one of {sorted(DUPLICATE_MODES)}, got {mode!r}")
    return m


def expected_after_duplicate(names: Sequence[str], track: str) -> dict[str, Any]:
    """A duplicate appears directly below the original."""
    idx = list(names).index(track)
    return {"insert_index": idx + 1, "expected_count": len(names) + 1}


def plan_duplicate(names: Sequence[str], track: str, mode: str = "settings", new_name: str | None = None) -> dict[str, Any]:
    resolved = resolve_names([track], names)[0]
    m = canonical_duplicate_mode(mode)
    if new_name is not None and norm(new_name) in {norm(n) for n in names}:
        raise ValueError(f"new_name {new_name!r} is already used by another track.")
    exp = expected_after_duplicate(names, resolved)
    steps = [f"Select track {resolved!r}", "Track > Other > " + DUPLICATE_MODES[m][0],
             "Verify the track count grew by one and the new track sits directly below the original"]
    if new_name:
        steps.append(f"Rename the new track to {new_name!r} (Track > Rename Track)")
    return {"track": resolved, "mode": m, "new_name": new_name, "menu_candidates": DUPLICATE_MODES[m],
            "expected_new_index": exp["insert_index"], "track_count_before": len(names), "steps": steps}


def plan_delete(names: Sequence[str], tracks: Sequence[str] | str, force: bool = False) -> dict[str, Any]:
    resolved = resolve_names(tracks, names)
    return {"tracks": resolved, "force": bool(force), "track_count_before": len(names),
            "expected_count_after": len(names) - len(resolved),
            "steps": [f"Delete {t!r} (Track > Delete Track); tracks with regions are refused unless force=True"
                      for t in resolved] + ["Verify each track is gone from the track header list"]}


def resolve_target_index(names: Sequence[str], track: str, to_index: int | None = None,
                         before: str | None = None, after: str | None = None) -> int:
    """Return the 0-based index the track should occupy after the move.

    Exactly one of to_index (1-based position in the final order), before or after must be given.
    """
    given = [x is not None for x in (to_index, before, after)]
    if sum(given) != 1:
        raise ValueError("Give exactly one of to_index, before or after.")
    names = list(names)
    if track not in names:
        raise ValueError(f"Track {track!r} is not in the track list.")
    if to_index is not None:
        i = int(to_index)
        if i < 1 or i > len(names):
            raise ValueError(f"to_index must be between 1 and {len(names)}, got {to_index}")
        return i - 1
    ref_req = before if before is not None else after
    ref = resolve_name(str(ref_req), names)
    if ref == track:
        raise ValueError("Cannot move a track before or after itself.")
    rest = [n for n in names if n != track]
    j = rest.index(ref)
    return j if before is not None else j + 1


def expected_order_after_move(names: Sequence[str], track: str, target_index: int) -> list[str]:
    rest = [n for n in names if n != track]
    rest.insert(int(target_index), track)
    return rest


def plan_move(names: Sequence[str], track: str, to_index: int | None = None,
              before: str | None = None, after: str | None = None) -> dict[str, Any]:
    resolved = resolve_names([track], names)[0]
    names = list(names)
    src = names.index(resolved)
    tgt = resolve_target_index(names, resolved, to_index, before, after)
    order = expected_order_after_move(names, resolved, tgt)
    return {"track": resolved, "from_index": src + 1, "to_index": tgt + 1, "noop": src == tgt,
            "expected_order": order,
            "steps": [f"Drag the header of {resolved!r} from position {src + 1} to position {tgt + 1} (Quartz drag)",
                      "Verify the track header order matches expected_order"]}


def plan_hidden(names: Sequence[str], tracks: Sequence[str] | str, hidden: bool) -> dict[str, Any]:
    resolved = resolve_names(tracks, names, allow_protected=True)
    if hidden:
        steps = [f"Select {resolved}", "Track > Hide Selected Tracks",
                 "Verify the tracks are no longer shown in the track header list"]
    else:
        steps = ["Track > Toggle Hide View if hidden tracks are not currently shown (Hide View off)",
                 f"Turn off the Hide button in the header of each of {resolved}",
                 "Verify the tracks are shown"]
    return {"tracks": resolved, "hidden": bool(hidden), "steps": steps}


TRACK_TYPES = {
    "audio": "audio", "software_instrument": "software_instrument", "software instrument": "software_instrument",
    "instrument": "software_instrument", "midi instrument": "software_instrument",
    "external_midi": "external_midi", "external midi": "external_midi",
    "aux": "aux", "auxiliary": "aux", "bus": "bus",
}
FORMATS = {"mono": "Mono", "stereo": "Stereo", "left": "Left", "right": "Right", "surround": "Surround"}


def _bus_number(bus: int | str | None) -> int | None:
    if bus is None:
        return None
    m = re.search(r"\d+", str(bus))
    if not m or int(m.group()) < 1:
        raise ValueError(f"bus must be a bus number >= 1, got {bus!r}")
    return int(m.group())


def plan_create_tracks(track_type: str, count: int = 1, channel_format: str | None = None,
                       input: str | int | None = None, output: str | None = None,
                       names: Sequence[str] | None = None, bus: int | str | None = None,
                       ascending_inputs: bool = False, existing: Sequence[str] = ()) -> dict[str, Any]:
    t = TRACK_TYPES.get(norm(track_type).replace("-", "_")) or TRACK_TYPES.get(norm(track_type))
    if t is None:
        raise ValueError(f"track_type must be one of audio, software_instrument, external_midi, aux, bus; got {track_type!r}")
    count = int(count)
    if count < 1 or count > 64:
        raise ValueError("count must be between 1 and 64")
    fmt = None
    if channel_format is not None:
        fmt = FORMATS.get(norm(channel_format))
        if fmt is None:
            raise ValueError(f"channel_format must be one of {sorted(set(FORMATS.values()))}")
        if t in ("external_midi",):
            raise ValueError("channel_format does not apply to external MIDI tracks")
    if names is not None:
        names = [str(n).strip() for n in names]
        if len(names) != count:
            raise ValueError(f"names must have {count} entries (one per new track), got {len(names)}")
        if any(not n for n in names):
            raise ValueError("names must not contain empty strings")
        if len({norm(n) for n in names}) != len(names):
            raise ValueError("names must be unique")
        clash = [n for n in names if norm(n) in {norm(e) for e in existing}]
        if clash:
            raise ValueError(f"names already used by existing tracks: {clash}")
        for n in names:
            reject_protected(n)
    bus_no = _bus_number(bus)
    if t == "bus" and bus_no is None:
        bus_no = _bus_number(input)
        if bus_no is None:
            raise ValueError("bus tracks need bus=<number> (the bus the new aux channel strip listens to)")
    if t in ("software_instrument", "external_midi") and input is not None:
        raise ValueError("input applies only to audio tracks")
    if t in ("aux", "bus"):
        route = "Mixer > Options > Create New Auxiliary Channel Strip (once per track)"
        if t == "bus" or bus_no is not None:
            route += f", set its input to Bus {bus_no}" if bus_no else ""
    else:
        route = "Track > New Tracks... (New Tracks dialog): choose type, count, format, input, output, Create"
    steps = [route]
    if names:
        steps.append(f"Rename the new tracks to {list(names)}")
    if fmt and t in ("aux", "bus"):
        steps.append(f"Set channel format {fmt}")
    if output:
        steps.append(f"Set output to {output!r}")
    steps.append("Verify the new tracks appear and report their names")
    return {"track_type": t, "count": count, "channel_format": fmt, "input": input, "output": output,
            "names": list(names) if names else None, "bus": bus_no, "ascending_inputs": bool(ascending_inputs),
            "steps": steps}


def plan_stack(names: Sequence[str], tracks: Sequence[str], stack_type: str = "summing",
               name: str | None = None) -> dict[str, Any]:
    st = norm(stack_type)
    if st in ("summing", "summing stack", "sum"):
        st = "summing"
    elif st in ("folder", "folder stack"):
        st = "folder"
    else:
        raise ValueError("stack_type must be 'summing' or 'folder'")
    resolved = resolve_names(tracks, names)
    if not resolved:
        raise ValueError("Give at least one track.")
    if name is not None and norm(name) in {norm(n) for n in names}:
        raise ValueError(f"name {name!r} is already used by another track.")
    return {"tracks": resolved, "stack_type": st, "name": name,
            "steps": [f"Select {resolved}", "Track > Create Track Stack...",
                      f"Choose {'Summing Stack' if st == 'summing' else 'Folder Stack'} and press Create",
                      "Verify a new stack track appears"] + ([f"Rename the stack to {name!r}"] if name else [])}


def new_names(before: Sequence[str], after: Sequence[str]) -> list[str]:
    """Names present in after but not before, counting duplicates."""
    pool = list(before)
    out = []
    for n in after:
        if n in pool:
            pool.remove(n)
        else:
            out.append(n)
    return out


def missing_names(before: Sequence[str], after: Sequence[str]) -> list[str]:
    return new_names(after, before)


# ---------------------------------------------------------------------------
# Live AX helpers (imported lazily so the pure logic works off macOS)
# ---------------------------------------------------------------------------

def _app() -> Any:
    from .plugins import _get_logic_app
    _, app = _get_logic_app(activate=True)
    return app


def _names(app: Any) -> list[str]:
    from .appearance import _header_names
    return list(_header_names(app))


def _wait_names(app: Any, pred, timeout: float = 4.0) -> list[str]:
    deadline = time.monotonic() + timeout
    cur = _names(app)
    while time.monotonic() < deadline:
        if pred(cur):
            return cur
        time.sleep(0.12)
        cur = _names(app)
    return cur


def _menu_enabled(app: Any, candidates: Sequence[Sequence[str]]) -> tuple[list[str] | None, bool | None]:
    from . import file_ops as fo
    from . import popup_menu as pm
    b = pm.AXBackend(app)
    for c in candidates:
        item, _ = fo._menu_bar_item(b, c)
        en = None if item is None else (b.attr(item, "AXEnabled") is not False)
        fo._close_menu_bar(b)
        if item is not None:
            return list(c), en
    return None, None


def _press_menu(app: Any, candidates: Sequence[Sequence[str]]) -> dict[str, Any]:
    from . import file_ops as fo
    from . import popup_menu as pm
    b = pm.AXBackend(app)
    path = fo.find_menu_bar_path(b, candidates)
    if path is None:
        raise RuntimeError(f"None of the menu paths {[list(c) for c in candidates]} was found.")
    res = fo.press_menu_bar_path(b, path)
    if not res.get("pressed"):
        raise RuntimeError(f"Menu item {' > '.join(path)} is disabled.")
    return res


def _select(app: Any, names: Sequence[str]) -> list[str]:
    from .architecture import _select_headers
    return _select_headers(app, list(names))


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def select_tracks(tracks: Sequence[str] | str) -> dict[str, Any]:
    """Select one or more arrange tracks by name. Not yet live-verified."""
    app = _app()
    names = _names(app)
    resolved = resolve_names(tracks, names, allow_protected=True)
    _select(app, resolved)
    from .appearance import selected_tracks
    sel = selected_tracks()
    ok = sorted(map(norm, sel)) == sorted(map(norm, resolved))
    return {"ok": ok, "requested": resolved, "selected": sel, "verified": ok, "live_verified": LIVE_VERIFIED}


def duplicate_track(track: str, mode: str = "settings", new_name: str | None = None,
                    confirm: bool = False) -> dict[str, Any]:
    """Duplicate a track below itself. mode: 'settings' (empty copy with the same settings),
    'settings_and_content' (also copies regions) or 'same_instrument' (same channel strip).
    Dry run unless confirm=True. Not yet live-verified."""
    app = _app()
    before = _names(app)
    plan = plan_duplicate(before, track, mode, new_name)
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    _select(app, [plan["track"]])
    cands = [["Track", "Other", t] for t in plan["menu_candidates"]] + [["Track", t] for t in plan["menu_candidates"]]
    menu = _press_menu(app, cands)
    after = _wait_names(app, lambda n: len(n) == len(before) + 1)
    created = new_names(before, after)
    idx = plan["expected_new_index"]
    placed = len(after) == len(before) + 1 and idx < len(after) and after[idx] in created
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "menu": menu, "created": created,
                              "tracks_after": after, "live_verified": LIVE_VERIFIED}
    final = created[0] if created else None
    if new_name and final:
        from .appearance import rename_track
        ren = rename_track(final, new_name)
        final = ren.get("after") or new_name
        result["rename"] = ren
        result["tracks_after"] = _names(app)
    result["new_track"] = final
    result["verified"] = bool(created) and placed and (not new_name or final == new_name)
    result["ok"] = result["verified"]
    return result


def delete_tracks(tracks: Sequence[str] | str, confirm: bool = False, force: bool = False) -> dict[str, Any]:
    """Delete one or more tracks (confirm-gated). Dry run unless confirm=True. Tracks that contain
    regions are refused unless force=True. Master and Stereo Out are rejected. Not yet live-verified."""
    from .architecture import delete_track
    app = _app()
    before = _names(app)
    plan = plan_delete(before, tracks, force)
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    results = []
    for t in plan["tracks"]:
        try:
            results.append(delete_track(t, force=force))
        except Exception as exc:
            results.append({"ok": False, "track": t, "error": str(exc)})
            break
    after = _names(app)
    gone = [t for t in plan["tracks"] if t not in after]
    ok = len(gone) == len(plan["tracks"])
    return {"ok": ok, "dry_run": False, "plan": plan, "results": results, "deleted": gone,
            "tracks_after": after, "verified": ok, "live_verified": LIVE_VERIFIED}


def move_track(track: str, to_index: int | None = None, before: str | None = None, after: str | None = None,
               confirm: bool = False) -> dict[str, Any]:
    """Move a track to a new position (1-based to_index in the final order, or before/after another track)
    by dragging its header. Dry run unless confirm=True. Not yet live-verified."""
    from .advanced import _drag_mouse
    from .appearance import _find_header, _rect
    app = _app()
    names = _names(app)
    plan = plan_move(names, track, to_index, before, after)
    if not confirm or plan["noop"]:
        return {"ok": True, "dry_run": not confirm, "plan": plan, "live_verified": LIVE_VERIFIED}
    src_el, _ = _find_header(app, plan["track"])
    sr = _rect(src_el)
    if sr is None:
        raise RuntimeError("Could not read the source track header position.")
    tgt = plan["to_index"] - 1
    moving_down = tgt > plan["from_index"] - 1
    # Anchor: the track currently at the target position; drop on its lower half when moving down.
    anchor_name = names[tgt]
    an_el, _ = _find_header(app, anchor_name)
    ar = _rect(an_el)
    if ar is None:
        raise RuntimeError("Could not read the target track header position.")
    x0 = sr[0] + sr[2] * 0.6  # empty-ish part of the header, right of the name/buttons
    y0 = sr[1] + sr[3] / 2
    x1 = ar[0] + ar[2] * 0.6
    y1 = ar[1] + ar[3] * (0.85 if moving_down else 0.15)
    _drag_mouse(x0, y0, x1, y1, hold_before=0.35)
    time.sleep(0.4)
    after_names = _names(app)
    ok = [norm(n) for n in after_names] == [norm(n) for n in plan["expected_order"]]
    return {"ok": ok, "dry_run": False, "plan": plan, "tracks_after": after_names, "verified": ok,
            "live_verified": LIVE_VERIFIED}


_HIDE_COMMANDS = ("Hide Selected Tracks", "Hide Selected Track", "Hide Track")


def _track_menu_entries(app: Any) -> list[tuple[list[str], Any]]:
    """Read Track menu commands and Track > Other without opening top-level menus."""
    from . import file_ops as fo
    from . import popup_menu as pm
    from . import locale_strings as loc

    b = pm.AXBackend(app)

    def same(title: Any, want: str) -> bool:
        return norm(title) == norm(want) or bool(loc.exact(title, want))

    mb = b.attr(app, "AXMenuBar")
    if mb is None:
        return []
    track = next((x for x in b.children(mb) if same(b.title(x), "Track")), None)
    if track is None:
        return []
    out: list[tuple[list[str], Any]] = []

    def children(item: Any) -> list[Any]:
        result = []
        for sub in b.children(item):
            if b.role(sub) == "AXMenu":
                result.extend(b.children(sub))
        return result

    direct = children(track)
    for item in direct:
        title = b.title(item)
        if title:
            out.append((["Track", title], item))
    for item in direct:
        if same(b.title(item), "Other"):
            for child in children(item):
                title = b.title(child)
                if title:
                    out.append((["Track", b.title(item), title], child))
    return out


def _find_hide_command(app: Any, commands: Sequence[str]) -> tuple[list[str], Any] | None:
    from . import locale_strings as loc
    entries = _track_menu_entries(app)
    # Prefer top-level commands, but preserve the requested command priority at each level.
    for depth in (2, 3):
        for command in commands:
            for path, item in entries:
                title = path[-1]
                if len(path) == depth and (norm(title) == norm(command) or loc.exact(title, command)):
                    return path, item
    return None


def _hide_view_path(app: Any) -> list[str] | None:
    found = _find_hide_command(app, ("Toggle Hide View",))
    return found[0] if found is not None else None


def _toggle_hide_view(app: Any) -> dict[str, Any]:
    path = _hide_view_path(app)
    if path is None:
        raise RuntimeError("Track > Toggle Hide View not found.")
    return _press_menu(app, [path])


def _header_hide_button(app: Any, track: str) -> Any | None:
    from .appearance import _attr, _children, _find_header
    try:
        h, _ = _find_header(app, track)
    except Exception:
        return None
    # Only match this track's Hide control, never the global Toggle Hide View control.
    queue = [(h, 0)]
    while queue:
        el, depth = queue.pop(0)
        for ch in _children(el):
            role = _attr(ch, "AXRole")
            if role in ("AXCheckBox", "AXButton", "AXToggleButton"):
                for value in (_attr(ch, "AXDescription"), _attr(ch, "AXTitle")):
                    label = norm(value)
                    if label in ("hide", "hide track", "hide button") or label.startswith(("hide,", "hide track,")):
                        return ch
            elif role == "AXGroup" and depth < 2:
                queue.append((ch, depth + 1))
    return None


def _press_hide_button(app: Any, track: str, want: bool) -> None:
    from .appearance import _attr, _click, _rect
    from . import popup_menu as pm

    btn = _header_hide_button(app, track)
    if btn is None:
        raise RuntimeError(f"Hide button is not exposed on the track header for {track!r}.")
    state = _hide_button_state(app, track)
    if state is want:
        return
    b = pm.AXBackend(app)
    b.perform(btn, "AXPress", timeout=1.0)

    def changed(timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _hide_button_state(app, track) is want:
                return True
            if want and track not in _names(app):
                return True
            time.sleep(0.1)
        return False

    if changed(0.8):
        return
    btn = _header_hide_button(app, track)
    r = _rect(btn) if btn is not None else None
    if r and r[2] > 0 and r[3] > 0:
        _click(r[0] + r[2] / 2, r[1] + r[3] / 2)
        if changed(1.0):
            return
    raise RuntimeError(f"Hide state of {track!r} did not change to {want}.")


def _hide_via_context_menu(app: Any, tracks: Sequence[str]) -> dict[str, Any] | None:
    """Use the track header's shortcut menu through AXShowMenu."""
    from .appearance import _find_header
    from . import popup_menu as pm
    from . import locale_strings as loc

    b = pm.AXBackend(app)
    h, _ = _find_header(app, tracks[0])
    if "AXShowMenu" not in (b.actions(h) or []):
        return None
    b.perform(h, "AXShowMenu", timeout=0.2)
    deadline = time.monotonic() + 1.5
    menu = None
    while time.monotonic() < deadline:
        menu = next((c for c in b.children(h) if b.role(c) == "AXMenu"), None)
        if menu is None:
            menus = pm.find_open_menus(b, timeout=0.3)
            menu = menus[0] if menus else None
        if menu is not None:
            break
        time.sleep(0.1)
    if menu is None:
        return None
    try:
        items = b.children(menu)
        for command in _HIDE_COMMANDS:
            item = next((i for i in items if b.role(i) == "AXMenuItem" and
                         (norm(b.title(i)) == norm(command) or loc.exact(b.title(i), command))), None)
            if item is not None:
                if b.attr(item, "AXEnabled") is False:
                    raise RuntimeError(f"Track header shortcut menu item {b.title(item)!r} is disabled.")
                b.perform(item, "AXPress", timeout=1.0)
                return {"path": [f"Track header {tracks[0]}", b.title(item)], "title": b.title(item),
                        "enabled": True, "pressed": True}
        return None
    finally:
        pm.close_menus(b, [menu])


def _hide_via_header_buttons(app: Any, tracks: Sequence[str]) -> dict[str, Any]:
    """Reveal per-track Hide buttons, mark the requested tracks, then hide the marked tracks."""
    buttons = {t: _header_hide_button(app, t) for t in tracks}
    view_shown = all(v is not None for v in buttons.values())
    if not view_shown:
        _toggle_hide_view(app)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if all(_header_hide_button(app, t) is not None for t in tracks):
                view_shown = True
                break
            time.sleep(0.1)
        if not view_shown:
            # Undo the view toggle that did not expose the needed controls.
            _toggle_hide_view(app)
            raise RuntimeError(
                "No Hide Selected Tracks menu command was found, and Track > Toggle Hide View "
                f"did not expose Hide buttons for {list(tracks)}."
            )
    try:
        for t in tracks:
            _press_hide_button(app, t, True)
    finally:
        _toggle_hide_view(app)
    return {"path": ["Track header", "Hide", "Track > Toggle Hide View"], "title": "Hide",
            "enabled": True, "pressed": True}


def _hide_button_state(app: Any, track: str) -> bool | None:
    from .appearance import _attr
    from .session_audit import _bool
    btn = _header_hide_button(app, track)
    return None if btn is None else _bool(_attr(btn, "AXValue"))


def list_hidden_tracks() -> dict[str, Any]:
    """Report which tracks are hidden, by briefly showing hidden tracks (Toggle Hide View) and
    restoring the previous view afterwards. Not yet live-verified."""
    app = _app()
    visible_before = _names(app)
    path = _hide_view_path(app)
    if path is None:
        return {"hidden_tracks": [], "note": "Track > Toggle Hide View not present: no tracks are hidden.",
                "tracks_shown": visible_before, "live_verified": LIVE_VERIFIED}
    _press_menu(app, [path])
    shown = _names(app)
    hidden = missing_names(shown, visible_before) if len(shown) >= len(visible_before) else []
    if len(shown) < len(visible_before):
        # We just hid the view of hidden tracks; toggle back and compute the other way.
        hidden = missing_names(visible_before, shown)
        _press_menu(app, [path])
    else:
        _press_menu(app, [path])
    restored = _names(app)
    return {"hidden_tracks": hidden, "tracks_shown": visible_before, "view_restored": restored == visible_before,
            "live_verified": LIVE_VERIFIED}


def set_track_hidden(tracks: Sequence[str] | str, hidden: bool = True, confirm: bool = False) -> dict[str, Any]:
    """Hide or unhide tracks and read the resulting track headers. Hiding uses the singular or plural
    Hide Selected Track(s) command in Track or Track > Other, falling back to the track header shortcut
    menu or the per-track Hide buttons. Unhiding shows hidden tracks with Track > Toggle Hide View,
    turns off each track's Hide button, then restores the view.
    Dry run unless confirm=True. Not yet live-verified."""
    app = _app()
    names = _names(app)
    if hidden:
        plan = plan_hidden(names, tracks, True)
    else:
        req = [tracks] if isinstance(tracks, str) else list(tracks)
        plan = {"tracks": req, "hidden": False, "steps": [
            "Show hidden tracks (Track > Toggle Hide View) if needed", f"Turn off Hide for {req}",
            "Restore the previous Hide View state", "Verify"]}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if hidden:
        targets = plan["tracks"]
        _select(app, targets)
        from .appearance import selected_tracks
        selected = selected_tracks()
        if selected and {norm(x) for x in selected} != {norm(x) for x in targets}:
            raise RuntimeError(
                f"Selection is {selected}, not exactly {targets}; no tracks were hidden."
            )
        found = _find_hide_command(app, _HIDE_COMMANDS)
        if found is not None:
            result["menu"] = _press_menu(app, [found[0]])
        else:
            context = _hide_via_context_menu(app, targets)
            result["menu"] = context if context is not None else _hide_via_header_buttons(app, targets)
        after = _wait_names(app, lambda n: all(t not in n for t in targets))
        ok = all(t not in after for t in targets)
        result.update({"tracks_after": after, "verified": ok, "ok": ok})
        return result
    # Unhide
    from .advanced import _set_header_component_visible
    path = _hide_view_path(app)
    shown = _names(app)
    resolved = []
    for r in plan["tracks"]:
        try:
            resolved.append(resolve_name(r, shown))
        except ValueError:
            resolved.append(r)

    toggled = False

    needs_view = any(r not in shown for r in resolved)
    per = []
    try:
        if needs_view:
            if path is None:
                raise RuntimeError("Track > Toggle Hide View is unavailable; hidden tracks cannot be shown.")
            _press_menu(app, [path])
            toggled = True
            initial = list(shown)
            shown = _wait_names(app, lambda n: n != initial, timeout=2.0)
        resolved = resolve_names(plan["tracks"], shown, allow_protected=True)
        if toggled and any(_header_hide_button(app, t) is None for t in resolved):
            _set_header_component_visible(app, "Hide", True)
        for t in resolved:
            st = _hide_button_state(app, t)
            if st:
                _press_hide_button(app, t, False)
            elif st is None and toggled and t not in initial:
                raise RuntimeError(f"Hide button is not exposed for hidden track {t!r}.")
            per.append({"track": t, "hide_button_before": st, "hide_button_after": _hide_button_state(app, t)})
    finally:
        if toggled:
            _press_menu(app, [path])
    after = _names(app)
    ok = all(t in after for t in resolved) and all(p["hide_button_after"] in (False, None) for p in per)
    result.update({"tracks": per, "tracks_after": after, "verified": ok, "ok": ok})
    return result


def _set_header_toggle(track: str, enabled: bool, keywords: tuple[str, ...], component: str,
                       confirm: bool) -> dict[str, Any]:
    plan = {"track": track, "enabled": bool(enabled), "component": component,
            "steps": [f"Find the {component} button on the track header (show it via Track > Configure Track Header if hidden)",
                      f"Click it if its state differs from {bool(enabled)}", "Read the button state back"]}
    reject_protected(track)
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    from .advanced import _find_header_toggle, _set_header_component_visible
    from .appearance import _attr, _click, _find_header, _rect
    app = _app()
    resolved = resolve_names([track], _names(app))[0]
    h, _ = _find_header(app, resolved)
    btn = _find_header_toggle(h, keywords)
    if btn is None:
        _set_header_component_visible(app, component, True)
        h, _ = _find_header(app, resolved)
        btn = _find_header_toggle(h, keywords)
    if btn is None:
        raise RuntimeError(f"{component} button not found on the header of {resolved!r}.")
    before = bool(_attr(btn, "AXValue"))
    if before != bool(enabled):
        import ApplicationServices as _AS
        _AS.AXUIElementPerformAction(btn, "AXPress")
        time.sleep(0.18)
        h_chk, _ = _find_header(app, resolved)
        btn_chk = _find_header_toggle(h_chk, keywords)
        if btn_chk is None or bool(_attr(btn_chk, "AXValue")) != bool(enabled):
            r = _rect(btn_chk or btn)
            if r is not None:
                _click(r[0] + r[2] / 2, r[1] + r[3] / 2)
            time.sleep(0.22)
    h, _ = _find_header(app, resolved)
    btn2 = _find_header_toggle(h, keywords)
    after = bool(_attr(btn2, "AXValue")) if btn2 is not None else before
    ok = after == bool(enabled)
    return {"ok": ok, "dry_run": False, "track": resolved, "before": before, "after": after,
            "verified": ok, "live_verified": LIVE_VERIFIED}


def set_record_enable(track: str, enabled: bool, confirm: bool = False) -> dict[str, Any]:
    """Turn a track's Record Enable (arm) button on or off. Dry run unless confirm=True. Not yet live-verified."""
    return _set_header_toggle(track, enabled, ("record enable", "record", "rec"), "Record Enable", confirm)


def set_input_monitoring(track: str, enabled: bool, confirm: bool = False) -> dict[str, Any]:
    """Turn a track's Input Monitoring button on or off. Dry run unless confirm=True. Not yet live-verified."""
    return _set_header_toggle(track, enabled, ("input monitoring", "monitoring"), "Input Monitoring", confirm)


def _dialog_controls(b: Any, dlg: Any) -> list[dict[str, Any]]:
    from . import file_ops as fo
    out = []
    for n in fo._walk(b, dlg, 10):
        role = b.role(n)
        if role in ("AXButton", "AXRadioButton", "AXCheckBox", "AXPopUpButton", "AXTextField", "AXDisclosureTriangle",
                    "AXStaticText", "AXMenuButton"):
            out.append({"role": role, "title": b.title(n), "description": b.attr(n, "AXDescription"),
                        "value": b.attr(n, "AXValue") if role != "AXStaticText" else b.attr(n, "AXValue"),
                        "el": n})
    return out


def _label(c: dict[str, Any]) -> str:
    return norm(c.get("title") or c.get("description") or "")


def _open_new_tracks_dialog(app: Any) -> tuple[Any, Any]:
    from . import file_ops as fo
    from . import popup_menu as pm
    b = pm.AXBackend(app)
    before = fo._dialogs(b)
    _press_menu(app, [["Track", "New Tracks..."], ["Track", "New Tracks"], ["Track", "Other", "New Tracks..."]])
    dlg = fo._wait_dialog(b, timeout=5.0)
    if dlg is None:
        raise RuntimeError("New Tracks dialog did not appear.")
    return b, dlg


def _choose_popup_value(b: Any, popup: Any, value: str) -> dict[str, Any]:
    from . import popup_menu as pm
    return pm.select_popup_path(b, popup, str(value))


def create_tracks(track_type: str, count: int = 1, channel_format: str | None = None,
                  input: str | int | None = None, output: str | None = None,
                  names: Sequence[str] | None = None, bus: int | str | None = None,
                  ascending_inputs: bool = False, confirm: bool = False) -> dict[str, Any]:
    """Create tracks of type 'audio', 'software_instrument' or 'external_midi' through the New Tracks
    dialog, or 'aux' / 'bus' channel strips through the Mixer. Options: count, channel_format
    (mono/stereo/...), input, output, names (one per new track), bus (for aux/bus), ascending_inputs.
    Dry run unless confirm=True. Not yet live-verified."""
    app = _app()
    before = _names(app)
    plan = plan_create_tracks(track_type, count, channel_format, input, output, names, bus, ascending_inputs, before)
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    t = plan["track_type"]
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    created: list[str] = []
    if t in ("aux", "bus"):
        from .architecture import create_aux_track
        for i in range(plan["count"]):
            nm = plan["names"][i] if plan["names"] else None
            bus_arg = plan["bus"] if plan["bus"] is not None else (input if input is not None else None)
            if bus_arg is None:
                raise ValueError("aux tracks need bus=<number> (or input='Bus N').")
            r = create_aux_track(bus_arg, name=nm, output=output)
            created.append(r.get("aux_track"))
            result.setdefault("aux_results", []).append(r)
        result.update({"created": created, "verified": len(created) == plan["count"], "ok": len(created) == plan["count"]})
        return result

    from . import file_ops as fo
    b, dlg = _open_new_tracks_dialog(app)
    applied: dict[str, Any] = {}
    try:
        ctrls = _dialog_controls(b, dlg)
        type_words = {"audio": ("audio", "mic or line", "guitar or bass"), "software_instrument": ("software instrument", "midi"),
                      "external_midi": ("external midi", "midi")}[t]
        btn = next((c for c in ctrls if c["role"] in ("AXButton", "AXRadioButton")
                    and any(w == _label(c) for w in type_words)), None)
        if btn is None:
            btn = next((c for c in ctrls if c["role"] in ("AXButton", "AXRadioButton")
                        and any(w in _label(c) for w in type_words)), None)
        if btn is None:
            raise RuntimeError(f"Track type control for {t!r} not found. Controls: {[(c['role'], _label(c)) for c in ctrls]}")
        b.perform(btn["el"], "AXPress")
        b.sleep(0.3)
        applied["type_control"] = _label(btn)
        if t == "external_midi":
            ctrls = _dialog_controls(b, dlg)
            ext = next((c for c in ctrls if c["role"] in ("AXRadioButton", "AXButton", "AXCheckBox")
                        and _label(c) == "external midi"), None)
            if ext is not None and ext["el"] != btn["el"]:
                b.perform(ext["el"], "AXPress")
                b.sleep(0.2)
                applied["external_midi"] = True
        # Details disclosure
        ctrls = _dialog_controls(b, dlg)
        disc = next((c for c in ctrls if c["role"] == "AXDisclosureTriangle" and not bool(c["value"])), None)
        if disc is not None:
            b.perform(disc["el"], "AXPress")
            b.sleep(0.3)
            ctrls = _dialog_controls(b, dlg)
        popups = [c for c in ctrls if c["role"] in ("AXPopUpButton", "AXMenuButton")]
        if plan["channel_format"]:
            fp = next((c for c in popups if "format" in _label(c) or norm(c["value"]) in ("mono", "stereo")), None)
            if fp is not None:
                applied["format"] = _choose_popup_value(b, fp["el"], plan["channel_format"])
        if input is not None and t == "audio":
            ip = next((c for c in popups if "input" in _label(c)), None)
            if ip is not None:
                applied["input"] = _choose_popup_value(b, ip["el"], str(input))
        if output is not None:
            op = next((c for c in popups if "output" in _label(c)), None)
            if op is not None:
                applied["output"] = _choose_popup_value(b, op["el"], str(output))
        if plan["count"] > 1:
            fields = [c for c in ctrls if c["role"] == "AXTextField"]
            cf = next((c for c in fields if str(c["value"] or "").strip().isdigit()), None)
            if cf is None:
                raise RuntimeError("Could not find the 'Number of tracks to create' field.")
            b.set_attr(cf["el"], "AXValue", str(plan["count"]))
            b.perform(cf["el"], "AXConfirm")
            b.sleep(0.2)
            applied["count"] = b.attr(cf["el"], "AXValue")
        if ascending_inputs:
            cb = next((c for c in ctrls if c["role"] == "AXCheckBox" and _label(c).startswith("ascending")), None)
            if cb is not None and not bool(cb["value"]):
                b.perform(cb["el"], "AXPress")
        pressed = fo._press_button(b, dlg, ["Create"])
        if pressed is None:
            raise RuntimeError("Create button not found in the New Tracks dialog.")
    except Exception:
        fo._cancel_dialog(b, dlg)
        raise
    after = _wait_names(app, lambda n: len(n) >= len(before) + plan["count"], timeout=6.0)
    created = new_names(before, after)
    result.update({"applied": applied, "created": created})
    if plan["names"] and len(created) == len(plan["names"]):
        from .appearance import rename_track
        renamed = []
        for old, new in zip(created, plan["names"]):
            rename_track(old, new)
            renamed.append(new)
        created = renamed
        after = _names(app)
    ok = len(created) == plan["count"] and all(c in after for c in created)
    result.update({"created": created, "tracks_after": after, "verified": ok, "ok": ok})
    return result


def create_stack(tracks: Sequence[str], stack_type: str = "summing", name: str | None = None,
                 confirm: bool = False) -> dict[str, Any]:
    """Create a summing or folder track stack from the given tracks (extends create_track_stack with
    a dry run and stricter name checks). Dry run unless confirm=True. Not yet live-verified."""
    from .architecture import create_track_stack
    app = _app()
    before = _names(app)
    plan = plan_stack(before, tracks, stack_type, name)
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    r = create_track_stack(plan["tracks"], stack_type=plan["stack_type"], name=name)
    after = _names(app)
    created = new_names(before, after)
    ok = bool(created)
    return {"ok": ok, "dry_run": False, "plan": plan, "result": r, "created": created, "tracks_after": after,
            "verified": ok, "live_verified": LIVE_VERIFIED}


@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, focus_tracks_area=True, panes={'Mixer': False, 'Editors': False}, preserve_windows=True))
def flatten_stack(stack_track: str, confirm: bool = False) -> dict[str, Any]:
    """Flatten (unpack) a track stack so its subtracks become normal tracks (Track > Flatten Stack).
    Dry run unless confirm=True. Not yet live-verified."""
    from .architecture import flatten_track_stack
    app = _app()
    before = _names(app)
    resolved = resolve_names([stack_track], before)[0]
    plan = {"stack_track": resolved, "steps": [f"Select {resolved!r}", "Track > Flatten Stack",
                                               "Verify the stack main track is gone or the subtracks are normal tracks"]}
    path, enabled = _menu_enabled(app, [["Track", "Flatten Stack"]])
    plan["flatten_menu_enabled"] = enabled
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    if enabled is False:
        return {"ok": False, "dry_run": False, "plan": plan, "error": "Track > Flatten Stack is disabled for this track (not a stack?).",
                "live_verified": LIVE_VERIFIED}
    r = flatten_track_stack(resolved)
    after = _names(app)
    ok = after != before
    return {"ok": ok, "dry_run": False, "plan": plan, "result": r, "tracks_after": after, "verified": ok,
            "live_verified": LIVE_VERIFIED}


@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, focus_tracks_area=True, panes={'Mixer': False, 'Editors': False}, preserve_windows=True))
def set_stack_collapsed(stack_track: str, collapsed: bool = True, confirm: bool = False) -> dict[str, Any]:
    """Collapse or expand a track stack's subtracks with its disclosure triangle. Dry run unless
    confirm=True. Not yet live-verified."""
    from .appearance import _attr, _children, _find_header
    app = _app()
    resolved = resolve_names([stack_track], _names(app), allow_protected=True)[0]
    plan = {"stack_track": resolved, "collapsed": bool(collapsed),
            "steps": ["Find the disclosure triangle on the stack header", "Press it if the state differs", "Verify"]}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    h, _ = _find_header(app, resolved)
    tri = next((c for c in _children(h) if _attr(c, "AXRole") in ("AXDisclosureTriangle", "AXButton")
                and "disclos" in norm(f"{_attr(c, 'AXDescription') or ''} {_attr(c, 'AXSubrole') or ''}")), None)
    if tri is None:
        tri = next((c for c in _children(h) if _attr(c, "AXRole") == "AXDisclosureTriangle"), None)
    if tri is None:
        raise RuntimeError(f"No disclosure triangle on {resolved!r}; is it a track stack?")
    before_names = _names(app)
    def _find_tri() -> Any:
        hh, _ = _find_header(app, resolved)
        tr = next((c for c in _children(hh) if _attr(c, "AXRole") in ("AXDisclosureTriangle", "AXButton")
                   and "disclos" in norm(f"{_attr(c, 'AXDescription') or ''} {_attr(c, 'AXSubrole') or ''}")), None)
        if tr is None:
            tr = next((c for c in _children(hh) if _attr(c, "AXRole") == "AXDisclosureTriangle"), None)
        return tr

    expanded = bool(_attr(tri, "AXValue"))
    if expanded == bool(collapsed):
        from .appearance import _press, _rect, _click
        import ApplicationServices as _AS
        _press(tri)
        time.sleep(0.3)
        tri2 = _find_tri() or tri
        if bool(_attr(tri2, "AXValue")) == bool(collapsed):
            try:
                _AS.AXUIElementSetAttributeValue(tri2, "AXValue", 0 if collapsed else 1)
                time.sleep(0.3)
            except Exception:
                pass
        tri2 = _find_tri() or tri2
        if bool(_attr(tri2, "AXValue")) == bool(collapsed):
            r = _rect(tri2)
            if r is not None:
                _click(r[0] + r[2] / 2.0, r[1] + r[3] / 2.0)
                time.sleep(0.35)
    after_names = _names(app)
    tri_final = _find_tri() or tri
    tri_after = bool(_attr(tri_final, "AXValue"))
    ok = tri_after != bool(collapsed)
    return {"ok": ok, "dry_run": False, "plan": plan, "expanded_before": expanded, "expanded_after": tri_after,
            "tracks_before": before_names, "tracks_after": after_names, "verified": ok, "live_verified": LIVE_VERIFIED}


def get_track_group(track: str) -> dict[str, Any]:
    """Read the Mixer group assigned to a track from its Group slot (AXDescription fast-path, menu fallback)."""
    import re as _re
    from .architecture import _attr, _find_strip_child, _get_strip_for_track, _read_group_from_menu
    app, strip, resolved = _get_strip_for_track(track)
    btn = _find_strip_child(strip, "group")
    if btn is None:
        raise RuntimeError(f"Group slot not found on {resolved!r}.")
    title = str(_attr(btn, "AXTitle") or "").strip()
    desc = str(_attr(btn, "AXDescription") or "").strip()
    combined = f"{title} {desc}".strip()
    m = _re.search(r"(?:group\s*,\s*|Group\s+)(\d+(?:\s*:[^,]+)?)", combined, _re.I)
    if m:
        return {"track": resolved, "group": f"Group {m.group(1).strip()}", "choices": [], "live_verified": True}
    if title.lower() in ("group, group", "group"):
        return {"track": resolved, "group": "No Group", "choices": [], "live_verified": True}
    current, items = _read_group_from_menu(app, btn)
    return {"track": resolved, "group": current, "choices": items, "live_verified": True}


def assign_tracks_to_group(tracks: Sequence[str] | str, group: str | int | None, confirm: bool = False) -> dict[str, Any]:
    """Assign several tracks to a Mixer group (1..32), or clear it with group=None/0/'off'.
    Dry run unless confirm=True. Not yet live-verified."""
    from .architecture import _parse_group_target, set_track_group
    app = _app()
    resolved = resolve_names(tracks, _names(app))
    _parse_group_target(group)
    plan = {"tracks": resolved, "group": group, "steps": [f"Set the Group slot of {t!r} to {group!r}" for t in resolved]
            + ["Read each Group slot back"]}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    results = []
    for t in resolved:
        try:
            results.append(set_track_group(t, group))
        except Exception as exc:
            results.append({"ok": False, "track": t, "error": str(exc)})
    ok = all(r.get("ok") for r in results)
    return {"ok": ok, "dry_run": False, "plan": plan, "results": results, "verified": ok, "live_verified": LIVE_VERIFIED}
