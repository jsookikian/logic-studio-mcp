"""Zero-keystroke Logic Pro 11.2.2 Playhead, Cycle Locators, Track/Region Listing, and Region Inspector Tools."""
from __future__ import annotations

from .locale_strings import ui as _L, read_ax as _locale_ax

import plistlib
import re
import time
from typing import Any

import AppKit
import ApplicationServices as AS

from .bounce import _set_time_group
from .plugins import _find_layout_area, _get_logic_app, _get_main_window, _get_mixer_layout_area, _get_strip_plugins
from .sessions import resolve_active_project_path

LOCATOR_DESC_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")


def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    from .master_guard import safe_ax_perform
    return safe_ax_perform(el, "AXPress")


def _find_lcd_group(container: Any, max_depth: int = 2) -> Any | None:
    """Find the LCD / Transport Display group inside Control Bar (Logic 11) or AXToolbar (Logic 13)."""
    wanted_descs = {_L("Control Bar"), _L("Transport Display"), "Transport Display", "Control Bar"}
    stack: list[tuple[Any, int]] = [(c, 0) for c in reversed(_children(container))]
    while stack:
        node, depth = stack.pop()
        if _attr(node, "AXRole") == "AXGroup" and (_attr(node, "AXDescription") or "") in wanted_descs:
            return node
        if depth < max_depth:
            for ch in reversed(_children(node)):
                stack.append((ch, depth + 1))
    return None


def _get_control_bar_and_lcd(app_el: Any) -> tuple[Any, Any]:
    main_win = _get_main_window(app_el)
    kids = _children(main_win)
    # Logic 11: AXGroup with AXDescription == 'Control Bar'. Logic 13: AXToolbar.
    ctrl_bar = next(
        (c for c in kids if _attr(c, "AXRole") in ("AXGroup", "AXToolbar") and _attr(c, "AXDescription") == _L("Control Bar")),
        None,
    )
    if ctrl_bar is None:
        for c in kids:
            if _attr(c, "AXRole") == "AXToolbar":
                if _find_lcd_group(c, max_depth=3) is not None:
                    ctrl_bar = c
                    break
    if ctrl_bar is None:
        raise RuntimeError("Control Bar / Transport Toolbar not found in Logic Pro main window")
    lcd = _find_lcd_group(ctrl_bar, max_depth=3)
    if lcd is None:
        raise RuntimeError("Control Bar LCD / Transport Display group not found")
    return ctrl_bar, lcd


def _set_display_mode(lcd: Any, target: str) -> str:
    dm_pb = next(
        (c for c in _children(lcd) if _attr(c, "AXRole") == "AXPopUpButton" and _attr(c, "AXDescription") == _L("Display Mode")),
        None,
    )
    if dm_pb is None:
        raise RuntimeError("LCD Display Mode popup not found")
    cur = str(_attr(dm_pb, "AXValue") or "")
    if cur == target:
        return cur
    for action in ("AXShowMenu", "AXPress", "AXShowMenu"):
        AS.AXUIElementPerformAction(dm_pb, action)
        time.sleep(0.22)
        menus = [c for c in _children(dm_pb) if _attr(c, "AXRole") == "AXMenu"]
        if menus:
            for mi in _children(menus[0]):
                if (_attr(mi, "AXTitle") or "") == target:
                    _press(mi)
                    time.sleep(0.3)
                    break
        if str(_attr(dm_pb, "AXValue") or "") == target:
            return target
    return str(_attr(dm_pb, "AXValue") or "")


def get_playhead() -> dict[str, Any]:
    """Read live playhead position (bar, beat, div, tick) from Logic Pro's Control Bar LCD via AX (zero keystrokes)."""
    _, app_el = _get_logic_app(activate=False)
    _, lcd = _get_control_bar_and_lcd(app_el)
    ph_grp = next(
        (
            c for c in _children(lcd)
            if _attr(c, "AXRole") == "AXGroup"
            and _attr(c, "AXDescription") == _L("Playhead Position")
            and any(_attr(k, "AXDescription") == _L("bar") for k in _children(c))
        ),
        None,
    )
    if ph_grp is None:
        raise RuntimeError("Playhead Position group not found in Control Bar LCD")

    vals: dict[str, int] = {"bar": 1, "beat": 1, "division": 1, "tick": 1}
    for k in _children(ph_grp):
        d = str(_attr(k, "AXDescription") or "")
        if d in vals:
            v = _attr(k, "AXValue")
            if v is not None:
                vals[d] = int(round(float(v)))

    return {
        "bar": vals["bar"],
        "beat": vals["beat"],
        "div": vals["division"],
        "tick": vals["tick"],
        "formatted": f"{vals['bar']} {vals['beat']} {vals['division']} {vals['tick']}",
    }


def set_playhead(bar: int, beat: int = 1) -> dict[str, Any]:
    """Move Logic Pro's playhead to exact bar & beat via Navigate > Go To > Position... (zero keystrokes)."""
    if bar < 1 or beat < 1:
        raise ValueError("bar and beat must be >= 1")
    _, app_el = _get_logic_app(activate=True)
    before = get_playhead()

    # Open Navigate > Go To > Position… via menu bar AXPress
    mb = _attr(app_el, "AXMenuBar")
    nav_mbi = [m for m in _children(mb) if _attr(m, "AXTitle") == _L("Navigate")][0]
    goto_mi = [m for m in _children(_children(nav_mbi)[0]) if _attr(m, "AXTitle") == _L("Go To")][0]
    pos_mi = [m for m in _children(_children(goto_mi)[0]) if (_attr(m, "AXTitle") or "").startswith(_L("Position"))][0]
    _press(pos_mi)

    win = None
    for _ in range(25):
        for w in list(_attr(app_el, "AXWindows") or []):
            if (_attr(w, "AXTitle") or "") == _L("Go To Position"):
                win = w
                break
        if win is not None:
            break
        time.sleep(0.1)
    if win is None:
        raise RuntimeError("Go To Position dialog did not open")

    try:
        # Second '\t...' AXGroup is 'New:' (first is 'Current:')
        time_groups = [
            c for c in _children(win)
            if _attr(c, "AXRole") == "AXGroup"
            and isinstance(_attr(c, "AXValue"), str)
            and _attr(c, "AXValue").startswith("\t")
        ]
        if len(time_groups) < 2:
            raise RuntimeError(f"Expected 2 time groups in Go To Position, found {len(time_groups)}")
        new_grp = time_groups[1]
        actual = _set_time_group(new_grp, bar, beat)

        ok_btn = [c for c in _children(win) if _attr(c, "AXRole") == "AXButton" and _attr(c, "AXTitle") == _L("OK")][0]
        _press(ok_btn)
        time.sleep(0.2)
    except Exception:
        for c in _children(win):
            if _attr(c, "AXRole") == "AXButton" and _attr(c, "AXTitle") == _L("Cancel"):
                _press(c)
                time.sleep(0.15)
                break
        raise

    after = get_playhead()
    return {
        "before": before["formatted"],
        "requested": f"{bar} {beat} 1 1",
        "dialog_set": f"{actual[0]} {actual[1]} {actual[2]} {actual[3]}",
        "after": after["formatted"],
        "verified": after["bar"] == bar and after["beat"] == beat,
    }


