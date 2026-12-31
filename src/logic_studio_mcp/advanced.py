"""Zero-keystroke Logic Pro 11.2.2 Advanced Mix Tools (Phase 11).

Tools:
- set_plugin_sidechain(track, slot_or_name, source): Route a plugin's Side Chain
  popup ('None'/'Internal', 'Bus 3', 'Track 1', 'Audio > Track 1', 'Bus > Bus 3', etc.).
- copy_channel_strip_setting(from_track, to_track): Copy/Paste Channel Strip
  Setting via Inspector/Mixer 'setting' button menu (zero keystrokes).
- set_track_power(track, enabled, restore_header_config=False): Toggle Track
  Power (On/Off) on the Arrange Track Header (enabling 'On/Off' via Track >
  Configure Track Header… popover if hidden).
- set_track_freeze(track, frozen, restore_header_config=False): Toggle Track
  Freeze on the Arrange Track Header (enabling 'Freeze' via Track > Configure
  Track Header… popover if hidden).
- write_plugin_param_ride(track, slot_or_name, param_name, start_bar, end_bar,
  start_value, end_value, steps=24): Write smooth Latch-mode plugin parameter
  automation in Controls view during real-time playback.
- reorder_plugin(track, from_slot, to_slot): Reorder/swap Audio FX insert slots
  on a channel strip using a smooth Quartz mouse drag (zero keystrokes).

All operations use bounded PyObjC Accessibility + Quartz (zero keystrokes) and
strictly reject Master.
"""
from __future__ import annotations

from .locale_strings import ui as _L

import plistlib
import re
import time
from typing import Any

import ApplicationServices as AS
import Quartz

from . import automation as _automation
from . import history as _history
from . import markers as _markers
from . import plugins as _plugins
from .appearance import (
    _attr,
    _children,
    _click,
    _ensure_selected,
    _find_header,
    _menu_item,
    _press,
    _rect,
)
from .architecture import (
    _close_open_menus,
    _find_strip_child,
    _get_strip_for_track,
    _reject_master,
    _wait_open_menu,
)
from .mcu import LogicMcu
from .plugins import (
    _get_logic_app,
    _get_main_window,
    _get_mixer_layout_area,
    _get_plugin_windows,
    _parse_controls_rows,
    _set_attr,
    _switch_to_controls_view,
)
from .routing import _ax_thread
from .sessions import resolve_active_project_path


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


# ---------------------------------------------------------------------------
# 1. set_plugin_sidechain
# ---------------------------------------------------------------------------

def _find_sidechain_popup(win: Any) -> Any | None:
    """Locate the Side Chain AXPopUpButton in an open Logic plugin window."""
    children = _children(win)
    for idx, ch in enumerate(children):
        if _attr(ch, "AXRole") == "AXStaticText" and _norm(str(_attr(ch, "AXValue") or "")) == "side chain:":
            for offset in (-1, 1, -2, 2):
                j = idx + offset
                if 0 <= j < len(children) and _attr(children[j], "AXRole") == "AXPopUpButton":
                    return children[j]
    for ch in children:
        if _attr(ch, "AXRole") == "AXPopUpButton":
            d = _norm(str(_attr(ch, "AXDescription") or _attr(ch, "AXTitle") or ""))
            if _L("side") in d and _L("chain") in d:
                return ch
    return None


def _match_sidechain_item(menu: Any, source: str) -> tuple[Any | None, str | None, list[str]]:
    """Find the target AXMenuItem inside the Side Chain popup menu (top-level or submenu).

    Supports:
      - 'None' / 'Off' / 'Internal' -> top-level 'Internal'
      - 'Audio > Track 1', 'Bus > Bus 3', 'Input > Input 1'
      - 'Track 1', 'Bus 3', 'Input 1' (searches submenus automatically)
    """
    raw = source.strip()
    n = _norm(raw)
    if n in ("none", "off", "internal"):
        want_cat: str | None = None
        want_item = _L("internal")
    elif ">" in raw:
        parts = [p.strip() for p in raw.split(">", 1)]
        want_cat = _norm(parts[0])
        want_item = _norm(parts[1])
    else:
        want_cat = None
        want_item = n

    avail: list[str] = []
    exact_match: tuple[Any, str] | None = None
    prefix_match: tuple[Any, str] | None = None
    substr_match: tuple[Any, str] | None = None

    for item in _children(menu):
        title = str(_attr(item, "AXTitle") or "").strip()
        if not title:
            continue
        t_norm = _norm(title)
        sub_children = _children(item)
        submenu = sub_children[0] if (sub_children and _attr(sub_children[0], "AXRole") == "AXMenu") else None

        if submenu is None:
            avail.append(title)
            if want_cat is None:
                if t_norm == want_item:
                    return item, title, avail
                if want_item in t_norm and substr_match is None:
                    substr_match = (item, title)
        else:
            if want_cat is not None and t_norm != want_cat:
                continue
            for sub_item in _children(submenu):
                st = str(_attr(sub_item, "AXTitle") or "").strip()
                if not st:
                    continue
                full_label = f"{title} > {st}"
                avail.append(full_label)
                st_norm = _norm(st)
                st_base = _norm(re.split(r"\s*(?:\(|\u2190|<-)", st, maxsplit=1)[0])
                if st_norm == want_item or st_base == want_item:
                    if exact_match is None:
                        exact_match = (sub_item, full_label)
                elif st_norm.startswith(want_item) or st_base.startswith(want_item):
                    if prefix_match is None:
                        prefix_match = (sub_item, full_label)
                elif want_item in st_norm:
                    if substr_match is None:
                        substr_match = (sub_item, full_label)

    chosen = exact_match or prefix_match or substr_match
    if chosen is not None:
        return chosen[0], chosen[1], avail
    return None, None, avail


def _child_menu(ctrl: Any) -> Any | None:
    for ch in _children(ctrl):
        if _attr(ch, "AXRole") == "AXMenu":
            return ch
    return None


def _cancel_child_menu(ctrl: Any) -> None:
    m = _child_menu(ctrl)
    if m is not None:
        try:
            AS.AXUIElementPerformAction(m, "AXCancel")
        except Exception:
            pass


def _sidechain_matches(after: str, before: str, want_internal: bool, want_token: str) -> bool:
    na = _norm(after)
    if want_internal:
        return na in ("internal", "none", "off")
    return bool(want_token and want_token in na) or (na != _norm(before) and bool(after))


