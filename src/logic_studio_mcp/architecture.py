"""Zero-keystroke Logic Pro 11.2.2 Track & Mixer Architecture Tools (Phase 10).

Tools:
- set_channel_format(track, channel_format): Mono / Stereo / Left / Right / Surround
  via Inspector/Mixer AXButton 'channel mode' (AXShowMenu + AXMenuItem AXPress).
- set_track_group(track, group): Assign or clear Mixer Group (None/0/'off' or 1..32)
  via Inspector/Mixer AXPopUpButton 'group'.
- create_audio_track(name=None, channel_format=None): Instant zero-dialog
  Track > New Audio Track, optional zero-keystroke rename and channel format.
- delete_track(track, force=False): Safety-guarded deletion (rejects Master and
  Stereo Out; refuses tracks with regions unless force=True). Also supports deleting
  Mixer-only Aux channel strips via Mixer Edit > Delete.
- create_track_stack(tracks, stack_type='summing', name=None): Zero-keystroke
  multi-track selection via AXSelectedChildren on 'Tracks header' + Track > Create
  Track Stack... sheet ('Summing Stack' / 'Folder Stack').
- flatten_track_stack(stack_track): Select stack track + Track > Flatten Stack.
- create_aux_track(bus, name=None, output=None): Mixer Options > Create New
  Auxiliary Channel Strip, assign Bus input, optional output & zero-keystroke rename.

All operations use bounded PyObjC Accessibility (zero keystrokes) and reject Master.
"""
from __future__ import annotations
from .preconditions import Preconditions, with_preconditions
import threading

from . import log as _log

from . import locale_strings as _locale

from .locale_strings import ui as _L

import re
import time
from typing import Any

import ApplicationServices as AS

from .appearance import (
    _attr,
    _children,
    _click,
    _ensure_selected,
    _find_header,
    _focused_rename_field,
    _header_names,
    _menu_item,
    _menu_title,
    _press,
    _rect,
    _track_headers,
    rename_track,
    selected_tracks,
)
from .plugins import _find_layout_area, _get_logic_app, _get_main_window, _get_mixer_layout_area
from .regions import _lane_regions, _track_lanes
from .routing import _ax_thread, _inspector_strip

_CHANNEL_FORMAT_ALIASES: dict[str, str] = {
    "mono": "Mono",
    "m": "Mono",
    "stereo": "Stereo",
    "s": "Stereo",
    "st": "Stereo",
    "left": "Left",
    "l": "Left",
    "right": "Right",
    "r": "Right",
    "surround": "Surround",
}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def _reject_master(track: str, *, also_stereo_out: bool = False) -> None:
    n = _norm(track)
    if n == "master":
        raise ValueError("Master channel is strictly read-only and cannot be mutated.")
    if also_stereo_out and n in ("stereo out", "stereo output", "output 1-2"):
        raise ValueError("Stereo Out cannot be deleted or stacked.")


def _set_attr(el: Any, name: str, value: Any) -> int:
    from .master_guard import safe_ax_set_attr
    return safe_ax_set_attr(el, name, value)


def _strip_name(strip: Any) -> str:
    """Reliable channel strip name: prefers AXTextField 'name' AXValue (works even when off-screen in Mixer)."""
    for ch in _children(strip):
        if _attr(ch, "AXRole") == "AXTextField" and _attr(ch, "AXDescription") == _L("name"):
            v = _attr(ch, "AXValue")
            if v:
                return str(v)
    return str(_attr(strip, "AXDescription") or "")


def _find_mixer_strip(app: Any, track_name: str) -> tuple[Any, str] | None:
    la = _get_mixer_layout_area(app)
    if la is None:
        return None
    want = _norm(track_name)
    strips = [c for c in _children(la) if _attr(c, "AXRole") == "AXLayoutItem"]
    for s in strips:
        nm = _strip_name(s)
        if _norm(nm) == want:
            return s, nm
    for s in strips:
        nm = _strip_name(s)
        if want and want in _norm(nm):
            return s, nm
    return None


def _find_inspector_strip_by_name(app: Any, resolved_name: str) -> Any | None:
    win = _get_main_window(app)
    want = _norm(resolved_name)
    for ch in _children(win):
        if _attr(ch, "AXDescription") == _L("Inspector"):
            la = _find_layout_area(ch, max_depth=6)
            if la is None:
                continue
            strips = [s for s in _children(la) if _attr(s, "AXRole") == "AXLayoutItem"]
            for s in strips:
                desc = _norm(str(_attr(s, "AXDescription") or ""))
                nm = _norm(str(_attr(_find_strip_child(s, _L("name"), "AXTextField"), "AXValue") or ""))
                if desc == want or nm == want:
                    return s
            if strips:
                return strips[0]
    return None


def _get_strip_for_track(track: str) -> tuple[Any, Any, str]:
    """Return (app, strip, resolved_name) from Inspector (for arrange tracks) or Mixer (for Auxes/Stereo Out)."""
    _, app = _get_logic_app(activate=True)
    n = _norm(track)
    if n.startswith("aux") or n in ("stereo out", "stereo output"):
        found = _find_mixer_strip(app, track)
        if found is not None:
            return app, found[0], found[1]
    try:
        resolved_sel = _select_headers(app, [track])[0]
        time.sleep(0.15)
        strip = _find_inspector_strip_by_name(app, resolved_sel)
        if strip is not None:
            return app, strip, resolved_sel
    except Exception:
        pass
    found = _find_mixer_strip(app, track)
    if found is not None:
        return app, found[0], found[1]
    raise ValueError(f"Track {track!r} not found in Inspector or Mixer.")


def _find_strip_child(strip: Any, desc: str, role: str | None = None) -> Any | None:
    want = desc.lower()
    for ch in _children(strip):
        d = str(_attr(ch, "AXDescription") or "").lower()
        r = str(_attr(ch, "AXRole") or "")
        if d == want and (role is None or r == role):
            return ch
    return None