def _set_lcd_locator(grp: Any, target_bar: int, target_beat: int = 1) -> tuple[int, int, int, int]:
    """Adjust a Custom-LCD Cycle Locator AXGroup (bar, beat, division, tick) safely with zero keystrokes."""
    sliders = {str(_attr(k, "AXDescription") or ""): k for k in _children(grp)}
    bar_sl = sliders["bar"]
    beat_sl = sliders["beat"]
    div_sl = sliders.get("division")
    tick_sl = sliders.get("tick")

    from .master_guard import assert_not_master_ax, safe_ax_perform, safe_ax_set_attr
    for _sl in (bar_sl, beat_sl, div_sl, tick_sl):
        if _sl is not None:
            assert_not_master_ax(_sl, "_set_lcd_locator")
            if str(_attr(_sl, "AXRole") or "") != "AXSlider":
                raise RuntimeError("_set_lcd_locator: locator segment is not an AXSlider")
    # Try direct AXValue first, then step cleanly by 1-bar/N-bar increments (never oscillating)
    cur = int(round(float(_attr(bar_sl, "AXValue"))))
    if cur != target_bar:
        safe_ax_set_attr(bar_sl, "AXValue", float(target_bar))
        time.sleep(0.05)

    for _ in range(400):
        cur = int(round(float(_attr(bar_sl, "AXValue"))))
        diff = target_bar - cur
        if diff == 0:
            break
        action = "AXIncrement" if diff > 0 else "AXDecrement"
        # Measure single step size to avoid overshoot
        safe_ax_perform(bar_sl, action)
        nxt = int(round(float(_attr(bar_sl, "AXValue"))))
        step = abs(nxt - cur)
        if step == 0:
            break
        rem = target_bar - nxt
        if (diff > 0 and rem <= 0) or (diff < 0 and rem >= 0):
            # If we crossed or hit target, fine-step with AXValue +/- 1 if needed
            if rem != 0:
                for _ in range(abs(rem) + 2):
                    c = int(round(float(_attr(bar_sl, "AXValue"))))
                    if c == target_bar:
                        break
                    safe_ax_set_attr(bar_sl, "AXValue", float(c + (1 if target_bar > c else -1)))
            break
        n_steps = abs(rem) // step
        for _ in range(min(n_steps, 40)):
            safe_ax_perform(bar_sl, action)

    # Align beat, division, tick to (target_beat, 1, 1)
    for sl, want in ((beat_sl, target_beat), (div_sl, 1), (tick_sl, 1)):
        if sl is None:
            continue
        for _ in range(25):
            cur = int(round(float(_attr(sl, "AXValue"))))
            diff = want - cur
            if diff == 0:
                break
            safe_ax_set_attr(sl, "AXValue", float(cur + (1 if diff > 0 else -1)))
            nxt = int(round(float(_attr(sl, "AXValue"))))
            if nxt == cur:
                safe_ax_perform(sl, "AXIncrement" if diff > 0 else "AXDecrement")
                if int(round(float(_attr(sl, "AXValue")))) == cur:
                    break

    return (
        int(round(float(_attr(bar_sl, "AXValue")))),
        int(round(float(_attr(beat_sl, "AXValue")))),
        int(round(float(_attr(div_sl, "AXValue")))) if div_sl is not None else 1,
        int(round(float(_attr(tick_sl, "AXValue")))) if tick_sl is not None else 1,
    )


def _find_cycle_locators(lcd: Any) -> tuple[Any, Any]:
    loc_groups = []
    for c in _children(lcd):
        if _attr(c, "AXRole") == "AXGroup":
            desc = str(_attr(c, "AXDescription") or "")
            if LOCATOR_DESC_RE.match(desc):
                loc_groups.append(c)
    if len(loc_groups) < 2:
        raise RuntimeError(f"Expected 2 Cycle Locator groups in Custom LCD, found {len(loc_groups)}")
    return loc_groups[0], loc_groups[1]