def _poll_sidechain_value(
    sc_popup: Any,
    before: str,
    want_internal: bool,
    want_token: str,
    timeout: float = 0.5,
) -> tuple[str, bool]:
    deadline = time.monotonic() + timeout
    after = str(_attr(sc_popup, "AXValue") or "")
    while True:
        if _sidechain_matches(after, before, want_internal, want_token):
            return after, True
        if time.monotonic() >= deadline:
            return after, False
        time.sleep(0.05)
        after = str(_attr(sc_popup, "AXValue") or "")


def _find_submenu_pair(menu: Any, parent_title: str, leaf_title: str) -> tuple[Any | None, Any | None]:
    top_it = None
    for it in _children(menu):
        if str(_attr(it, "AXTitle") or "").strip().lower() == parent_title:
            top_it = it
            break
    if top_it is None:
        return None, None
    sub_menu = _child_menu(top_it)
    if sub_menu is None:
        return top_it, None
    leaf_it = None
    for sub_it in _children(sub_menu):
        st = str(_attr(sub_it, "AXTitle") or "").strip().lower()
        if st == leaf_title or leaf_title in st:
            leaf_it = sub_it
            if st == leaf_title:
                break
    return top_it, leaf_it


def _select_attr(el: Any) -> None:
    try:
        AS.AXUIElementSetAttributeValue(el, "AXSelected", True)
    except Exception:
        pass


def _hover_element(el: Any) -> bool:
    r = _rect(el)
    if r is None or r[2] <= 0 or r[3] <= 0:
        return False
    cx, cy = r[0] + r[2] * 0.5, r[1] + r[3] * 0.5
    ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (cx, cy), 0)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
    return True


def _open_sidechain_menu(app_el: Any, sc_popup: Any, timeout: float = 1.5) -> Any | None:
    for act in ("AXShowMenu", "AXPress"):
        _ax_thread(lambda a=act: AS.AXUIElementPerformAction(sc_popup, a), timeout=0.12)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            m = _child_menu(sc_popup)
            if m is not None:
                return m
            time.sleep(0.05)
    return None


def _reopen_sidechain_menu(app_el: Any, sc_popup: Any) -> Any | None:
    m = _child_menu(sc_popup)
    if m is not None:
        return m
    return _open_sidechain_menu(app_el, sc_popup, timeout=1.2)


def _press_sidechain_item(
    app_el: Any,
    sc_popup: Any,
    menu: Any,
    target_item: Any,
    label: str,
    before: str,
    want_internal: bool,
    want_token: str,
) -> tuple[int, str, bool]:
    if " > " not in label:
        _select_attr(target_item)
        rc = int(AS.AXUIElementPerformAction(target_item, "AXPress"))
        after, verified = _poll_sidechain_value(sc_popup, before, want_internal, want_token, timeout=0.8)
        return rc, after, verified

    parts = [p.strip() for p in label.split(" > ")]
    parent_title = parts[0].lower()
    leaf_title = parts[-1].lower()

    # Attempt 1 (pure AX): select parent submenu item + select leaf + AXPress leaf.
    # popup_menu.expand_submenu returns early when AXMenu already exists without selecting
    # the parent, leaving Logic's submenu unexpanded so AXPress on the child is ignored.
    top_it, sub_it = _find_submenu_pair(menu, parent_title, leaf_title)
    if top_it is not None:
        _select_attr(top_it)
        time.sleep(0.06)
        _, refreshed = _find_submenu_pair(menu, parent_title, leaf_title)
        if refreshed is not None:
            sub_it = refreshed
    press_el = sub_it if sub_it is not None else target_item
    _select_attr(press_el)
    time.sleep(0.04)
    rc = int(AS.AXUIElementPerformAction(press_el, "AXPress"))
    after, verified = _poll_sidechain_value(sc_popup, before, want_internal, want_token, timeout=0.45)
    if verified:
        return rc, after, True

    # Attempt 2 (pure AX): activate parent submenu via AXPress/AXShowMenu before pressing leaf.
    menu2 = _reopen_sidechain_menu(app_el, sc_popup)
    if menu2 is not None:
        top_it, sub_it = _find_submenu_pair(menu2, parent_title, leaf_title)
        if top_it is not None:
            _select_attr(top_it)
            _ax_thread(lambda: AS.AXUIElementPerformAction(top_it, "AXPress"), timeout=0.12)
            time.sleep(0.08)
            _, refreshed = _find_submenu_pair(menu2, parent_title, leaf_title)
            if refreshed is not None:
                sub_it = refreshed
            if sub_it is not None:
                _select_attr(sub_it)
                time.sleep(0.04)
                rc = int(AS.AXUIElementPerformAction(sub_it, "AXPress"))
                after, verified = _poll_sidechain_value(sc_popup, before, want_internal, want_token, timeout=0.5)
                if verified:
                    return rc, after, True

    # Attempt 3 (last-resort hover only, no click): let AppKit's NSMenu tracking open the submenu,
    # then press the leaf via AXPress.
    menu3 = _reopen_sidechain_menu(app_el, sc_popup)
    if menu3 is not None:
        top_it, sub_it = _find_submenu_pair(menu3, parent_title, leaf_title)
        if top_it is not None and _hover_element(top_it):
            time.sleep(0.12)
            _, refreshed = _find_submenu_pair(menu3, parent_title, leaf_title)
            if refreshed is not None:
                sub_it = refreshed
            if sub_it is not None:
                _select_attr(sub_it)
                time.sleep(0.04)
                rc = int(AS.AXUIElementPerformAction(sub_it, "AXPress"))
                after, verified = _poll_sidechain_value(sc_popup, before, want_internal, want_token, timeout=0.5)
                return rc, after, verified

    return rc, after, False