_SKIP_MENU_WALK = frozenset({_L("Apple Loops"), _L("Library"), _L("Tracks")})


def _find_open_menus(app: Any) -> list[Any]:
    """Bounded AX walk for open AXMenu elements in Inspector, Mixer, and windows (never walks Apple Loops/Library/Tracks)."""
    found: list[Any] = []
    budget = [12000]
    deadline = time.monotonic() + 4.0

    def walk(el: Any, d: int) -> None:
        if d > 12 or budget[0] <= 0 or time.monotonic() > deadline:
            return
        budget[0] -= 1
        role = _attr(el, "AXRole")
        if role == "AXMenu":
            found.append(el)
            return
        if d > 1 and role in ("AXGroup", "AXLayoutArea", "AXScrollArea", "AXSplitGroup", "AXList", "AXOutline", "AXTable"):
            if str(_attr(el, "AXDescription") or "") in _SKIP_MENU_WALK:
                return
        for k in _children(el):
            walk(k, d + 1)

    for w in _attr(app, "AXWindows") or []:
        walk(w, 0)
    return found


def _close_open_menus(app: Any) -> None:
    for m in _find_open_menus(app):
        try:
            AS.AXUIElementPerformAction(m, "AXCancel")
        except Exception:
            pass
    time.sleep(0.1)


def _menu_at_element(app: Any, anchor_el: Any | None) -> Any | None:
    if anchor_el is None:
        return None
    r = _rect(anchor_el)
    if r is None:
        return None
    cx = r[0] + r[2] / 2.0
    cy = r[1] + r[3] / 2.0
    for dy in (0.0, 14.0, -14.0):
        err, hit = AS.AXUIElementCopyElementAtPosition(app, cx, cy + dy, None)
        if err == 0 and hit is not None:
            role = _attr(hit, "AXRole")
            if role == "AXMenu":
                return hit
            if role == "AXMenuItem":
                par = _attr(hit, "AXParent")
                if par is not None and _attr(par, "AXRole") == "AXMenu":
                    return par
    return None


def _wait_open_menu(app: Any, timeout: float = 2.0, anchor_el: Any | None = None) -> Any | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        m = _menu_at_element(app, anchor_el)
        if m is not None:
            return m
        menus = _find_open_menus(app)
        if menus:
            return menus[0]
        time.sleep(0.08)
    return None


def _guarded_click_header(header_el: Any, *, command: bool = False) -> bool:
    """Click the empty right-center area of a track header only if Logic is frontmost and owns the point."""
    from .logic_app import is_point_owned_by_logic
    from .plugins import _rect

    r = _rect(header_el)
    if r is None or r[2] <= 4 or r[3] <= 4:
        return False
    # Right-center empty area of the header avoids Mute/Solo/Rec/Input buttons on the left.
    cx = r[0] + r[2] * 0.82
    cy = r[1] + r[3] * 0.5
    if not is_point_owned_by_logic(cx, cy):
        return False
    import Quartz

    pt = (float(cx), float(cy))
    flags = Quartz.kCGEventFlagMaskCommand if command else 0
    for et in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        ev = Quartz.CGEventCreateMouseEvent(None, et, pt, Quartz.kCGMouseButtonLeft)
        if flags and et != Quartz.kCGEventMouseMoved:
            Quartz.CGEventSetFlags(ev, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.03)
    return True


def _select_headers(app: Any, track_names: list[str]) -> list[str]:
    """Select one or more arrange tracks via AXSelectedChildren, falling back to guarded header clicks (Logic 13).

    Bounded attempts; never calls _ensure_selected (avoids mutual recursion).
    """
    headers = _track_headers(app)
    if not headers:
        raise RuntimeError("No track headers found in Logic Pro main window.")
    parent = _attr(headers[0], "AXParent")
    if parent is None:
        raise RuntimeError("Tracks header parent group not found.")

    resolved_headers: list[Any] = []
    resolved_names: list[str] = []
    for req in track_names:
        h, rname = _find_header(app, req)
        resolved_headers.append(h)
        resolved_names.append(rname)

    want_lower = {r.lower() for r in resolved_names}
    err = 0
    # 1. Accessibility route (Logic 11): bounded to 3 attempts (initial + XOR deltas)
    initial_cur = {c.lower() for c in selected_tracks()}
    ax_had_effect = False
    for attempt in range(3):
        cur = selected_tracks()
        cur_lower = {c.lower() for c in cur}
        if cur_lower == want_lower:
            return resolved_names
        if attempt == 0:
            err = _set_attr(parent, "AXSelectedChildren", resolved_headers)
        else:
            cur_hdrs = _track_headers(app)
            delta = []
            for h in cur_hdrs:
                d = str(_attr(h, "AXDescription") or "")
                nm = d.split("“", 1)[1].split("”", 1)[0] if "“" in d else d
                is_sel = bool(_attr(h, "AXSelected"))
                if (nm.lower() in want_lower) != is_sel:
                    delta.append(h)
            if delta:
                err = _set_attr(parent, "AXSelectedChildren", delta)
        time.sleep(0.12)
        after_lower = {c.lower() for c in selected_tracks()}
        if after_lower == want_lower:
            return resolved_names
        if after_lower != initial_cur:
            ax_had_effect = True
        elif attempt >= 1 and not ax_had_effect:
            # AXSelectedChildren had zero effect (e.g. Logic 13); break early to click fallback.
            break

    # 2. Guarded click fallback (Logic 13): bounded to 2 attempts, confirms Logic frontmost & owns point.
    for _click_attempt in range(2):
        clicked_any = False
        for idx, nm in enumerate(resolved_names):
            h, _ = _find_header(app, nm)
            if _guarded_click_header(h, command=(idx > 0)):
                clicked_any = True
                time.sleep(0.12)
        if not clicked_any:
            break
        cur = selected_tracks()
        if {c.lower() for c in cur} == want_lower:
            return resolved_names

    cur = selected_tracks()
    if {c.lower() for c in cur} != want_lower:
        raise RuntimeError(
            f"Failed to select tracks {resolved_names} after AX and guarded-click attempts "
            f"(err={err}, currently selected={cur}). Manually click the track header(s) in Logic Pro and retry."
        )
    return resolved_names