def set_cycle_range(start_bar: int, end_bar: int, enabled: bool = True, mcu: Any = None) -> dict[str, Any]:
    """Set Cycle Left/Right locators and Cycle ON/OFF cleanly via Custom LCD AX (zero keystrokes), restoring LCD mode."""
    if end_bar <= start_bar:
        raise ValueError("end_bar must be greater than start_bar")

    _, app_el = _get_logic_app(activate=True)
    ctrl_bar, lcd = _get_control_bar_and_lcd(app_el)

    dm_pb = next(
        (c for c in _children(lcd) if _attr(c, "AXRole") == "AXPopUpButton" and _attr(c, "AXDescription") == _L("Display Mode")),
        None,
    )
    orig_dm = str(_attr(dm_pb, "AXValue") or "") if dm_pb is not None else ""
    cycle_cb = next((c for c in _children(ctrl_bar) if _attr(c, "AXRole") == "AXCheckBox" and _attr(c, "AXTitle") == _L("Cycle")), None)
    before_enabled = bool(_attr(cycle_cb, "AXValue")) if cycle_cb is not None else None

    try:
        need_custom = orig_dm != _L("Custom")
        if not need_custom:
            try:
                _find_cycle_locators(lcd)
            except RuntimeError:
                need_custom = True
        if need_custom:
            # Re-selecting Custom (or briefly toggling Cycle when already Custom) forces Logic to materialize Cycle Locators
            if orig_dm == _L("Custom") and cycle_cb is not None and not before_enabled:
                _press(cycle_cb)
                time.sleep(0.15)
            _set_display_mode(lcd, _L("Custom"))
            for _ in range(15):
                time.sleep(0.1)
                ctrl_bar, lcd = _get_control_bar_and_lcd(app_el)
                try:
                    _find_cycle_locators(lcd)
                    break
                except RuntimeError:
                    pass

        left_grp, right_grp = _find_cycle_locators(lcd)
        before_left = str(_attr(left_grp, "AXDescription") or "").strip()
        before_right = str(_attr(right_grp, "AXDescription") or "").strip()
        cur_right_bar = int(round(float(_attr([k for k in _children(right_grp) if _attr(k, "AXDescription") == _L("bar")][0], "AXValue"))))

        # Order updates so Left never gets clamped by Right
        if end_bar > cur_right_bar:
            actual_right = _set_lcd_locator(right_grp, end_bar, 1)
            actual_left = _set_lcd_locator(left_grp, start_bar, 1)
        else:
            actual_left = _set_lcd_locator(left_grp, start_bar, 1)
            actual_right = _set_lcd_locator(right_grp, end_bar, 1)

        time.sleep(0.12)
        ctrl_bar_cur, _ = _get_control_bar_and_lcd(app_el)
        cycle_cb = next((c for c in _children(ctrl_bar_cur) if _attr(c, "AXRole") == "AXCheckBox" and _attr(c, "AXTitle") == _L("Cycle")), cycle_cb)
        if cycle_cb is not None and bool(_attr(cycle_cb, "AXValue")) != bool(enabled):
            _press(cycle_cb)
            time.sleep(0.18)
        if cycle_cb is not None and bool(_attr(cycle_cb, "AXValue")) != bool(enabled) and mcu is not None:
            mcu.transport("cycle")
            time.sleep(0.35)
        ctrl_bar2, _ = _get_control_bar_and_lcd(app_el)
        cycle_cb2 = next((c for c in _children(ctrl_bar2) if _attr(c, "AXRole") == "AXCheckBox" and _attr(c, "AXTitle") == _L("Cycle")), None)
        after_enabled = bool(_attr(cycle_cb2, "AXValue")) if cycle_cb2 is not None else None
    finally:
        if orig_dm and orig_dm != _L("Custom"):
            _set_display_mode(lcd, orig_dm)

    return {
        "before": {"left": before_left, "right": before_right, "enabled": before_enabled},
        "after": {
            "left": f"{actual_left[0]} {actual_left[1]} {actual_left[2]} {actual_left[3]}",
            "right": f"{actual_right[0]} {actual_right[1]} {actual_right[2]} {actual_right[3]}",
            "enabled": after_enabled,
        },
        "verified": actual_left[0] == start_bar and actual_right[0] == end_bar and after_enabled == bool(enabled),
    }


def list_tracks_and_regions() -> dict[str, Any]:
    """List all Mixer tracks (order, level, mute, solo, automation mode, plugins) + active project metadata & takes."""
    _, app_el = _get_logic_app(activate=False)
    la = _get_mixer_layout_area(app_el)
    tracks = []
    for idx, strip in enumerate(_children(la), 1):
        name = str(_attr(strip, "AXDescription") or "").strip()
        mute = None
        solo = None
        vol_text = None
        auto_desc = None
        for ch in _children(strip):
            d = str(_attr(ch, "AXDescription") or "")
            if d == _L("mute"):
                mute = str(_attr(ch, "AXValue") or "") == "on"
            elif d == _L("solo"):
                solo = str(_attr(ch, "AXValue") or "") == "on"
            elif d == _L("volume fader level"):
                vol_text = str(_attr(ch, "AXTitle") or "")
            elif _L("automation") in d.lower():
                auto_desc = d
        plugs = [p["name"] for p in _get_strip_plugins(strip)]
        tracks.append(
            {
                "index": idx,
                "name": name,
                "volume": vol_text,
                "mute": mute,
                "solo": solo,
                "automation": auto_desc,
                "plugins": plugs,
            }
        )

    proj_info: dict[str, Any] = {}
    try:
        proj = resolve_active_project_path(None)
        proj_info["project_path"] = str(proj)
        mp = proj / "Alternatives" / "000" / "MetaData.plist"
        if mp.is_file():
            meta = plistlib.loads(mp.read_bytes())
            proj_info["bpm"] = meta.get("BeatsPerMinute")
            proj_info["sample_rate"] = meta.get("SampleRate")
            proj_info["time_signature"] = f"{meta.get('SongSignatureNumerator', 4)}/{meta.get('SongSignatureDenominator', 4)}"
            proj_info["number_of_tracks"] = meta.get("NumberOfTracks")
            proj_info["used_audio_files_count"] = len(meta.get("AudioFiles") or [])
            proj_info["unused_audio_files_count"] = len(meta.get("UnusedAudioFiles") or [])
    except Exception as e:
        proj_info["error"] = str(e)

    from .track_ids import assign_track_ids
    assign_track_ids(tracks)
    return {
        "project": proj_info,
        "playhead": get_playhead(),
        "track_count": len(tracks),
        "tracks": tracks,
    }


def _find_region_inspector_table(app_el: Any) -> tuple[str, Any]:
    main_win = _get_main_window(app_el)
    insp = next(
        (c for c in _children(main_win) if _attr(c, "AXRole") == "AXGroup" and _attr(c, "AXDescription") == _L("Inspector")),
        None,
    )
    if insp is None:
        raise RuntimeError("Inspector pane not found")
    insp_list = _children(insp)[0]
    reg_box = _children(insp_list)[0]
    sel_label = ""
    table = None
    for ch in _children(reg_box):
        r = _attr(ch, "AXRole")
        if r == "AXTextField":
            sel_label = str(_attr(ch, "AXValue") or "")
        elif r == "AXScrollArea":
            for sub in _children(ch):
                if _attr(sub, "AXRole") in ("AXTable", "AXOutline"):
                    table = sub
                    break
    if table is None:
        raise RuntimeError("Region Inspector parameter table not found")
    return sel_label, table


