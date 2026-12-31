"""Software instrument tracks, Library/Browser patch scanning and loading, instrument slot (zero keystrokes).

Routes:
- New software instrument track: Track > New Software Instrument Track (menu-bar AX).
- Library / Browser: View > Show Library / View > Show Browser, then read the pane's
  outline/list rows; load a patch by selecting its row (AXSelected) or double-clicking it (Quartz).
- Instrument slot: the channel strip's Instrument slot popup (popup-menu pattern).

Not yet live-verified.
"""
from __future__ import annotations

import time
from typing import Any, Sequence

from . import popup_menu as pm

LIVE_VERIFIED = False

TRACK_KINDS = {
    "software_instrument": [["Track", "New Software Instrument Track"]],
    "external_midi": [["Track", "New External MIDI Track"]],
}


def _reject_master(track: str | None) -> None:
    if track is not None and str(track).strip().lower() == "master":
        raise ValueError("Master is read-only")


def _names() -> list[str]:
    from .midi_compose import track_names
    return track_names()


def plan_create_instrument_track(name: str | None, kind: str, patch: str | None, instrument: str | None) -> dict[str, Any]:
    kind = str(kind or "software_instrument").strip().lower().replace(" ", "_")
    if kind not in TRACK_KINDS:
        raise ValueError(f"kind must be one of {list(TRACK_KINDS)}")
    if name is not None and pm.norm(name) == "master":
        raise ValueError("Master is read-only")
    steps = [" > ".join(TRACK_KINDS[kind][0]), "Verify the track count increased by one"]
    if name:
        steps.append(f"Rename the new track to {name!r}")
    if patch:
        steps.append(f"Load Library patch {patch!r} onto the new track")
    if instrument:
        steps.append(f"Insert instrument {instrument!r} in the Instrument slot")
    return {"name": name, "kind": kind, "patch": patch, "instrument": instrument, "steps": steps}


def create_software_instrument_track(name: str | None = None, patch: str | None = None,
                                     instrument: str | None = None, kind: str = "software_instrument",
                                     confirm: bool = False) -> dict[str, Any]:
    """Create a software instrument track (or external MIDI track with kind='external_midi'), optionally
    rename it, load a Library patch and/or insert an instrument plugin. Dry run unless confirm=True.

    Not yet live-verified.
    """
    plan = plan_create_instrument_track(name, kind, patch, instrument)
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    from . import file_ops as fo
    from .midi_compose import select_track

    before = _names()
    b, _ = fo._app()
    menu = fo.find_menu_bar_path(b, TRACK_KINDS[plan["kind"]])
    res: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if menu is None:
        raise RuntimeError(f"Menu {' > '.join(TRACK_KINDS[plan['kind']][0])} not found")
    res["menu"] = fo.press_menu_bar_path(b, menu)
    deadline = time.monotonic() + 5
    after = before
    while time.monotonic() < deadline:
        after = _names()
        if len(after) == len(before) + 1:
            break
        time.sleep(0.15)
    new = [n for n in after if n not in before] or ([after[-1]] if len(after) > len(before) else [])
    if len(after) != len(before) + 1 or not new:
        res.update({"ok": False, "verified": False, "error": f"track count {len(before)} -> {len(after)}"})
        return res
    created = new[0]
    try:
        from .appearance import selected_tracks
        sel = selected_tracks()
        if len(sel) == 1:
            created = sel[0]
    except Exception:
        pass
    res["created"] = created
    current = created
    if name and name.strip() and pm.norm(name) != pm.norm(created):
        from .routing import rename_track
        ren = rename_track(created, name.strip())
        current = ren.get("after") or name.strip()
        res["rename"] = ren
    if patch:
        res["patch"] = load_library_patch(current, patch, confirm=True)
    if instrument:
        res["instrument"] = insert_instrument_plugin(current, instrument, confirm=True)
    res["track"] = current
    res["track_count_before"], res["track_count_after"] = len(before), len(_names())
    ok = res["track_count_after"] == len(before) + 1
    if patch:
        ok = ok and bool(res["patch"].get("verified"))
    if instrument:
        ok = ok and bool(res["instrument"].get("verified"))
    res["verified"] = ok
    res["ok"] = ok
    return res


# ---------------------------------------------------------------------------
# Library / Browser pane
# ---------------------------------------------------------------------------

def _pane(b: pm.AXBackend) -> tuple[Any | None, str | None]:
    from .plugins import _get_main_window
    win = _get_main_window(b.app)
    for c in b.children(win):
        d = pm.norm(b.attr(c, "AXDescription") or b.title(c))
        if d in ("library", "browser"):
            return c, d
    # nested one level
    for c in b.children(win):
        for k in b.children(c):
            d = pm.norm(b.attr(k, "AXDescription") or b.title(k))
            if d in ("library", "browser"):
                return k, d
    return None, None