@_log.traced("menu", "menu.press_app_item", args=(1, 2))
def _press_app_menu_item(app: Any, menu_name: str, item_name: str, *, prefix: bool = False) -> str:
    """Open top-level app menu (triggering Cocoa menuNeedsUpdate:), verify enabled, and press item."""
    mb = _attr(app, "AXMenuBar")
    if mb is None:
        raise RuntimeError("Logic Pro AXMenuBar not found.")
    mbi = None
    for c in _children(mb):
        if _locale.exact(_attr(c, "AXTitle"), menu_name):
            mbi = c
            break
    if mbi is None:
        raise RuntimeError(f"Menu {menu_name!r} not found in Logic Pro menu bar.")

    # Read AXMenu child directly without entering macOS NSMenuBarTrackingSession.
    subs = _children(mbi)
    if not subs:
        raise RuntimeError(f"Menu {menu_name!r} has no submenu.")
    sub = subs[0]
    want = _norm(item_name)
    try:
        chosen = None
        chosen_title = ""
        for it in _children(sub):
            t = str(_attr(it, "AXTitle") or "")
            nt = _norm(t)
            if (prefix and _locale.matches(t, item_name, prefix=True)) or (not prefix and _locale.matches(t, item_name)):
                chosen = it
                chosen_title = t
                break
        if chosen is None:
            avail = [str(_attr(it, "AXTitle") or "") for it in _children(sub) if _attr(it, "AXTitle")]
            raise RuntimeError(f"Menu item {menu_name} > {item_name!r} not found. Available: {avail}")
        if not bool(_attr(chosen, "AXEnabled")):
            raise ValueError(f"Menu item '{menu_name} > {chosen_title}' is disabled.")
        _press(chosen)
        time.sleep(0.22)
        return chosen_title
    except Exception:
        try:
            AS.AXUIElementPerformAction(sub, "AXCancel")
        except Exception:
            pass
        raise


def _find_mixer_menu_button(app: Any, desc: str) -> Any:
    """Find 'Edit', 'Options', or 'View' AXMenuButton in the Mixer header bar."""
    win = _get_main_window(app)
    for ch in _children(win):
        if _attr(ch, "AXDescription") == _L("Mixer"):
            for mc in _children(ch):
                if _attr(mc, "AXRole") == "AXGroup" and _attr(mc, "AXDescription") == _L("Mixer"):
                    for gc in _children(mc):
                        if _attr(gc, "AXRole") == "AXGroup":
                            for ggc in _children(gc):
                                if (
                                    _attr(ggc, "AXRole") == "AXMenuButton"
                                    and str(_attr(ggc, "AXDescription") or "").lower() == desc.lower()
                                ):
                                    return ggc
    raise RuntimeError(f"Mixer '{desc}' menu button not found (ensure Mixer pane is open).")


def _press_mixer_menu_item(app: Any, menu_desc: str, item_title: str) -> None:
    btn = _find_mixer_menu_button(app, menu_desc)
    _close_open_menus(app)
    _ax_thread(lambda: AS.AXUIElementPerformAction(btn, "AXPress"))
    menu = _wait_open_menu(app, timeout=2.5)
    if menu is None:
        raise RuntimeError(f"Mixer '{menu_desc}' menu did not open.")
    try:
        target = None
        want = _norm(item_title)
        for it in _children(menu):
            t = str(_attr(it, "AXTitle") or "")
            if _locale.matches(t, item_title):
                target = it
                break
        if target is None:
            avail = [str(_attr(it, "AXTitle") or "") for it in _children(menu) if _attr(it, "AXTitle")]
            raise RuntimeError(f"Menu item {item_title!r} not found in Mixer {menu_desc}. Available: {avail}")
        if not bool(_attr(target, "AXEnabled")):
            raise RuntimeError(f"Menu item {item_title!r} in Mixer {menu_desc} is disabled.")
        _press(target)
        time.sleep(0.25)
    finally:
        _close_open_menus(app)


def _find_sheet_or_dialog(app: Any, timeout: float = 2.5) -> Any | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        win = _get_main_window(app)
        for ch in _children(win):
            if _attr(ch, "AXRole") == "AXSheet":
                return ch
        for w in _attr(app, "AXWindows") or []:
            sub = str(_attr(w, "AXSubrole") or "")
            role = str(_attr(w, "AXRole") or "")
            if sub in ("AXDialog", "AXSystemDialog", "AXSheet") or role in ("AXSheet", "AXDialog"):
                return w
        time.sleep(0.1)
    return None


def _walk_bounded(el: Any, max_depth: int = 6, _d: int = 0) -> list[Any]:
    out = [el]
    if _d >= max_depth:
        return out
    for c in _children(el):
        out.extend(_walk_bounded(c, max_depth, _d + 1))
    return out


# ---------------------------------------------------------------------------
# 1. set_channel_format
# ---------------------------------------------------------------------------