def set_plugin_sidechain(
    track: str,
    slot_or_name: str | int,
    source: str,
) -> dict[str, Any]:
    """Set a plugin's Side Chain source via AX (zero keystrokes) and verify read-back. Master rejected."""
    _reject_master(track)
    opened = _plugins.open_plugin(track, slot_or_name, controls_view=False)

    _, app_el = _get_logic_app(activate=True)
    p_wins = _get_plugin_windows(app_el)
    if not p_wins:
        raise RuntimeError(f"Plugin window did not open for {track!r} slot/name {slot_or_name!r}.")
    win = p_wins[0]
    sc_popup = None

    try:
        sc_deadline = time.monotonic() + 0.6
        while sc_popup is None:
            sc_popup = _find_sidechain_popup(win)
            if sc_popup is not None or time.monotonic() >= sc_deadline:
                break
            time.sleep(0.05)
        if sc_popup is None:
            raise RuntimeError(
                f"Plugin on {track!r} ({opened.get('window_title') or slot_or_name}) does not expose a Side Chain popup."
            )

        before = str(_attr(sc_popup, "AXValue") or "")
        want_internal = _norm(source) in ("none", "off", "internal")
        if want_internal and _norm(before) in ("internal", "none", "off"):
            return {
                "ok": True,
                "track": opened.get("track", track),
                "slot": opened.get("slot"),
                "before": before,
                "after": before,
                "selected": "Internal",
                "changed": False,
                "verified": True,
            }

        try:
            AS.AXUIElementPerformAction(win, "AXRaise")
        except Exception:
            pass
        _cancel_child_menu(sc_popup)
        menu = _open_sidechain_menu(app_el, sc_popup, timeout=1.5)
        if menu is None:
            raise RuntimeError("Side Chain popup menu did not open.")

        target_item, label, avail = _match_sidechain_item(menu, source)
        if target_item is None:
            AS.AXUIElementPerformAction(menu, "AXCancel")
            time.sleep(0.1)
            raise ValueError(
                f"Side Chain source {source!r} not found. Available (first 25): {avail[:25]}"
            )

        want_token = _norm(source.split(">")[-1])
        rc, after, verified = _press_sidechain_item(
            app_el, sc_popup, menu, target_item, label, before, want_internal, want_token
        )

        return {
            "ok": verified,
            "track": opened.get("track", track),
            "slot": opened.get("slot"),
            "before": before,
            "after": after,
            "selected": label,
            "press_rc": rc,
            "changed": _norm(before) != _norm(after),
            "verified": verified,
        }
    finally:
        if sc_popup is not None:
            _cancel_child_menu(sc_popup)
        _plugins.close_plugin_windows()


# ---------------------------------------------------------------------------
# 2. copy_channel_strip_setting
# ---------------------------------------------------------------------------

def _enclosing_strip(el: Any) -> Any | None:
    cur = el
    for _ in range(4):
        cur = _attr(cur, "AXParent")
        if cur is None:
            break
        if _attr(cur, "AXRole") == "AXLayoutItem":
            return cur
    return None


def _strip_plugin_names(strip: Any | None, track: str) -> list[str]:
    if strip is None:
        return _read_plugin_names(track)
    names = [name for _, name, _ in _strip_audio_fx_groups(strip)]
    if names and all(n.lower() == "audio plug-in" for n in names):
        return _read_plugin_names(track)
    return names


def _click_setting_menu_item(
    track: str,
    item_title: str,
    *,
    located: tuple[Any, Any, str, bool] | None = None,
) -> tuple[str, int]:
    """Open the channel strip 'setting' menu on track and press item_title."""
    from . import channel_strip_settings as css
    if located is not None:
        app_el, btn, resolved, positional = located
    else:
        app_el, btn, resolved, positional = css.locate(track)

    _cancel_child_menu(btn)
    _ax_thread(lambda: AS.AXUIElementPerformAction(btn, "AXPress"), timeout=0.1)
    menu = _wait_open_menu(app_el, timeout=2.0, anchor_el=btn)
    if menu is not None and positional:
        try:
            css.check_titles([_attr(mi, "AXTitle") for mi in _children(menu)], resolved)
        except RuntimeError:
            AS.AXUIElementPerformAction(menu, "AXCancel")
            raise
    if menu is None:
        raise RuntimeError(f"Channel Strip Setting menu did not open for {resolved!r}.")

    want = _norm(item_title)
    target = None
    avail: list[str] = []
    for mi in _children(menu):
        t = str(_attr(mi, "AXTitle") or "").strip()
        if not t:
            continue
        avail.append(t)
        if _norm(t) == want:
            target = mi
            break
    if target is None:
        AS.AXUIElementPerformAction(menu, "AXCancel")
        time.sleep(0.1)
        raise RuntimeError(f"Menu item {item_title!r} not found in Setting menu. Available: {avail[:20]}")

    rc = int(AS.AXUIElementPerformAction(target, "AXPress"))
    close_deadline = time.monotonic() + 0.35
    while time.monotonic() < close_deadline:
        if _child_menu(btn) is None:
            break
        time.sleep(0.03)
    return resolved, rc


def copy_channel_strip_setting(from_track: str, to_track: str) -> dict[str, Any]:
    from .project_ui import preserve_ui_windows as _preserve_ui_windows
    with _preserve_ui_windows(settle_s=0.15):
        return _copy_channel_strip_setting_inner(from_track, to_track)


def _copy_channel_strip_setting_inner(from_track: str, to_track: str) -> dict[str, Any]:
    """Copy Channel Strip Setting from from_track to to_track via AX 'setting' menu (zero keystrokes).

    Rejects Master (and Stereo Out as destination).
    """
    from . import channel_strip_settings as css
    _reject_master(from_track)
    _reject_master(to_track, also_stereo_out=True)

    src_resolved, rc_copy = _click_setting_menu_item(from_track, _L("Copy Channel Strip Setting"))
    dst_located = css.locate(to_track)
    _, dst_btn, dst_resolved, _ = dst_located
    dst_strip = _enclosing_strip(dst_btn)
    raw_before = [name for _, name, _ in _strip_audio_fx_groups(dst_strip)] if dst_strip is not None else []
    before_names = _strip_plugin_names(dst_strip, dst_resolved)

    dst_resolved, rc_paste = _click_setting_menu_item(
        dst_resolved, _L("Paste Channel Strip Setting"), located=dst_located
    )

    if dst_strip is not None:
        poll_deadline = time.monotonic() + 0.8
        raw_after = raw_before
        while time.monotonic() < poll_deadline:
            raw_after = [name for _, name, _ in _strip_audio_fx_groups(dst_strip)]
            if raw_after != raw_before:
                break
            time.sleep(0.05)
        after_names = _strip_plugin_names(dst_strip, dst_resolved)
    else:
        time.sleep(0.3)
        after_names = _read_plugin_names(dst_resolved)

    return {
        "ok": True,
        "from_track": src_resolved,
        "to_track": dst_resolved,
        "copy_rc": rc_copy,
        "paste_rc": rc_paste,
        "to_plugin_count_before": len(before_names),
        "to_plugin_count_after": len(after_names),
        "to_plugins_after": after_names,
    }


