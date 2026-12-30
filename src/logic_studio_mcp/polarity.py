"""Phase 8B track polarity and Phase 9 Stereo Out mono check via the stock Logic Gain plugin (zero UAD DSP, zero keystrokes).

Live findings (Logic 11.2.2):
- Stock Gain Controls view exposes phase as AXRadioButtons, which plugins.get_plugin_params does not parse:
    mono instance:   'Phase Invert:' Norm | Inv
    stereo instance: 'Phase Left:' Norm | Inv, 'Phase Right:' Norm | Inv, 'Swap L/R:', 'Make Mono:' Stereo | Mono
- insert_plugin (MCU) works on tracks but 'Stereo Out' is not on the Mackie Control banks, so Gain is inserted
  there through the Inspector empty-slot plug-in menu (AXPress -> 'Gain' -> 'Stereo').
- Plugin windows are opened through the Inspector slot 'open' button (Inspector slot names are reliable).
"""
from __future__ import annotations

from .locale_strings import ui as _L

import threading
import time
from typing import Any

import ApplicationServices as AS

from . import plugins as P
from .preconditions import Postcondition, Preconditions, attach_postcondition, ensure_preconditions, verify_postcondition
from . import regions as R


def _is_master(track: str) -> bool:
    return str(track).strip().lower() == "master"


def _inspector_strip(app: Any, track: str) -> tuple[Any, str]:
    win = P._get_main_window(app)
    insp = next((c for c in R._children(win) if R._attr(c, "AXDescription") == _L("Inspector")), None)
    if insp is None:
        raise RuntimeError("Inspector not visible")
    strips: list[Any] = []

    def walk(e: Any, d: int) -> None:
        if R._attr(e, "AXRole") == "AXLayoutItem":
            strips.append(e)
            return
        if d < 6:
            for k in R._children(e):
                walk(k, d + 1)

    walk(insp, 0)
    q = track.strip().lower()
    aliases = {q} | ({"output", "stereo out", "stereo output"} if q in ("stereo out", "stereo output") else set())
    hit = next((s for s in strips if str(R._attr(s, "AXDescription") or "").strip().lower() in aliases), None)
    if hit is None and q in ("stereo out", "stereo output", "output"):
        # The Inspector's right strip is the selected track's OUTPUT: for a track inside a summing
        # stack that is the stack, not Stereo Out. Use the Mixer channel strip for Stereo Out instead.
        try:
            mstrip, mname = _stereo_out_mixer_strip(app)
            if str(mname).strip().lower() in ("stereo out", "stereo output", "output", "output 1-2"):
                return mstrip, str(mname).strip()
        except Exception:
            pass
    if hit is None:
        mixer = next((c for c in R._children(win) if R._attr(c, "AXDescription") == "Mixer"), None)
        if mixer is not None:
            mstrips = []
            def walk_m(e, d=0):
                if R._attr(e, "AXRole") == "AXLayoutItem":
                    mstrips.append(e)
                    return
                if d < 6:
                    for k in R._children(e):
                        walk_m(k, d + 1)
            walk_m(mixer, 0)
            hit = next((s for s in mstrips if str(R._attr(s, "AXDescription") or "").strip().lower() in aliases), None)
    if hit is None:
        raise ValueError(f"Track {track!r} not found in Inspector strips: {[R._attr(s, 'AXDescription') for s in strips]}")
    return hit, str(R._attr(hit, "AXDescription")).strip()


def _strip_plugin_groups(strip: Any) -> list[tuple[str, Any]]:
    out = []
    for ch in R._children(strip):
        if R._attr(ch, "AXRole") != "AXGroup":
            continue
        d = str(R._attr(ch, "AXDescription") or "").strip()
        if _L("automation") in d.lower() or d.lower().startswith(_L("bus")):
            continue
        if any(R._attr(k, "AXDescription") == _L("open") for k in R._children(ch)):
            out.append((d, ch))
    return out