def set_channel_format(track: str, channel_format: str) -> dict[str, Any]:
    """Switch a track's channel format (Mono, Stereo, Left, Right, Surround) via AX, zero keystrokes."""
    _reject_master(track)
    fmt_key = _norm(channel_format)
    if fmt_key not in _CHANNEL_FORMAT_ALIASES:
        raise ValueError(
            f"Unsupported channel_format {channel_format!r}; expected one of: Mono, Stereo, Left, Right, Surround."
        )
    target = _CHANNEL_FORMAT_ALIASES[fmt_key]

    app, strip, resolved = _get_strip_for_track(track)
    btn = _find_strip_child(strip, _L("channel mode"), "AXButton")
    if btn is None:
        raise RuntimeError(f"'channel mode' button not found on strip for {resolved!r}.")

    before = str(_attr(btn, "AXValue") or "")
    if _norm(before) == _norm(target):
        return {
            "ok": True,
            "verified": True,
            "track": resolved,
            "before": before,
            "after": before,
            "changed": False,
        }

    _close_open_menus(app)
    threading.Thread(target=lambda: AS.AXUIElementPerformAction(btn, "AXShowMenu"), daemon=True).start()
    menu = _wait_open_menu(app, timeout=2.5, anchor_el=btn)
    if menu is None:
        raise RuntimeError(f"Channel mode menu did not open for {resolved!r}.")

    try:
        chosen = None
        available: list[str] = []
        for it in _children(menu):
            t = str(_attr(it, "AXTitle") or "")
            if not t:
                continue
            available.append(t)
            if _norm(t) == _norm(target):
                chosen = it
                break
        if chosen is None:
            raise ValueError(f"Format {target!r} not available on {resolved!r}; menu options: {available}")
        if not bool(_attr(chosen, "AXEnabled")):
            raise RuntimeError(f"Format {target!r} is disabled on {resolved!r}.")
        _press(chosen)
        time.sleep(0.25)
    finally:
        _close_open_menus(app)

    # Re-read to verify
    _, strip2, _ = _get_strip_for_track(resolved)
    btn2 = _find_strip_child(strip2, _L("channel mode"), "AXButton")
    after = str(_attr(btn2, "AXValue") or "") if btn2 is not None else ""
    if _norm(after) != _norm(target):
        raise RuntimeError(f"Channel format verification failed on {resolved!r}: expected {target!r}, read {after!r}")

    return {
        "ok": True,
        "verified": True,
        "track": resolved,
        "before": before,
        "after": after,
        "changed": True,
    }


# ---------------------------------------------------------------------------
# 2. set_track_group
# ---------------------------------------------------------------------------

def _parse_group_target(group: str | int | None) -> tuple[bool, int | None, str]:
    """Return (is_none, group_num, norm_label)."""
    if group is None:
        return True, None, "no group"
    if isinstance(group, int):
        if group == 0:
            return True, None, "no group"
        if 1 <= group <= 32:
            return False, group, f"group {group}"
        raise ValueError(f"Group number must be 0 (off) or 1..32, got {group}")
    s = _norm(str(group))
    if s in ("", "0", "none", "off", "no group", "clear"):
        return True, None, "no group"
    m = re.fullmatch(r"(?:group\s*)?(\d+)", s)
    if m:
        num = int(m.group(1))
        if num == 0:
            return True, None, "no group"
        if 1 <= num <= 32:
            return False, num, f"group {num}"
        raise ValueError(f"Group number must be 1..32, got {num}")
    return False, None, s


def _read_group_from_menu(app: Any, grp_btn: Any) -> tuple[str | None, list[str]]:
    _close_open_menus(app)
    threading.Thread(target=lambda: AS.AXUIElementPerformAction(grp_btn, "AXPress"), daemon=True).start()
    menu = _wait_open_menu(app, timeout=2.5, anchor_el=grp_btn)
    if menu is None:
        return None, []
    checked: str | None = None
    items: list[str] = []
    try:
        for it in _children(menu):
            t = str(_attr(it, "AXTitle") or "")
            if not t:
                continue
            items.append(t)
            if _attr(it, "AXMenuItemMarkChar"):
                checked = t
    finally:
        _close_open_menus(app)
    return checked, items


def set_track_group(track: str, group: str | int | None) -> dict[str, Any]:
    """Assign a track to a Mixer Group (1..32 or name) or clear group (None/0/'off'), verified by read-back."""
    _reject_master(track)
    is_none, group_num, want_label = _parse_group_target(group)

    app, strip, resolved = _get_strip_for_track(track)
    grp_btn = _find_strip_child(strip, _L("group"), "AXPopUpButton")
    if grp_btn is None:
        raise RuntimeError(f"'group' popup button not found on strip for {resolved!r}.")

    cur_title = str(_attr(grp_btn, "AXTitle") or "")
    ncur = _norm(cur_title)
    already_set = False
    if is_none and ncur in (_L("group, group"), _L("group")):
        already_set = True
    elif group_num is not None and (ncur == f"group, {group_num}" or ncur.startswith(f"group, {group_num} ") or f", {group_num}" in ncur):
        already_set = True
    if already_set:
        label = "No Group" if is_none else f"Group {group_num}"
        return {
            "ok": True,
            "track": resolved,
            "before": label,
            "after": label,
            "group_title": cur_title,
            "changed": False,
        }

    _close_open_menus(app)
    threading.Thread(target=lambda: AS.AXUIElementPerformAction(grp_btn, "AXPress"), daemon=True).start()
    menu = _wait_open_menu(app, timeout=2.5, anchor_el=grp_btn)
    if menu is None:
        raise RuntimeError(f"Group menu did not open for {resolved!r}.")

    before_checked: str | None = None
    chosen = None
    chosen_title = ""
    available: list[str] = []
    try:
        for it in _children(menu):
            t = str(_attr(it, "AXTitle") or "")
            if not t:
                continue
            available.append(t)
            if _attr(it, "AXMenuItemMarkChar"):
                before_checked = t
            nt = _norm(t)
            if is_none:
                if nt == _L("no group"):
                    chosen = it
                    chosen_title = t
            elif group_num is not None:
                if nt == f"group {group_num}" or nt.startswith(f"group {group_num}:"):
                    chosen = it
                    chosen_title = t
            else:
                if want_label in nt and nt != _L("open group settings…") and nt != _L("no group"):
                    chosen = it
                    chosen_title = t

        if chosen is None:
            raise ValueError(
                f"Group {group!r} not found in menu for {resolved!r}. Available: {available}"
            )
        if _attr(chosen, "AXMenuItemMarkChar") and already_set:
            _close_open_menus(app)
            return {
                "ok": True,
                "track": resolved,
                "before": before_checked,
                "after": chosen_title,
                "group_title": str(_attr(grp_btn, "AXTitle") or ""),
                "changed": False,
            }
        _press(chosen)
        time.sleep(0.3)
    finally:
        _close_open_menus(app)

    # Cancel menu if still open at anchor
    lingering = _menu_at_element(app, grp_btn)
    if lingering is not None:
        try:
            AS.AXUIElementPerformAction(lingering, "AXCancel")
        except Exception:
            pass
        time.sleep(0.1)

    # Verify read-back via AXTitle ('group, Group' / 'group' when none; 'group, 1' when Group 1)
    after_title = str(_attr(grp_btn, "AXTitle") or "")
    if not after_title:
        _, strip2, _ = _get_strip_for_track(resolved)
        grp_btn2 = _find_strip_child(strip2, _L("group"), "AXPopUpButton")
        after_title = str(_attr(grp_btn2, "AXTitle") or "") if grp_btn2 is not None else ""
    ntitle = _norm(after_title)

    if is_none:
        ok_verified = ntitle in (_L("group, group"), _L("group"), "")
        after_label = "No Group"
    elif group_num is not None:
        ok_verified = (
            ntitle == f"group, {group_num}"
            or ntitle.startswith(f"group, {group_num} ")
            or f", {group_num}" in ntitle
        )
        after_label = chosen_title
    else:
        ok_verified = ntitle not in (_L("group, group"), _L("group"), "")
        after_label = chosen_title

    if not ok_verified:
        raise RuntimeError(
            f"Group verification failed on {resolved!r}: expected {group!r}, read title={after_title!r}"
        )

    return {
        "ok": True,
        "track": resolved,
        "before": before_checked,
        "after": after_label,
        "group_title": after_title,
        "changed": True,
    }