def get_region_inspector() -> dict[str, Any]:
    """Read the currently selected region(s) and exposed parameters from Logic Pro's Region Inspector via AX."""
    _, app_el = _get_logic_app(activate=False)
    sel_label, table = _find_region_inspector_table(app_el)
    rows_out = []
    for row in _children(table):
        if _attr(row, "AXRole") != "AXRow":
            continue
        elems: list[tuple[str, Any, Any]] = []
        def grab(e: Any, d: int = 0) -> None:
            r = _attr(e, "AXRole") or ""
            if r in ("AXTextField", "AXStaticText", "AXCheckBox", "AXPopUpButton", "AXSlider"):
                elems.append((r, _attr(e, "AXValue"), e))
            if d < 4:
                for k in _children(e):
                    grab(k, d + 1)
        grab(row)
        if len(elems) >= 2:
            label = str(elems[0][1] or "").strip().rstrip(":")
            role = elems[1][0]
            val = bool(elems[1][1]) if role == "AXCheckBox" else elems[1][1]
            if label and label != "-":
                rows_out.append({"name": label, "role": role, "value": val})
    return {
        "selection": sel_label,
        "param_count": len(rows_out),
        "params": rows_out,
    }


def toggle_region_mute(muted: bool | None = None) -> dict[str, Any]:
    """Toggle or set Mute on the currently selected region(s) via Region Inspector Mute checkbox (zero keystrokes)."""
    _, app_el = _get_logic_app(activate=True)
    sel_label, table = _find_region_inspector_table(app_el)
    mute_cb = None
    for row in _children(table):
        if _attr(row, "AXRole") != "AXRow":
            continue
        texts: list[str] = []
        cbs: list[Any] = []
        def grab(e: Any, d: int = 0) -> None:
            r = _attr(e, "AXRole") or ""
            if r in ("AXTextField", "AXStaticText"):
                texts.append(str(_attr(e, "AXValue") or "").strip())
            elif r == "AXCheckBox":
                cbs.append(e)
            if d < 4:
                for k in _children(e):
                    grab(k, d + 1)
        grab(row)
        if any(t.startswith("Mute") for t in texts) and cbs:
            mute_cb = cbs[0]
            break
    if mute_cb is None:
        raise RuntimeError("Mute checkbox not found in Region Inspector (no region selected?)")

    before = bool(_attr(mute_cb, "AXValue"))
    want = (not before) if muted is None else bool(muted)
    if before != want:
        _press(mute_cb)
        time.sleep(0.15)
    after = bool(_attr(mute_cb, "AXValue"))
    return {
        "selection": sel_label,
        "before_muted": before,
        "after_muted": after,
        "verified": after == want,
    }


def _select_track_header_ax(track_name: str) -> dict[str, Any]:
    """Select a track in the Tracks area header via proven architecture._select_headers (zero keystrokes)."""
    from .appearance import selected_tracks
    from .architecture import _select_headers
    from . import log as _log_d
    _, app_el = _get_logic_app(activate=True)
    matched = _select_headers(app_el, [track_name])
    sel = selected_tracks()
    q = track_name.strip().lower()
    verified = any(s.strip().lower() == q or q in s.strip().lower() for s in sel)
    resolved = matched[0] if matched else track_name
    _log_d.decision(
        "track.select_header",
        f"select header {resolved!r} -> verified={verified} sel={sel}",
        route="ax",
        chosen="architecture._select_headers",
        expected=track_name,
        observed=sel,
    )
    return {"track": resolved, "selected": sel, "verified": verified}


def select_track(track_name: str) -> dict[str, Any]:
    """Select a track in Logic Pro (TouchOSC silently when connected, else Tracks header AX).

    Not yet live-verified.
    """
    from .routes import RouteResult, dispatch_route

    def _via_osc() -> RouteResult:
        try:
            from .osc_surface import get_live_controller
            ctrl = get_live_controller(auto_start=False)
        except Exception:
            ctrl = None
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        res = ctrl.select_track(track_name)
        if res.status == "confirmed" and res.detail == "already_selected":
            # Verify TouchOSC's cached /3/trackname is not stale after an AX/UI selection
            try:
                from .architecture import selected_tracks as _sel_tracks
                sel = _sel_tracks()
                if not (len(sel) == 1 and sel[0].strip().lower() == track_name.strip().lower()):
                    return RouteResult(route="osc", status="not_applicable", sent=False, detail=f"OSC cache stale (AX selected={sel})")
            except Exception:
                pass
        return res

    def _via_ax() -> RouteResult:
        data = _select_track_header_ax(track_name)
        return RouteResult(
            route="ax_header",
            status="confirmed" if data.get("verified") else "unverified",
            sent=True,
            data=data,
        )

    return dispatch_route("track.select", {"osc": _via_osc, "ax_header": _via_ax}).data


def split_at_playhead() -> dict[str, Any]:
    """Split selected region(s) at playhead (MIDI key command when bound, else Edit > Split menu AX)."""
    from .midi_keycmds import try_run_key_command_route
    from .routes import RouteResult, dispatch_route

    def _via_keycmd() -> RouteResult:
        return try_run_key_command_route("split_at_playhead")

    def _via_menu() -> RouteResult:
        _, app_el = _get_logic_app(activate=True)
        _focus_tracks_area(app_el)
        ph = get_playhead()
        mb = _attr(app_el, "AXMenuBar")
        edit_mbi = [m for m in _children(mb) if _attr(m, "AXTitle") == _L("Edit")][0]
        split_mi = [m for m in _children(_children(edit_mbi)[0]) if _attr(m, "AXTitle") == _L("Split")][0]
        at_ph = [m for m in _children(_children(split_mi)[0]) if _attr(m, "AXTitle") == _L("Regions at Playhead")][0]
        enabled = bool(_attr(at_ph, "AXEnabled"))
        if not enabled:
            return RouteResult(
                route="menu",
                status="failed",
                sent=False,
                data={"triggered": False, "menu_enabled": False, "playhead": ph["formatted"]},
                detail="Edit > Split > Regions at Playhead menu item disabled",
            )
        _press(at_ph)
        time.sleep(0.15)
        return RouteResult(
            route="menu",
            status="confirmed",
            sent=True,
            data={"triggered": True, "menu_enabled": True, "playhead": ph["formatted"]},
        )

    return dispatch_route("region.split_at_playhead", {"keycmd": _via_keycmd, "menu": _via_menu}).data



# ---------------------------------------------------------------------------
# Phase 8A: Region Inspector controls (Gain / Fades / Delay), zero keystrokes.
#
# Live findings (Logic 11.2.2):
# - AXPress on a region layout item DESELECTS everything (Inspector shows "Audio Defaults").
#   Setting the region's AXSelected = True selects exactly that one region.
# - Region Inspector value controls are AXSliders whose AXValue is settable directly:
#     Gain: tenths of dB (-300..300 == -30.0..+30.0 dB); Delay: ticks; Fade-In/Fade-Out: ms;
#     Curve: -99..99.
# - The Fade-In / Fade-Out mode popups and the fade-out "Type" popup do not expose their menus
#   via AXShowMenu/AXPress; a synthetic mouse click on the popup opens the menu, and the menu
#   items can then be AXPressed. Menus are closed with AXCancel.
# ---------------------------------------------------------------------------