# ---------------------------------------------------------------------------
# 3. set_track_power & set_track_freeze
# ---------------------------------------------------------------------------

def _find_tracks_popover(app_el: Any) -> Any | None:
    """Find an open AXPopover inside the main window's Tracks group (bounded)."""
    mw = _get_main_window(app_el)
    tracks_grp = next(
        (c for c in _children(mw) if _attr(c, "AXDescription") == _L("Tracks")),
        None,
    )
    if tracks_grp is None:
        return None
    q: list[tuple[Any, int]] = [(tracks_grp, 0)]
    seen = 0
    while q and seen < 250:
        el, d = q.pop(0)
        seen += 1
        if _attr(el, "AXRole") == "AXPopover":
            return el
        desc = _attr(el, "AXDescription") or ""
        if d >= 6 or desc in (_L("Tracks contents"), _L("Library"), _L("Apple Loops")):
            continue
        for c in _children(el)[:40]:
            if desc == _L("Tracks header") and _attr(c, "AXRole") == "AXGroup":
                continue
            q.append((c, d + 1))
    return None


def _close_tracks_popover(app_el: Any) -> None:
    """Dismiss any open Track Header Configuration popover by clicking the main window title bar."""
    if _find_tracks_popover(app_el) is None:
        return
    mw = _get_main_window(app_el)
    r = _rect(mw)
    if r:
        _click(r[0] + r[2] / 2, r[1] + 12)
        time.sleep(0.25)


def _set_header_component_visible(app_el: Any, component_title: str, visible: bool) -> bool:
    """Ensure a Track Header component ('On/Off', 'Freeze', etc.) is shown/hidden via Track > Configure Track Header….

    Returns the previous visibility state (bool).
    """
    pop = _find_tracks_popover(app_el)
    if pop is None:
        # Ensure Tracks pane has focus so Track > Configure Track Header... opens its popover
        try:
            mw = _get_main_window(app_el)
            from .appearance import _track_headers
            hdrs = _track_headers(app_el)
            if hdrs:
                hr = _rect(hdrs[0][0])
                if hr:
                    _click(hr[0] + hr[2] - 20, hr[1] + hr[3] / 2)
                    time.sleep(0.15)
        except Exception:
            pass
        mi = _menu_item(app_el, _L("Track"), _L("Configure Track Header\u2026"))
        AS.AXUIElementPerformAction(mi, "AXPress")
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and pop is None:
            time.sleep(0.1)
            pop = _find_tracks_popover(app_el)
    if pop is None:
        raise RuntimeError("Track > Configure Track Header… popover did not open.")

    try:
        want = _norm(component_title)
        cb = None
        q: list[tuple[Any, int]] = [(pop, 0)]
        seen = 0
        while q and seen < 150:
            el, d = q.pop(0)
            seen += 1
            if _attr(el, "AXRole") == "AXCheckBox":
                t = _norm(str(_attr(el, "AXTitle") or _attr(el, "AXDescription") or ""))
                if t == want:
                    cb = el
                    break
            if d < 5:
                for c in _children(el)[:40]:
                    q.append((c, d + 1))
        if cb is None:
            raise RuntimeError(f"Checkbox {component_title!r} not found in Configure Track Header popover.")

        was_visible = bool(_attr(cb, "AXValue"))
        if was_visible != visible:
            _press(cb)
            time.sleep(0.25)
        return was_visible
    finally:
        _close_tracks_popover(app_el)


def _find_header_toggle(header_el: Any, keywords: tuple[str, ...]) -> Any | None:
    """Find a toggle button/checkbox on a Track Header matching any keyword in AXDescription/AXTitle."""
    for ch in _children(header_el):
        r = _attr(ch, "AXRole")
        if r not in ("AXCheckBox", "AXButton", "AXToggleButton"):
            continue
        label = _norm(f"{_attr(ch, 'AXDescription') or ''} {_attr(ch, 'AXTitle') or ''}")
        if any(k in label for k in keywords):
            return ch
    return None


def set_track_power(
    track: str,
    enabled: bool,
    restore_header_config: bool = False,
) -> dict[str, Any]:
    """Turn a track's Power (On/Off) button on or off via Arrange Track Header AX (zero keystrokes).

    Rejects Master and Stereo Out. Automatically exposes the 'On/Off' Track Header
    button via Track > Configure Track Header… if currently hidden.
    """
    _reject_master(track, also_stereo_out=True)
    _, app_el = _get_logic_app(activate=True)

    header, resolved = _find_header(app_el, track)
    btn = _find_header_toggle(header, (_L("on/off"), _L("power"), _L("track on")))
    was_visible: bool | None = None
    if btn is None:
        was_visible = _set_header_component_visible(app_el, _L("On/Off"), True)
        time.sleep(0.2)
        header, resolved = _find_header(app_el, track)
        btn = _find_header_toggle(header, (_L("on/off"), _L("power"), _L("track on")))
        if btn is None:
            if restore_header_config and was_visible is False:
                _set_header_component_visible(app_el, _L("On/Off"), False)
            raise RuntimeError(f"Track Power ('On/Off') button not found on Track Header for {resolved!r}.")

    try:
        before = bool(_attr(btn, "AXValue"))
        changed = False
        if before != bool(enabled):
            _press(btn)
            time.sleep(0.18)
            h_chk, _ = _find_header(app_el, resolved)
            b_chk = _find_header_toggle(h_chk, (_L("on/off"), _L("power"), _L("track on")))
            if b_chk is None or bool(_attr(b_chk, "AXValue")) != bool(enabled):
                r = _rect(b_chk or btn)
                if r is not None:
                    _click(r[0] + r[2] / 2, r[1] + r[3] / 2)
                time.sleep(0.22)
            changed = True
        header, resolved = _find_header(app_el, track)
        btn2 = _find_header_toggle(header, (_L("on/off"), _L("power"), _L("track on")))
        after = bool(_attr(btn2, "AXValue")) if btn2 is not None else before
        return {
            "ok": after == bool(enabled),
            "track": resolved,
            "before": before,
            "after": after,
            "changed": changed,
            "verified": after == bool(enabled),
            "header_component_was_visible": True if was_visible is None else was_visible,
        }
    finally:
        if restore_header_config and was_visible is False:
            _set_header_component_visible(app_el, _L("On/Off"), False)