def _stereo_out_mixer_strip(app: Any) -> tuple[Any, str]:
    """Stereo Out's Mixer strip is labelled 'Stereo Out' or, on this system, 'Output'."""
    last: Exception | None = None
    for cand in ("Stereo Out", "Output", "Stereo Output"):
        try:
            strip, nm = P._find_channel_strip(app, cand, strict=True)
            if str(nm).strip().lower() in ("stereo out", "stereo output", "output", "output 1-2"):
                return strip, str(nm).strip()
        except Exception as exc:
            last = exc
    raise ValueError(f"Stereo Out Mixer strip not found: {last}")


def _plugins(track: str) -> list[dict[str, Any]]:
    res = P.inspector_track_plugins(track)
    if res is None and track.strip().lower() in ("stereo out", "stereo output"):
        res = P.inspector_track_plugins("Output")
    if res is None and track.strip().lower() in ("stereo out", "stereo output"):
        # Stereo Out not shown in the Inspector (e.g. selected track is inside a summing stack):
        # read the Stereo Out Mixer channel strip instead.
        try:
            _, app = P._get_logic_app(activate=False)
            strip, _nm = _stereo_out_mixer_strip(app)
            return [{"slot": s.get("slot"), "name": s.get("name"), "bypassed": s.get("bypassed")}
                    for s in P._get_strip_plugins(strip)]
        except Exception:
            return []
    return res or []


def _find_gain(track: str) -> int | None:
    for p in _plugins(track):
        if p["name"].strip().lower() == "gain":
            return int(p["slot"])
    return None


def _open_windows(app: Any) -> list[tuple[str, str]]:
    return [(P._plugin_window_meta(w)["window_title"], P._plugin_window_meta(w)["plugin_name"]) for w in P._get_plugin_windows(app)]


def _find_gain_window(app: Any, nm: str) -> Any | None:
    nm_low = nm.strip().lower()
    for w in P._get_plugin_windows(app):
        meta = P._plugin_window_meta(w)
        if meta["window_title"].strip().lower() == nm_low and meta["plugin_name"].strip().lower() == "gain":
            return w
    return None


def _ensure_controls_view(w: Any) -> None:
    if _gain_controls(w):
        return
    P._switch_to_controls_view(w)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if _gain_controls(w):
            return
        time.sleep(0.05)


def _open_gain_window(app: Any, track: str) -> Any:
    w = _find_gain_window(app, track)
    if w is not None:
        _ensure_controls_view(w)
        return w
    strip, nm = _inspector_strip(app, track)
    w = _find_gain_window(app, nm)
    if w is not None:
        _ensure_controls_view(w)
        return w
    grp = next((g for n, g in _strip_plugin_groups(strip) if n.lower() == "gain"), None)
    if grp is None:
        raise RuntimeError(f"No Gain plugin on {nm!r}")
    ob = next(k for k in R._children(grp) if R._attr(k, "AXDescription") == _L("open"))
    for _ in range(3):
        R._press(ob)
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            w = _find_gain_window(app, nm)
            if w is not None:
                _ensure_controls_view(w)
                return w
            time.sleep(0.05)
    raise RuntimeError(f"Gain plugin window on {nm!r} did not open")


def _gain_controls(win: Any) -> dict[str, dict[str, Any]]:
    """Map label -> {'radios': {title: element}} for the Gain plugin window."""
    rows: dict[str, dict[str, Any]] = {}

    def find_rows(e: Any, d: int) -> list[Any]:
        if R._attr(e, "AXRole") == "AXRow":
            return [e]
        out: list[Any] = []
        if d < 8:
            for k in R._children(e):
                out.extend(find_rows(k, d + 1))
        return out

    for row in find_rows(win, 0):
        label = None
        radios: dict[str, Any] = {}
        sliders: list[Any] = []

        def scan(e: Any, d: int) -> None:
            nonlocal label
            role = R._attr(e, "AXRole")
            if role == "AXStaticText" and label is None:
                label = str(R._attr(e, "AXValue") or "").strip().rstrip(":").strip()
            elif role == "AXRadioButton":
                radios[str(R._attr(e, "AXTitle") or "").strip()] = e
            elif role == "AXSlider":
                sliders.append(e)
            if d < 5:
                for k in R._children(e):
                    scan(k, d + 1)

        scan(row, 0)
        if label:
            rows[label] = {"radios": radios, "sliders": sliders}
    return rows