import threading

_RI_SKIP_DESC = (_L("Apple Loops"), _L("Library"), _L("Tracks"))


def _rect_of(el: Any) -> tuple[float, float, float, float] | None:
    pos_v = _attr(el, "AXPosition")
    sz_v = _attr(el, "AXSize")
    if pos_v is None or sz_v is None:
        return None
    ok1, pt = AS.AXValueGetValue(pos_v, AS.kAXValueCGPointType, None)
    ok2, sz = AS.AXValueGetValue(sz_v, AS.kAXValueCGSizeType, None)
    if ok1 and ok2:
        return float(pt.x), float(pt.y), float(sz.width), float(sz.height)
    return None


def _mouse_click(x: float, y: float) -> None:
    import Quartz

    for t in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        ev = Quartz.CGEventCreateMouseEvent(None, t, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.05)


def _tracks_contents(app_el: Any) -> Any:
    main_win = _get_main_window(app_el)
    tracks = next(
        (c for c in _children(main_win) if _attr(c, "AXRole") == "AXGroup" and _attr(c, "AXDescription") == _L("Tracks")),
        None,
    )
    if tracks is None:
        raise RuntimeError("Tracks area not found in Logic main window")
    found: list[Any] = []

    def walk(e: Any, d: int) -> None:
        if found or d > 6:
            return
        if _attr(e, "AXDescription") == _L("Tracks contents"):
            found.append(e)
            return
        for k in _children(e):
            walk(k, d + 1)

    for c in _children(tracks):
        walk(c, 0)
    if not found:
        raise RuntimeError("Tracks contents area not found")
    return found[0]


def _lane_name(desc: str) -> str:
    m = re.search(r"“(.+?)”", desc)
    return m.group(1) if m else desc.strip()


def _track_lanes(app_el: Any) -> list[tuple[str, Any]]:
    # Logic 11.2.2 corrupts AXLayoutArea.AXDescription (stride-2 / empty) when Track Stacks
    # or extra tracks are present, whereas each lane's AXPosition.y matches its exact track
    # header's AXPosition.y to the pixel. Match by Y first, falling back to AXDescription.
    hdr_rows: list[tuple[float, float, str]] = []
    try:
        from .appearance import _track_headers as _app_track_headers
        for h in _app_track_headers(app_el):
            desc = str(_attr(h, "AXDescription") or "")
            nm = _lane_name(desc)
            pos = _attr(h, "AXPosition")
            sz = _attr(h, "AXSize")
            if pos is not None:
                ok_p, pt = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
                ok_s, s = AS.AXValueGetValue(sz, AS.kAXValueCGSizeType, None) if sz is not None else (False, None)
                if ok_p:
                    hy = float(pt.y)
                    hh = float(s.height) if (ok_s and s.height > 0) else 60.0
                    hdr_rows.append((hy, hy + hh, nm))
    except Exception:
        hdr_rows = []

    out: list[tuple[str, Any]] = []
    for la in _children(_tracks_contents(app_el)):
        if _attr(la, "AXRole") != "AXLayoutArea":
            continue
        matched_name: str | None = None
        if hdr_rows:
            pos = _attr(la, "AXPosition")
            if pos is not None:
                ok_p, pt = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
                if ok_p:
                    ly = float(pt.y)
                    # Exact or within header vertical band
                    best: tuple[float, str] | None = None
                    for hy, hy_end, nm in hdr_rows:
                        if hy - 4.0 <= ly < hy_end - 2.0:
                            dist = abs(ly - hy)
                            if best is None or dist < best[0]:
                                best = (dist, nm)
                    if best is not None:
                        matched_name = best[1]
        if matched_name is None:
            matched_name = _lane_name(str(_attr(la, "AXDescription") or ""))
        out.append((matched_name, la))
    return out


def _lane_regions(la: Any) -> list[Any]:
    return [k for k in _children(la) if _attr(k, "AXRole") == "AXLayoutItem"]


def _selected_regions(app_el: Any) -> list[tuple[str, int, str]]:
    sel = []
    for name, la in _track_lanes(app_el):
        for i, it in enumerate(_lane_regions(la)):
            if _attr(it, "AXSelected"):
                sel.append((name, i, str(_attr(it, "AXDescription") or "")))
    return sel


def _in_tracks_area(app_el: Any) -> bool:
    """Return True when Logic's actual focused element is inside the Tracks area."""
    el = _attr(app_el, "AXFocusedUIElement")
    for _ in range(12):
        if el is None:
            return False
        if _attr(el, "AXRole") == "AXGroup" and (
            str(_attr(el, "AXTitle") or "") == _L("Tracks")
            or str(_attr(el, "AXDescription") or "") == _L("Tracks")
        ):
            return True
        if _attr(el, "AXRole") == "AXWindow":
            return False
        el = _attr(el, "AXParent")
    return False


def _focus_tracks_area(app_el: Any) -> bool:
    """Ensure Logic's Tracks area has focus so Edit menu exposes Tracks commands (Split, Select, Copy, Join)."""
    if _in_tracks_area(app_el):
        return True
    # The outer Tracks group is not focusable: setting AXFocused on it returns success
    # but leaves focus on the Mixer. Continue into nested Tracks groups and verify.
    for w in _children(app_el):
        if _attr(w, "AXRole") != "AXWindow" or _attr(w, "AXSubrole") != "AXStandardWindow":
            continue
        stack = [(w, 0)]
        while stack:
            el, d = stack.pop()
            if _attr(el, "AXRole") == "AXGroup" and (
                str(_attr(el, "AXTitle") or "") == _L("Tracks")
                or str(_attr(el, "AXDescription") or "") == _L("Tracks")
            ):
                AS.AXUIElementSetAttributeValue(el, "AXFocused", True)
                deadline = time.monotonic() + 0.1
                while True:
                    if _in_tracks_area(app_el):
                        return True
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.01)
            if d < 5:
                for ch in _children(el):
                    stack.append((ch, d + 1))
    return False