def set_track_freeze(
    track: str,
    frozen: bool,
    restore_header_config: bool = False,
) -> dict[str, Any]:
    """Toggle a track's Freeze button via Arrange Track Header AX (zero keystrokes).

    Note: Logic Pro freezes tracks on the next playback pass; toggling the Freeze
    button arms/disarms freeze immediately without hanging. Rejects Master and Stereo Out.
    """
    _reject_master(track, also_stereo_out=True)
    _, app_el = _get_logic_app(activate=True)

    header, resolved = _find_header(app_el, track)
    btn = _find_header_toggle(header, (_L("freeze"),))
    was_visible: bool | None = None
    if btn is None:
        was_visible = _set_header_component_visible(app_el, _L("Freeze"), True)
        time.sleep(0.2)
        header, resolved = _find_header(app_el, track)
        btn = _find_header_toggle(header, (_L("freeze"),))
        if btn is None:
            if restore_header_config and was_visible is False:
                _set_header_component_visible(app_el, _L("Freeze"), False)
            raise RuntimeError(f"Track Freeze button not found on Track Header for {resolved!r}.")

    try:
        before = bool(_attr(btn, "AXValue"))
        changed = False
        if before != bool(frozen):
            _press(btn)
            time.sleep(0.18)
            h_chk, _ = _find_header(app_el, resolved)
            b_chk = _find_header_toggle(h_chk, (_L("freeze"),))
            if b_chk is None or bool(_attr(b_chk, "AXValue")) != bool(frozen):
                r = _rect(b_chk or btn)
                if r is not None:
                    _click(r[0] + r[2] / 2, r[1] + r[3] / 2)
                time.sleep(0.22)
            changed = True
        header, resolved = _find_header(app_el, track)
        btn2 = _find_header_toggle(header, (_L("freeze"),))
        after = bool(_attr(btn2, "AXValue")) if btn2 is not None else before
        return {
            "ok": after == bool(frozen),
            "track": resolved,
            "before": before,
            "after": after,
            "changed": changed,
            "verified": after == bool(frozen),
            "header_component_was_visible": True if was_visible is None else was_visible,
        }
    finally:
        if restore_header_config and was_visible is False:
            _set_header_component_visible(app_el, _L("Freeze"), False)


# ---------------------------------------------------------------------------
# 4. write_plugin_param_ride
# ---------------------------------------------------------------------------


def _set_strip_automation_mode(track: str, mode: str) -> dict[str, Any]:
    """Set automation mode ('Read', 'Touch', 'Latch', 'Write') via Inspector AX automation 'list' button."""
    app_el, strip, resolved = _get_strip_for_track(track)
    auto_grp = None
    for ch in _children(strip):
        if _attr(ch, "AXRole") == "AXGroup" and _L("automation") in str(_attr(ch, "AXDescription") or "").lower():
            auto_grp = ch
            break
    if auto_grp is None:
        # Fallback to MCU automation.set_automation_mode
        return _automation.set_automation_mode(resolved, mode)

    before_desc = str(_attr(auto_grp, "AXDescription") or "")
    list_btn = next((c for c in _children(auto_grp) if _attr(c, "AXRole") == "AXButton" and _attr(c, "AXDescription") == _L("list")), None)
    if list_btn is None:
        return _automation.set_automation_mode(resolved, mode)

    _close_open_menus(app_el)
    _ax_thread(lambda: AS.AXUIElementPerformAction(list_btn, "AXPress"))
    menu = _wait_open_menu(app_el, timeout=2.0, anchor_el=list_btn)
    if menu is None:
        return _automation.set_automation_mode(resolved, mode)

    want = _norm(mode)
    target = next((m for m in _children(menu) if _norm(str(_attr(m, "AXTitle") or "")) == want), None)
    if target is None:
        AS.AXUIElementPerformAction(menu, "AXCancel")
        time.sleep(0.15)
        raise ValueError(f"Automation mode {mode!r} not found in automation menu.")
    AS.AXUIElementPerformAction(target, "AXPress")
    time.sleep(0.25)

    # Re-read description
    _, strip2, _ = _get_strip_for_track(resolved)
    after_desc = ""
    for ch in _children(strip2):
        if _attr(ch, "AXRole") == "AXGroup" and _L("automation") in str(_attr(ch, "AXDescription") or "").lower():
            after_desc = str(_attr(ch, "AXDescription") or "")
            break
    return {
        "track": resolved,
        "before": before_desc,
        "after": after_desc,
        "requested": mode,
        "verified": want in _norm(after_desc),
    }


