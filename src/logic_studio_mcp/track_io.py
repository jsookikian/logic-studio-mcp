"""Track input/output read and set through the channel-strip popup menus.

Logic's mixer and Inspector Input/Output slot buttons often expose only a
generic accessibility description ("input"/"output"), not the assignment shown
on screen. Clicking the slot opens a standard NSMenu whose items, and the check
mark (AXMenuItemMarkChar) on the current assignment, are readable. These tools
use the reusable helper in popup_menu.py to read and set those assignments.

Tools:
- get_track_io(track_name): opens the Input and Output slot menus, reads the
  checked path of each, closes them, and also reports the slot descriptions.
- list_track_io_options(track_name, which): lists every choice in the menus.
- set_track_input(track_name, path, confirm=True)
- set_track_output(track_name, path, confirm=True)
  With confirm=False they return a dry-run plan (current value, matched target,
  available choices) without changing anything.

The previous MCU-based setters remain available as set_track_input_mcu and
set_track_output_mcu. Master is read-only.

Not yet live-verified.
"""
from __future__ import annotations

from .locale_strings import ui as _L

import time
from typing import Any, Sequence

from . import popup_menu as pm

LIVE_VERIFIED = False


def _norm(s: Any) -> str:
    return pm.norm(s)


def _reject_master(track: str) -> None:
    if _norm(track) == "master":
        raise ValueError("Master channel is strictly read-only and cannot be mutated.")


def classify_slot(desc: str) -> str | None:
    """Classify a channel-strip button description as 'input', 'output' or None."""
    d = _norm(desc)
    if not d or d in (_L("channel mode"), _L("setting"), _L("mute"), _L("solo"), _L("group"), _L("send button"), _L("bypass"), _L("list"), _L("open")):
        return None
    if d == _L("input") or d.startswith(_L("input ")) or d.startswith(_L("input:")) or d == _L("no input"):
        return "input"
    if (
        d == _L("output") or d.startswith(_L("output ")) or d.startswith(_L("output:")) or d == _L("no output")
        or d.startswith(_L("stereo out")) or d.startswith(_L("bus ")) or d.startswith(_L("surround"))
    ):
        return "output"
    return None