def _deselect_all_regions(app_el: Any) -> None:
    """Edit > Select > Deselect All via menu bar AXPress (zero keystrokes)."""
    _focus_tracks_area(app_el)
    mb = _attr(app_el, "AXMenuBar")
    edit = next(m for m in _children(mb) if _attr(m, "AXTitle") == _L("Edit"))
    sel = next((m for m in _children(_children(edit)[0]) if _attr(m, "AXTitle") == _L("Select")), None)
    if sel is None:
        # Retry once after forcing Tracks focus
        _focus_tracks_area(app_el)
        time.sleep(0.15)
        sel = next(m for m in _children(_children(edit)[0]) if _attr(m, "AXTitle") == _L("Select"))
    item = next(m for m in _children(_children(sel)[0]) if _attr(m, "AXTitle") == _L("Deselect All"))
    _press(item)
    time.sleep(0.25)


def select_region(track: str, region_index: int = 0) -> dict[str, Any]:
    """Select exactly one region (0-based index within the track lane) by setting AXSelected (zero keystrokes)."""
    _, app_el = _get_logic_app(activate=True)
    lanes = _track_lanes(app_el)
    q = track.strip().lower()
    match = [l for l in lanes if l[0].lower() == q] or [l for l in lanes if q in l[0].lower()]
    if not match:
        raise ValueError(f"Track {track!r} not found in Tracks area. Available: {[l[0] for l in lanes]}")
    name, la = match[0]
    regs = _lane_regions(la)
    idx = int(region_index)
    if idx < 0:
        idx += len(regs)
    if not 0 <= idx < len(regs):
        raise IndexError(f"region_index {region_index} out of range; {name!r} has {len(regs)} regions")
    before = _selected_regions(app_el)
    # NOTE: setting AXSelected=True behaves as a TOGGLE on region items; only set it when not already
    # the sole selected region, otherwise it would deselect.
    already = len(before) == 1 and before[0][0] == name and before[0][1] == idx
    if not already:
        if len(before) > 1:
            # In a multi-selection, AXSelected=True toggles items OFF instead of selecting exclusively.
            # Deselect everything first (Edit > Select > Deselect All), then select the target.
            _deselect_all_regions(app_el)
        elif len(before) == 1:
            # Selecting another single region: deselect current first to avoid leaving it selected.
            _deselect_all_regions(app_el)
        AS.AXUIElementSetAttributeValue(regs[idx], "AXSelected", True)
        time.sleep(0.35)
        if not _selected_regions(app_el):
            AS.AXUIElementSetAttributeValue(regs[idx], "AXSelected", True)
            time.sleep(0.35)
    after = _selected_regions(app_el)
    label = _find_region_inspector_table(app_el)[0]
    return {
        "track": name,
        "region_index": idx,
        "region": str(_attr(regs[idx], "AXDescription") or ""),
        "region_count": len(regs),
        "before_selection": before,
        "after_selection": after,
        "inspector_selection": label,
        "verified": len(after) == 1 and after[0][0] == name and after[0][1] == idx,
    }


def _ensure_region_target(track: str | None, region_index: int | None) -> dict[str, Any]:
    _, app_el = _get_logic_app(activate=True)
    info: dict[str, Any] = {"selection_changed": False}
    if track is not None and region_index is not None:
        s = select_region(track, region_index)
        info.update({"selection_changed": True, "select_result": s})
    elif track is not None:
        sel = [x for x in _selected_regions(app_el) if x[0].lower() == track.strip().lower()]
        if len(sel) == 1 and len(_selected_regions(app_el)) == 1:
            pass
        else:
            s = select_region(track, 0)
            info.update({"selection_changed": True, "select_result": s})
    elif region_index is not None:
        sel = _selected_regions(app_el)
        tracks = {x[0] for x in sel}
        if len(tracks) != 1:
            raise ValueError("region_index given without track, and selection does not identify a single track")
        s = select_region(next(iter(tracks)), region_index)
        info.update({"selection_changed": True, "select_result": s})
    sel = _selected_regions(app_el)
    label = _find_region_inspector_table(app_el)[0]
    if len(sel) != 1:
        raise RuntimeError(
            f"Exactly one region must be selected (found {len(sel)}; inspector shows {label!r}). "
            "Pass track and region_index."
        )
    info["region"] = {"track": sel[0][0], "region_index": sel[0][1], "name": sel[0][2]}
    info["inspector_selection"] = label
    return info


def _ri_rows(app_el: Any) -> tuple[str, list[dict[str, Any]]]:
    sel_label, table = _find_region_inspector_table(app_el)
    rows: list[dict[str, Any]] = []
    curve_n = 0
    for row in _children(table):
        if _attr(row, "AXRole") != "AXRow":
            continue
        ks = _children(row)
        if len(ks) < 2:
            continue
        left, ctl = ks[0], ks[1]
        label = str(_attr(left, "AXValue") or "").strip().rstrip(":").strip()
        disc = None
        if _attr(left, "AXRole") == "AXGroup":
            for s in _children(left):
                if _attr(s, "AXRole") == "AXDisclosureTriangle":
                    disc = s
                elif _attr(s, "AXRole") == "AXTextField":
                    label = str(_attr(s, "AXValue") or "").strip()
        key = label
        if label == _L("Curve"):
            key = "Fade In Curve" if curve_n == 0 else "Fade Out Curve"
            curve_n += 1
        elif label == _L("Type"):
            key = _L("Fade Out Type")
        elif label in (_L("Fade-In"), _L("Fade In")):
            key = _L("Fade In")
        elif label in (_L("Fade-Out"), _L("Fade Out"), _L("Slow Down")):
            key = _L("Fade Out")
        rows.append(
            {
                "key": key,
                "label": label,
                "left": left,
                "left_role": str(_attr(left, "AXRole") or ""),
                "control": ctl,
                "role": str(_attr(ctl, "AXRole") or ""),
                "disclosure": disc,
            }
        )
    return sel_label, rows


def _ri_get(app_el: Any, key: str) -> dict[str, Any] | None:
    _, rows = _ri_rows(app_el)
    return next((r for r in rows if r["key"] == key), None)


def _more_state(app_el: Any) -> tuple[Any | None, bool | None]:
    r = _ri_get(app_el, "More")
    if r is None or r["disclosure"] is None:
        return None, None
    return r["disclosure"], bool(_attr(r["disclosure"], "AXValue"))