def write_plugin_param_ride(
    track: str,
    slot_or_name: str | int,
    param_name: str,
    start_bar: int,
    end_bar: int,
    start_value: float,
    end_value: float,
    steps: int = 24,
) -> dict[str, Any]:
    """Write a smooth plugin parameter automation ride in Latch mode via Controls view (zero keystrokes).

    Opens the plugin in Controls view, switches the track to Latch automation,
    locates playhead to start_bar, plays through end_bar while ramping param_name
    from start_value to end_value across steps, stops playback, returns the
    track to Read mode, and closes plugin windows. Rejects Master.
    """
    _reject_master(track)
    steps = max(2, int(steps))
    if end_bar <= start_bar:
        raise ValueError(f"end_bar ({end_bar}) must be greater than start_bar ({start_bar}).")

    bpm, sig_num = 120.0, 4
    try:
        proj = resolve_active_project_path(None)
        mp = proj / "Alternatives" / "000" / "MetaData.plist"
        if mp.is_file():
            meta = plistlib.loads(mp.read_bytes())
            bpm = float(meta.get("BeatsPerMinute") or bpm)
            sig_num = int(meta.get("SongSignatureNumerator") or sig_num)
    except Exception:
        pass
    sec_per_bar = (60.0 / bpm) * sig_num
    duration = max(0.6, (float(end_bar) - float(start_bar)) * sec_per_bar)

    # Locate playhead BEFORE opening the plugin window so Control Bar LCD & Go To Position dialog work cleanly
    _plugins.close_plugin_windows()
    _, _app_pre = _get_logic_app(activate=True)
    _mw_pre = _get_main_window(_app_pre)
    AS.AXUIElementPerformAction(_mw_pre, "AXRaise")
    time.sleep(0.15)
    _markers.set_playhead(int(start_bar), 1)
    undo_before = _history.get_undo_status()

    opened = _plugins.open_plugin(track, slot_or_name, controls_view=True)
    _, app_el = _get_logic_app(activate=True)
    p_wins = _get_plugin_windows(app_el)
    if not p_wins:
        raise RuntimeError(f"Plugin window did not open for {track!r} {slot_or_name!r}.")
    win = p_wins[0]
    if opened.get("view") != "Controls":
        _switch_to_controls_view(win)
    raw_params = _parse_controls_rows(win)

    q = param_name.strip().lower()
    target = next((p for p in raw_params if p["name"].lower() == q), None)
    if target is None:
        target = next((p for p in raw_params if q in p["name"].lower()), None)
    if target is None:
        _plugins.close_plugin_windows()
        avail = [p["name"] for p in raw_params]
        raise ValueError(f"Parameter {param_name!r} not found. Available: {avail[:30]}")
    if target["role"] != "AXSlider":
        _plugins.close_plugin_windows()
        raise ValueError(f"Parameter {target['name']!r} has role {target['role']!r}; expected AXSlider for continuous ride.")

    ctrl = target["_control"]
    mn, mx = target["min"], target["max"]

    def _clamp(v: float) -> float:
        if mn is not None:
            v = max(float(mn), v)
        if mx is not None:
            v = min(float(mx), v)
        return v

    s_val = _clamp(float(start_value))
    e_val = _clamp(float(end_value))
    before_val = target["value"]
    before_desc = target["value_description"]
    resolved_track = opened.get("track", track)

    own_mcu = False
    mcu = _automation._BOUND_MCU
    if mcu is None:
        mcu = LogicMcu("LogicMCP")
        own_mcu = True

    updates = 0
    mode_after: dict[str, Any] | None = None
    try:
        mcu.connect()
        if own_mcu:
            _automation.bind_mcu(mcu)
        _automation.set_automation_mode(resolved_track, "Latch")
        _set_attr(ctrl, "AXValue", s_val)
        time.sleep(0.05)

        stopped = False
        mcu.transport("play")
        time.sleep(0.08)
        t0 = time.monotonic()
        for i in range(steps + 1):
            frac = i / steps
            target_t = t0 + frac * duration
            now = time.monotonic()
            if target_t > now:
                time.sleep(target_t - now)
            val = s_val + (e_val - s_val) * frac
            _set_attr(ctrl, "AXValue", val)
            updates += 1

        time.sleep(0.06)
        mcu.transport("stop")
        stopped = True
        time.sleep(0.1)
    finally:
        if not stopped:
            try:
                mcu.transport("stop")
            except Exception:
                pass
        _plugins.close_plugin_windows()
        try:
            res_read = _automation.set_automation_mode(resolved_track, "Read")
            mode_after = {"after": res_read.get("raw_after") or res_read.get("after")}
        except Exception:
            pass
        if own_mcu:
            try:
                _automation.bind_mcu(None)
                mcu.close()
            except Exception:
                pass

    undo_after = _history.get_undo_status()
    wrote_automation = (
        undo_after.get("undo_title") != undo_before.get("undo_title")
        or "automation" in str(undo_after.get("undo_title") or "").lower()
    )

    return {
        "ok": True,
        "track": resolved_track,
        "slot": opened.get("slot"),
        "param": target["name"],
        "before": {"value": before_val, "value_description": before_desc},
        "start_bar": int(start_bar),
        "end_bar": int(end_bar),
        "start_value": s_val,
        "end_value": e_val,
        "steps": steps,
        "updates": updates,
        "bpm": bpm,
        "duration_sec": round(duration, 2),
        "mode_restored": mode_after.get("after") if isinstance(mode_after, dict) else None,
        "undo_before": undo_before.get("undo_title"),
        "undo_after": undo_after.get("undo_title"),
        "verified": wrote_automation,
    }


# ---------------------------------------------------------------------------
# 5. reorder_plugin
# ---------------------------------------------------------------------------

def _drag_mouse(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    steps: int = 24,
    duration: float = 0.5,
    hold_before: float = 0.22,
    hold_after: float = 0.15,
) -> None:
    """Perform a smooth Quartz left-button drag from (x0, y0) to (x1, y1) with Logic-friendly hold timing."""
    ev_move = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x0, y0), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_move)
    time.sleep(0.08)

    ev_down = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, (x0, y0), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_down)
    time.sleep(hold_before)

    # Small initial nudge to cross AppKit drag threshold
    dy = 2.0 if y1 >= y0 else -2.0
    ev_nudge = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDragged, (x0, y0 + dy), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_nudge)
    time.sleep(0.05)

    dt = max(0.012, duration / max(1, steps))
    for i in range(1, steps + 1):
        frac = i / steps
        xi = x0 + (x1 - x0) * frac
        yi = y0 + (y1 - y0) * frac
        ev_drag = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDragged, (xi, yi), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_drag)
        time.sleep(dt)

    time.sleep(hold_after)
    ev_up = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, (x1, y1), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_up)
    time.sleep(0.3)


def _strip_audio_fx_groups(strip: Any) -> list[tuple[Any, str, tuple[float, float, float, float]]]:
    """Return occupied Audio FX AXGroup slots on a strip as (el, name, rect) sorted top-to-bottom (slot 1 first)."""
    slots: list[tuple[Any, str, tuple[float, float, float, float]]] = []
    for ch in _children(strip):
        if _attr(ch, "AXRole") != "AXGroup":
            continue
        desc = str(_attr(ch, "AXDescription") or "").strip()
        if _L("automation") in desc.lower() or desc.lower().startswith(_L("bus")):
            continue
        sub = _children(ch)
        has_open = any(_attr(k, "AXDescription") == _L("open") for k in sub)
        if not has_open and desc != _L("audio plug-in"):
            continue
        r = _rect(ch)
        if r is not None and r[2] > 0 and r[3] > 0:
            slots.append((ch, desc, r))
    slots.sort(key=lambda item: item[2][1])
    return slots