# ---------------------------------------------------------------------------
# 3. create_audio_track & delete_track
# ---------------------------------------------------------------------------

def create_audio_track(
    name: str | None = None,
    channel_format: str | None = None,
) -> dict[str, Any]:
    """Create a new audio track via Track > New Audio Track (zero dialog, zero keystrokes)."""
    _, app = _get_logic_app(activate=True)
    def _mixer_names() -> list[str]:
        la = _get_mixer_layout_area(app)
        if la is None:
            return []
        return [_strip_name(c) for c in _children(la) if _attr(c, "AXRole") == "AXLayoutItem"]

    before_names = _header_names(app)
    before_mixer = _mixer_names()
    before_sel = selected_tracks()
    before_count = max(len(before_names), len(before_mixer))

    _press_app_menu_item(app, _L("Track"), _L("New Audio Track"))

    # Wait for track count to increment (handles scrolled viewports via Mixer strips + selection)
    deadline = time.monotonic() + 4.0
    after_names = before_names
    after_mixer = before_mixer
    sel = before_sel
    created = False
    while time.monotonic() < deadline:
        after_names = _header_names(app)
        after_mixer = _mixer_names()
        sel = selected_tracks()
        if len(after_names) > len(before_names) or len(after_mixer) > len(before_mixer):
            created = True
            break
        if sel and sel != before_sel and any(s not in before_names and s not in before_mixer for s in sel):
            created = True
            break
        time.sleep(0.12)

    if not created:
        raise RuntimeError(
            f"Expected track count to increment after New Audio Track (headers {len(before_names)}->{len(after_names)}, mixer {len(before_mixer)}->{len(after_mixer)})"
        )

    created_name = sel[0] if len(sel) == 1 else (after_names[-1] if len(after_names) > len(before_names) else (after_mixer[-1] if after_mixer else ""))
    final_name = created_name

    if name is not None and name.strip():
        ren = rename_track(created_name, name.strip())
        final_name = ren.get("after") or name.strip()

    fmt_result = None
    if channel_format is not None:
        fmt_result = set_channel_format(final_name, channel_format)

    return {
        "ok": True,
        "track": final_name,
        "initial_name": created_name,
        "track_count_before": before_count,
        "track_count_after": len(_header_names(app)),
        "channel_format": fmt_result["after"] if fmt_result else None,
    }


def _count_track_regions(app: Any, resolved_name: str) -> int:
    want = _norm(resolved_name)
    for lane_name, lane_el in _track_lanes(app):
        if _norm(lane_name) == want:
            return len(_lane_regions(lane_el))
    return 0


def _delete_mixer_aux_strip(app: Any, strip: Any, resolved_name: str) -> dict[str, Any]:
    la = _get_mixer_layout_area(app)
    if la is None:
        raise RuntimeError("Mixer layout area not found.")
    before_strips = [
        _strip_name(c)
        for c in _children(la)
        if _attr(c, "AXRole") == "AXLayoutItem"
    ]
    err = _set_attr(la, "AXSelectedChildren", [strip])
    if err != 0:
        raise RuntimeError(f"Failed to select Mixer strip {resolved_name!r} (err={err}).")
    time.sleep(0.2)

    _press_mixer_menu_item(app, _L("Edit"), _L("Delete"))

    # Handle confirmation dialog if one appears
    dlg = _find_sheet_or_dialog(app, timeout=0.6)
    if dlg is not None:
        for el in _walk_bounded(dlg, 5):
            if _attr(el, "AXRole") == "AXButton" and _norm(str(_attr(el, "AXTitle") or "")) in (_L("delete"), _L("ok")):
                _press(el)
                time.sleep(0.2)
                break

    deadline = time.monotonic() + 3.0
    after_strips = before_strips
    while time.monotonic() < deadline:
        la2 = _get_mixer_layout_area(app)
        after_strips = [
            _strip_name(c)
            for c in _children(la2)
            if _attr(c, "AXRole") == "AXLayoutItem"
        ] if la2 is not None else []
        if len(after_strips) < len(before_strips):
            break
        time.sleep(0.12)

    if len(after_strips) >= len(before_strips):
        raise RuntimeError(f"Mixer strip {resolved_name!r} was not deleted.")

    return {
        "ok": True,
        "deleted_track": resolved_name,
        "kind": "mixer_strip",
        "mixer_strip_count_before": len(before_strips),
        "mixer_strip_count_after": len(after_strips),
    }