def _radio_state(rows: dict[str, dict[str, Any]]) -> dict[str, str | None]:
    st: dict[str, str | None] = {}
    for label, r in rows.items():
        if r["radios"]:
            st[label] = next((t for t, e in r["radios"].items() if R._attr(e, "AXValue")), None)
    for label, r in rows.items():
        if r["sliders"] and not r["radios"]:
            st[label] = R._attr(r["sliders"][0], "AXValue")
    return st


def _set_radio(app: Any, track: str, label: str, title: str, win: Any = None) -> str | None:
    if win is None:
        win = _open_gain_window(app, track)
    rows = _gain_controls(win)
    if label not in rows or title not in rows[label]["radios"]:
        raise RuntimeError(f"Gain control {label!r}/{title!r} not found; available: {_radio_state(rows)}")
    btn = rows[label]["radios"][title]
    if not R._attr(btn, "AXValue"):
        R._press(btn)
        deadline = time.monotonic() + 0.8
        while time.monotonic() < deadline:
            if R._attr(btn, "AXValue"):
                break
            time.sleep(0.04)
    return _radio_state(_gain_controls(win)).get(label)


def _press_async(el: Any) -> None:
    t = threading.Thread(target=lambda: R._press(el), daemon=True)
    t.start()
    t.join(6)


def _menu_children_menu(item: Any) -> Any | None:
    return next((c for c in R._children(item) if R._attr(c, "AXRole") == "AXMenu"), None)


def _insert_gain_via_inspector(app: Any, track: str) -> dict[str, Any]:
    """Insert stock Gain in the lowest empty Inspector insert slot (below existing plugins where possible)."""
    strip, nm = _inspector_strip(app, track)
    before = _plugins(nm)
    empties = []
    for ch in R._children(strip):
        if R._attr(ch, "AXRole") == "AXButton" and R._attr(ch, "AXDescription") == _L("audio plug-in"):
            rc = R._rect_of(ch)
            if rc and rc[3] >= 12:  # skip the thin MIDI-FX slot
                empties.append((rc[1], ch))
    if not empties:
        raise RuntimeError(f"No empty insert slot visible on {nm!r} in the Inspector")
    empties.sort(key=lambda t: -t[0])  # AX y grows upward; smallest y = lowest slot
    btn = empties[0][1]
    # Raise main Tracks window first so Inspector Audio FX popup opens even after auxiliary windows (e.g. AEL)
    for _w in R._children(app):
        if R._attr(_w, "AXRole") == "AXWindow" and R._attr(_w, "AXSubrole") == "AXStandardWindow":
            try:
                AS.AXUIElementPerformAction(_w, "AXRaise")
            except Exception:
                pass
            break
    R._close_open_menus(app)
    _press_async(btn)
    menus: list[Any] = []
    for _ in range(20):
        time.sleep(0.15)
        menus = R._find_open_menus(app)
        if menus:
            break
    if not menus:
        # Fallback to Mixer AX insert_plugin when Inspector popup fails to open
        fb = P.insert_plugin(nm, "Gain")
        after_fb = _plugins(nm)
        if _find_gain(nm) is not None:
            return {"before": before, "after": after_fb, "inserted": True, "fallback": "ax_mixer_menu", "detail": fb}
        raise RuntimeError("Plug-in menu did not open")
    try:
        gain = next((mi for mi in R._children(menus[0]) if str(R._attr(mi, "AXTitle") or "").strip() == _L("Gain")), None)
        if gain is None:
            util = next((mi for mi in R._children(menus[0]) if str(R._attr(mi, "AXTitle") or "").strip() == _L("Utility")), None)
            sub = _menu_children_menu(util) if util is not None else None
            if sub is not None:
                gain = next((mi for mi in R._children(sub) if str(R._attr(mi, "AXTitle") or "").strip() == _L("Gain")), None)
        if gain is None:
            raise RuntimeError("'Gain' not found in plug-in menu")
        sub = _menu_children_menu(gain)
        target = gain
        if sub is not None:
            opts = [mi for mi in R._children(sub) if R._attr(mi, "AXRole") == "AXMenuItem"]
            target = next((mi for mi in opts if str(R._attr(mi, "AXTitle") or "").strip() == _L("Stereo")), opts[0] if opts else gain)
        R._ax_async(lambda: R._press(target))
        for _ in range(12):
            time.sleep(0.1)
            if _find_gain(nm) is not None:
                break
    finally:
        R._close_open_menus(app)
    after = _plugins(nm)
    return {"before": before, "after": after, "inserted": len(after) > len(before)}