def _ensure_more(app_el: Any, expanded: bool) -> bool | None:
    disc, state = _more_state(app_el)
    if disc is None:
        return None
    if state != expanded:
        _press(disc)
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            time.sleep(0.04)
            cur = _more_state(app_el)[1]
            if cur == expanded:
                return cur
    return _more_state(app_el)[1]


def _ri_snapshot(app_el: Any) -> dict[str, Any]:
    """Read Gain/Delay/Fades/curves/types. Temporarily expands More if collapsed, then restores it."""
    _, was_expanded = _more_state(app_el)
    if was_expanded is False:
        _ensure_more(app_el, True)
    try:
        sel, rows = _ri_rows(app_el)
        vals = {r["key"]: _attr(r["control"], "AXValue") for r in rows}
        modes = {
            r["key"]: ("Fade-Out" if str(_attr(r["left"], "AXValue") or "").strip() == _L("Fade-Out") else str(_attr(r["left"], "AXValue") or "").strip())
            for r in rows
            if r["left_role"] == "AXPopUpButton"
        }
    finally:
        if was_expanded is False:
            _ensure_more(app_el, False)
    g = vals.get("Gain")
    return {
        "selection": sel,
        "gain_raw": g,
        "gain_db": (float(g) / 10.0) if isinstance(g, (int, float)) else g,
        "delay_ticks": vals.get("Delay"),
        "fade_in_ms": vals.get("Fade In"),
        "fade_in_mode": modes.get("Fade In"),
        "fade_in_curve": vals.get("Fade In Curve"),
        "fade_out_ms": vals.get("Fade Out"),
        "fade_out_mode": modes.get("Fade Out"),
        "fade_out_type": vals.get("Fade Out Type"),
        "fade_out_curve": vals.get("Fade Out Curve"),
        "more_expanded": was_expanded,
    }


def _ri_set_slider(app_el: Any, key: str, raw: int) -> Any:
    r = _ri_get(app_el, key)
    if r is None:
        raise RuntimeError(f"Region Inspector field {key!r} not found (single audio region selected?)")
    ctl = r["control"]
    mn, mx = _attr(ctl, "AXMinValue"), _attr(ctl, "AXMaxValue")
    if mn is not None and raw < mn or mx is not None and raw > mx:
        raise ValueError(f"{key} value {raw} outside range {mn}..{mx}")
    if _attr(ctl, "AXValue") != raw:
        from .master_guard import safe_ax_set_attr
        safe_ax_set_attr(ctl, "AXValue", raw)
        time.sleep(0.3)
    r2 = _ri_get(app_el, key)
    return _attr(r2["control"], "AXValue") if r2 else None


def _find_open_menus(app_el: Any) -> list[Any]:
    found: list[Any] = []
    budget = [20000]
    deadline = time.monotonic() + 6.0

    def walk(e: Any, d: int) -> None:
        if d > 16 or budget[0] <= 0 or time.monotonic() > deadline:
            return
        budget[0] -= 1
        role = _attr(e, "AXRole")
        if role == "AXMenu":
            found.append(e)
            return
        if role in ("AXGroup", "AXLayoutArea", "AXScrollArea", "AXSplitGroup", "AXList") and d > 1:
            if str(_attr(e, "AXDescription") or "") in _RI_SKIP_DESC:
                return
        for k in _children(e):
            walk(k, d + 1)

    for w in _attr(app_el, "AXWindows") or []:
        walk(w, 0)
    return found


def _close_open_menus(app_el: Any) -> None:
    for _ in range(3):
        ms = _find_open_menus(app_el)
        if not ms:
            return
        for m in ms:
            AS.AXUIElementPerformAction(m, "AXCancel")
        time.sleep(0.3)


def _ax_async(fn: Any, timeout: float = 6.0) -> None:
    t = threading.Thread(target=fn, daemon=True)
    t.start()
    t.join(timeout)


def _popup_choose(app_el: Any, popup: Any, want: str, list_only: bool = False) -> dict[str, Any]:
    """Open a Region Inspector popup by mouse click (AX actions do not expose these menus), choose item."""
    _close_open_menus(app_el)
    rc = _rect_of(popup)
    if rc is None:
        raise RuntimeError("Popup has no frame")
    _mouse_click(rc[0] + rc[2] / 2, rc[1] + rc[3] / 2)
    menus: list[Any] = []
    for _ in range(15):
        time.sleep(0.15)
        menus = _find_open_menus(app_el)
        if menus:
            break
    if not menus:
        raise RuntimeError("Region Inspector popup menu did not open")
    items = [mi for mi in _children(menus[0]) if _attr(mi, "AXRole") == "AXMenuItem"]
    options = [str(_attr(mi, "AXTitle") or "") for mi in items]
    checked = [str(_attr(mi, "AXTitle") or "") for mi in items if _attr(mi, "AXMenuItemMarkChar")]
    if list_only:
        _close_open_menus(app_el)
        return {"options": options, "checked": checked}
    target = next((mi for mi in items if str(_attr(mi, "AXTitle") or "").strip().lower() == want.strip().lower()), None)
    if target is None:
        target = next((mi for mi in items if str(_attr(mi, "AXTitle") or "").strip().lower().startswith(want.strip().lower())), None)
    if target is None:
        _close_open_menus(app_el)
        raise ValueError(f"Option {want!r} not in menu {options}")
    chosen = str(_attr(target, "AXTitle") or "")
    if chosen in checked:
        _close_open_menus(app_el)
    else:
        _ax_async(lambda: _press(target))
        time.sleep(0.5)
        _close_open_menus(app_el)
    return {"options": options, "checked_before": checked, "chosen": chosen}


def _norm_fade_out_type(s: str) -> tuple[str, str]:
    """Return (which_popup, menu_title): which is 'mode' (Fade-Out popup) or 'type' (Type popup)."""
    k = re.sub(r"[\s_\-]+", " ", str(s).strip().lower())
    if k in (_L("slow down"), _L("slowdown")):
        return "mode", "Slow Down"
    if k in (_L("fade out"), _L("fadeout")):
        return "mode", "Fade-Out"
    if k in (_L("out"),):
        return "type", "Out"
    if k in (_L("eqp"), _L("eqp equal power crossfade"), _L("equal power"), _L("equal power crossfade")):
        return "type", "EqP (Equal Power Crossfade)"
    if k in ("x", _L("x fade"), _L("xfade"), _L("x crossfade"), _L("crossfade"), _L("x (crossfade)")):
        return "type", "X (Crossfade)"
    if k in (_L("x s"), _L("xs"), _L("s curved"), _L("s curved crossfade"), _L("x s s curved crossfade")):
        return "type", "X S (S-Curved Crossfade)"
    raise ValueError(
        f"Unknown fade_out_type {s!r}. Use 'Fade Out'/'Slow Down' (fade mode) or 'Out'/'X'/'EqP'/'X S' (crossfade type)."
    )