def ensure_library_open(b: pm.AXBackend) -> tuple[Any, str, bool]:
    from . import file_ops as fo
    pane, kind = _pane(b)
    if pane is not None:
        return pane, kind or "", False
    for path in (["View", "Show Library"], ["View", "Show Browser"]):
        if fo.find_menu_bar_path(b, [path]) is not None:
            fo.press_menu_bar_path(b, path)
            b.sleep(0.6)
            pane, kind = _pane(b)
            if pane is not None:
                return pane, kind or "", True
    raise RuntimeError("Library/Browser pane not found and could not be opened via View menu")


def _row_text(b: pm.AXBackend, row: Any) -> str:
    from . import file_ops as fo
    for n in fo._walk(b, row, 4):
        for a in ("AXValue", "AXTitle", "AXDescription"):
            v = b.attr(n, a)
            if isinstance(v, str) and v.strip() and b.role(n) in ("AXStaticText", "AXTextField", "AXCell"):
                return v.strip()
    return str(b.attr(row, "AXDescription") or b.title(row) or "").strip()


def _collect_rows(b: pm.AXBackend, pane: Any) -> list[dict[str, Any]]:
    from . import file_ops as fo
    rows = []
    for n in fo._walk(b, pane, 12):
        if b.role(n) == "AXRow":
            txt = _row_text(b, n)
            if txt:
                rows.append({"name": txt, "expanded": b.attr(n, "AXDisclosing"),
                             "selected": bool(b.attr(n, "AXSelected")),
                             "level": b.attr(n, "AXDisclosureLevel"), "_el": n})
    return rows


def list_library_patches(query: str | None = None, max_items: int = 500) -> dict[str, Any]:
    """Open the Library (or Browser) pane if needed and list visible patch rows, optionally filtered by text.

    Read-only apart from opening the pane. Not yet live-verified.
    """
    from . import file_ops as fo
    b, _ = fo._app()
    pane, kind, opened = ensure_library_open(b)
    rows = _collect_rows(b, pane)
    q = pm.norm(query) if query else None
    items = [{"name": r["name"], "expanded": r["expanded"], "selected": r["selected"], "level": r["level"]}
             for r in rows if q is None or q in pm.norm(r["name"])]
    return {"pane": kind, "opened_pane": opened, "count": len(items), "items": items[: int(max_items)],
            "live_verified": LIVE_VERIFIED}


def resolve_patch(names: Sequence[str], patch: str) -> dict[str, Any]:
    """Resolve a patch name against visible row names: exact (case-insensitive) first, then unique substring."""
    want = pm.norm(patch)
    if not want:
        raise ValueError("patch name is empty")
    exact = [i for i, n in enumerate(names) if pm.norm(n) == want]
    if len(exact) == 1:
        return {"index": exact[0], "name": names[exact[0]], "match": "exact"}
    if len(exact) > 1:
        return {"index": None, "ambiguous": [names[i] for i in exact], "match": "exact"}
    part = [i for i, n in enumerate(names) if want in pm.norm(n)]
    if len(part) == 1:
        return {"index": part[0], "name": names[part[0]], "match": "substring"}
    if len(part) > 1:
        return {"index": None, "ambiguous": [names[i] for i in part], "match": "substring"}
    return {"index": None, "match": None}


def _setting_name(track: str) -> str | None:
    try:
        from . import file_ops as fo
        b, btn, _ = fo._setting_button(track)
        return str(b.attr(btn, "AXTitle") or b.attr(btn, "AXDescription") or b.attr(btn, "AXValue") or "") or None
    except Exception:
        return None


def _double_click(b: pm.AXBackend, el: Any) -> bool:
    import Quartz
    r = b.rect(el)
    if r is None:
        return False
    x, y = r[0] + r[2] / 2, r[1] + r[3] / 2
    for state in (1, 2):
        for t in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            ev = Quartz.CGEventCreateMouseEvent(None, t, (x, y), Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, state)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.04)
    return True