def _insert_gain(app: Any, track: str) -> dict[str, Any]:
    if track.strip().lower() == "stereo out":
        res = _insert_gain_via_inspector(app, track)
        res["method"] = "inspector_plugin_menu"
        return res
    res = P.insert_plugin(track, "Gain")
    res["method"] = "ax_mixer_menu"
    if not (res.get("inserted") or res.get("verified")):
        res2 = _insert_gain_via_inspector(app, track)
        res2["method"] = "inspector_plugin_menu"
        res2["mcu_error"] = res.get("error")
        return res2
    return res


def _remove_gain(track: str, slot: int) -> dict[str, Any]:
    return P.remove_plugin(track, slot)


def _remove_gain_via_inspector(app: Any, track: str) -> dict[str, Any]:
    """Remove Gain by choosing 'No Plug-in' in the slot's plug-in menu (Inspector AX)."""
    strip, nm = _inspector_strip(app, track)
    before = _plugins(nm)
    grp = next((g for n, g in _strip_plugin_groups(strip) if n.lower() == "gain"), None)
    if grp is None:
        return {"removed": False, "reason": "no Gain"}
    lb = next((k for k in R._children(grp) if R._attr(k, "AXDescription") == _L("list")), None)
    # The slot body itself opens the plug-in menu on AXPress? Use the group; fall back to list button.
    R._close_open_menus(app)
    menus: list[Any] = []
    for target_el in ([lb, grp] if lb is not None else [grp]):
        _press_async(target_el)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            menus = R._find_open_menus(app)
            if menus:
                break
            time.sleep(0.05)
        if menus:
            break
    titles = []
    try:
        if menus:
            items = R._children(menus[0])
            titles = [str(R._attr(mi, "AXTitle") or "") for mi in items]
            nop = next((mi for mi in items if str(R._attr(mi, "AXTitle") or "").strip().lower() in (_L("no plug-in"), _L("no plugin"))), None)
            if nop is not None:
                R._ax_async(lambda: R._press(nop))
                deadline = time.monotonic() + 1.2
                while time.monotonic() < deadline:
                    if _find_gain(nm) is None:
                        break
                    time.sleep(0.08)
    finally:
        R._close_open_menus(app)
    after = _plugins(nm)
    return {"before": before, "after": after, "menu_titles": titles[:12], "removed": len(after) < len(before)}


def _gain_is_neutral(state: dict[str, Any]) -> bool:
    for label, v in state.items():
        if label in ("Phase Invert", "Phase Left", "Phase Right") and v not in ("Norm", None):
            return False
        if label == "Swap L/R" and v not in ("Norm", None):
            return False
        if label == "Make Mono" and v not in ("Stereo", None):
            return False
        if label == "Gain" and v is not None and float(v) != 960.0:
            return False
    return True