def get_region_params(track: str | None = None, region_index: int | None = None) -> dict[str, Any]:
    """Read Region Inspector Gain/Delay/Fades for one region (optionally selecting track/region_index first)."""
    info = _ensure_region_target(track, region_index)
    _, app_el = _get_logic_app(activate=False)
    return {**info, "params": _ri_snapshot(app_el)}


def set_region_gain(
    gain_db: float, track: str | None = None, region_index: int | None = None
) -> dict[str, Any]:
    """Set Region Inspector Gain (-30.0..+30.0 dB) on one region via AXValue (zero keystrokes), verified by read-back."""
    g = float(gain_db)
    if not -30.0 <= g <= 30.0:
        raise ValueError("gain_db must be within -30.0..+30.0 dB")
    info = _ensure_region_target(track, region_index)
    _, app_el = _get_logic_app(activate=True)
    before = _ri_snapshot(app_el)
    raw = int(round(g * 10))
    after_raw = _ri_set_slider(app_el, "Gain", raw)
    after = _ri_snapshot(app_el)
    return {
        **info,
        "requested_gain_db": g,
        "before": before,
        "after": after,
        "verified": after_raw == raw,
    }


def set_region_fades(
    fade_in_ms: int | None = None,
    fade_out_ms: int | None = None,
    fade_out_type: str | None = None,
    fade_in_curve: int | None = None,
    fade_out_curve: int | None = None,
    track: str | None = None,
    region_index: int | None = None,
) -> dict[str, Any]:
    """Set Region Inspector Fade In/Out (ms), curves (-99..99) and fade-out mode/type (zero keystrokes), verified."""
    if all(v is None for v in (fade_in_ms, fade_out_ms, fade_out_type, fade_in_curve, fade_out_curve)):
        raise ValueError("Nothing to set")
    for nm, v, lo, hi in (
        ("fade_in_ms", fade_in_ms, 0, 99999),
        ("fade_out_ms", fade_out_ms, 0, 99999),
        ("fade_in_curve", fade_in_curve, -99, 99),
        ("fade_out_curve", fade_out_curve, -99, 99),
    ):
        if v is not None and not lo <= int(v) <= hi:
            raise ValueError(f"{nm} must be within {lo}..{hi}")
    type_target = _norm_fade_out_type(fade_out_type) if fade_out_type is not None else None
    info = _ensure_region_target(track, region_index)
    _, app_el = _get_logic_app(activate=True)
    _, was_expanded = _more_state(app_el)
    before = _ri_snapshot(app_el)
    checks: dict[str, bool] = {}
    popup_info: dict[str, Any] = {}
    try:
        _ensure_more(app_el, True)
        if fade_in_ms is not None:
            checks["fade_in_ms"] = _ri_set_slider(app_el, "Fade In", int(fade_in_ms)) == int(fade_in_ms)
        if fade_out_ms is not None:
            checks["fade_out_ms"] = _ri_set_slider(app_el, "Fade Out", int(fade_out_ms)) == int(fade_out_ms)
        if fade_in_curve is not None:
            checks["fade_in_curve"] = _ri_set_slider(app_el, "Fade In Curve", int(fade_in_curve)) == int(fade_in_curve)
        if fade_out_curve is not None:
            checks["fade_out_curve"] = _ri_set_slider(app_el, "Fade Out Curve", int(fade_out_curve)) == int(fade_out_curve)
        if type_target is not None:
            which, title = type_target
            if which == "mode":
                r = _ri_get(app_el, "Fade Out")
                popup_info = _popup_choose(app_el, r["left"], title)
            else:
                r = _ri_get(app_el, "Fade Out Type")
                popup_info = _popup_choose(app_el, r["control"], title)
    finally:
        _close_open_menus(app_el)
        if was_expanded is False:
            _ensure_more(app_el, False)
    after = _ri_snapshot(app_el)
    if type_target is not None:
        which, title = type_target
        got = after["fade_out_mode"] if which == "mode" else after["fade_out_type"]
        # The Type popup displays abbreviated values ("Out", "X", "EqP", "X S").
        abbrev = {"Out": "Out", "X (Crossfade)": "X", "EqP (Equal Power Crossfade)": "EqP", "X S (S-Curved Crossfade)": "X S"}
        g = str(got or "").strip()
        checks["fade_out_type"] = g == title or (which == "type" and g == abbrev.get(title))
    return {
        **info,
        "requested": {
            "fade_in_ms": fade_in_ms,
            "fade_out_ms": fade_out_ms,
            "fade_out_type": fade_out_type,
            "fade_in_curve": fade_in_curve,
            "fade_out_curve": fade_out_curve,
        },
        "before": before,
        "after": after,
        "checks": checks,
        "popup": popup_info or None,
        "verified": bool(checks) and all(checks.values()),
    }


def set_region_delay(
    delay_value: str | float, track: str | None = None, region_index: int | None = None
) -> dict[str, Any]:
    """Set Region Inspector Delay in ticks (Logic exposes ticks here) via AXValue, zero keystrokes, verified."""
    if isinstance(delay_value, str):
        m = re.search(r"[-+]?\d+(?:\.\d+)?", delay_value)
        if not m:
            raise ValueError(f"Could not parse delay_value {delay_value!r}")
        ticks = int(round(float(m.group(0))))
    else:
        ticks = int(round(float(delay_value)))
    info = _ensure_region_target(track, region_index)
    _, app_el = _get_logic_app(activate=True)
    _, was_expanded = _more_state(app_el)
    before = _ri_snapshot(app_el)
    try:
        _ensure_more(app_el, True)
        after_raw = _ri_set_slider(app_el, "Delay", ticks)
    finally:
        if was_expanded is False:
            _ensure_more(app_el, False)
    after = _ri_snapshot(app_el)
    return {
        **info,
        "requested_delay_ticks": ticks,
        "unit": "ticks",
        "before": before,
        "after": after,
        "verified": after_raw == ticks,
    }