def delete_track(track: str, force: bool = False) -> dict[str, Any]:
    """Delete an arrange track (or Mixer-only Aux strip). Rejects Master/Stereo Out and tracks with regions unless force=True."""
    _reject_master(track, also_stereo_out=True)
    _, app = _get_logic_app(activate=True)

    before_names = _header_names(app)
    # Check if it's an arrange track first
    arrange_match = None
    try:
        arrange_match = _find_header(app, track)
    except Exception:
        arrange_match = None

    if arrange_match is None:
        # Fallback: check if it's a Mixer-only Aux strip
        mix_found = _find_mixer_strip(app, track)
        if mix_found is not None:
            strip, rname = mix_found
            _reject_master(rname, also_stereo_out=True)
            return _delete_mixer_aux_strip(app, strip, rname)
        raise ValueError(f"Track {track!r} not found in arrange headers or Mixer.")

    _, resolved = arrange_match
    _reject_master(resolved, also_stereo_out=True)

    region_count = _count_track_regions(app, resolved)
    if region_count > 0 and not force:
        raise ValueError(
            f"Refusing to delete track {resolved!r} because it has {region_count} region(s). Pass force=True to override."
        )

    # Select ONLY this track
    _select_headers(app, [resolved])
    sel = selected_tracks()
    if sel != [resolved]:
        raise RuntimeError(f"Safety abort: expected only [{resolved!r}] selected, got {sel!r}")

    _press_app_menu_item(app, _L("Track"), _L("Delete Track"))

    # Handle optional confirmation sheet (e.g., when force=True on a track with regions)
    dlg = _find_sheet_or_dialog(app, timeout=0.8)
    if dlg is not None:
        for el in _walk_bounded(dlg, 5):
            if _attr(el, "AXRole") == "AXButton" and _norm(str(_attr(el, "AXTitle") or "")) in (_L("delete"), _L("delete anyway"), _L("ok")):
                _press(el)
                time.sleep(0.25)
                break

    deadline = time.monotonic() + 3.5
    after_names = before_names
    while time.monotonic() < deadline:
        after_names = _header_names(app)
        if len(after_names) == len(before_names) - 1:
            break
        time.sleep(0.12)

    if len(after_names) != len(before_names) - 1:
        raise RuntimeError(
            f"Track count did not decrease after deleting {resolved!r}: before={len(before_names)}, after={len(after_names)}"
        )

    return {
        "ok": True,
        "deleted_track": resolved,
        "kind": "arrange_track",
        "had_regions": region_count,
        "track_count_before": len(before_names),
        "track_count_after": len(after_names),
    }


# ---------------------------------------------------------------------------
# 4. create_track_stack & flatten_track_stack
# ---------------------------------------------------------------------------

@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, focus_tracks_area=True, panes={'Mixer': False, 'Editors': False}, preserve_windows=True))
def create_track_stack(
    tracks: list[str],
    stack_type: str = "summing",
    name: str | None = None,
) -> dict[str, Any]:
    """Create a Summing or Folder Track Stack from >=2 tracks using zero-keystroke AX multi-selection."""
    if not tracks or len(tracks) < 2:
        raise ValueError("create_track_stack requires at least 2 tracks.")
    for t in tracks:
        _reject_master(t, also_stereo_out=True)

    st_norm = _norm(stack_type)
    if st_norm in ("summing", "summing stack", "sum"):
        want_radio = _L("summing stack")
        canonical_type = "summing"
    elif st_norm in ("folder", "folder stack"):
        want_radio = _L("folder stack")
        canonical_type = "folder"
    else:
        raise ValueError(f"stack_type must be 'summing' or 'folder', got {stack_type!r}")

    _, app = _get_logic_app(activate=True)
    before_names = _header_names(app)
    resolved_members = _select_headers(app, tracks)

    _press_app_menu_item(app, _L("Track"), _L("Create Track Stack"), prefix=True)

    sheet = _find_sheet_or_dialog(app, timeout=3.0)
    if sheet is None:
        raise RuntimeError("Create Track Stack sheet/dialog did not appear.")

    nodes = _walk_bounded(sheet, 6)
    radio_target = None
    create_btn = None
    for el in nodes:
        r = str(_attr(el, "AXRole") or "")
        t = _norm(str(_attr(el, "AXTitle") or ""))
        d = _norm(str(_attr(el, "AXDescription") or ""))
        if r == "AXRadioButton" and (want_radio in t or want_radio in d):
            radio_target = el
        elif r == "AXButton" and t == _L("create"):
            create_btn = el

    if radio_target is not None:
        _press(radio_target)
        time.sleep(0.15)
    if create_btn is None:
        raise RuntimeError("Could not find 'Create' button in Create Track Stack sheet.")
    _press(create_btn)

    deadline = time.monotonic() + 4.0
    after_names = before_names
    while time.monotonic() < deadline:
        after_names = _header_names(app)
        if len(after_names) == len(before_names) + 1:
            break
        time.sleep(0.12)

    if len(after_names) != len(before_names) + 1:
        raise RuntimeError(
            f"Expected track count {len(before_names) + 1} after Create Track Stack, got {len(after_names)}"
        )

    sel = selected_tracks()
    stack_name = sel[0] if sel else next((n for n in after_names if n not in before_names), after_names[0])
    final_name = stack_name

    if name is not None and name.strip():
        ren = rename_track(stack_name, name.strip())
        final_name = ren.get("after") or name.strip()

    return {
        "ok": True,
        "stack_track": final_name,
        "initial_name": stack_name,
        "stack_type": canonical_type,
        "member_tracks": resolved_members,
        "track_count_before": len(before_names),
        "track_count_after": len(_header_names(app)),
    }