def pick_slots(buttons: list[dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
    """Choose the input and output slot from strip buttons [{desc, y, ...}].

    Buttons whose description names the slot win. A description such as "Bus 5" is
    ambiguous (an Aux input or a track output routed to a bus), so it is resolved by
    vertical position: the Input slot sits above the Output slot on the strip.
    """
    cands = []
    for bt in buttons:
        kind = classify_slot(str(bt.get("desc") or ""))
        if kind:
            cands.append({**bt, "kind": kind})
    cands.sort(key=lambda c: c.get("y") if c.get("y") is not None else 0.0)

    def definite(c: dict[str, Any], kind: str) -> bool:
        d = _norm(c.get("desc"))
        if kind == "input":
            return d == _L("input") or d.startswith(_L("input")) or d == _L("no input")
        return d == _L("output") or d.startswith(_L("output")) or d.startswith(_L("stereo out")) or d == _L("no output")

    inp = next((c for c in cands if c["kind"] == "input" and definite(c, "input")), None)
    out = next((c for c in reversed(cands) if c["kind"] == "output" and definite(c, "output")), None)
    rest = [c for c in cands if c is not inp and c is not out]
    if inp is None and rest:
        above = [c for c in rest if out is None or (c.get("y") or 0) < (out.get("y") or 0)]
        if above:
            inp = above[0]
            rest = [c for c in rest if c is not inp]
    if out is None and rest:
        below = [c for c in rest if inp is None or (c.get("y") or 0) > (inp.get("y") or 0)]
        if below:
            out = below[-1]
    return {"input": inp, "output": out}


# ---------------------------------------------------------------------------
# Live strip lookup
# ---------------------------------------------------------------------------

def _strip_buttons(b: pm.AXBackend, strip: Any) -> list[dict[str, Any]]:
    out = []
    for ch in b.children(strip):
        role = b.role(ch)
        if role not in ("AXButton", "AXPopUpButton", "AXMenuButton"):
            continue
        desc = str(b.attr(ch, "AXDescription") or "").strip()
        title = str(b.attr(ch, "AXTitle") or "").strip()
        r = b.rect(ch)
        out.append({"desc": desc or title, "title": title, "y": r[1] if r else None, "el": ch, "role": role,
                    "value": b.attr(ch, "AXValue")})
    return out


def _locate(track_name: str) -> tuple[pm.AXBackend, Any, str, str]:
    """Return (backend, strip, resolved_name, where)."""
    from .architecture import _find_mixer_strip, _get_strip_for_track
    app, strip, resolved = _get_strip_for_track(track_name)
    b = pm.AXBackend(app)
    where = "inspector_or_mixer"
    slots = pick_slots(_strip_buttons(b, strip))
    if slots["input"] is None or slots["output"] is None:
        found = _find_mixer_strip(app, resolved)
        if found is not None:
            mslots = pick_slots(_strip_buttons(b, found[0]))
            if (mslots["input"] is not None or slots["input"] is None) and \
                    (mslots["output"] is not None or slots["output"] is None):
                strip, where = found[0], "mixer"
    return b, strip, resolved, where


def _channel_mode(buttons: list[dict[str, Any]]) -> str | None:
    for x in buttons:
        if _norm(x["desc"]) == "channel mode":
            v = x.get("value")
            return str(v) if v is not None else None
    return None


def _read_slot(b: pm.AXBackend, slot: dict[str, Any] | None, *, probe_submenus: bool = False,
               target_prefix: Sequence[str] | None = None) -> dict[str, Any]:
    if slot is None:
        return {"found": False}
    info: dict[str, Any] = {"found": True, "slot_description": slot["desc"]}
    try:
        r = pm.read_popup(
            b, slot["el"],
            probe_submenus=probe_submenus,
            target_prefix=target_prefix,
            only_checked_submenus=(not probe_submenus and target_prefix is None),
        )
        info.update({
            "path": r["checked_path"],
            "value": pm.path_str(r["checked_path"]),
            "opened_via": r["opened_via"],
            "menu_closed": r["menu_closed"],
            "choices": [it["path_str"] for it in r["items"] if not it["has_submenu"]],
        })
    except Exception as exc:
        info.update({"path": None, "value": None, "menu_error": str(exc)})
    return info


def get_track_io(track_name: str, include_choices: bool = False) -> dict[str, Any]:
    """Read a track's Input and Output by opening the slot popup menus and reading the checked item.

    Falls back to the slot's AX description when a menu cannot be opened.
    Not yet live-verified.
    """
    b, strip, resolved, where = _locate(track_name)
    buttons = _strip_buttons(b, strip)
    slots = pick_slots(buttons)
    inp = _read_slot(b, slots["input"], probe_submenus=include_choices)
    out = _read_slot(b, slots["output"], probe_submenus=include_choices)
    res: dict[str, Any] = {
        "track": resolved,
        "strip": where,
        "input": inp.get("value") or inp.get("slot_description"),
        "output": out.get("value") or out.get("slot_description"),
        "input_path": inp.get("path"),
        "output_path": out.get("path"),
        "input_slot_description": inp.get("slot_description"),
        "output_slot_description": out.get("slot_description"),
        "channel_mode": _channel_mode(buttons),
        "method": "popup_menu_checked_item",
        "input_menu_error": inp.get("menu_error"),
        "output_menu_error": out.get("menu_error"),
        "menus_closed": all(x.get("menu_closed", True) for x in (inp, out)),
        "live_verified": LIVE_VERIFIED,
    }
    if include_choices:
        res["input_choices"] = inp.get("choices")
        res["output_choices"] = out.get("choices")
    return res


def list_track_io_options(track_name: str, which: str = "both") -> dict[str, Any]:
    """List every Input and/or Output choice offered by a track's slot menus (read-only). Not yet live-verified."""
    which = _norm(which)
    if which not in ("both", "input", "output"):
        raise ValueError("which must be 'both', 'input' or 'output'")
    b, strip, resolved, _where = _locate(track_name)
    slots = pick_slots(_strip_buttons(b, strip))
    res: dict[str, Any] = {"track": resolved, "live_verified": LIVE_VERIFIED}
    for key in ("input", "output"):
        if which in ("both", key):
            r = _read_slot(b, slots[key], probe_submenus=True)
            res[key] = {"current": pm.path_str(r.get("path")) or r.get("slot_description"), "choices": r.get("choices"), "error": r.get("menu_error")}
    return res


def _set_slot(track_name: str, path: str | Sequence[str] | None, which: str, confirm: bool) -> dict[str, Any]:
    _reject_master(track_name)
    segs = pm.parse_path(path if path is not None else "")
    if not segs:
        raise ValueError(f"No {which} path given")
    b, strip, resolved, _where = _locate(track_name)
    _reject_master(resolved)
    slots = pick_slots(_strip_buttons(b, strip))
    slot = slots[which]
    if slot is None:
        raise RuntimeError(f"{which.capitalize()} slot not found on the channel strip for {resolved!r}")
    if not confirm:
        before = _read_slot(b, slot, target_prefix=segs)
        result: dict[str, Any] = {
            "track": resolved,
            "slot": which,
            "requested": pm.path_str(segs),
            "before": pm.path_str(before.get("path")) or before.get("slot_description"),
            "method": "popup_menu",
            "live_verified": LIVE_VERIFIED,
        }
        choices = before.get("choices") or []
        matched = None
        err = None
        try:
            menu_items = [{"path": pm.parse_path(c), "has_submenu": False} for c in choices]
            matched = pm.path_str(pm.match_path(menu_items, segs)["path"]) if menu_items else None
        except ValueError as exc:
            err = str(exc)
        result.update({"dry_run": True, "matched_target": matched, "available": choices,
                       "would_change": matched is not None and _norm(matched) != _norm(result["before"] or "")})
        if err:
            result["error"] = err
        result["note"] = "Dry run: nothing changed. Call again with confirm=True to apply."
        return result
    before_desc = b.attr(slot["el"], "AXDescription")
    sel = pm.select_popup_path(b, slot["el"], segs, verify=False, probe_submenus=True)
    before_checked = sel.get("before_checked") or []
    matched_path = sel.get("matched_path") or []
    # Poll fresh channel strip & slot element briefly for Logic to finish applying I/O change
    leaf_want = (matched_path[-1] if matched_path else segs[-1]).strip().lower()
    fresh_slot = slot
    deadline = time.monotonic() + 1.0
    desc_matched = False
    while time.monotonic() < deadline:
        try:
            _, fresh_strip, _, _ = _locate(resolved)
        except Exception:
            fresh_strip = strip
        fresh_slots = pick_slots(_strip_buttons(b, fresh_strip))
        fresh_slot = fresh_slots[which] or slot
        cur_desc = str(fresh_slot.get("desc") or "").strip().lower()
        if cur_desc and leaf_want and leaf_want in cur_desc:
            desc_matched = True
            break
        if cur_desc and before_desc and cur_desc != str(before_desc).strip().lower():
            break
        time.sleep(0.08)
    if desc_matched:
        after_path = list(matched_path) if matched_path else list(segs)
        after_r = {"found": True, "slot_description": fresh_slot.get("desc"), "path": after_path, "menu_closed": True}
    else:
        after_r = _read_slot(b, fresh_slot, probe_submenus=True, target_prefix=matched_path or segs)
        after_path = after_r.get("path")
    after_desc = str(after_r.get("slot_description") or fresh_slot.get("desc") or "")
    after_leaf = (after_path[-1] if after_path else after_desc).strip().lower()
    verified = bool(
        (after_path and matched_path and pm.leaf_matches(after_path, matched_path))
        or (leaf_want and leaf_want in after_leaf)
    )
    result = {
        "track": resolved,
        "slot": which,
        "requested": pm.path_str(segs),
        "before": pm.path_str(before_checked[0]) if before_checked else before_desc,
        "method": "popup_menu",
        "live_verified": LIVE_VERIFIED,
        "dry_run": False,
        "matched_target": pm.path_str(matched_path),
        "after": pm.path_str(after_path) if after_path else after_r.get("slot_description"),
        "after_path": after_path,
        "changed": sel.get("changed"),
        "opened_via": sel.get("opened_via"),
        "verified": verified,
        "menus_closed": bool(after_r.get("menu_closed", True)),
    }
    return result


def set_track_input(track_name: str, path: str | Sequence[str] | None = None, confirm: bool = True,
                    input_source: str | None = None) -> dict[str, Any]:
    """Set a track's input by choosing it in the Input slot popup menu (zero keystrokes), then verify.

    path: e.g. "Input 3", "Input 3-4", "Bus > Bus 5", or ["Input", "Input 3"].
    confirm=False returns a dry-run plan. Master is rejected. Not yet live-verified.
    """
    return _set_slot(track_name, path if path is not None else input_source, "input", confirm)


def set_track_output(track_name: str, path: str | Sequence[str] | None = None, confirm: bool = True,
                     output: str | None = None) -> dict[str, Any]:
    """Set a track's output by choosing it in the Output slot popup menu (zero keystrokes), then verify.

    path: e.g. "Stereo Output", "Bus > Bus 12", "Output > Output 3-4", or "No Output".
    confirm=False returns a dry-run plan. Master is rejected. Not yet live-verified.
    """
    return _set_slot(track_name, path if path is not None else output, "output", confirm)




# ---------------------------------------------------------------------------
# Send destination (bus assignment) through the Inspector send-slot menu
# ---------------------------------------------------------------------------

def set_send_destination(track_name: str, slot: int, bus: str | int, confirm: bool = False) -> dict[str, Any]:
    """Change the bus an existing send slot points to, using the Inspector send-slot popup menu.

    slot: 1..8 (must already hold a send; use add_track_send for an empty slot).
    bus: e.g. 5, "Bus 5" or "Bus > Bus 5". Dry run unless confirm=True. Master is rejected.
    Send pre/post/post-pan position is handled by the existing get/set_send_position tools.
    Not yet live-verified.
    """
    from . import routing as rt
    _reject_master(track_name)
    slot = int(slot)
    want = rt._norm_bus(bus)
    app, _strip, nm = rt._inspector_strip(track_name)
    _reject_master(nm)
    b = pm.AXBackend(app)
    menu, row = rt._open_slot_menu(app, nm, slot)
    try:
        if not row["assigned"]:
            raise ValueError(f"Send slot {slot} on {nm} is empty; use add_track_send")
        before_bus = row["bus"]
        want_segs = pm.parse_path(want)
        tp_segs = want_segs if len(want_segs) > 1 else ["Bus", want]
        items = pm.walk_menu(b, menu, probe_submenus=True, target_prefix=tp_segs)
        checked = pm.checked_paths(items)
        matched, err = None, None
        try:
            matched = pm.match_path(items, want)
        except ValueError as exc:
            err = str(exc)
        plan = {
            "track": nm, "slot": slot, "before_bus": before_bus, "requested": want,
            "checked_before": [pm.path_str(p) for p in checked],
            "matched": pm.path_str(matched["path"]) if matched else None,
            "available": [it["path_str"] for it in pm.public_items(items) if not it["has_submenu"]],
            "live_verified": LIVE_VERIFIED,
        }
        if err:
            plan["error"] = err
        if not confirm or matched is None:
            plan["dry_run"] = True
            return plan
        if not matched.get("enabled", True):
            raise ValueError(f"{plan['matched']} is disabled")
        b.perform(matched["_el"], "AXPress", timeout=0.35)
        b.sleep(0.2)
    finally:
        rt._close_send_menus(app)
    _, after_rows = rt._assigned_sends(nm)
    after_bus = next((r["bus"] for r in after_rows if r["slot"] == slot), None)
    plan.update({"dry_run": False, "after_bus": after_bus,
                 "verified": after_bus is not None and rt._bus_label_matches(str(after_bus), want)})
    return plan