def set_polarity(
    track: str, inverted: bool, channel: str = "both", remove_if_neutral: bool = False
) -> dict[str, Any]:
    """Invert (or restore) a track's polarity with the stock Gain plugin's phase controls. Master is rejected."""
    with ensure_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, panes={"Inspector": True, "Mixer": False, "Editors": False}, selected_tracks=track, preserve_windows=True)):
        return _set_polarity_impl(track=track, inverted=inverted, channel=channel, remove_if_neutral=remove_if_neutral)


def _set_polarity_impl(
    track: str, inverted: bool, channel: str = "both", remove_if_neutral: bool = False
) -> dict[str, Any]:
    if _is_master(track):
        raise ValueError("Master is strictly read-only")
    ch = str(channel).strip().lower()
    if ch not in ("both", "left", "right"):
        raise ValueError("channel must be 'both', 'left' or 'right'")
    _, app = P._get_logic_app(activate=True)
    _, nm = _inspector_strip(app, track)
    if _is_master(nm):
        raise ValueError("Master is strictly read-only")
    windows_before = _open_windows(app)
    plugins_before = _plugins(nm)
    inserted = False
    insert_info = None
    slot = _find_gain(nm)
    if slot is None and inverted:
        insert_info = _insert_gain(app, nm)
        for _ in range(10):
            if _find_gain(nm) is not None:
                break
            time.sleep(0.1)
        inserted = _find_gain(nm) is not None
        if not inserted:
            try:
                insert_info = _insert_gain_via_inspector(app, nm)
            except Exception as _exc:
                insert_info = {"primary": insert_info, "inspector_fallback_error": str(_exc)}
            inserted = _find_gain(nm) is not None
        if not inserted:
            P.close_plugin_windows()
            raise RuntimeError(f"Could not insert stock Gain on {nm!r}: {insert_info}")
    result: dict[str, Any] = {
        "track": nm,
        "requested_inverted": bool(inverted),
        "channel": ch,
        "gain_inserted": inserted,
        "plugins_before": plugins_before,
    }
    try:
        if _find_gain(nm) is None:
            result.update({"note": "No Gain plugin present; polarity already normal", "verified": not inverted})
            return result
        win = _open_gain_window(app, nm)
        state_before = _radio_state(_gain_controls(win))
        stereo = "Phase Left" in state_before
        result["gain_format"] = "stereo" if stereo else "mono"
        result["state_before"] = state_before
        want = "Inv" if inverted else "Norm"
        if stereo:
            labels = {"both": ["Phase Left", "Phase Right"], "left": ["Phase Left"], "right": ["Phase Right"]}[ch]
        else:
            if ch != "both":
                raise ValueError(f"{nm!r} has a mono Gain instance; channel must be 'both'")
            labels = ["Phase Invert"]
        for lb in labels:
            _set_radio(app, nm, lb, want, win=win)
        pc = verify_postcondition(Postcondition(
            name="set_polarity",
            expected={lb: want for lb in labels},
            reader=lambda: {lb: _radio_state(_gain_controls(win)).get(lb) for lb in labels},
            source="gain_window_ax",
            timeout_s=0.8,
            poll_s=0.04,
        ))
        state_after = _radio_state(_gain_controls(win))
        result["state_after"] = state_after
        attach_postcondition(result, pc)
    finally:
        pass  # ensure_preconditions(preserve_windows=True) closes only newly opened windows
    removed = None
    if not inverted and remove_if_neutral and _find_gain(nm) is not None:
        if _gain_is_neutral(result.get("state_after", {})):
            # Inspector slot menu 'No Plug-in' removes exactly the Gain slot. (MCU remove_plugin slot
            # numbering follows the Mixer AX order, which is reversed vs the Inspector, and removed
            # Channel EQ when asked for Inspector slot 1.)
            removed = _remove_gain_via_inspector(app, nm)
            if _find_gain(nm) is not None:
                removed["warning"] = "Gain still present after removal attempt"
            P.close_plugin_windows()
    result["removed_gain"] = removed
    result["plugins_after"] = _plugins(nm)
    _, app2 = P._get_logic_app(activate=False)
    result["open_plugin_windows_after"] = _open_windows(app2)
    return result