def load_library_patch(track_name: str, patch: str, confirm: bool = False) -> dict[str, Any]:
    """Load a Library/Browser patch by name onto a track (select track, open pane, select or double-click the row).

    Dry run unless confirm=True. Verifies by the channel strip Setting name or track name. Not yet live-verified.
    """
    _reject_master(track_name)
    if not str(patch).strip():
        raise ValueError("patch is required")
    plan = {"track": track_name, "patch": patch,
            "steps": [f"Select track {track_name!r}", "Open the Library (or Browser) pane",
                      f"Find the row {patch!r} (exact, else unique partial match; refuse if ambiguous)",
                      "Select the row (AXSelected) or double-click it",
                      "Verify via the channel strip Setting name or the track name"]}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    from . import file_ops as fo
    from .midi_compose import select_track
    res: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    res["selected_track"] = select_track(track_name)
    before_setting = _setting_name(track_name)
    b, _ = fo._app()
    pane, kind, opened = ensure_library_open(b)
    res["pane"] = kind
    rows = _collect_rows(b, pane)
    r = resolve_patch([x["name"] for x in rows], patch)
    if r.get("index") is None and kind == "browser":
        # Try the Browser search field.
        from . import file_ops as fo2
        sf = next((n for n in fo2._walk(b, pane, 8) if b.role(n) in ("AXTextField", "AXSearchField")
                   or str(b.attr(n, "AXSubrole") or "") == "AXSearchField"), None)
        if sf is not None:
            b.set_attr(sf, "AXValue", str(patch))
            b.perform(sf, "AXConfirm")
            b.sleep(0.8)
            rows = _collect_rows(b, pane)
            r = resolve_patch([x["name"] for x in rows], patch)
            res["searched"] = True
    if r.get("index") is None:
        res.update({"ok": False, "verified": False,
                    "error": "ambiguous patch name" if r.get("ambiguous") else "patch not found among visible rows",
                    "candidates": r.get("ambiguous"), "visible": [x["name"] for x in rows][:200]})
        return res
    row = rows[r["index"]]
    res["match"] = {"name": row["name"], "how": r["match"]}
    b.set_attr(row["_el"], "AXSelected", True)
    b.sleep(0.8)
    after_setting = _setting_name(track_name)
    names_after = _names()
    loaded = (after_setting and pm.norm(row["name"]) in pm.norm(after_setting)) or \
             any(pm.norm(n) == pm.norm(row["name"]) for n in names_after)
    if not loaded:
        res["double_click"] = _double_click(b, row["_el"])
        b.sleep(1.0)
        after_setting = _setting_name(track_name)
        names_after = _names()
        loaded = (after_setting and pm.norm(row["name"]) in pm.norm(after_setting)) or \
                 any(pm.norm(n) == pm.norm(row["name"]) for n in names_after)
    res.update({"setting_before": before_setting, "setting_after": after_setting,
                "verified": bool(loaded), "ok": bool(loaded)})
    if not loaded:
        res["note"] = "Could not confirm the patch loaded from the Setting name or track names; check the track."
    return res


# ---------------------------------------------------------------------------
# Instrument slot
# ---------------------------------------------------------------------------

def _strip_slots(track: str) -> tuple[pm.AXBackend, Any, list[dict[str, Any]]]:
    """Return channel strip slot groups in Inspector order with descriptions and rects."""
    from . import file_ops as fo
    from .architecture import _get_strip_for_track
    b, _ = fo._app()
    strip = None
    try:
        got = _get_strip_for_track(track)
        strip = got[1] if isinstance(got, tuple) and len(got) >= 2 else got
    except Exception:
        strip = None
    if strip is None:
        raise RuntimeError(f"Channel strip for {track!r} not found")
    slots = []
    for ch in b.children(strip):
        if b.role(ch) != "AXGroup":
            continue
        d = str(b.attr(ch, "AXDescription") or "").strip()
        slots.append({"description": d, "_el": ch, "rect": b.rect(ch)})
    return b, strip, slots


_NON_INSTRUMENT_PREFIXES = (
    "read", "touch", "latch", "write", "off", "automation",
    "bus ", "send", "input", "output", "stereo out", "no output",
    "midi fx", "audio fx", "setting", "group", "eq", "pan", "volume",
)


def find_instrument_slot(slots: Sequence[dict[str, Any]], instrument_names: Sequence[str] = ()) -> int | None:
    """Index of the instrument slot: a slot described as 'instrument', else the topmost loaded instrument slot.

    Pure helper over slot descriptions (uses rect y-coordinate when available to pick the topmost slot).
    """
    for i, s in enumerate(slots):
        d = pm.norm(s.get("description"))
        if d == "instrument" or d.startswith("instrument slot") or d == "instrument plugin":
            return i
    names = {pm.norm(n) for n in instrument_names if n}
    if names:
        for i, s in enumerate(slots):
            d = pm.norm(s.get("description"))
            if d in names or any(n in d for n in names):
                return i
    candidates: list[tuple[float, int]] = []
    for i, s in enumerate(slots):
        d = pm.norm(s.get("description"))
        if not d:
            continue
        if any(d == pref or d.startswith(pref) or "automation" in d for pref in _NON_INSTRUMENT_PREFIXES):
            continue
        rect = s.get("rect")
        y = float(rect[1]) if isinstance(rect, (tuple, list)) and len(rect) >= 2 else float(i)
        candidates.append((y, i))
    if candidates:
        candidates.sort()
        return candidates[0][1]
    return None