def flatten_track_stack(stack_track: str) -> dict[str, Any]:
    """Flatten an existing Track Stack via Track > Flatten Stack (zero keystrokes)."""
    _reject_master(stack_track, also_stereo_out=True)
    _, app = _get_logic_app(activate=True)
    before_names = _header_names(app)

    resolved = _select_headers(app, [stack_track])[0]
    _press_app_menu_item(app, _L("Track"), _L("Flatten Stack"))

    deadline = time.monotonic() + 3.5
    after_names = before_names
    while time.monotonic() < deadline:
        after_names = _header_names(app)
        if len(after_names) == len(before_names) - 1:
            break
        time.sleep(0.12)

    if len(after_names) != len(before_names) - 1:
        raise RuntimeError(
            f"Expected track count {len(before_names) - 1} after Flatten Stack, got {len(after_names)}"
        )

    return {
        "ok": True,
        "flattened_stack": resolved,
        "track_count_before": len(before_names),
        "track_count_after": len(after_names),
    }


# ---------------------------------------------------------------------------
# 5. create_aux_track
# ---------------------------------------------------------------------------

def _norm_bus_label(bus: int | str) -> str:
    if isinstance(bus, int):
        if not (1 <= bus <= 256):
            raise ValueError(f"Bus number must be 1..256, got {bus}")
        return f"Bus {bus}"
    s = str(bus).strip()
    m = re.fullmatch(r"(?:bus\s*)?(\d+)", s, re.I)
    if m:
        return f"Bus {int(m.group(1))}"
    return s


def _pick_bus_from_input_menu(app: Any, input_btn: Any, bus_label: str) -> str:
    """Open an Aux strip's input button menu, navigate into 'Bus' submenu, and select bus_label."""
    _close_open_menus(app)
    threading.Thread(target=lambda: AS.AXUIElementPerformAction(input_btn, "AXPress"), daemon=True).start()
    menu = _wait_open_menu(app, timeout=2.5, anchor_el=input_btn)
    if menu is None:
        raise RuntimeError("Aux input menu did not open.")

    want = _norm(bus_label)
    try:
        # Look for 'Bus' submenu item
        bus_item = None
        for it in _children(menu):
            if _norm(str(_attr(it, "AXTitle") or "")) == _L("bus"):
                bus_item = it
                break
        if bus_item is None:
            avail = [str(_attr(it, "AXTitle") or "") for it in _children(menu) if _attr(it, "AXTitle")]
            raise RuntimeError(f"'Bus' submenu not found in Aux input menu. Available: {avail}")

        # Logic exposes the submenu as an AXMenu child of the AXMenuItem
        sub_menus = [c for c in _children(bus_item) if _attr(c, "AXRole") == "AXMenu"]
        if not sub_menus:
            # Hover/press to populate submenu if lazy
            r = _rect(bus_item)
            if r:
                _click(r[0] + r[2] / 2.0, r[1] + r[3] / 2.0, clicks=1)
                time.sleep(0.25)
            sub_menus = [c for c in _children(bus_item) if _attr(c, "AXRole") == "AXMenu"]
        if not sub_menus:
            raise RuntimeError("'Bus' submenu has no AXMenu child.")

        def _find_in_menu(m: Any, depth: int = 0) -> tuple[Any, str] | None:
            for sub_it in _children(m):
                t = str(_attr(sub_it, "AXTitle") or "")
                nt = _norm(t)
                if nt == want or nt.startswith(want + " ") or nt.startswith(want + "("):
                    return sub_it, t
                if depth < 3:
                    nested = [c for c in _children(sub_it) if _attr(c, "AXRole") == "AXMenu"]
                    for nm in nested:
                        hit = _find_in_menu(nm, depth + 1)
                        if hit is not None:
                            return hit
            return None

        hit = _find_in_menu(sub_menus[0])
        chosen, chosen_title = hit if hit is not None else (None, "")
        if chosen is None:
            raise ValueError(f"{bus_label!r} not found in Aux input Bus submenu.")
        _press(chosen)
        time.sleep(0.25)
        return chosen_title
    finally:
        _close_open_menus(app)


def _pick_output_from_menu(app: Any, output_btn: Any, output: str) -> str:
    _close_open_menus(app)
    threading.Thread(target=lambda: AS.AXUIElementPerformAction(output_btn, "AXPress"), daemon=True).start()
    menu = _wait_open_menu(app, timeout=2.5, anchor_el=output_btn)
    if menu is None:
        raise RuntimeError("Aux output menu did not open.")
    want = _norm(output)
    try:
        # Check top-level items and one level of submenus (e.g. Output > Stereo Output, Bus > Bus N)
        for it in _children(menu):
            t = str(_attr(it, "AXTitle") or "")
            if _norm(t) == want:
                _press(it)
                time.sleep(0.25)
                return t
            for sub in _children(it):
                if _attr(sub, "AXRole") == "AXMenu":
                    for sit in _children(sub):
                        st = str(_attr(sit, "AXTitle") or "")
                        nst = _norm(st)
                        if nst == want or nst.startswith(want + " ") or nst.startswith(want + "("):
                            _press(sit)
                            time.sleep(0.25)
                            return st
        raise ValueError(f"Output {output!r} not found in Aux output menu.")
    finally:
        _close_open_menus(app)