def _read_plugin_names(track: str) -> list[str]:
    """Read actual plugin names on track; if strip AX reports generic 'audio plug-in', identify each slot via window title."""
    _, strip, _ = _get_strip_for_track(track)
    groups = _strip_audio_fx_groups(strip)
    names = [name for _, name, _ in groups]
    if names and all(n.lower() == "audio plug-in" for n in names):
        from .plugins import open_plugin, close_plugin_windows
        resolved: list[str] = []
        try:
            for idx in range(1, len(names) + 1):
                info = open_plugin(track, idx, controls_view=False)
                resolved.append(str(info.get("plugin_name") or info.get("window_title") or f"slot-{idx}"))
        finally:
            try:
                close_plugin_windows()
            except Exception:
                pass
        if len(resolved) == len(names):
            return resolved
    return names


def _held_plugin_drag(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    hold_before: float = 0.6,
    steps: int = 30,
    dt: float = 0.015,
    hold_after: float = 0.6,
) -> None:
    """Held left-button drag that Logic accepts for Mixer Audio FX slots.

    Press and hold on the slot name, keep the button down through small dragged
    steps, pause over the drop point, then release.
    """
    src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)

    def post(typ: int, x: float, y: float, click: int = 0) -> None:
        ev = Quartz.CGEventCreateMouseEvent(src, typ, (x, y), Quartz.kCGMouseButtonLeft)
        if click:
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, click)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    post(Quartz.kCGEventMouseMoved, x0, y0)
    time.sleep(0.15)
    post(Quartz.kCGEventLeftMouseDown, x0, y0, click=1)
    time.sleep(hold_before)

    px, py = x0, y0
    for i in range(1, steps + 1):
        frac = i / steps
        x = x0 + (x1 - x0) * frac
        y = y0 + (y1 - y0) * frac
        ev = Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventLeftMouseDragged, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaX, int(round(x - px)))
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaY, int(round(y - py)))
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        px, py = x, y
        time.sleep(dt)

    time.sleep(hold_after)
    post(Quartz.kCGEventLeftMouseUp, x1, y1, click=1)
    time.sleep(0.8)


def _mixer_strip_for_track(app_el: Any, resolved: str) -> Any:
    """Return the Mixer channel strip for a track, showing the Mixer pane if needed."""
    mixer_la = _get_mixer_layout_area(app_el)
    want = _norm(resolved)
    partial = None
    for st in _children(mixer_la):
        desc = str(_attr(st, "AXDescription") or "")
        if _norm(desc) == want:
            return st
        if want and want in _norm(desc) and partial is None:
            partial = st
    if partial is not None:
        return partial
    raise RuntimeError(f"Mixer channel strip for {resolved!r} not found")


def _slot_listing(track: str) -> list[dict[str, Any]]:
    from .plugins import list_track_plugins
    return list(list_track_plugins(track).get("plugins") or [])


def _expected_order(names: list[str], from_slot: int, to_slot: int) -> list[str]:
    out = list(names)
    moved = out.pop(from_slot - 1)
    out.insert(to_slot - 1, moved)
    return out


def reorder_plugin(track: str, from_slot: int, to_slot: int, allow_reinsert: bool = False) -> dict[str, Any]:
    """Move an Audio FX plugin to another insert slot by a held Mixer drag.

    1-based slots. Rejects Master. The drag presses and holds on the plugin name,
    moves with the button still down, and releases only after a pause over the
    drop point.

    Drop points on the Mixer:
    - Moving up: the top edge of the target slot (inserts before it).
    - Moving down, when the target is not the last occupied slot: the bottom edge
      of the target slot (inserts after it).
    - Moving down onto the last slot: adjacent lower-half swaps, one slot at a
      time. Dropping on or below the last slot either swaps the ends or leaves
      the source slot empty.

    Remove-and-reinsert can lose UAD internal state, so it runs only when
    allow_reinsert is true and the drag did not produce the requested order.
    """
    _reject_master(track)
    from_slot = int(from_slot)
    to_slot = int(to_slot)
    allow_reinsert = bool(allow_reinsert)
    if from_slot < 1 or to_slot < 1:
        raise ValueError("from_slot and to_slot must be >= 1.")

    from .plugins import close_plugin_windows
    try:
        close_plugin_windows()
    except Exception:
        pass

    app_el, _strip, resolved = _get_strip_for_track(track)
    listing = _slot_listing(resolved)
    before_names = [str(p.get("name") or "") for p in listing]
    slot_nums = [int(p.get("slot", i + 1)) for i, p in enumerate(listing)]
    if from_slot == to_slot:
        return {
            "ok": True,
            "verified": True,
            "track": resolved,
            "from_slot": from_slot,
            "to_slot": to_slot,
            "before": before_names,
            "after": before_names,
            "changed": False,
            "source": "none",
        }
    if len(before_names) < max(from_slot, to_slot):
        raise ValueError(
            f"Track {resolved!r} only has {len(before_names)} occupied Audio FX slot(s); cannot reorder {from_slot} -> {to_slot}."
        )
    if slot_nums != list(range(1, len(slot_nums) + 1)):
        raise ValueError(
            f"Track {resolved!r} has empty Audio FX slots between plugins ({slot_nums}); compact them before reordering."
        )

    target_order = _expected_order(before_names, from_slot, to_slot)
    try:
        AS.AXUIElementPerformAction(_get_main_window(app_el), "AXRaise")
    except Exception:
        pass

    drags: list[dict[str, Any]] = []

    def current_names() -> list[str]:
        return [str(p.get("name") or "") for p in _slot_listing(resolved)]

    def do_drag(src_slot: int, dst_slot: int, drop: str) -> None:
        slots = []
        for _attempt in range(4):
            mixer_strip = _mixer_strip_for_track(app_el, resolved)
            slots = _strip_audio_fx_groups(mixer_strip)
            if len(slots) >= max(src_slot, dst_slot):
                break
            time.sleep(0.25)
        if len(slots) < max(src_slot, dst_slot):
            raise RuntimeError(
                f"Mixer strip for {resolved!r} shows {len(slots)} Audio FX slot(s); need {max(src_slot, dst_slot)}."
            )
        _, _, r_from = slots[src_slot - 1]
        _, _, r_to = slots[dst_slot - 1]
        x0 = r_from[0] + r_from[2] * 0.5
        y0 = r_from[1] + r_from[3] * 0.5
        x1 = r_to[0] + r_to[2] * 0.5
        if drop == "boundary_above":
            y1 = r_to[1]
        elif drop == "boundary_below":
            y1 = r_to[1] + r_to[3]
        elif drop == "lower":
            y1 = r_to[1] + r_to[3] * 0.8
        else:
            raise ValueError(drop)
        drags.append({
            "from_slot": src_slot,
            "to_slot": dst_slot,
            "drop": drop,
            "from": [round(x0, 1), round(y0, 1)],
            "to": [round(x1, 1), round(y1, 1)],
        })
        _held_plugin_drag(x0, y0, x1, y1)

    n = len(before_names)
    drag_error = None
    try:
        if from_slot > to_slot:
            do_drag(from_slot, to_slot, "boundary_above")
        elif to_slot < n:
            do_drag(from_slot, to_slot, "boundary_below")
        else:
            for pos in range(from_slot, to_slot):
                do_drag(pos, pos + 1, "lower")
                step_names = current_names()
                # Each adjacent downward step should swap the plugin with the next slot.
                if step_names == before_names and pos == from_slot:
                    break
    except Exception as exc:
        drag_error = f"{type(exc).__name__}: {exc}"

    try:
        close_plugin_windows()
    except Exception:
        pass
    after_names = current_names()
    verified = after_names == target_order
    used_source = "mixer_held_drag" if verified else None

    reinsert_info = None
    if not verified and allow_reinsert:
        reinsert_info = _reorder_via_reinsert(resolved, before_names, from_slot, to_slot)
        after_names = current_names()
        verified = after_names == target_order
        used_source = "reinsert_with_params"

    out: dict[str, Any] = {
        "ok": verified,
        "verified": verified,
        "track": resolved,
        "from_slot": from_slot,
        "to_slot": to_slot,
        "before": before_names,
        "after": after_names,
        "target": target_order,
        "changed": after_names != before_names,
        "source": used_source,
        "drags": drags,
        "allow_reinsert": allow_reinsert,
    }
    if drag_error:
        out["drag_error"] = drag_error
    if not verified and not allow_reinsert:
        out["error"] = (
            "Held Mixer drag did not produce the requested plugin order. "
            "Remove-and-reinsert was not used because allow_reinsert is false."
        )
    if reinsert_info is not None:
        out["reinsert"] = reinsert_info
    return out