def get_instrument_slot(track_name: str) -> dict[str, Any]:
    """Read the Instrument slot of a software instrument track's channel strip. Read-only. Not yet live-verified."""
    _reject_master(track_name)
    b, strip, slots = _strip_slots(track_name)
    idx = find_instrument_slot(slots)
    return {"track": track_name, "instrument_slot_index": idx,
            "instrument": slots[idx]["description"] if idx is not None else None,
            "slots": [s["description"] for s in slots], "live_verified": LIVE_VERIFIED}


def insert_instrument_plugin(track_name: str, instrument: str, confirm: bool = False) -> dict[str, Any]:
    """Insert or replace the instrument plugin in a software instrument track's Instrument slot (slot popup menu).

    instrument: menu path such as 'Retro Synth' or 'AU Instruments > Vendor > Name'. Dry run unless confirm=True.
    Not yet live-verified.
    """
    _reject_master(track_name)
    if not str(instrument).strip():
        raise ValueError("instrument is required")
    plan = {"track": track_name, "instrument": instrument,
            "steps": [f"Find the Instrument slot on {track_name!r}", "Open its popup menu",
                      f"Choose {instrument!r}", "Close the plugin window if it opens", "Read the slot back"]}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    b, strip, slots = _strip_slots(track_name)
    idx = find_instrument_slot(slots)
    res: dict[str, Any] = {"dry_run": False, "plan": plan, "slots_before": [s["description"] for s in slots],
                           "live_verified": LIVE_VERIFIED}
    if idx is None:
        res.update({"ok": False, "verified": False,
                    "error": "Instrument slot not identified on this channel strip (is it a software instrument track?)"})
        return res
    slot_el = slots[idx]["_el"]
    # Prefer the slot's popup/menu button (not the open-plugin or bypass button); fall back to the last button or slot group.
    slot_kids = b.children(slot_el)
    btn = (
        next((c for c in slot_kids if b.role(c) in ("AXMenuButton", "AXPopUpButton")), None)
        or next((c for c in slot_kids if b.role(c) == "AXButton" and any(k in str(b.attr(c, "AXDescription") or "").lower() for k in ("menu", "list", "popup", "select"))), None)
        or next((c for c in reversed(slot_kids) if b.role(c) == "AXButton"), None)
        or slot_el
    )
    before = slots[idx]["description"]
    try:
        sel = pm.select_popup_path(b, btn, instrument)
    except ValueError as exc:
        if "submenu" not in str(exc).lower():
            raise
        import re as _re
        m = _re.match(r"'([^']+)' is a submenu", str(exc))
        base = m.group(1) if m else instrument
        b.sleep(0.25)
        try:
            sel = pm.select_popup_path(b, btn, f"{base} > Stereo")
        except Exception:
            b.sleep(0.2)
            sel = pm.select_popup_path(b, btn, f"{base} > Mono")
    if isinstance(sel, dict) and not sel.get("verified") and ">" not in str(instrument):
        # Recent Plug-ins entry at top level may require choosing its Stereo/Mono format child.
        b.sleep(0.25)
        for fmt in ("Stereo", "Mono"):
            try:
                sel2 = pm.select_popup_path(b, btn, f"{instrument} > {fmt}")
                if isinstance(sel2, dict):
                    sel = sel2
                    break
            except Exception:
                continue
    res["menu"] = {k: v for k, v in sel.items() if not k.startswith("_")} if isinstance(sel, dict) else sel
    b.sleep(0.8)
    try:
        from .plugins import close_plugin_windows
        close_plugin_windows()
    except Exception:
        pass
    after = None
    after_slots = []
    leaf_hint = instrument.split(">")[-1].strip()
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline:
        _, _, after_slots = _strip_slots(track_name)
        idx2 = find_instrument_slot(after_slots, [leaf_hint])
        after = after_slots[idx2]["description"] if idx2 is not None else None
        if after and pm.norm(after) != pm.norm(before):
            break
        b.sleep(0.25)
    leaf = pm.norm(str(instrument).split(">")[-1])
    res.update({"before": before, "after": after, "slots_after": [s["description"] for s in after_slots]})
    after_c = pm.norm(after).replace(" ", "") if after else ""
    leaf_c = leaf.replace(" ", "")
    res["verified"] = bool(after_c) and (leaf_c in after_c or after_c in leaf_c)
    res["ok"] = res["verified"]
    return res