def _rename_mixer_strip(app: Any, strip: Any, new_name: str) -> str:
    """Rename a Mixer-only channel strip (such as an Aux) via double-click + AXValue + AXConfirm (zero keystrokes)."""
    expected_before = _strip_name(strip)
    _reject_master(expected_before)
    la = _get_mixer_layout_area(app)
    if la is not None:
        _set_attr(la, "AXSelectedChildren", [strip])
        time.sleep(0.25)
    # Re-resolve strip fresh after selection in case Mixer scrolled
    fresh = _find_mixer_strip(app, expected_before)
    if fresh is not None:
        strip = fresh[0]
    name_el = _find_strip_child(strip, _L("name"), "AXTextField")
    if name_el is None:
        raise RuntimeError("Name field not found on Mixer strip.")
    field = None
    # First try zero-click AXFocused=True on the strip's AXTextField
    _set_attr(name_el, "AXFocused", True)
    time.sleep(0.12)
    f0 = _attr(app, "AXFocusedUIElement")
    if f0 is not None and _attr(f0, "AXRole") == "AXTextField" and _norm(str(_attr(f0, "AXValue") or "")) == _norm(expected_before):
        field = f0
    for attempt in range(2):
        if field is not None:
            break
        r = _rect(name_el)
        if r is None:
            raise RuntimeError("Could not read rect of Mixer strip name field.")
        _click(r[0] + r[2] / 2.0, r[1] + r[3] / 2.0, clicks=2)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            f = _attr(app, "AXFocusedUIElement")
            if f is not None and _attr(f, "AXRole") == "AXTextField":
                cur_val = str(_attr(f, "AXValue") or "")
                if _norm(cur_val) == _norm(expected_before):
                    field = f
                    break
                # Wrong field focused (never overwrite another strip!)
                AS.AXUIElementPerformAction(f, "AXCancel")
                time.sleep(0.1)
                break
            time.sleep(0.08)
        if field is not None:
            break
        time.sleep(0.2)
    if field is None:
        raise RuntimeError(f"Mixer strip rename field for {expected_before!r} did not open after double-click.")
    err = _set_attr(field, "AXValue", new_name)
    if err != 0:
        raise RuntimeError(f"Setting AXValue on Mixer rename field failed (err={err}).")
    AS.AXUIElementPerformAction(field, "AXConfirm")
    time.sleep(0.25)
    return new_name


@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, panes={'Mixer': True}, preserve_windows=True))
def create_aux_track(
    bus: int | str,
    name: str | None = None,
    output: str | None = None,
) -> dict[str, Any]:
    """Create a new Auxiliary channel strip in the Mixer, assign its Bus input, and optionally set output & name."""
    bus_label = _norm_bus_label(bus)
    _, app = _get_logic_app(activate=True)
    la = _get_mixer_layout_area(app)
    if la is None:
        raise RuntimeError("Mixer layout area not found (ensure Mixer pane is open).")

    before_strips = [
        _strip_name(c)
        for c in _children(la)
        if _attr(c, "AXRole") == "AXLayoutItem"
    ]

    _press_mixer_menu_item(app, _L("Options"), _L("Create New Auxiliary Channel Strip"))

    deadline = time.monotonic() + 4.0
    retry_at = time.monotonic() + 1.6
    retried = False
    new_strip = None
    new_name = ""
    while time.monotonic() < deadline:
        la2 = _get_mixer_layout_area(app)
        if la2 is not None:
            cur_items = [c for c in _children(la2) if _attr(c, "AXRole") == "AXLayoutItem"]
            if len(cur_items) > len(before_strips):
                # Find the newly created Aux strip
                for c in cur_items:
                    d = _strip_name(c)
                    if d not in before_strips:
                        new_strip = c
                        new_name = d
                        break
                if new_strip is None:
                    # Fallback to selected child in Mixer
                    sel_c = _attr(la2, "AXSelectedChildren") or []
                    if sel_c:
                        new_strip = sel_c[0]
                        new_name = _strip_name(new_strip)
                break
            elif not retried and time.monotonic() >= retry_at:
                retried = True
                try:
                    _press_mixer_menu_item(app, _L("Options"), _L("Create New Auxiliary Channel Strip"))
                except Exception:
                    pass
        time.sleep(0.12)

    if new_strip is None:
        raise RuntimeError("New Auxiliary channel strip did not appear in Mixer.")

    # Select the new Aux strip in Mixer
    la3 = _get_mixer_layout_area(app)
    if la3 is not None:
        _set_attr(la3, "AXSelectedChildren", [new_strip])
        time.sleep(0.15)

    # Set Input to bus_label (on Aux strips, AXDescription may be 'input', 'No Input', or 'Bus N'; fall back to track_io.pick_slots)
    in_btn = _find_strip_child(new_strip, _L("input"), "AXButton")
    if in_btn is None:
        from . import popup_menu as _pm, track_io as _tio
        _b = _pm.AXBackend(app)
        _slots = _tio.pick_slots(_tio._strip_buttons(_b, new_strip))
        if _slots.get("input"):
            in_btn = _slots["input"]["el"]
    if in_btn is None:
        raise RuntimeError(f"'input' button not found on new Aux strip {new_name!r}.")
    assigned_input = _pick_bus_from_input_menu(app, in_btn, bus_label)

    # Optional Output
    assigned_output = None
    if output is not None and output.strip():
        found_again = _find_mixer_strip(app, new_name)
        strip_ref = found_again[0] if found_again else new_strip
        out_btn = _find_strip_child(strip_ref, _L("output"), "AXButton")
        if out_btn is None:
            from . import popup_menu as _pm, track_io as _tio
            _b = _pm.AXBackend(app)
            _slots = _tio.pick_slots(_tio._strip_buttons(_b, strip_ref))
            if _slots.get("output"):
                out_btn = _slots["output"]["el"]
        if out_btn is None:
            raise RuntimeError(f"'output' button not found on Aux strip {new_name!r}.")
        assigned_output = _pick_output_from_menu(app, out_btn, output.strip())

    # Optional Rename
    final_name = new_name
    if name is not None and name.strip():
        found_again = _find_mixer_strip(app, new_name)
        strip_ref = found_again[0] if found_again else new_strip
        _rename_mixer_strip(app, strip_ref, name.strip())
        # Verify renamed strip appears in Mixer
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            chk = _find_mixer_strip(app, name.strip())
            if chk is not None:
                final_name = chk[1]
                break
            time.sleep(0.1)

    la_end = _get_mixer_layout_area(app)
    after_count = len([c for c in _children(la_end) if _attr(c, "AXRole") == "AXLayoutItem"]) if la_end else 0

    return {
        "ok": True,
        "aux_track": final_name,
        "initial_name": new_name,
        "bus": assigned_input,
        "output": assigned_output,
        "mixer_strip_count_before": len(before_strips),
        "mixer_strip_count_after": after_count,
    }