def _reorder_via_reinsert(track: str, before_names: list[str], from_slot: int, to_slot: int) -> dict[str, Any]:
    """Safe fallback: snapshot params + bypass for affected suffix slots, remove, re-insert in target order, restore & verify."""
    from . import plugins as _pl
    min_idx = min(from_slot, to_slot) - 1  # 0-based start of affected suffix
    cur_list = _pl.list_track_plugins(track).get("plugins") or []
    bypass_by_slot = {int(p.get("slot", i + 1)): bool(p.get("bypassed", False)) for i, p in enumerate(cur_list)}

    # 1. Snapshot params and bypass for each slot in the affected suffix
    snapshots: list[dict[str, Any]] = []
    for idx in range(min_idx, len(before_names)):
        slot_num = idx + 1
        name = before_names[idx]
        params: dict[str, Any] = {}
        try:
            pr = _pl.get_plugin_params(track, slot_or_name=slot_num)
            for item in (pr.get("parameters") or pr.get("params") or []):
                if isinstance(item, dict) and item.get("name") is not None and item.get("value") is not None:
                    params[str(item["name"])] = item["value"]
        except Exception:
            pass
        snapshots.append({"name": name, "bypassed": bypass_by_slot.get(slot_num, False), "params": params})
    try:
        _pl.close_plugin_windows()
    except Exception:
        pass

    # Reorder snapshot list identically to target_order[min_idx:]
    rel_from = (from_slot - 1) - min_idx
    rel_to = (to_slot - 1) - min_idx
    moved_snap = snapshots.pop(rel_from)
    snapshots.insert(rel_to, moved_snap)

    # 2. Remove affected suffix slots bottom-to-top
    for slot_num in range(len(before_names), min_idx, -1):
        _pl.remove_plugin(track, slot_or_name=slot_num)
        time.sleep(0.15)

    # 3. Re-insert plugins in new target order
    for snap in snapshots:
        _pl.insert_plugin(track, plugin_name=snap["name"])
        time.sleep(0.2)
    try:
        _pl.close_plugin_windows()
    except Exception:
        pass

    # 4. Restore any non-default params and bypass state with read-back verification
    restored_summary: list[dict[str, Any]] = []
    for offset, snap in enumerate(snapshots):
        new_slot = min_idx + 1 + offset
        restored_count = 0
        verified_count = 0
        if snap["params"]:
            try:
                cur_pr = _pl.get_plugin_params(track, slot_or_name=new_slot)
                cur_map = {
                    str(item["name"]): item["value"]
                    for item in (cur_pr.get("parameters") or cur_pr.get("params") or [])
                    if isinstance(item, dict) and item.get("name") is not None
                }
                for pname, pval in snap["params"].items():
                    if cur_map.get(pname) == pval:
                        continue
                    try:
                        sr = _pl.set_plugin_param(track, slot_or_name=new_slot, param_name=pname, value=pval)
                        restored_count += 1
                        if isinstance(sr, dict) and sr.get("verified", sr.get("ok", True)):
                            verified_count += 1
                    except Exception:
                        pass
            except Exception:
                pass
        if snap["bypassed"]:
            try:
                _pl.toggle_plugin_bypass(track, slot_or_name=new_slot, bypass=True)
            except Exception:
                pass
        restored_summary.append({
            "slot": new_slot,
            "name": snap["name"],
            "saved_params": len(snap["params"]),
            "restored_params": restored_count,
            "verified_params": verified_count,
            "bypassed": snap["bypassed"],
        })
    try:
        _pl.close_plugin_windows()
    except Exception:
        pass
    return {"method": "remove_and_reinsert", "suffix_start_slot": min_idx + 1, "slots": restored_summary}