def toggle_mono_out(enabled: bool, remove_when_off: bool = False) -> dict[str, Any]:
    """Mono-check the mix bus: stock Gain on Stereo Out with 'Make Mono' on/off. Never touches Master."""
    from .preconditions import get_pane_states, set_pane_state
    from .plugins import _get_logic_app
    _, _app = _get_logic_app(activate=False)
    _panes_before = get_pane_states(_app, ("Mixer", "Editors"))
    try:
        with ensure_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, panes={"Inspector": True, "Mixer": False, "Editors": False}, preserve_windows=True)):
            return _toggle_mono_out_impl(enabled=enabled, remove_when_off=remove_when_off)
    finally:
        # Reading Stereo Out from the Mixer opens the Mixer pane when it was hidden; put the
        # bottom pane back to what it was before this call.
        try:
            now = get_pane_states(_app, ("Mixer", "Editors"))
            if _panes_before.get("Mixer") is False and now.get("Mixer") is True:
                if _panes_before.get("Editors") is True:
                    set_pane_state(_app, "Editors", True)
                else:
                    set_pane_state(_app, "Mixer", False)
        except Exception:
            pass


def _toggle_mono_out_impl(enabled: bool, remove_when_off: bool = False) -> dict[str, Any]:
    nm = "Stereo Out"
    _, app = P._get_logic_app(activate=True)
    plugins_before = _plugins(nm)
    inserted = False
    insert_info = None
    if _find_gain(nm) is None and enabled:
        insert_info = _insert_gain_via_inspector(app, nm)
        for _ in range(10):
            if _find_gain(nm) is not None:
                break
            time.sleep(0.1)
        inserted = _find_gain(nm) is not None
        if not inserted:
            P.close_plugin_windows()
            raise RuntimeError(f"Could not insert stock Gain on Stereo Out: {insert_info}")
    result: dict[str, Any] = {"target": nm, "requested_enabled": bool(enabled), "gain_inserted": inserted,
                             "plugins_before": plugins_before}
    try:
        if _find_gain(nm) is None:
            result.update({"note": "No Gain plugin on Stereo Out; mono check already off", "verified": not enabled})
            return result
        win = _open_gain_window(app, nm)
        state_before = _radio_state(_gain_controls(win))
        result["state_before"] = state_before
        if "Make Mono" not in state_before:
            raise RuntimeError(f"Stereo Out Gain has no 'Make Mono' control: {state_before}")
        want = "Mono" if enabled else "Stereo"
        _set_radio(app, nm, "Make Mono", want)
        win = _open_gain_window(app, nm)
        pc = verify_postcondition(Postcondition(
            name="toggle_mono_out",
            expected=want,
            reader=lambda: _radio_state(_gain_controls(win)).get("Make Mono"),
            source="gain_window_ax",
            timeout_s=0.8,
            poll_s=0.04,
        ))
        state_after = _radio_state(_gain_controls(win))
        result["state_after"] = state_after
        attach_postcondition(result, pc)
    finally:
        pass  # ensure_preconditions(preserve_windows=True) closes only newly opened windows
    removed = None
    if not enabled and remove_when_off and _find_gain(nm) is not None:
        if _gain_is_neutral(result.get("state_after", {})):
            removed = _remove_gain_via_inspector(app, nm)
            P.close_plugin_windows()
    result["removed_gain"] = removed
    result["plugins_after"] = _plugins(nm)
    _, app2 = P._get_logic_app(activate=False)
    result["open_plugin_windows_after"] = _open_windows(app2)
    return result
