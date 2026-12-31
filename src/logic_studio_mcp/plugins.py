"""Zero-keystroke Logic Pro 11.2.2 Plugin Control (Stock + 3rd-Party, Stereo Out & Auxes) via PyObjC AX."""
from __future__ import annotations
from .preconditions import Preconditions, with_preconditions

from . import log as _log

from .locale_strings import ui as _L, read_ax as _locale_ax

import re
import threading
import time
from typing import Any

import AppKit
import ApplicationServices as AS
import Quartz


@_log.ax_read
def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


@_log.traced("ax", "ax.press")
def _press(el: Any) -> int:
    from .master_guard import safe_ax_perform
    return safe_ax_perform(el, "AXPress")


@_log.traced("ax", "ax.set", args=(1, 2))
def _set_attr(el: Any, name: str, value: Any) -> int:
    from .master_guard import safe_ax_set_attr
    return safe_ax_set_attr(el, name, value)


def _pos_y(el: Any) -> float:
    pos = _attr(el, "AXPosition")
    if pos is None:
        return 0.0
    try:
        ok, pt = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
        if ok:
            return float(pt.y)
    except Exception:
        pass
    return 0.0


def _rect(el: Any) -> tuple[float, float, float, float] | None:
    pos = _attr(el, "AXPosition")
    sz = _attr(el, "AXSize")
    if pos is None or sz is None:
        return None
    ok1, pt = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
    ok2, s = AS.AXValueGetValue(sz, AS.kAXValueCGSizeType, None)
    if ok1 and ok2:
        return (float(pt.x), float(pt.y), float(s.width), float(s.height))
    return None


def _quartz_click(x: float, y: float) -> None:
    for ev_type, delay in (
        (Quartz.kCGEventMouseMoved, 0.03),
        (Quartz.kCGEventLeftMouseDown, 0.05),
        (Quartz.kCGEventLeftMouseUp, 0.04),
    ):
        ev = Quartz.CGEventCreateMouseEvent(None, ev_type, (float(x), float(y)), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(delay)


def _quartz_move(x: float, y: float) -> None:
    ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (float(x), float(y)), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
    time.sleep(0.05)


def _find_open_menus_any(root: Any, max_depth: int = 4, _d: int = 0) -> list[Any]:
    """Find open popup AXMenu elements on root, strictly skipping AXMenuBar; falls back to architecture._find_open_menus for app_el."""
    if root is None:
        return []
    r = _attr(root, "AXRole")
    if r == "AXApplication":
        from .architecture import _find_open_menus
        return _find_open_menus(root)
    if r in ("AXMenuBar", "AXMenuBarItem"):
        return []
    if r == "AXMenu":
        return [root]
    if _d >= max_depth:
        return []
    out: list[Any] = []
    for ch in _children(root):
        out.extend(_find_open_menus_any(ch, max_depth, _d + 1))
    return out


def _close_open_menus(app_el: Any) -> None:
    from .architecture import _find_open_menus
    menus = _find_open_menus(app_el)
    for m in menus:
        try:
            AS.AXUIElementPerformAction(m, "AXCancel")
        except Exception:
            pass
    if menus:
        time.sleep(0.12)
        still = _find_open_menus(app_el)
        if still:
            mr = _rect(still[0])
            if mr is not None:
                _quartz_click(mr[0] - 12.0, mr[1] + 5.0)
                time.sleep(0.12)


def _norm_space(s: str) -> str:
    return re.sub(r"\s+", "", str(s).strip().lower())


def _parse_display_value(text: Any) -> tuple[float | None, str]:
    """Parse an engineering/display value like '-18.2 dB', '8 kHz', '10 ms', '3.50', '-∞' into (number, unit).

    Normalizes kHz -> Hz (x1000) and s -> ms (x1000) so comparisons work across unit scales.
    """
    if text is None:
        return None, ""
    s = str(text).strip()
    if not s:
        return None, ""
    low = s.lower()
    if low in ("-∞", "-inf", "-infinity", _L("off"), "−∞"):
        return float("-inf"), "db"
    m = re.search(r"([+-]?\d+(?:\.\d+)?)", s.replace("−", "-"))
    if not m:
        return None, low
    num = float(m.group(1))
    rest = s[m.end():].strip().lower()
    # Extract leading unit token
    um = re.match(r"([a-z%/:]+)", rest)
    unit = um.group(1) if um else ""
    if unit == "khz":
        return num * 1000.0, "hz"
    if unit == "hz":
        return num, "hz"
    if unit in ("s", "sec", "secs"):
        return num * 1000.0, "ms"
    if unit == "ms":
        return num, "ms"
    if unit == "db":
        return num, "db"
    return num, unit


def _solve_slider_raw_for_display(
    get_desc_fn,
    set_raw_fn,
    min_val: float,
    max_val: float,
    target_display: str | float,
    current_raw: float | None = None,
    max_iters: int = 18,
    tolerance: float | None = None,
    exact: bool = False,
) -> dict[str, Any]:
    """Map a target displayed/engineering value (e.g. '3.5', '-18.2 dB', '8 kHz', 'Auto') to raw AXSlider value.

    Uses monotonic bisection for numeric values and coarse-to-fine probing for discrete text values.
    """
    target_str = str(target_display).strip()
    target_num, target_unit = _parse_display_value(target_str)
    from .exact_values import display_equal, parse as parse_exact
    if exact:
        tolerance = 0.0
        max_iters = max(max_iters, 36)
        parsed_num, parsed_unit = parse_exact(target_display if not isinstance(target_display, bool) else None)
        if parsed_num is not None:
            target_num, target_unit = parsed_num, parsed_unit
    lo = float(min_val)
    hi = float(max_val)
    if hi < lo:
        lo, hi = hi, lo
    span = max(1e-9, hi - lo)
    iterations = 0

    def probe(raw: float) -> tuple[float, str | None]:
        nonlocal iterations
        clamped = max(lo, min(hi, float(raw)))
        set_raw_fn(clamped)
        iterations += 1
        return clamped, get_desc_fn()

    # Discrete / non-numeric target (e.g. 'Auto', 'Linear')
    if target_num is None:
        want_norm = _norm_space(target_str)
        best_raw = current_raw if current_raw is not None else lo
        best_desc = get_desc_fn()
        if best_desc and want_norm == _norm_space(best_desc):
            return {"raw_set": best_raw, "display_after": best_desc, "iterations": 0, "converged": True}
        steps = max(8, min(max_iters, 16))
        for i in range(steps + 1):
            r = lo + span * (i / steps)
            r_set, desc = probe(r)
            if desc:
                dn = _norm_space(desc)
                if dn == want_norm or (not exact and want_norm in dn):
                    return {"raw_set": r_set, "display_after": desc, "iterations": iterations, "converged": True}
            best_raw, best_desc = r_set, desc
        return {"raw_set": best_raw, "display_after": best_desc, "iterations": iterations, "converged": False}

    # Handle -inf target (e.g. '-inf dB' or '-∞')
    if target_num == float("-inf"):
        r_lo, d_lo = probe(lo)
        n_lo, _ = _parse_display_value(d_lo)
        if n_lo == float("-inf"):
            return {"raw_set": r_lo, "display_after": d_lo, "iterations": iterations, "converged": True}
        r_hi, d_hi = probe(hi)
        n_hi, _ = _parse_display_value(d_hi)
        return {
            "raw_set": r_hi if n_hi == float("-inf") else r_lo,
            "display_after": d_hi if n_hi == float("-inf") else d_lo,
            "iterations": iterations,
            "converged": n_hi == float("-inf"),
        }

    # Check if already at target
    if current_raw is not None:
        cur_desc = get_desc_fn()
        cur_num, cur_unit = _parse_display_value(cur_desc)
        if cur_num is not None and cur_num != float("-inf"):
            tol = tolerance if tolerance is not None else max(0.05, abs(target_num) * 0.015)
            if exact:
                if display_equal(target_display, cur_desc):
                    return {"raw_set": float(current_raw), "display_after": cur_desc, "iterations": 0, "converged": True}
            elif abs(cur_num - target_num) <= tol:
                return {"raw_set": float(current_raw), "display_after": cur_desc, "iterations": 0, "converged": True}

    # Probe endpoints to determine direction (ascending vs descending)
    r_lo, d_lo = probe(lo)
    n_lo, u_lo = _parse_display_value(d_lo)
    r_hi, d_hi = probe(hi)
    n_hi, u_hi = _parse_display_value(d_hi)

    # If target had no unit (e.g. '8') and slider reports kHz->Hz, keep target as-is unless units match
    if not target_unit and u_hi == "hz" and n_hi is not None and n_hi >= 1000.0 and target_num < 50.0 and n_lo is not None and n_lo >= 10.0:
        pass  # keep literal numeric value

    tol = tolerance if tolerance is not None else max(0.02, abs(target_num) * 0.008)

    # Handle -inf at one endpoint (common for dB faders/knobs: min_val -> -inf)
    lo_val = -1e9 if n_lo == float("-inf") else n_lo
    hi_val = -1e9 if n_hi == float("-inf") else n_hi
    if lo_val is None or hi_val is None:
        # Probe a few interior points to find valid numeric bounds
        mid = 0.5 * (lo + hi)
        _, d_mid = probe(mid)
        n_mid, _ = _parse_display_value(d_mid)
        if lo_val is None:
            lo_val = n_mid if n_mid is not None else 0.0
        if hi_val is None:
            hi_val = n_mid if n_mid is not None else 1.0

    ascending = hi_val >= lo_val

    # Clamp if target is outside slider range
    if ascending:
        if target_num <= lo_val:
            r_set, desc = probe(lo)
            return {"raw_set": r_set, "display_after": desc, "iterations": iterations, "converged": abs((lo_val if lo_val > -1e8 else target_num) - target_num) <= tol}
        if target_num >= hi_val:
            return {"raw_set": r_hi, "display_after": d_hi, "iterations": iterations, "converged": abs(hi_val - target_num) <= tol}
    else:
        if target_num >= lo_val:
            r_set, desc = probe(lo)
            return {"raw_set": r_set, "display_after": desc, "iterations": iterations, "converged": abs(lo_val - target_num) <= tol}
        if target_num <= hi_val:
            return {"raw_set": r_hi, "display_after": d_hi, "iterations": iterations, "converged": abs(hi_val - target_num) <= tol}

    best_raw = r_hi
    best_desc = d_hi
    best_err = abs(hi_val - target_num)
    if abs(lo_val - target_num) < best_err:
        best_raw, best_desc, best_err = r_lo, d_lo, abs(lo_val - target_num)

    a, b = lo, hi
    min_step = max(1e-4, span / 100000.0)
    while iterations < max_iters and (b - a) > min_step:
        mid = 0.5 * (a + b)
        r_mid, d_mid = probe(mid)
        n_mid, _ = _parse_display_value(d_mid)
        val_mid = -1e9 if n_mid == float("-inf") else n_mid
        if val_mid is None:
            a = mid
            continue
        err = abs(val_mid - target_num)
        if err < best_err:
            best_raw, best_desc, best_err = r_mid, d_mid, err
        if err <= tol:
            return {"raw_set": r_mid, "display_after": d_mid, "iterations": iterations, "converged": True}
        if ascending:
            if val_mid < target_num:
                a = mid
            else:
                b = mid
        else:
            if val_mid > target_num:
                a = mid
            else:
                b = mid

    # Ensure slider is parked on the best raw value found
    if best_raw != r_mid if "r_mid" in locals() else True:
        best_raw, best_desc = probe(best_raw)
    return {
        "raw_set": best_raw,
        "display_after": best_desc,
        "iterations": iterations,
        "converged": display_equal(target_display, best_desc) if exact else best_err <= max(tol * 1.5, 0.15),
    }


def _get_logic_app(activate: bool = True) -> tuple[Any, Any]:
    from .logic_app import find_running_logic_app
    _app = find_running_logic_app()
    apps = [_app] if _app is not None else []
    if not apps:
        raise RuntimeError("Logic Pro is not running")
    app = apps[0]
    if activate and not app.isActive():
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        time.sleep(0.15)
    el = AS.AXUIElementCreateApplication(app.processIdentifier())
    try:
        AS.AXUIElementSetMessagingTimeout(el, 2.5)
    except Exception:
        pass
    return app, el


def ensure_tracks_window_main(app_el: Any, *, raise_if_needed: bool = True) -> Any | None:
    """Find the Logic Pro Tracks window and switch focus to it via AX (zero mouse, never closes user windows)."""
    std: list[Any] = []
    tracks_win = None
    for attempt in range(4):
        wins = list(_attr(app_el, "AXWindows") or [])
        if not wins:
            for attr_name in ("AXMainWindow", "AXFocusedWindow"):
                cand = _attr(app_el, attr_name)
                if cand is not None:
                    wins.append(cand)
        std = [w for w in wins if _attr(w, "AXSubrole") == "AXStandardWindow"]
        if not std and wins:
            std = [w for w in wins if _L(" - Tracks") in str(_attr(w, "AXTitle") or "")]
        for w in std:
            title = str(_attr(w, "AXTitle") or "")
            if _L(" - Tracks") in title or any(_attr(c, "AXDescription") == _L("Control Bar") for c in _children(w)):
                tracks_win = w
                break
        if tracks_win is not None or std:
            break
        if attempt < 3:
            time.sleep(0.15)
    if tracks_win is None:
        tracks_win = std[0] if std else None
    if tracks_win is None:
        return None
    if raise_if_needed:
        cur_main = _attr(app_el, "AXMainWindow")
        cur_title = str(_attr(cur_main, "AXTitle") or "") if cur_main is not None else ""
        want_title = str(_attr(tracks_win, "AXTitle") or "")
        if cur_title != want_title:
            try:
                AS.AXUIElementPerformAction(tracks_win, "AXRaise")
                AS.AXUIElementSetAttributeValue(tracks_win, "AXMain", True)
                time.sleep(0.12)
            except Exception:
                pass
    return tracks_win


def _get_main_window(app_el: Any) -> Any:
    w = ensure_tracks_window_main(app_el, raise_if_needed=True)
    if w is not None:
        return w
    raise RuntimeError("Logic Pro main window not found")


def _find_layout_area(el: Any, max_depth: int = 5, _d: int = 0) -> Any | None:
    if _attr(el, "AXRole") == "AXLayoutArea":
        return el
    if _d >= max_depth:
        return None
    for ch in _children(el):
        found = _find_layout_area(ch, max_depth, _d + 1)
        if found is not None:
            return found
    return None


def _get_mixer_layout_area(app_el: Any) -> Any:
    main_win = _get_main_window(app_el)
    mixer_grps = [
        c for c in _children(main_win)
        if _attr(c, "AXRole") == "AXGroup" and _attr(c, "AXDescription") == _L("Mixer")
    ]
    if mixer_grps:
        la = _find_layout_area(mixer_grps[0])
        if la is not None and _children(la):
            return la

    # If Mixer pane is hidden, toggle Control Bar 'Mixer' checkbox via AXPress (zero keystrokes)
    ctrl_bars = [
        c for c in _children(main_win)
        if _attr(c, "AXRole") == "AXGroup" and _attr(c, "AXDescription") == _L("Control Bar")
    ]
    if ctrl_bars:
        for ch in _children(ctrl_bars[0]):
            if _attr(ch, "AXRole") == "AXCheckBox" and _attr(ch, "AXTitle") == _L("Mixer"):
                if not bool(_attr(ch, "AXValue")):
                    _press(ch)
                    time.sleep(0.35)
                break

    mixer_grps = [
        c for c in _children(main_win)
        if _attr(c, "AXRole") == "AXGroup" and _attr(c, "AXDescription") == _L("Mixer")
    ]
    if mixer_grps:
        la = _find_layout_area(mixer_grps[0])
        if la is not None:
            return la
    raise RuntimeError("Logic Pro Mixer layout area not found")


def _find_channel_strip(app_el: Any, track_name: str, strict: bool = False) -> tuple[Any, str]:
    la = _get_mixer_layout_area(app_el)
    strips = _children(la)
    q = track_name.strip().lower()
    exact_matches: list[tuple[Any, str]] = []
    partial_matches: list[tuple[Any, str]] = []
    names: list[str] = []

    for s in strips:
        desc = str(_attr(s, "AXDescription") or "").strip()
        for k in _children(s):
            if _attr(k, "AXRole") == "AXTextField" and _attr(k, "AXDescription") == _L("name"):
                nv = str(_attr(k, "AXValue") or "").strip()
                if nv:
                    desc = nv
                break
        names.append(desc)
        dl = desc.lower()
        if dl == q:
            exact_matches.append((s, desc))
        elif q in dl:
            partial_matches.append((s, desc))

    if len(exact_matches) == 1:
        return exact_matches[0]
    if len(exact_matches) > 1:
        if strict:
            raise ValueError(
                f"Ambiguous track name {track_name!r}: {len(exact_matches)} Mixer strips share this exact name."
            )
        return exact_matches[0]
    if len(partial_matches) == 1:
        return partial_matches[0]
    if len(partial_matches) > 1:
        if strict:
            matched_names = [m[1] for m in partial_matches]
            raise ValueError(
                f"Ambiguous track name {track_name!r}: matches multiple strips {matched_names}. Pass an exact track name."
            )
        return partial_matches[0]
    raise ValueError(f"Track {track_name!r} not found in Mixer. Available: {names}")


def _get_strip_plugins(strip: Any) -> list[dict[str, Any]]:
    raw_slots: list[tuple[float, dict[str, Any]]] = []
    for ch in _children(strip):
        if _attr(ch, "AXRole") != "AXGroup":
            continue
        kids = _children(ch)
        bypass_cb = None
        open_btn = None
        for k in kids:
            r = _attr(k, "AXRole")
            d = _attr(k, "AXDescription") or ""
            if r == "AXCheckBox" and d == _L("bypass"):
                bypass_cb = k
            elif r == "AXButton" and d == _L("open"):
                open_btn = k
        if bypass_cb is not None and open_btn is not None:
            name = str(_attr(ch, "AXDescription") or "").strip()
            raw_slots.append(
                (
                    _pos_y(ch),
                    {
                        "name": name,
                        # Mixer Audio FX bypass checkbox: AXValue=True means BYPASSED, False means ACTIVE
                        "bypassed": bool(_attr(bypass_cb, "AXValue")),
                        "_group": ch,
                        "_open_btn": open_btn,
                        "_bypass_cb": bypass_cb,
                    },
                )
            )
    raw_slots.sort(key=lambda pair: pair[0])
    out: list[dict[str, Any]] = []
    for idx, (_, item) in enumerate(raw_slots, 1):
        item["slot"] = idx
        out.append(item)
    return out




def _generic_plugin_label(name: Any) -> bool:
    return str(name or "").strip().lower() in ("audio plug-in", "audio plugin", "")


def _plugin_window_display_name(win: Any) -> str:
    """Plugin name shown in a plugin window, skipping the 'Side Chain:' label some plugins show first."""
    meta = _plugin_window_meta(win)
    title = meta["window_title"]
    texts: list[str] = []
    for ch in _children(win):
        if _attr(ch, "AXRole") == "AXStaticText":
            v = str(_attr(ch, "AXValue") or "").strip()
            if v:
                texts.append(v)
    for t in texts:
        if t != title and not t.lower().startswith("side chain"):
            return t
    return str(meta["plugin_name"] or "")


def resolve_generic_strip_plugin_names(track_name: str, strip: Any, slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Replace generic 'audio plug-in' Mixer labels (seen on Stereo Out) with real plugin names.

    Opens each generic slot's plugin window just long enough to read its name, then closes the
    windows it opened. Slots with real labels are left untouched.
    """
    if not any(_generic_plugin_label(s.get("name")) for s in slots):
        return slots
    _, app_el = _get_logic_app(activate=False)
    preexisting = {id(w) for w in _get_plugin_windows(app_el)}
    had_windows = bool(preexisting)
    try:
        for s in slots:
            if not _generic_plugin_label(s.get("name")):
                continue
            btn = s.get("_open_btn")
            if btn is None:
                continue
            before_ids = {id(w) for w in _get_plugin_windows(app_el)}
            before_names = [(_plugin_window_meta(w)["window_title"], _plugin_window_display_name(w)) for w in _get_plugin_windows(app_el)]
            _press(btn)
            found = None
            for _ in range(25):
                time.sleep(0.08)
                wins = _get_plugin_windows(app_el)
                new = [w for w in wins if id(w) not in before_ids]
                if new:
                    found = new[0]
                    break
                # Logic reuses one plugin window per channel strip: detect content change.
                now_names = [(_plugin_window_meta(w)["window_title"], _plugin_window_display_name(w)) for w in wins]
                if wins and now_names != before_names:
                    found = wins[0]
                    break
            if found is None:
                wins = _get_plugin_windows(app_el)
                found = wins[0] if wins else None
            if found is not None:
                nm = _plugin_window_display_name(found)
                if nm:
                    s["name"] = nm
                    s["name_source"] = "plugin_window"
            # Close the window we opened by pressing the slot again only if it stays; close via close button instead.
            for w in _get_plugin_windows(app_el):
                if id(w) not in preexisting:
                    cb = _attr(w, "AXCloseButton")
                    if cb is None:
                        cb = next((c for c in _children(w) if _attr(c, "AXRole") == "AXButton" and _attr(c, "AXDescription") == _L("close")), None)
                    if cb is not None:
                        _press(cb)
            time.sleep(0.15)
    finally:
        if not had_windows:
            try:
                close_plugin_windows()
            except Exception:
                pass
    return slots





def read_slot_bypass_window(track_name: str, slot: int) -> bool | None:
    """Read one insert's bypass from its plugin window header, then close windows opened here."""
    _, app_el = _get_logic_app(activate=False)
    had = bool(_get_plugin_windows(app_el))
    if had:
        close_plugin_windows()
        time.sleep(0.1)
    strip, matched = _find_channel_strip(app_el, track_name, strict=True)
    slots = _get_strip_plugins(strip)
    target = next((s for s in slots if s["slot"] == int(slot)), None)
    if target is None:
        return None
    _press(target["_open_btn"])
    bypassed = None
    for _ in range(20):
        time.sleep(0.05)
        wins = _get_plugin_windows(app_el)
        if wins:
            bypassed = _plugin_window_meta(wins[0])["bypassed"]
            break
    if not had:
        close_plugin_windows()
    return None if bypassed is None else bool(bypassed)

def _sorted_inspector_slots(track_name: str) -> list[dict] | None:
    """Read Inspector slots in the same numerical order as the Mixer and OSC inserts."""
    _, app = _get_logic_app(activate=False)
    win = _get_main_window(app)
    insp = next((c for c in _children(win) if _attr(c, "AXDescription") == _L("Inspector")), None)
    if insp is None:
        return None
    from .routing import _scan_inspector_for_track
    hit = _scan_inspector_for_track(insp, track_name)
    if hit is None or str(hit[1]).strip().lower() != track_name.strip().lower():
        return None
    found = []
    for ch in _children(hit[0]):
        if _attr(ch, "AXRole") != "AXGroup":
            continue
        d = str(_attr(ch, "AXDescription") or "").strip()
        if _L("automation") in d.lower() or d.lower().startswith(_L("bus")):
            continue
        sub = _children(ch)
        opened = next((k for k in sub if _attr(k, "AXDescription") == _L("open")), None)
        bypass = next((k for k in sub if _attr(k, "AXDescription") == _L("bypass")), None)
        if opened is None:
            continue
        bv = _attr(bypass, "AXValue") if bypass is not None else None
        found.append((_pos_y(ch), d, None if bv is None else bool(bv)))
    found.sort(key=lambda x: x[0])
    return [{"slot": i, "name": d, "bypassed": bv} for i, (_, d, bv) in enumerate(found, 1)]


def read_inspector_slots_selecting(track_name: str) -> list[dict] | None:
    """Fresh Inspector read; temporarily select an arrange track and restore the selection."""
    current = _sorted_inspector_slots(track_name)
    if current is not None:
        return current
    from . import architecture as A
    from .appearance import selected_tracks, _track_headers
    _, app = _get_logic_app(activate=False)
    try:
        headers = _track_headers(app)
    except Exception:
        return None
    names = []
    for h in headers:
        d = str(_attr(h, "AXDescription") or "")
        names.append((d.split("“", 1)[1].split("”", 1)[0] if "“" in d else d).strip())
    q = track_name.strip().lower()
    if [n.lower() for n in names].count(q) != 1:
        return None
    previous = selected_tracks()
    # Do not change selection if the previous selection cannot be restored reliably.
    if not previous or any([n.lower() for n in names].count(p.strip().lower()) != 1 for p in previous):
        return None
    try:
        A._select_headers(app, [track_name])
        deadline = time.monotonic() + 1.2
        while True:
            current = _sorted_inspector_slots(track_name)
            if current is not None:
                return current
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.08)
    finally:
        A._select_headers(app, previous)


def _slot_window_name(win: Any, track_name: str) -> str | None:
    title = str(_attr(win, "AXTitle") or "").strip()
    if title.lower() != track_name.strip().lower():
        return None
    for ch in _children(win):
        if _attr(ch, "AXRole") != "AXStaticText":
            continue
        value = str(_attr(ch, "AXValue") or "").strip()
        low = value.lower()
        if not value or low == title.lower() or _generic_plugin_label(value):
            continue
        if low in ("view", "view:", "side chain", "side chain:", "setting:", "settings:"):
            continue
        if low.startswith(("view:", "side chain")):
            continue
        return value
    return None


def read_mixer_slot_details(track_name: str, slot: int) -> dict[str, Any]:
    """Fresh read of one auxiliary slot, using the window opened by that exact slot if needed."""
    _, app = _get_logic_app(activate=False)
    strip, matched = _find_channel_strip(app, track_name, strict=True)
    if str(matched).strip().lower() != track_name.strip().lower():
        raise ValueError(f"Mixer strip {matched!r} is not an exact match for {track_name!r}")
    target = next((s for s in _get_strip_plugins(strip) if s.get("slot") == int(slot)), None)
    unknown = {"slot": int(slot), "name": None, "bypassed": None}
    if target is None:
        return unknown
    if not _generic_plugin_label(target.get("name")):
        return {"slot": int(slot), "name": target.get("name"), "bypassed": target.get("bypassed")}

    preexisting = list(_get_plugin_windows(app))

    def contains(items, w):
        for item in items:
            if item is w:
                return True
            try:
                if bool(item == w):
                    return True
            except Exception:
                pass
        return False

    def close(w):
        cb = _attr(w, "AXCloseButton")
        if cb is not None:
            _press(cb)
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                if not contains(list(_get_plugin_windows(app)), w):
                    break
                time.sleep(0.04)

    def same_windows():
        return [w for w in _get_plugin_windows(app)
                if str(_attr(w, "AXTitle") or "").strip().lower() == matched.lower()]

    def open_and_read(button):
        _press(button)
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            for w in same_windows():
                if not contains(preexisting, w):
                    nm = _slot_window_name(w, matched)
                    bp = _plugin_window_meta(w).get("bypassed")
                    if nm and bp is not None:
                        return {"slot": int(slot), "name": nm, "bypassed": bool(bp)}
            time.sleep(0.08)
        return dict(unknown)

    # Logic links plugin windows on the same channel. If this channel already has
    # a plugin window, preserve it by reopening the same plugin afterward.
    existing = same_windows()
    previous_name = _slot_window_name(existing[0], matched) if existing else None
    previous_view = _plugin_window_meta(existing[0]).get("view") if existing else None
    if existing:
        if previous_name is None:
            return unknown
        close(existing[0])
        preexisting = [w for w in preexisting if not contains(existing, w)]

    try:
        return open_and_read(target["_open_btn"])
    finally:
        restored = False
        windows = [w for w in same_windows() if not contains(preexisting, w)]
        if previous_name and windows and _slot_window_name(windows[0], matched) == previous_name:
            restored = True
        if not restored:
            for w in windows:
                close(w)
            if previous_name:
                strip2, _ = _find_channel_strip(app, matched, strict=True)
                for candidate in _get_strip_plugins(strip2):
                    if candidate.get("slot") == int(slot):
                        continue
                    info = open_and_read(candidate["_open_btn"])
                    if info.get("name") == previous_name:
                        break
                    for w in same_windows():
                        if not contains(preexisting, w):
                            close(w)
        if previous_name and previous_view == "Controls":
            for w in same_windows():
                if _plugin_window_meta(w).get("view") != "Controls":
                    _switch_to_controls_view(w)


def _osc_insert_names(track_name: str, count: int) -> list[str] | None:
    """Insert names from the TouchOSC surface, which labels generic Mixer slots. None if unavailable or mismatched."""
    ctrl = _osc_controller_or_none()
    if ctrl is None:
        return None
    try:
        res = ctrl.list_inserts(track_name)
    except Exception:
        return None
    if getattr(res, "status", None) != "confirmed":
        return None
    inserts = (res.data or {}).get("plugins") or []
    if len(inserts) != count:
        return None
    by_slot = {int(i.get("slot")): str(i.get("name") or "") for i in inserts if i.get("slot") is not None}
    names = [by_slot.get(n, "") for n in range(1, count + 1)]
    if any(not n or _generic_plugin_label(n) for n in names):
        return None
    return names


_OSC_NAME_CACHE: dict[str, tuple[float, tuple, list[str]]] = {}
_OSC_NAME_CACHE_TTL_S = 120.0


def _slot_signature(slots: list[dict[str, Any]]) -> tuple:
    return tuple((s.get("slot"), bool(s.get("bypassed"))) for s in slots)


def invalidate_osc_name_cache() -> None:
    _OSC_NAME_CACHE.clear()


def _strip_slots_for_lookup(strip: Any, track_name: str, slot_or_name: str | int) -> list[dict[str, Any]]:
    """Insert slots for matching. Numeric slots keep Mixer labels; names resolve generic 'audio plug-in' labels.

    Generic labels are resolved from TouchOSC insert names when available, which avoids opening each
    slot's plugin window (about 1 s per slot). Window resolution remains the fallback.
    """
    slots = _get_strip_plugins(strip)
    numeric = isinstance(slot_or_name, int) or (isinstance(slot_or_name, str) and str(slot_or_name).strip().isdigit())
    if not numeric:
        if any(_generic_plugin_label(s.get("name")) for s in slots):
            key = str(track_name).lower()
            sig = _slot_signature(slots)
            hit = _OSC_NAME_CACHE.get(key)
            if hit is not None and hit[1] == sig and time.monotonic() - hit[0] < _OSC_NAME_CACHE_TTL_S:
                for sl, n in zip(slots, hit[2]):
                    if _generic_plugin_label(sl.get("name")):
                        sl["name"] = n
                        sl["name_source"] = "osc_inserts_cached"
                return slots
            # An open plugin window can stop TouchOSC from proving the selected track
            # ("Could not prove track ... on TouchOSC surface"), and the failed attempt costs ~4.5 s.
            # Close plugin windows first (about 0.2 s) so the OSC lookup succeeds.
            try:
                _, app_el = _get_logic_app(activate=False)
                if _get_plugin_windows(app_el):
                    close_plugin_windows()
                    time.sleep(0.1)
            except Exception:
                pass
            names = _osc_insert_names(track_name, len(slots))
            if names is not None:
                _OSC_NAME_CACHE[key] = (time.monotonic(), sig, list(names))
                for s, n in zip(slots, names):
                    if _generic_plugin_label(s.get("name")):
                        s["name"] = n
                        s["name_source"] = "osc_inserts"
        resolve_generic_strip_plugin_names(track_name, strip, slots)
    return slots


def _slot_listing(slots: list[dict[str, Any]], track_name: str | None) -> str:
    """'slot: name' listing for error messages, with generic Mixer labels replaced by cached OSC names."""
    names = [str(s.get("name")) for s in slots]
    if track_name and any(_generic_plugin_label(n) for n in names):
        hit = _OSC_NAME_CACHE.get(str(track_name).lower())
        if hit is not None and len(hit[2]) == len(slots):
            names = [c if _generic_plugin_label(n) else n for n, c in zip(names, hit[2])]
        else:
            try:
                osc = _osc_insert_names(track_name, len(slots))
            except Exception:
                osc = None
            if osc is not None:
                _OSC_NAME_CACHE[str(track_name).lower()] = (time.monotonic(), _slot_signature(slots), list(osc))
                names = [c if _generic_plugin_label(n) else n for n, c in zip(names, osc)]
    return ", ".join(f"{s['slot']}: {n}" for s, n in zip(slots, names))


def _match_plugin_slot(
    slots: list[dict[str, Any]],
    slot_or_name: str | int,
    strict: bool = False,
    track_name: str | None = None,
) -> dict[str, Any]:
    if isinstance(slot_or_name, int) or (isinstance(slot_or_name, str) and slot_or_name.strip().isdigit()):
        idx = int(slot_or_name)
        for s in slots:
            if s["slot"] == idx:
                return s
        avail = _slot_listing(slots, track_name)
        raise ValueError(
            f"Plugin slot {idx} not found (track has {len(slots)} active Audio FX inserts). "
            f"Slot numbers shift after a plugin is removed or inserted; address the plugin by name instead. "
            f"Current inserts: {avail}"
        )
    q = str(slot_or_name).strip().lower()
    occurrence: int | None = None
    if "#" in q:
        base, _, occ = q.rpartition("#")
        if base.strip() and occ.strip().isdigit() and int(occ.strip()) >= 1:
            q = base.strip().lower()
            occurrence = int(occ.strip())
    if occurrence is not None:
        exact = [s for s in slots if s["name"].lower() == q]
        matches = exact or [s for s in slots if q in s["name"].lower()]
        if occurrence <= len(matches):
            return matches[occurrence - 1]
        avail = _slot_listing(slots, track_name)
        raise ValueError(
            f"Plugin {slot_or_name!r} not found: occurrence {occurrence} requested but {len(matches)} match. "
            f"Current inserts: {avail}"
        )
    exact = [s for s in slots if s["name"].lower() == q]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        if strict:
            desc = [f"{s['slot']}: {s['name']}" for s in exact]
            raise ValueError(
                f"Ambiguous plugin name {slot_or_name!r}: matches multiple slots {desc}. Pass Name#1 / Name#2 or an explicit 1-based slot index."
            )
        return exact[0]
    partial = [s for s in slots if q in s["name"].lower()]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        if strict:
            desc = [f"{s['slot']}: {s['name']}" for s in partial]
            raise ValueError(
                f"Ambiguous plugin name {slot_or_name!r}: matches multiple slots {desc}. Pass an explicit 1-based slot index."
            )
        return partial[0]
    avail = [f"{s['slot']}: {s['name']}" for s in slots]
    raise ValueError(
        f"Plugin {slot_or_name!r} not found. Available inserts: {avail}. "
        "Use a name from this list, optionally with an occurrence such as 'Channel EQ#2'."
    )


def _is_plugin_window(win: Any) -> bool:
    if _attr(win, "AXSubrole") != "AXDialog":
        return False
    ident = str(_attr(win, "AXIdentifier") or "")
    title = str(_attr(win, "AXTitle") or "")
    if ident == "save-panel" or title.startswith(_L("Bounce")):
        return False
    for ch in _children(win):
        r = _attr(ch, "AXRole")
        d = _attr(ch, "AXDescription") or ""
        if (r == "AXMenuButton" and d == _L("view")) or (r == "AXCheckBox" and d == _L("bypass")):
            return True
    return False


def _get_plugin_windows(app_el: Any) -> list[Any]:
    return [w for w in list(_attr(app_el, "AXWindows") or []) if _is_plugin_window(w)]


def _plugin_window_meta(win: Any) -> dict[str, Any]:
    title = str(_attr(win, "AXTitle") or "")
    view_btn = None
    bypass_cb = None
    texts: list[str] = []
    # Walk up to depth 3 so Logic 13 toolbar/header groups containing AXMenuButton are found.
    stack: list[tuple[Any, int]] = [(ch, 0) for ch in reversed(_children(win))]
    while stack:
        ch, depth = stack.pop()
        r = _attr(ch, "AXRole")
        d = str(_attr(ch, "AXDescription") or "")
        t = str(_attr(ch, "AXTitle") or "")
        if r == "AXMenuButton" and view_btn is None and (
            d.lower() == _L("view").lower()
            or t in (_L("Editor"), _L("Controls"), "Editor", "Controls")
        ):
            view_btn = ch
        elif r == "AXCheckBox" and bypass_cb is None and d.lower() == _L("bypass").lower():
            bypass_cb = ch
        elif r == "AXStaticText" and depth <= 1:
            v = str(_attr(ch, "AXValue") or "").strip()
            if v:
                texts.append(v)
        elif depth < 3 and r in ("AXGroup", "AXToolbar"):
            for sub in reversed(_children(ch)):
                stack.append((sub, depth + 1))
    _CHROME_LABELS = {"side chain", "side chain:", "view", "view:", "compare", "settings", "editor", "controls", "link"}
    clean_texts = [
        t for t in texts
        if t != title
        and not t.endswith(":")
        and t.strip().lower() not in _CHROME_LABELS
    ]
    plugin_name = clean_texts[0] if clean_texts else ""
    # Plugin window header bypass checkbox is the blue power button: val=1 means ACTIVE (not bypassed)
    bypassed = (not bool(_attr(bypass_cb, "AXValue"))) if bypass_cb is not None else None
    view_mode = str(_attr(view_btn, "AXTitle") or "") if view_btn is not None else ""
    return {
        "window_title": title,
        "plugin_name": plugin_name,
        "view": view_mode,
        "bypassed": bypassed,
        "_view_btn": view_btn,
        "_bypass_cb": bypass_cb,
    }


def _switch_to_controls_view(win: Any) -> str:
    meta = _plugin_window_meta(win)
    vb = meta["_view_btn"]
    if vb is None:
        return meta["view"]
    if meta["view"] == _L("Controls") or meta["view"] == "Controls":
        return "Controls"
    for action in ("AXPress", "AXShowMenu"):
        if action == "AXPress":
            _press(vb)
        else:
            AS.AXUIElementPerformAction(vb, action)
        time.sleep(0.22)
        menus = [c for c in _children(vb) if _attr(c, "AXRole") == "AXMenu"]
        if not menus:
            # Logic 13 may attach the AXMenuButton menu to the window or app rather than vb.
            menus = [c for c in _children(win) if _attr(c, "AXRole") == "AXMenu"]
        if menus:
            for mi in _children(menus[0]):
                mt = str(_attr(mi, "AXTitle") or "")
                if mt in (_L("Controls"), "Controls"):
                    _press(mi)
                    time.sleep(0.45)
                    break
        cur_title = str(_attr(vb, "AXTitle") or "")
        if cur_title in (_L("Controls"), "Controls") or _find_controls_table(win) is not None:
            return cur_title or "Controls"
    return str(_attr(vb, "AXTitle") or "")


def _find_controls_table(win: Any) -> Any | None:
    for ch in _children(win):
        if _attr(ch, "AXRole") == "AXScrollArea":
            for sub in _children(ch):
                if _attr(sub, "AXRole") == "AXTable":
                    return sub
    return None


def _collect_row_controls(el: Any, out: dict[str, list[Any]], max_depth: int = 5, _d: int = 0) -> None:
    r = _attr(el, "AXRole") or ""
    if r in ("AXStaticText", "AXSlider", "AXPopUpButton", "AXCheckBox", "AXButton", "AXTextField"):
        out.setdefault(r, []).append(el)
    if _d >= max_depth:
        return
    for ch in _children(el):
        _collect_row_controls(ch, out, max_depth, _d + 1)


def _parse_controls_rows(win: Any) -> list[dict[str, Any]]:
    table = _find_controls_table(win)
    if table is None:
        return []
    params: list[dict[str, Any]] = []
    for row in _children(table):
        if _attr(row, "AXRole") != "AXRow":
            continue
        found: dict[str, list[Any]] = {}
        _collect_row_controls(row, found)
        labels = [str(_attr(t, "AXValue") or "").strip().rstrip(":") for t in found.get("AXStaticText", [])]
        labels = [lb for lb in labels if lb]
        if not labels:
            continue
        name = labels[0]

        if found.get("AXSlider"):
            sliders = found["AXSlider"]
            vdesc = None
            primary = sliders[-1]
            for sl in sliders:
                vd = _attr(sl, "AXValueDescription")
                if vd is not None:
                    vdesc = str(vd)
                    primary = sl
                    break
            params.append(
                {
                    "name": name,
                    "role": "AXSlider",
                    "value": _attr(primary, "AXValue"),
                    "value_description": vdesc,
                    "min": _attr(primary, "AXMinValue"),
                    "max": _attr(primary, "AXMaxValue"),
                    "_control": sliders[-1],
                    "_desc_control": primary,
                }
            )
        elif found.get("AXPopUpButton"):
            pb = found["AXPopUpButton"][0]
            params.append(
                {
                    "name": name,
                    "role": "AXPopUpButton",
                    "value": _attr(pb, "AXValue"),
                    "value_description": None,
                    "min": None,
                    "max": None,
                    "_control": pb,
                }
            )
        elif found.get("AXCheckBox"):
            cb = found["AXCheckBox"][0]
            params.append(
                {
                    "name": name,
                    "role": "AXCheckBox",
                    "value": bool(_attr(cb, "AXValue")),
                    "value_description": None,
                    "min": None,
                    "max": None,
                    "_control": cb,
                }
            )
    return params


def _osc_controller_or_none():
    try:
        from .osc_surface import get_live_controller
        return get_live_controller(auto_start=False)
    except Exception:
        return None


def _resolved_slot_names(slots: list[dict[str, Any]], track_name: str) -> list[str] | None:
    """Real insert names for a strip, resolving generic Mixer labels via cached or live TouchOSC names.

    Returns None when a generic label cannot be resolved.
    """
    names = [str(sl.get("name") or "") for sl in slots]
    if not any(_generic_plugin_label(n) for n in names):
        return names
    real = None
    hit = _OSC_NAME_CACHE.get(str(track_name).lower())
    if hit is not None and len(hit[2]) == len(slots):
        real = hit[2]
    else:
        try:
            real = _osc_insert_names(track_name, len(slots))
        except Exception:
            real = None
        if real is not None:
            _OSC_NAME_CACHE[str(track_name).lower()] = (time.monotonic(), _slot_signature(slots), list(real))
    if real is None:
        return None
    return [str(r) if (_generic_plugin_label(n) and r) else n for n, r in zip(names, real)]


def _open_window_reuse_is_safe(slots: list[dict[str, Any]], track_name: str, target: dict[str, Any]) -> bool:
    """True only when the target plugin name occurs exactly once on the track.

    An open plugin window identifies its plugin by name only. When the same plugin is inserted
    more than once (e.g. three Channel EQs on Bass), an open window with that name may belong to a
    different slot, and reusing it reads or edits the wrong instance.
    """
    names = _resolved_slot_names(slots, track_name)
    if names is None:
        return False
    idx = int(target.get("slot") or 0) - 1
    if not (0 <= idx < len(names)):
        return False
    want = names[idx].strip().lower()
    if not want or _generic_plugin_label(want):
        return False
    return sum(1 for n in names if n.strip().lower() == want) == 1


def _match_open_plugin_window(p_wins: list[Any], matched_track: str, target_plugin_name: str) -> Any | None:
    """Return an already-open floating plugin window matching track + plugin name, else None."""
    want_track = matched_track.strip().lower()
    want_full = target_plugin_name.strip().lower()
    want_tok = want_full.split()[0] if want_full else ""
    track_matches: list[Any] = []
    for w in p_wins:
        meta = _plugin_window_meta(w)
        w_title = str(meta.get("window_title") or "").strip().lower()
        if w_title != want_track and want_track not in w_title:
            continue
        track_matches.append(w)
        w_plug = str(meta.get("plugin_name") or "").strip().lower()
        if want_tok and (want_tok in w_plug or want_full in w_plug or want_tok in w_title):
            return w
        # Also inspect all AXStaticText / AXMenuButton children (Editor view may list 'Side Chain:' before plugin name)
        for ch in _children(w):
            for a in ("AXValue", "AXTitle", "AXDescription"):
                v = str(_attr(ch, a) or "").strip().lower()
                if want_tok and (want_tok in v or want_full in v):
                    return w
    # Do not fall back to "the only open window on this track": a different plugin on the same
    # track would be reused and read or edited as if it were the requested one
    # (seen live: get_plugin_params Bass 'Channel EQ#3' returned the open UAD Pultec window).
    return None


@with_preconditions(Preconditions(panes={'Mixer': True}, preserve_windows=False))
def list_track_plugins(track_name: str) -> dict[str, Any]:
    """List all Audio FX insert plugins on a Logic Pro channel strip (including Stereo Out & Auxes)."""
    from .routes import RouteResult, dispatch_route

    def _via_osc() -> RouteResult:
        ctrl = _osc_controller_or_none()
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        res = ctrl.list_inserts(track_name)
        if res.status == "confirmed":
            res.data.setdefault("track_name", track_name)
            res.data.setdefault("matched_strip", res.data.get("track", track_name))
            res.data.setdefault("strip_visible", True)
        return res

    def _via_ax() -> RouteResult:
        _, app_el = _get_logic_app(activate=False)
        strip, matched = _find_channel_strip(app_el, track_name)
        slots = _get_strip_plugins(strip)
        return RouteResult(
            route="ax_mixer",
            status="confirmed",
            sent=False,
            data={
                "track_name": track_name,
                "matched_strip": matched,
                "strip_visible": True,
                "plugin_count": len(slots),
                "plugins": [
                    {"slot": s["slot"], "name": s["name"], "bypassed": s["bypassed"]}
                    for s in slots
                ],
            },
        )

    result = dispatch_route("plugin.list", {"osc": _via_osc, "ax_mixer": _via_ax}).data
    try:
        from .uad_state import annotate
        if isinstance(result, dict) and isinstance(result.get("plugins"), list):
            annotate(result["plugins"])
            warns = [f"slot {p.get('slot')}: {p['uad_warning']}" for p in result["plugins"] if isinstance(p, dict) and p.get("uad_warning")]
            if warns:
                result["uad_warnings"] = warns
    except Exception:
        pass
    return result


def open_plugin(track_name: str, slot_or_name: str | int, controls_view: bool = True) -> dict[str, Any]:
    """Open a plugin window on a track via AXPress on its Mixer insert slot (zero keystrokes).

    Idempotent: if the target plugin window is already open, raises it instead
    of pressing the insert button (which would toggle the window closed).
    """
    _, app_el = _get_logic_app(activate=True)
    strip, matched = _find_channel_strip(app_el, track_name)
    slots = _strip_slots_for_lookup(strip, matched, slot_or_name)
    target = _match_plugin_slot(slots, slot_or_name, track_name=matched)

    open_before = _get_plugin_windows(app_el)
    if open_before and _generic_plugin_label(target.get("name")):
        # Numeric slots keep the generic Mixer label "audio plug-in"; resolve the real insert
        # name so an already-open window is recognized instead of being toggled closed.
        real = None
        hit = _OSC_NAME_CACHE.get(str(matched).lower())
        if hit is not None and len(hit[2]) == len(slots):
            real = hit[2]
        else:
            try:
                real = _osc_insert_names(matched, len(slots))
            except Exception:
                real = None
            if real is not None:
                _OSC_NAME_CACHE[str(matched).lower()] = (time.monotonic(), _slot_signature(slots), list(real))
        idx = int(target.get("slot") or 0) - 1
        if real is not None and 0 <= idx < len(real) and real[idx]:
            target = dict(target, name=real[idx])

    existing = _match_open_plugin_window(open_before, matched, target["name"])
    if existing is not None and not _open_window_reuse_is_safe(slots, matched, target):
        # Same plugin name on several slots: the open window may be another instance.
        # Close plugin windows, then open the requested slot fresh.
        existing = None
        try:
            close_plugin_windows()
            time.sleep(0.1)
        except Exception:
            pass
        open_before = []
    if existing is not None:
        try:
            AS.AXUIElementPerformAction(existing, "AXRaise")
        except Exception:
            pass
        if controls_view:
            _switch_to_controls_view(existing)
        meta = _plugin_window_meta(existing)
        params = _parse_controls_rows(existing) if meta["view"] == "Controls" else []
        return {
            "track": matched,
            "slot": target["slot"],
            "plugin_name": meta["plugin_name"] or target["name"],
            "window_title": meta["window_title"],
            "view": meta["view"],
            "bypassed": meta["bypassed"],
            "param_count": len(params),
            "already_open": True,
            "route": "ax_window",
        }

    _press(target["_open_btn"])

    win = None
    for _ in range(25):
        p_wins = _get_plugin_windows(app_el)
        for w in p_wins:
            meta = _plugin_window_meta(w)
            if meta["window_title"].lower() == matched.lower() and target["name"].lower().split()[0] in meta["plugin_name"].lower():
                win = w
                break
        if win is not None:
            break
        if p_wins:
            win = p_wins[0]
            break
        time.sleep(0.12)

    if win is None and open_before and not _get_plugin_windows(app_el):
        # The press closed the target window (it was open but not recognized); press again to reopen.
        _press(target["_open_btn"])
        for _ in range(25):
            p_wins = _get_plugin_windows(app_el)
            if p_wins:
                win = p_wins[0]
                break
            time.sleep(0.12)

    if win is None:
        raise RuntimeError(f"Plugin window for {target['name']!r} on {matched!r} did not open")

    if controls_view:
        _switch_to_controls_view(win)

    meta = _plugin_window_meta(win)
    params = _parse_controls_rows(win) if meta["view"] == "Controls" else []
    return {
        "track": matched,
        "slot": target["slot"],
        "plugin_name": meta["plugin_name"] or target["name"],
        "window_title": meta["window_title"],
        "view": meta["view"],
        "bypassed": meta["bypassed"],
        "param_count": len(params),
    }


@with_preconditions(Preconditions(transport_stopped=True, restore_transport=False, focus_main_window=True, panes={'Mixer': True}, preserve_windows=True, settle_s=0.15, keep_plugin_windows=True))
def get_plugin_params(track_name: str | None = None, slot_or_name: str | int | None = None) -> dict[str, Any]:
    """Read all exposed parameters of a plugin (uses TouchOSC silently when connected, else Controls view AX)."""
    from .routes import RouteResult, dispatch_route

    def _via_osc() -> RouteResult:
        if track_name is None or slot_or_name is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="track_name and slot_or_name required for OSC")
        ctrl = _osc_controller_or_none()
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        return ctrl.get_plugin_params(track_name, slot_or_name)

    def _via_ax() -> RouteResult:
        _target_plugin_name: str | None = None
        _reuse = None
        if track_name is not None and slot_or_name is not None:
            # Reuse the requested plugin window when it is already open instead of closing and reopening it.
            _, _app0 = _get_logic_app(activate=False)
            _wins0 = _get_plugin_windows(_app0)
            if _wins0:
                try:
                    _strip0, _matched0 = _find_channel_strip(_app0, track_name)
                    _tgt0 = _match_plugin_slot(_strip_slots_for_lookup(_strip0, _matched0, slot_or_name), slot_or_name, track_name=_matched0)
                    _target_plugin_name = _tgt0.get("name")
                    _reuse = _match_open_plugin_window(_wins0, _matched0, _tgt0["name"])
                    if _reuse is not None and not _open_window_reuse_is_safe(
                        _strip_slots_for_lookup(_strip0, _matched0, _tgt0["slot"]), _matched0, _tgt0
                    ):
                        _reuse = None
                except Exception:
                    _reuse = None
            if _reuse is None:
                closed = close_plugin_windows()
                if closed.get("closed_count"):
                    time.sleep(0.25)
                opened = open_plugin(track_name, slot_or_name, controls_view=True)
                if isinstance(opened, dict) and opened.get("plugin_name"):
                    _target_plugin_name = str(opened["plugin_name"])

        _, app_el = _get_logic_app(activate=False)
        p_wins = _get_plugin_windows(app_el)
        if not p_wins:
            raise RuntimeError("No open plugin window found. Pass track_name and slot_or_name to open one.")
        win = _reuse if (_reuse is not None and _reuse in p_wins) else p_wins[0]
        _switch_to_controls_view(win)
        meta = _plugin_window_meta(win)
        raw_params = _parse_controls_rows(win)
        resolved_plugin_name = meta["plugin_name"] or _target_plugin_name or meta["window_title"]
        return RouteResult(
            route="ax_window",
            status="confirmed",
            sent=False,
            data={
                "track": meta["window_title"],
                "plugin_name": resolved_plugin_name,
                "view": meta["view"],
                "bypassed": meta["bypassed"],
                "param_count": len(raw_params),
                "params": [
                    {
                        "name": p["name"],
                        "role": p["role"],
                        "value": p["value"],
                        "value_description": p["value_description"],
                        "min": p["min"],
                        "max": p["max"],
                    }
                    for p in raw_params
                ],
            },
        )

    return dispatch_route("plugin.get_params", {"osc": _via_osc, "ax_window": _via_ax}).data


def _open_popup_menu_for_control(app_el: Any, win: Any, ctrl: Any) -> Any | None:
    """Open an AXPopUpButton menu robustly via threaded AXPress, threaded AXShowMenu, or Quartz click."""
    def poll_menu(timeout_s: float = 0.9) -> Any | None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            for scope in (ctrl, win, app_el):
                menus = _find_open_menus_any(scope, max_depth=3)
                if menus:
                    return menus[0]
            time.sleep(0.06)
        return None

    threading.Thread(target=lambda: _press(ctrl), daemon=True).start()
    menu = poll_menu(0.85)
    if menu is not None:
        return menu

    threading.Thread(target=lambda: AS.AXUIElementPerformAction(ctrl, "AXShowMenu"), daemon=True).start()
    menu = poll_menu(0.75)
    if menu is not None:
        return menu

    r = _rect(ctrl)
    if r is not None and r[2] > 0 and r[3] > 0:
        _quartz_click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
        menu = poll_menu(0.85)
        if menu is not None:
            return menu
    return None


def _match_menu_item(items: list[Any], want: str, *, exact_only: bool = False) -> Any | None:
    q = want.strip().lower()
    qn = _norm_space(want)
    for m in items:
        t = str(_attr(m, "AXTitle") or "").strip()
        if t and t.lower() == q:
            return m
    for m in items:
        t = str(_attr(m, "AXTitle") or "").strip()
        if t and _norm_space(t) == qn:
            return m
    if exact_only:
        return None
    for m in items:
        t = str(_attr(m, "AXTitle") or "").strip()
        if t and (q in t.lower() or (qn and qn in _norm_space(t))):
            return m
    return None


def _press_menu_item(item: Any) -> None:
    err = _press(item)
    if err != 0:
        r = _rect(item)
        if r is not None and r[2] > 0 and r[3] > 0:
            _quartz_click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)


@with_preconditions(Preconditions(transport_stopped=True, restore_transport=False, focus_main_window=True, panes={'Mixer': True}, preserve_windows=True, settle_s=0.15, keep_plugin_windows=True))
def set_plugin_param(
    param_name: str,
    value: str | float | bool | None = None,
    track_name: str | None = None,
    slot_or_name: str | int | None = None,
    value_display: str | float | None = None,
) -> dict[str, Any]:
    """Set a plugin parameter (uses TouchOSC silently when connected, else Controls view AX) and verify readback.

    For AXSlider (including 0-10000 UAD sliders), pass either:
    - raw numeric value (legacy/raw mode), OR
    - value_display (e.g. '3.5', '-18.2 dB', '8 kHz', 'Auto') to map to raw automatically.
    For AXPopUpButton, opens the popup robustly (threaded AXPress / AXShowMenu / Quartz fallback) and selects by title.
    """
    if value is None and value_display is None:
        raise ValueError("Pass either value or value_display")

    from .routes import RouteResult, dispatch_route

    def _via_osc() -> RouteResult:
        if track_name is None or slot_or_name is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="track_name and slot_or_name required for OSC")
        ctrl = _osc_controller_or_none()
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        return ctrl.set_plugin_param(
            track_name,
            slot_or_name,
            param_name,
            value=value,
            value_display=value_display,
        )

    def _via_ax() -> RouteResult:
        data = _set_plugin_param_ax(
            param_name=param_name,
            value=value,
            track_name=track_name,
            slot_or_name=slot_or_name,
            value_display=value_display,
        )
        return RouteResult(
            route="ax_window",
            status="confirmed" if data.get("verified", True) else "unverified",
            sent=True,
            data=data,
        )

    stopped_playback = False
    if value_display is not None:
        from .preconditions import ensure_transport_stopped_or_raise
        try:
            _, _app_check = _get_logic_app(activate=False)
            stopped_playback = ensure_transport_stopped_or_raise(_app_check)
        except RuntimeError:
            raise
        except Exception:
            pass
    out = dispatch_route("plugin.set_param", {"osc": _via_osc, "ax_window": _via_ax}).data
    if stopped_playback and isinstance(out, dict):
        out["stopped_playback"] = True
    return out


def _set_plugin_param_ax(
    param_name: str,
    value: str | float | bool | None = None,
    track_name: str | None = None,
    slot_or_name: str | int | None = None,
    value_display: str | float | None = None,
) -> dict[str, Any]:

    if track_name is not None and slot_or_name is not None:
        open_plugin(track_name, slot_or_name, controls_view=True)

    _, app_el = _get_logic_app(activate=True)
    p_wins = _get_plugin_windows(app_el)
    if not p_wins:
        raise RuntimeError("No open plugin window found. Pass track_name and slot_or_name.")
    win = p_wins[0]
    _switch_to_controls_view(win)
    raw_params = _parse_controls_rows(win)

    q = param_name.strip().lower()
    target = next((p for p in raw_params if p["name"].lower() == q), None)
    if target is None:
        target = next((p for p in raw_params if q in p["name"].lower()), None)
    if target is None:
        avail = [p["name"] for p in raw_params]
        raise ValueError(f"Parameter {param_name!r} not found. Available: {avail[:30]}")

    before = {"value": target["value"], "value_description": target["value_description"]}
    role = target["role"]
    ctrl = target["_control"]
    solver_info: dict[str, Any] | None = None

    if role == "AXSlider":
        mn = float(target["min"]) if target["min"] is not None else 0.0
        mx = float(target["max"]) if target["max"] is not None else 1.0
        if value_display is not None:
            def _read_desc() -> str | None:
                vd = _attr(ctrl, "AXValueDescription")
                if vd is not None:
                    return str(vd)
                desc_ctrl = target.get("_desc_control")
                if desc_ctrl is not None and desc_ctrl != ctrl:
                    vd = _attr(desc_ctrl, "AXValueDescription")
                    if vd is not None:
                        return str(vd)
                for rp in _parse_controls_rows(win):
                    if rp["name"] == target["name"]:
                        return rp["value_description"]
                return None

            from .preconditions import assert_transport_not_playing, ensure_transport_stopped_or_raise
            ensure_transport_stopped_or_raise(app_el)

            def _write_raw(r: float) -> None:
                assert_transport_not_playing(app_el)
                _set_attr(ctrl, "AXValue", float(r))
                time.sleep(0.035)

            cur_raw = float(target["value"]) if target["value"] is not None else None
            solver_info = _solve_slider_raw_for_display(
                get_desc_fn=_read_desc,
                set_raw_fn=_write_raw,
                min_val=mn,
                max_val=mx,
                target_display=value_display,
                current_raw=cur_raw,
                exact=True,
            )
            time.sleep(0.1)
        else:
            num = float(value)
            num = max(mn, min(mx, num))
            _set_attr(ctrl, "AXValue", num)
            time.sleep(0.12)
    elif role == "AXPopUpButton":
        want = str(value_display if value_display is not None else value).strip()
        cur_val = str(_attr(ctrl, "AXValue") or _attr(ctrl, "AXTitle") or "").strip()
        if _norm_space(cur_val) != _norm_space(want):
            menu = _open_popup_menu_for_control(app_el, win, ctrl)
            if menu is None:
                raise RuntimeError(f"Could not open popup menu for parameter {target['name']!r}")
            try:
                from .exact_values import display_equal, parse as parse_exact
                deadline = time.monotonic() + 1.5
                while True:
                    own_menu = next((m for m in _children(ctrl) if _attr(m, "AXRole") == "AXMenu"), None)
                    if own_menu is not None:
                        menu = own_menu
                    items = [m for m in _children(menu) if _attr(m, "AXRole") == "AXMenuItem"]
                    matched = _match_menu_item(items, want)
                    if matched is None:
                        matched = next((m for m in items if _attr(m, "AXTitle")
                                        and parse_exact(want)[0] is not None
                                        and display_equal(want, str(_attr(m, "AXTitle")))), None)
                    if matched is not None or time.monotonic() >= deadline:
                        break
                    time.sleep(0.1)
                if matched is None:
                    avail = [str(_attr(m, "AXTitle") or "") for m in items if _attr(m, "AXTitle")]
                    _close_open_menus(app_el)
                    raise ValueError(f"Option {want!r} not found for {target['name']!r}. Available: {avail}")
                _press_menu_item(matched)
                time.sleep(0.18)
            finally:
                _close_open_menus(app_el)
    elif role == "AXCheckBox":
        raw_v = value_display if value_display is not None else value
        want_bool = raw_v if isinstance(raw_v, bool) else str(raw_v).strip().lower() in ("1", "true", "on", "yes")
        if bool(_attr(ctrl, "AXValue")) != want_bool:
            _press(ctrl)
            time.sleep(0.12)
    else:
        raise RuntimeError(f"Unsupported control role: {role}")

    updated_params = _parse_controls_rows(win)
    updated = next((p for p in updated_params if p["name"] == target["name"]), None)
    after = (
        {"value": updated["value"], "value_description": updated["value_description"]}
        if updated is not None
        else {"value": None, "value_description": None}
    )

    from .exact_values import display_equal, raw_equal
    verified = False
    if role == "AXSlider" and after["value"] is not None:
        if value_display is not None:
            verified = display_equal(value_display, after["value_description"])
        else:
            verified = raw_equal(value, after["value"])
    elif role == "AXPopUpButton" and after["value"] is not None:
        want_s = str(value_display if value_display is not None else value)
        verified = display_equal(want_s, after["value"])
    elif role == "AXCheckBox" and after["value"] is not None:
        raw_v = value_display if value_display is not None else value
        want_bool = raw_v if isinstance(raw_v, bool) else str(raw_v).strip().lower() in ("1", "true", "on", "yes")
        verified = bool(after["value"]) == want_bool

    res: dict[str, Any] = {
        "param": target["name"],
        "role": role,
        "before": before,
        "after": after,
        "verified": verified,
    }
    if solver_info is not None:
        res["value_display"] = str(value_display)
        res["solver"] = solver_info
    return res


@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, panes={'Mixer': True}, preserve_windows=True, settle_s=0.15))
def toggle_plugin_bypass(
    track_name: str,
    slot_or_name: str | int,
    bypassed: bool | None = None,
) -> dict[str, Any]:
    """Set or toggle bypass on exactly one Audio FX insert slot (TouchOSC silently when connected, else Mixer AX).

    Refuses Master and ambiguous track or plugin names, snapshots the entire insert chain,
    and verifies ONLY the targeted slot changed.
    """
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")

    from .routes import RouteResult, dispatch_route

    def _via_osc() -> RouteResult:
        if track_name.strip().lower() in ("stereo out", "output 1-2", "output"):
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="Stereo Out is not on the TouchOSC track surface")
        ctrl = _osc_controller_or_none()
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        return ctrl.toggle_plugin_bypass(track_name, slot_or_name, bypassed=bypassed)

    def _via_ax() -> RouteResult:
        data = _toggle_plugin_bypass_ax(track_name, slot_or_name, bypassed=bypassed)
        return RouteResult(
            route="ax_window",
            status="confirmed" if data.get("verified") else "unverified",
            sent=True,
            data=data,
        )

    return dispatch_route("plugin.toggle_bypass", {"osc": _via_osc, "ax_window": _via_ax}).data


def _toggle_plugin_bypass_ax(
    track_name: str,
    slot_or_name: str | int,
    bypassed: bool | None = None,
) -> dict[str, Any]:
    _, app_el = _get_logic_app(activate=True)
    strip, matched = _find_channel_strip(app_el, track_name, strict=True)
    slots = _strip_slots_for_lookup(strip, matched, slot_or_name)
    target = _match_plugin_slot(slots, slot_or_name, strict=True, track_name=matched)

    before_chain = {s["slot"]: bool(s["bypassed"]) for s in slots}
    close_plugin_windows()
    meta_before = open_plugin(matched, target["slot"], controls_view=False)
    before = bool(meta_before["bypassed"])
    want = (not before) if bypassed is None else bool(bypassed)
    if before != want:
        p_wins = _get_plugin_windows(app_el)
        if p_wins:
            hdr_cb = next(
                (k for k in _children(p_wins[0]) if _attr(k, "AXRole") == "AXCheckBox" and _attr(k, "AXDescription") == _L("bypass")),
                None,
            )
            if hdr_cb is not None:
                _press(hdr_cb)
                time.sleep(0.18)
            else:
                _press(target["_bypass_cb"])
                time.sleep(0.18)
        else:
            _press(target["_bypass_cb"])
            time.sleep(0.18)
    p_wins_after = _get_plugin_windows(app_el)
    after = bool(_plugin_window_meta(p_wins_after[0])["bypassed"]) if p_wins_after else None
    close_plugin_windows()

    after_slots = _get_strip_plugins(strip)
    after_chain = {s["slot"]: bool(s["bypassed"]) for s in after_slots}
    other_slots_changed = [
        {"slot": sl, "before": before_chain[sl], "after": after_chain.get(sl)}
        for sl in before_chain
        if sl != target["slot"] and after_chain.get(sl) != before_chain[sl]
    ]
    verified = (after == want) and (len(other_slots_changed) == 0)
    return {
        "track": matched,
        "slot": target["slot"],
        "plugin_name": target["name"],
        "before_bypassed": before,
        "after_bypassed": after,
        "other_slots_changed": other_slots_changed,
        "verified": verified,
    }

def close_plugin_windows() -> dict[str, Any]:
    """Cleanly close all open floating Logic Pro plugin windows via AXCloseButton (zero keystrokes)."""
    _, app_el = _get_logic_app(activate=False)
    closed: list[str] = []
    for win in _get_plugin_windows(app_el):
        meta = _plugin_window_meta(win)
        label = f"{meta['window_title']}: {meta['plugin_name']}"
        cb = _attr(win, "AXCloseButton")
        if cb is None:
            cb = next((c for c in _children(win) if _attr(c, "AXRole") == "AXButton" and _attr(c, "AXDescription") == _L("close")), None)
        if cb is not None:
            _press(cb)
            time.sleep(0.15)
            closed.append(label)
    return {"closed_count": len(closed), "closed_windows": closed}



_BOUND_MCU = None


def bind_mcu(mcu) -> None:
    global _BOUND_MCU
    _BOUND_MCU = mcu


def inspector_track_plugins(track_name: str) -> list[dict] | None:
    """Plugin slots from the Inspector channel strip, which stays accurate when Mixer AX labels are stale."""
    from .routing import _attr as rattr, _children as rchildren
    _, app = _get_logic_app(activate=False)
    win = _get_main_window(app)
    insp = next((c for c in rchildren(win) if rattr(c, "AXDescription") == _L("Inspector")), None)
    if insp is None:
        return None
    q = track_name.strip().lower()
    stack = [insp]
    while stack:
        el = stack.pop()
        if rattr(el, "AXRole") == "AXLayoutItem" and str(rattr(el, "AXDescription") or "").strip().lower() == q:
            found = []
            slot = 0
            for ch in rchildren(el):
                if rattr(ch, "AXRole") != "AXGroup":
                    continue
                d = str(rattr(ch, "AXDescription") or "").strip()
                if _L("automation") in d.lower() or d.lower().startswith(_L("bus")):
                    continue
                sub = rchildren(ch)
                open_btn = next((k for k in sub if rattr(k, "AXDescription") == _L("open")), None)
                bypass = next((k for k in sub if rattr(k, "AXDescription") == _L("bypass")), None)
                if open_btn is None:
                    continue
                slot += 1
                found.append({"slot": slot, "name": d, "bypassed": bool(rattr(bypass, "AXValue")) if bypass is not None else None})
            return found
        for k in rchildren(el):
            stack.append(k)
    return None


def _restore_pan(mcu) -> dict:
    from .routing import _ensure_mcu_mixer_names
    try:
        mcu._send(bytes([0x90, 0x28, 0x00]))
    except Exception:
        pass
    st = _ensure_mcu_mixer_names(mcu, wait_s=0.4)
    with mcu._lock:
        plugin_led = bool(mcu.state.leds.get(0x2B, False))
    return {"plugin_mode": plugin_led, "lcd_row1": st["lcd_row1"], "lcd_row2": st["lcd_row2"], "master": st["master_readonly"]}


def _enter_plugin_channel_view(mcu) -> list[str]:
    mcu._send_button(0x2A)
    time.sleep(0.2)
    mcu._send_button(0x2B)
    time.sleep(0.3)
    st = mcu.get_mixer_state(wait_s=0.4)
    if "Ins1" not in (st["lcd_row1"] or ""):
        mcu._send_button(0x2B)
        time.sleep(0.35)
        st = mcu.get_mixer_state(wait_s=0.4)
    if "Ins1" not in (st["lcd_row1"] or ""):
        raise RuntimeError(f"MCU plugin channel view not reached: {st['lcd_row1']!r}")
    row = st["lcd_row2"] or ""
    return [row[i*7:(i+1)*7].strip() for i in range(8)]


def _norm_name(s: str) -> str:
    return "".join(c for c in s.lower() if c.isalnum())


def _cell_matches(cell: str, plugin_name: str) -> bool:
    c = _norm_name(cell)
    q = _norm_name(plugin_name)
    if not q or not c:
        return False
    if q in c:
        return True
    # LCD abbreviations, e.g. Channel EQ -> ChaEQ
    if len(q) >= 4 and q[:3] in c and q[-2:] in c:
        return True
    return False


def _scan_slot(mcu, slot_idx: int, predicate, direction: int = 1, limit: int = 280) -> str:
    cc = 0x10 + slot_idx
    val = 0x01 if direction > 0 else 0x41
    cell = ""
    for _ in range(limit):
        st = mcu.get_mixer_state(wait_s=0.16)
        row = st["lcd_row2"] or ""
        # slot cells are 7 chars, but long names spill right; use a wider window
        cell = row[slot_idx*7: slot_idx*7 + 28].strip()
        if predicate(cell):
            return cell
        mcu._send(bytes([0xB0, cc, val]))
        time.sleep(0.08)
    return cell


def _strip_channel_mode(strip: Any) -> str:
    for ch in _children(strip):
        if _attr(ch, "AXRole") == "AXButton" and _attr(ch, "AXDescription") == _L("channel mode"):
            v = str(_attr(ch, "AXValue") or "").strip()
            if v:
                return v
    return "Stereo"


def _empty_insert_buttons(strip: Any) -> list[tuple[Any, tuple[float, float, float, float]]]:
    """Return empty Audio FX slot buttons prioritized by full-height (>=14px) top-most first, then thin 9px button."""
    full_h: list[tuple[float, Any, tuple[float, float, float, float]]] = []
    thin_h: list[tuple[float, Any, tuple[float, float, float, float]]] = []
    for ch in _children(strip):
        if _attr(ch, "AXRole") == "AXButton" and _attr(ch, "AXDescription") == _L("audio plug-in"):
            r = _rect(ch)
            if r is not None and r[2] > 0 and r[3] > 0:
                if r[3] >= 14.0:
                    full_h.append((r[1], ch, r))
                else:
                    thin_h.append((r[1], ch, r))
    full_h.sort(key=lambda x: x[0])
    thin_h.sort(key=lambda x: x[0])
    return [(ch, r) for _, ch, r in full_h] + [(ch, r) for _, ch, r in thin_h]


def _open_insert_slot_menu(app_el: Any, btn: Any, rect: tuple[float, float, float, float] | None) -> Any | None:
    def poll_menu(timeout_s: float = 1.0) -> Any | None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            for k in _children(btn):
                if _attr(k, "AXRole") == "AXMenu":
                    return k
            menus = _find_open_menus_any(app_el)
            if menus:
                return menus[0]
            time.sleep(0.06)
        return None

    _close_open_menus(app_el)
    threading.Thread(target=lambda: _press(btn), daemon=True).start()
    m = poll_menu(0.85)
    if m is not None:
        return m

    threading.Thread(target=lambda: AS.AXUIElementPerformAction(btn, "AXShowMenu"), daemon=True).start()
    m = poll_menu(0.75)
    if m is not None:
        return m

    if rect is not None and rect[2] > 0 and rect[3] > 0:
        _quartz_click(rect[0] + rect[2] * 0.5, rect[1] + rect[3] * 0.5)
        m = poll_menu(0.85)
        if m is not None:
            return m
    return None


def _expand_submenu(item: Any) -> Any | None:
    def child_menu() -> Any | None:
        for ch in _children(item):
            if _attr(ch, "AXRole") == "AXMenu":
                return ch
        return None

    m = child_menu()
    if m is not None:
        return m

    # Pure AX first (zero mouse movement): AXSelected + AXPress
    try:
        _set_attr(item, "AXSelected", True)
    except Exception:
        pass
    deadline = time.monotonic() + 0.35
    while time.monotonic() < deadline:
        m = child_menu()
        if m is not None:
            return m
        time.sleep(0.04)

    threading.Thread(target=lambda: _press(item), daemon=True).start()
    deadline = time.monotonic() + 0.45
    while time.monotonic() < deadline:
        m = child_menu()
        if m is not None:
            return m
        time.sleep(0.04)

    # Last-resort hover fallback only if pure AX failed to open the submenu
    r = _rect(item)
    if r is not None and r[2] > 0 and r[3] > 0:
        _quartz_move(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            m = child_menu()
            if m is not None:
                return m
            time.sleep(0.05)
    return None


def _walk_and_pick_menu_path(
    root_menu: Any,
    segments: list[str],
    default_format: str = "Stereo",
    *,
    exact_only: bool = False,
) -> tuple[bool, list[str]]:
    cur_menu = root_menu
    picked: list[str] = []
    for i, seg in enumerate(segments):
        items = [m for m in _children(cur_menu) if _attr(m, "AXRole") == "AXMenuItem"]
        matched = _match_menu_item(items, seg, exact_only=exact_only)
        if matched is None:
            return False, picked
        title = str(_attr(matched, "AXTitle") or seg)
        picked.append(title)
        is_last = (i == len(segments) - 1)
        if not is_last:
            sub = _expand_submenu(matched)
            if sub is None:
                return False, picked
            cur_menu = sub
        else:
            sub = None
            for ch in _children(matched):
                if _attr(ch, "AXRole") == "AXMenu":
                    sub = ch
                    break
            if sub is None:
                r = _rect(matched)
                if r is not None and r[2] > 0 and r[3] > 0:
                    _quartz_move(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
                    time.sleep(0.18)
                for ch in _children(matched):
                    if _attr(ch, "AXRole") == "AXMenu":
                        sub = ch
                        break
            if sub is not None:
                sub_items = [m for m in _children(sub) if _attr(m, "AXRole") == "AXMenuItem"]
                fmt_item = _match_menu_item(sub_items, default_format) or (sub_items[0] if sub_items else None)
                if fmt_item is None:
                    return False, picked
                picked.append(str(_attr(fmt_item, "AXTitle") or default_format))
                _press_menu_item(fmt_item)
                return True, picked
            _press_menu_item(matched)
            return True, picked
    return False, picked


_STOCK_PLUGIN_CATEGORIES = (
    "EQ",
    "Dynamics",
    "Utility",
    "Metering",
    "Reverb",
    "Delay",
    "Distortion",
    "Modulation",
    "Filter",
    "Imaging",
    "Pitch",
    "Amps and Pedals",
    "Specialized",
    "Multi Effects",
)


def _build_plugin_menu_paths(plugin_name: str, channel_format: str) -> list[list[str]]:
    raw = plugin_name.strip()
    if ">" in raw:
        segs = [s.strip() for s in raw.split(">") if s.strip()]
        return [segs]
    paths: list[list[str]] = []
    if raw.lower().startswith("uad"):
        paths.append([raw])
        paths.append(["Audio Units", "Universal Audio (UAD-2)", raw, channel_format])
        paths.append(["Audio Units", "Universal Audio", raw, channel_format])
        paths.append(["Audio Units", "Universal Audio (UAD-2)", raw])
        paths.append(["Audio Units", "Universal Audio", raw])
    else:
        # Prefer exact stock plugin categories before top-level/recent or third-party partial matches.
        for cat in _STOCK_PLUGIN_CATEGORIES:
            paths.append([cat, raw, channel_format])
            paths.append([cat, raw])
        paths.append([raw])
    return paths


def _has_hidden_insert_names(slots: list[dict[str, Any]]) -> bool:
    """Return True if any occupied insert slot is only described generically (e.g. 'audio plug-in')."""
    return any(_generic_plugin_label(s.get("name")) for s in slots)


def _make_mixer_taller(app_el: Any, delta_px: float = 220.0) -> bool:
    """Try to make the bottom Mixer pane taller by moving its horizontal AXSplitter up."""
    try:
        main_win = _get_main_window(app_el)
    except Exception:
        return False
    # Find horizontal AXSplitter in main_win's AXSplitGroup hierarchy
    splitters: list[Any] = []
    stack: list[tuple[Any, int]] = [(main_win, 0)]
    while stack:
        node, depth = stack.pop()
        role = str(_attr(node, "AXRole") or "")
        if role == "AXSplitter":
            r = _rect(node)
            # Horizontal divider separating Tracks (top) from Mixer (bottom) is wider than tall
            if r is not None and r[2] > r[3] * 3:
                splitters.append(node)
        if depth < 6:
            for ch in _children(node):
                stack.append((ch, depth + 1))
    if not splitters:
        return False
    # Pick the lowest horizontal splitter (most likely the Tracks/Mixer divider)
    splitters.sort(key=lambda s: (_rect(s) or (0, 0, 0, 0))[1], reverse=True)
    sp = splitters[0]
    cur = _attr(sp, "AXValue")
    mn = _attr(sp, "AXMinValue")
    if cur is None:
        return False
    cur_f = float(cur)
    target = max(float(mn) if mn is not None else 120.0, cur_f - abs(delta_px))
    if abs(target - cur_f) < 10.0:
        return False
    err = _set_attr(sp, "AXValue", target)
    time.sleep(0.25)
    after = _attr(sp, "AXValue")
    return err == 0 and after is not None and float(after) < cur_f - 5.0


def _insert_plugin_via_ax(
    track_name: str,
    plugin_name: str,
    slot: int | None = None,
    channel_format: str | None = None,
    close_window: bool = True,
) -> dict[str, Any]:
    _, app_el = _get_logic_app(activate=True)
    strip_sources: list[tuple[str, Any]] = []
    matched = track_name
    primary_strip = None

    # Mixer-first (fast ~1.4s path, always exposes Audio FX slots even when Inspector top is scrolled/hidden)
    try:
        mx_strip, mx_name = _find_channel_strip(app_el, track_name, strict=True)
        if mx_strip is not None:
            try:
                AS.AXUIElementPerformAction(mx_strip, "AXScrollToVisible")
            except Exception:
                pass
            if _empty_insert_buttons(mx_strip) or _get_strip_plugins(mx_strip):
                strip_sources.append(("ax_mixer_menu", mx_strip))
                primary_strip = mx_strip
                matched = mx_name
    except Exception:
        pass

    # Inspector fallback (ONLY if Inspector strip actually exposes visible Audio FX slots)
    try:
        from .routing import _inspector_strip
        _, insp_strip, insp_name = _inspector_strip(matched)
        if insp_strip is not None and (_empty_insert_buttons(insp_strip) or _get_strip_plugins(insp_strip)):
            strip_sources.append(("ax_inspector_menu", insp_strip))
            if primary_strip is None:
                primary_strip = insp_strip
                matched = insp_name
    except Exception:
        pass

    if primary_strip is None:
        mx_strip, mx_name = _find_channel_strip(app_el, track_name, strict=True)
        strip_sources.append(("ax_mixer_menu", mx_strip))
        primary_strip = mx_strip
        matched = mx_name

    before_slots = _get_strip_plugins(primary_strip)
    if before_slots and _has_hidden_insert_names(before_slots):
        # Task 4.1: 'audio plug-in' means insert names are hidden (short Mixer pane), NOT empty.
        # Try making the Mixer taller and re-reading before refusing.
        if _make_mixer_taller(app_el):
            try:
                mx_retry, mx_name2 = _find_channel_strip(app_el, matched, strict=True)
                if mx_retry is not None:
                    primary_strip = mx_retry
                    matched = mx_name2
                    strip_sources = [("ax_mixer_menu", mx_retry)] + [s for s in strip_sources if s[0] != "ax_mixer_menu"]
                    before_slots = _get_strip_plugins(primary_strip)
            except Exception:
                pass
        if _has_hidden_insert_names(before_slots):
            # Also check if TouchOSC can supply the real insert names cleanly
            osc_names = None
            try:
                osc_names = _osc_insert_names(matched, len(before_slots))
            except Exception:
                osc_names = None
            if osc_names and len(osc_names) == len(before_slots) and all(n and not _generic_plugin_label(n) for n in osc_names):
                for s, nm in zip(before_slots, osc_names):
                    s["name"] = nm
            else:
                return {
                    "track": matched,
                    "requested_plugin": plugin_name,
                    "method": "refused_hidden_insert_names",
                    "before_count": len(before_slots),
                    "after_count": len(before_slots),
                    "inserted": False,
                    "verified": False,
                    "hidden_insert_names": True,
                    "error": (
                        f"Refusing to insert {plugin_name!r} on {matched!r}: Mixer insert names read as "
                        "'audio plug-in' (unknown, not empty) even after attempting to make the Mixer taller. "
                        "Drag the Mixer pane taller so plugin names are visible and retry."
                    ),
                }
    before_count = len(before_slots)
    fmt = channel_format or _strip_channel_mode(primary_strip)
    candidate_paths = _build_plugin_menu_paths(plugin_name, fmt)

    last_err = None
    picked_path: list[str] = []
    used_method = "ax_mixer_menu"
    replacing = False

    for method_name, cur_strip in strip_sources:
        cur_occupied = _get_strip_plugins(cur_strip)
        targets: list[tuple[Any, tuple[float, float, float, float] | None]] = []
        if slot is not None and 1 <= int(slot) <= len(cur_occupied):
            replacing = True
            grp = cur_occupied[int(slot) - 1]["_group"]
            list_btn = next((k for k in _children(grp) if _attr(k, "AXRole") == "AXButton" and _attr(k, "AXDescription") == _L("list")), None)
            if list_btn is not None:
                targets.append((list_btn, _rect(list_btn)))
        else:
            targets.extend(_empty_insert_buttons(cur_strip)[:3])

        for btn, r in targets:
            for attempt in range(2):
                menu = _open_insert_slot_menu(app_el, btn, r)
                if menu is None:
                    last_err = f"Insert popup menu did not open via {method_name} (attempt {attempt + 1})"
                    time.sleep(0.15)
                    continue
                try:
                    ok = False
                    # Pass 1: exact name matches first (ensures stock 'Limiter' beats partial third-party matches)
                    for path_segs in candidate_paths:
                        ok, picked_path = _walk_and_pick_menu_path(menu, path_segs, default_format=fmt, exact_only=True)
                        if ok:
                            break
                    # Pass 2: allow partial matches only if no exact match succeeded
                    if not ok:
                        for path_segs in candidate_paths:
                            ok, picked_path = _walk_and_pick_menu_path(menu, path_segs, default_format=fmt, exact_only=False)
                            if ok:
                                break
                    if ok:
                        used_method = method_name
                        time.sleep(0.45)
                        if close_window:
                            try:
                                close_plugin_windows()
                            except Exception:
                                pass
                        strip_after = None
                        if used_method == "ax_inspector_menu":
                            try:
                                from .routing import _inspector_strip
                                _, strip_after, _ = _inspector_strip(matched)
                            except Exception:
                                strip_after = None
                        if strip_after is None:
                            strip_after, _ = _find_channel_strip(app_el, matched, strict=True)
                        after_slots = _get_strip_plugins(strip_after)
                        after_count = len(after_slots)
                        verified = (after_count == before_count) if replacing else (after_count > before_count)
                        return {
                            "track": matched,
                            "requested_plugin": plugin_name,
                            "channel_format": fmt,
                            "method": used_method,
                            "menu_path_picked": picked_path,
                            "before_count": before_count,
                            "after_count": after_count,
                            "before": [{"slot": s["slot"], "name": s["name"], "bypassed": s["bypassed"]} for s in before_slots],
                            "after": [{"slot": s["slot"], "name": s["name"], "bypassed": s["bypassed"]} for s in after_slots],
                            "inserted": after_count > before_count,
                            "verified": verified,
                        }
                    last_err = f"Menu path not found in {method_name}; tried {candidate_paths}"
                finally:
                    _close_open_menus(app_el)

    return {
        "track": matched,
        "requested_plugin": plugin_name,
        "method": "ax_failed",
        "before_count": before_count,
        "after_count": before_count,
        "inserted": False,
        "verified": False,
        "error": last_err or "Failed to insert plugin via AX menu",
    }


@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, panes={'Mixer': True}, preserve_windows=True, settle_s=0.15))
def insert_plugin(
    track_name: str,
    plugin_name: str,
    slot: int | None = None,
    channel_format: str | None = None,
) -> dict:
    """Insert a plugin on a track's Audio FX strip.

    Supports vendor submenu paths (e.g. 'Audio Units > Universal Audio > UAD Pultec EQP-1A > Mono')
    and shorthand plugin names (e.g. 'UAD Pultec EQP-1A', 'Channel EQ'). Uses robust AX insert-slot
    menu opening (18px empty slot prioritized over thin 9px button, threaded AXPress / AXShowMenu /
    Quartz click / Inspector fallback) verified by re-counting plugin groups, with MCU V-Pot fallback
    for stock plugins.
    """
    invalidate_osc_name_cache()
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")

    from .project_ui import preserve_ui_windows as _preserve_ui_windows
    with _preserve_ui_windows(settle_s=0.15):
        ax_res = _insert_plugin_via_ax(
            track_name=track_name,
            plugin_name=plugin_name,
            slot=slot,
            channel_format=channel_format,
            close_window=False,
        )
    if ax_res.get("verified") or ax_res.get("hidden_insert_names") or ">" in plugin_name:
        return ax_res

    from .routing import _locate_mcu_channel
    before = inspector_track_plugins(track_name)
    own = False
    mcu = _BOUND_MCU
    if mcu is None:
        from .mcu import LogicMcu
        mcu = LogicMcu("LogicMCP")
        own = True
    error = None
    chosen = None
    restore = None
    try:
        mcu.connect()
        time.sleep(0.4)
        ch, _ = _locate_mcu_channel(mcu, track_name)
        if getattr(mcu, "_use_daemon", False):
            mcu._pull_daemon_state()
        cur_names = mcu.state.channel_names()
        actual_ch_name = cur_names[ch - 1] if 0 <= (ch - 1) < len(cur_names) else ""
        if not actual_ch_name or not _cell_matches(actual_ch_name, track_name):
            raise RuntimeError(
                f"Refusing MCU plugin insert: channel {ch} LCD reads {actual_ch_name!r}, "
                f"does not match requested track {track_name!r}."
            )
        mcu._send_button(0x18 + (ch - 1))
        time.sleep(0.25)
        if getattr(mcu, "_use_daemon", False):
            mcu._pull_daemon_state()
        cur_names2 = mcu.state.channel_names()
        actual_ch_name2 = cur_names2[ch - 1] if 0 <= (ch - 1) < len(cur_names2) else ""
        if not actual_ch_name2 or not _cell_matches(actual_ch_name2, track_name):
            raise RuntimeError(
                f"Refusing MCU plugin insert: after selecting ch {ch}, LCD reads {actual_ch_name2!r}, "
                f"expected {track_name!r}."
            )
        if mcu.state.leds and not mcu.state.leds.get(0x18 + (ch - 1), False):
            raise RuntimeError(
                f"Refusing MCU plugin insert: select LED for channel {ch} ({track_name!r}) did not confirm."
            )
        slots = _enter_plugin_channel_view(mcu)
        if slot is None:
            empty = next((i for i, name in enumerate(slots) if name in ("--", "-", "")), None)
            if empty is None:
                raise RuntimeError(f"No empty insert slot visible: {slots}")
            slot_idx = empty
        else:
            slot_idx = int(slot) - 1
            if not 0 <= slot_idx <= 7:
                raise ValueError("slot must be 1..8")
        cell = _scan_slot(mcu, slot_idx, lambda c: _cell_matches(c, plugin_name), +1)
        chosen = cell
        if not _cell_matches(cell, plugin_name):
            cell = _scan_slot(mcu, slot_idx, lambda c: _cell_matches(c, plugin_name), -1)
            chosen = cell
        if not _cell_matches(cell, plugin_name):
            raise RuntimeError(f"Plugin {plugin_name!r} not found in MCU list; last LCD {cell!r}")
        mcu._send_button(0x20 + slot_idx)
        time.sleep(0.8)
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            restore = _restore_pan(mcu)
        except Exception as exc:
            restore = {"restore_error": str(exc)}
        try:
            close_plugin_windows()
        except Exception:
            pass
        if own:
            try:
                mcu.close()
            except Exception:
                pass
    _, app_el = _get_logic_app(activate=False)
    strip_after, matched = _find_channel_strip(app_el, track_name, strict=True)
    after_slots = _get_strip_plugins(strip_after)
    after = inspector_track_plugins(track_name) or [{"slot": s["slot"], "name": s["name"], "bypassed": s["bypassed"]} for s in after_slots]
    inserted = len(after_slots) > int(ax_res.get("before_count", 0))
    out = {
        "track": matched,
        "requested_plugin": plugin_name,
        "method": "mcu_vpot",
        "lcd_choice": chosen,
        "before_count": ax_res.get("before_count", 0),
        "after_count": len(after_slots),
        "before": before,
        "after": after,
        "inserted": inserted,
        "verified": inserted,
        "mcu_restore": restore,
        "ax_error": ax_res.get("error"),
    }
    if error:
        out["error"] = error
        out["verified"] = False
    return out

def _remove_plugin_via_ax(track_name: str, slot_or_name: str | int) -> dict[str, Any]:
    """Remove a plugin via pure AXPress on the slot's list button -> 'No Plug-in' (zero mouse movement)."""
    _, app_el = _get_logic_app(activate=True)
    strip, matched = _find_channel_strip(app_el, track_name, strict=True)
    before_slots = _get_strip_plugins(strip)
    before = [{"slot": s["slot"], "name": s["name"], "bypassed": s["bypassed"]} for s in before_slots]
    if not before_slots:
        return {"track": matched, "removed_target": slot_or_name, "before": before, "after": before, "removed": False, "verified": False, "method": "ax_mixer_menu", "error": f"No plugins on {matched}", "not_found": True}
    if not (isinstance(slot_or_name, int) or (isinstance(slot_or_name, str) and str(slot_or_name).strip().isdigit())):
        resolve_generic_strip_plugin_names(matched, strip, before_slots)
    target = _match_plugin_slot(before_slots, slot_or_name, strict=True, track_name=matched)
    grp = target["_group"]
    list_btn = next((k for k in _children(grp) if _attr(k, "AXRole") == "AXButton" and _attr(k, "AXDescription") == _L("list")), None)
    if list_btn is None:
        return {"track": matched, "removed_target": slot_or_name, "before": before, "after": before, "removed": False, "verified": False, "method": "ax_mixer_menu", "error": "Slot list button not found"}
    menu = _open_insert_slot_menu(app_el, list_btn, _rect(list_btn))
    if menu is None:
        try:
            close_plugin_windows()
        except Exception:
            pass
        menu = _open_insert_slot_menu(app_el, list_btn, _rect(list_btn))
    if menu is None:
        return {"track": matched, "removed_target": slot_or_name, "before": before, "after": before, "removed": False, "verified": False, "method": "ax_mixer_menu", "error": "Slot popup menu did not open"}
    try:
        items = [c for c in _children(menu) if _attr(c, "AXRole") == "AXMenuItem"]
        no_plug = next((it for it in items if str(_attr(it, "AXTitle") or "").strip().lower() in ("no plug-in", "no plugin")), None)
        if no_plug is None:
            return {"track": matched, "removed_target": slot_or_name, "before": before, "after": before, "removed": False, "verified": False, "method": "ax_mixer_menu", "error": "'No Plug-in' item not found in slot menu"}
        _press(no_plug)
    finally:
        _close_open_menus(app_el)
    deadline = time.monotonic() + 1.2
    after_slots = before_slots
    while time.monotonic() < deadline:
        time.sleep(0.12)
        strip_after, _ = _find_channel_strip(app_el, matched, strict=True)
        after_slots = _get_strip_plugins(strip_after)
        if len(after_slots) < len(before_slots):
            break
    after = [{"slot": s["slot"], "name": s["name"], "bypassed": s["bypassed"]} for s in after_slots]
    removed = len(after) < len(before)
    return {
        "track": matched,
        "removed_target": slot_or_name,
        "slot": target["slot"],
        "removed_plugin": target["name"],
        "method": "ax_mixer_menu",
        "before": before,
        "after": after,
        "removed": removed,
        "verified": removed,
    }


@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, panes={'Mixer': True}, preserve_windows=True, settle_s=0.15))
def remove_plugin(track_name: str, slot_or_name: str | int) -> dict:
    """Remove a plugin via pure AX slot menu ('No Plug-in'), with MCU Plug-In channel view fallback."""
    invalidate_osc_name_cache()
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    ax_error: Exception | None = None
    ax_res: dict | None = None
    try:
        ax_res = _remove_plugin_via_ax(track_name, slot_or_name)
        if ax_res.get("verified"):
            return ax_res
    except Exception as exc:
        ax_error = exc
    if isinstance(ax_res, dict) and ax_res.get("not_found"):
        raise ValueError(f"No plugins on {ax_res.get('track')}; nothing to remove.")
    if isinstance(ax_error, ValueError) and ("not found" in str(ax_error) or "No plugins" in str(ax_error)):
        # The slot or name does not exist (for example after slot numbers shifted). Do not fall back
        # to the MCU route, which banks channels and reports an unrelated error.
        raise ax_error
    from .routing import _locate_mcu_channel
    before = inspector_track_plugins(track_name) or []
    own = False
    mcu = _BOUND_MCU
    if mcu is None:
        from .mcu import LogicMcu
        mcu = LogicMcu("LogicMCP")
        own = True
    error = None
    restore = None
    slot_idx = None
    try:
        mcu.connect()
        time.sleep(0.3)
        ch, _ = _locate_mcu_channel(mcu, track_name)
        if getattr(mcu, "_use_daemon", False):
            mcu._pull_daemon_state()
        cur_names = mcu.state.channel_names()
        actual_ch_name = cur_names[ch - 1] if 0 <= (ch - 1) < len(cur_names) else ""
        if not actual_ch_name or not _cell_matches(actual_ch_name, track_name):
            raise RuntimeError(
                f"Refusing MCU plugin removal: channel {ch} LCD reads {actual_ch_name!r}, "
                f"does not match requested track {track_name!r}."
            )
        mcu._send_button(0x18 + (ch - 1))
        time.sleep(0.25)
        if getattr(mcu, "_use_daemon", False):
            mcu._pull_daemon_state()
        cur_names2 = mcu.state.channel_names()
        actual_ch_name2 = cur_names2[ch - 1] if 0 <= (ch - 1) < len(cur_names2) else ""
        if not actual_ch_name2 or not _cell_matches(actual_ch_name2, track_name):
            raise RuntimeError(
                f"Refusing MCU plugin removal: after selecting ch {ch}, LCD reads {actual_ch_name2!r}, "
                f"expected {track_name!r}."
            )
        if mcu.state.leds and not mcu.state.leds.get(0x18 + (ch - 1), False):
            raise RuntimeError(
                f"Refusing MCU plugin removal: select LED for channel {ch} ({track_name!r}) did not confirm."
            )
        slots = _enter_plugin_channel_view(mcu)
        if isinstance(slot_or_name, int) or str(slot_or_name).strip().isdigit():
            slot_idx = int(slot_or_name) - 1
        else:
            q = str(slot_or_name)
            slot_idx = next((i for i, name in enumerate(slots) if _cell_matches(name, q) or _norm_name(q)[:3] in _norm_name(name)), None)
            if slot_idx is None:
                raise RuntimeError(f"Plugin {slot_or_name!r} not found in MCU slots {slots}")
        cell = _scan_slot(mcu, slot_idx, lambda c: c.startswith("--") or c == "-", -1, limit=320)
        if not (cell.startswith("--") or cell == "-"):
            cell = _scan_slot(mcu, slot_idx, lambda c: c.startswith("--") or c == "-", +1, limit=320)
        if not (cell.startswith("--") or cell == "-"):
            raise RuntimeError(f"Could not reach no-plugin on slot {slot_idx+1}; LCD {cell!r}")
        if getattr(mcu, "_use_daemon", False):
            mcu._pull_daemon_state()
        if mcu.state.leds and not mcu.state.leds.get(0x18 + (ch - 1), False):
            raise RuntimeError(
                f"Refusing MCU plugin removal commit: channel {ch} ({track_name!r}) is no longer selected."
            )
        mcu._send_button(0x20 + slot_idx)
        time.sleep(0.7)
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            restore = _restore_pan(mcu)
        except Exception as exc:
            restore = {"restore_error": str(exc)}
        try:
            close_plugin_windows()
        except Exception:
            pass
        if own:
            try:
                mcu.close()
            except Exception:
                pass
    after = inspector_track_plugins(track_name) or []
    out = {
        "track": track_name,
        "removed_target": slot_or_name,
        "before": before,
        "after": after,
        "removed": len(after) < len(before),
        "verified": len(after) < len(before),
        "mcu_restore": restore,
    }
    if error:
        out["error"] = error
        out["verified"] = False
    return out


def get_channel_eq_band(track_name: str, band: str) -> dict[str, Any]:
    """Read a Channel EQ band's Frequency, Q, and Gain (TouchOSC page 4 silently when connected, else AX Controls view).

    Not yet live-verified.
    """
    from .osc_surface import canonical_eq_band
    from .routes import RouteResult, dispatch_route

    band = canonical_eq_band(band)

    def _via_osc() -> RouteResult:
        ctrl = _osc_controller_or_none()
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        return ctrl.get_channel_eq_band(track_name, band)

    def _via_ax() -> RouteResult:
        data = get_plugin_params(track_name=track_name, slot_or_name="Channel EQ")
        q = band.strip().lower()
        matching = [p for p in data.get("params", []) if q in str(p.get("name", "")).lower()]
        return RouteResult(
            route="ax_window",
            status="confirmed",
            sent=False,
            data={"track": data.get("track", track_name), "band": band, "parameters": matching},
        )

    return dispatch_route("eq.get_band", {"osc": _via_osc, "ax_window": _via_ax}).data




def _eq_row_name(band: str, parameter: str) -> str:
    from .osc_surface import canonical_eq_band
    b = canonical_eq_band(band)
    p = str(parameter or "").strip().lower()
    if p in ("frequency", "freq", "frq", "hz"):
        suffix = "Frequency"
    elif p in ("q", "q-factor", "q factor"):
        suffix = "Q-Factor"
    elif p in ("gain", "db"):
        suffix = "Gain"
    elif p == "slope" and b in ("Low Cut", "High Cut"):
        suffix = "Slope"
    else:
        raise ValueError(f"Unsupported Channel EQ parameter {parameter!r}")
    return f"{b} {suffix}"


def _eq_display_equal(want: Any, got: Any) -> bool:
    from .osc_surface import parse_display_number
    wn, _ = parse_display_number(None if want is None else str(want))
    gn, _ = parse_display_number(None if got is None else str(got))
    if wn is not None and gn is not None:
        if wn == float("-inf") or gn == float("-inf"):
            return wn == gn
        return abs(wn - gn) < 1e-6
    if want is None or got is None:
        return False
    return _norm_space(str(want)).lower() == _norm_space(str(got)).lower()


def _open_channel_eq_controls(track_name: str) -> tuple[Any, bool]:
    """Open the track's Channel EQ in Controls view. Returns (window, opened_by_us)."""
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    _, app_el = _get_logic_app(activate=False)
    before = list(_get_plugin_windows(app_el))
    before_ids = {id(w) for w in before}
    strip, matched = _find_channel_strip(app_el, track_name, strict=True)
    existing = None
    for w in _get_plugin_windows(app_el):
        meta = _plugin_window_meta(w)
        if _norm_space(meta["window_title"]).lower() == _norm_space(matched).lower() and "channel eq" in _plugin_window_display_name(w).lower():
            existing = w
            break
    opened = False
    if existing is None:
        if before:
            close_plugin_windows()
            time.sleep(0.15)
        eq_btn = next(
            (
                ch for ch in _children(strip)
                if _attr(ch, "AXRole") == "AXButton" and str(_attr(ch, "AXDescription") or "") == "EQ"
            ),
            None,
        )
        if eq_btn is not None:
            _press(eq_btn)
            for _ in range(20):
                time.sleep(0.05)
                wins = _get_plugin_windows(app_el)
                hit = None
                for w in wins:
                    meta = _plugin_window_meta(w)
                    if _norm_space(meta["window_title"]).lower() == _norm_space(matched).lower() and "channel eq" in _plugin_window_display_name(w).lower():
                        hit = w
                        break
                if hit is not None:
                    existing = hit
                    break
            opened = existing is not None
        if existing is None:
            slots = _strip_slots_for_lookup(strip, matched, "Channel EQ")
            target = _match_plugin_slot(slots, "Channel EQ", strict=True)
            open_plugin(matched, target["slot"], controls_view=True)
            opened = True
            wins = _get_plugin_windows(app_el)
            existing = wins[0] if wins else None
    if existing is None:
        raise RuntimeError(f"Could not open Channel EQ on {matched!r}")
    _switch_to_controls_view(existing)
    return existing, opened


def read_channel_eq_band_ax(track_name: str, band: str, parameter: str) -> dict[str, Any]:
    """Independent Channel EQ read-back from the plugin Controls view."""
    row_name = _eq_row_name(band, parameter)
    win, opened = _open_channel_eq_controls(track_name)
    try:
        rows = _parse_controls_rows(win)
        hit = next((r for r in rows if r["name"].strip().lower() == row_name.lower()), None)
        if hit is None:
            raise ValueError(f"Channel EQ row {row_name!r} not found")
        return {
            "route": "ax_controls",
            "row": row_name,
            "display": hit.get("value") if hit.get("role") == "AXPopUpButton" else hit.get("value_description"),
            "raw": hit.get("value"),
            "min": hit.get("min"),
            "max": hit.get("max"),
        }
    finally:
        if opened:
            try:
                close_plugin_windows()
            except Exception:
                pass


def set_channel_eq_band_ax_exact(
    track_name: str,
    band: str,
    parameter: str,
    value_display: str | float,
) -> dict[str, Any]:
    """Set a Channel EQ band by writing integer Controls-view slider steps until the display matches exactly."""
    from .osc_surface import parse_display_number
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    row_name = _eq_row_name(band, parameter)
    target_num, _ = parse_display_number(str(value_display))
    if target_num is None:
        raise ValueError(f"Non-numeric Channel EQ display target {value_display!r}")
    win, opened = _open_channel_eq_controls(track_name)
    try:
        rows = _parse_controls_rows(win)
        hit = next((r for r in rows if r["name"].strip().lower() == row_name.lower()), None)
        if hit is None or hit.get("role") != "AXSlider":
            raise ValueError(f"Channel EQ slider {row_name!r} not found")
        ctrl = hit["_control"]
        lo = int(round(float(hit["min"] if hit["min"] is not None else 0)))
        hi = int(round(float(hit["max"] if hit["max"] is not None else 1050)))
        before_disp = hit.get("value_description")
        before_raw = int(round(float(hit["value"]))) if hit.get("value") is not None else None

        def _row_display() -> str | None:
            cell = _attr(ctrl, "AXParent")
            if cell is None:
                return None
            for ch in _children(cell):
                vd = _attr(ch, "AXValueDescription")
                if vd:
                    return str(vd)
                if _attr(ch, "AXRole") == "AXGroup":
                    gv = _attr(ch, "AXValue")
                    if isinstance(gv, str) and gv.strip():
                        return gv.strip()
                    for g in _children(ch):
                        gvd = _attr(g, "AXValueDescription")
                        if gvd:
                            return str(gvd)
            return None

        def read_now() -> tuple[int | None, str | None]:
            raw = _attr(ctrl, "AXValue")
            desc = _attr(ctrl, "AXValueDescription") or _row_display()
            if desc is None:
                for rp in _parse_controls_rows(win):
                    if rp["name"] == row_name:
                        desc = rp.get("value_description")
                        raw = rp.get("value")
                        break
            return (int(round(float(raw))) if raw is not None else None, None if desc is None else str(desc))

        def write_raw(raw: int) -> tuple[int | None, str | None]:
            raw = max(lo, min(hi, int(raw)))
            _set_attr(ctrl, "AXValue", float(raw))
            time.sleep(0.05)
            return read_now()

        seen: dict[int, str | None] = {}
        cur_raw, cur_disp = before_raw, None if before_disp is None else str(before_disp)
        if cur_raw is not None:
            seen[cur_raw] = cur_disp
        if _eq_display_equal(value_display, cur_disp):
            return {
                "track": track_name,
                "band": band,
                "parameter": parameter,
                "row": row_name,
                "before": {"display": before_disp, "raw": before_raw},
                "after": {"display": cur_disp, "raw": cur_raw},
                "verified": True,
                "detail": "already_at_display_exact",
                "route": "ax_controls",
            }

        def num_of(disp: str | None) -> float | None:
            n, _ = parse_display_number(disp)
            return n

        if cur_raw is None:
            raise RuntimeError(f"Channel EQ slider {row_name!r} has no value")
        probe = cur_raw + 1 if cur_raw < hi else cur_raw - 1
        p_raw, p_disp = write_raw(probe)
        if p_raw is None:
            p_raw = probe
        seen[p_raw] = p_disp
        if _eq_display_equal(value_display, p_disp):
            return _eq_ax_result(track_name, band, parameter, row_name, before_disp, before_raw, p_disp, p_raw, True, "display_exact")

        cur_num = num_of(cur_disp)
        p_num = num_of(p_disp)
        if cur_num is None or p_num is None or p_raw == cur_raw:
            return _eq_ax_result(track_name, band, parameter, row_name, before_disp, before_raw, p_disp, p_raw, False, "could not read Channel EQ display")
        increasing = (p_num - cur_num) * (p_raw - cur_raw) > 0
        slope = abs(p_num - cur_num) / max(1, abs(p_raw - cur_raw))
        last_raw, last_num, last_disp = p_raw, p_num, p_disp
        for _ in range(18):
            if slope <= 0:
                break
            delta = (target_num - last_num) / slope
            if not increasing:
                delta = -delta
            move = int(round(delta))
            if move == 0:
                move = 1 if ((target_num > last_num) == increasing) else -1
            nxt = max(lo, min(hi, last_raw + move))
            if nxt in seen:
                direction = 1 if ((target_num > last_num) == increasing) else -1
                nxt = last_raw + direction
                if nxt in seen or nxt < lo or nxt > hi:
                    break
            n_raw, n_disp = write_raw(nxt)
            if n_raw is None:
                n_raw = nxt
            seen[n_raw] = n_disp
            if _eq_display_equal(value_display, n_disp):
                return _eq_ax_result(track_name, band, parameter, row_name, before_disp, before_raw, n_disp, n_raw, True, "display_exact")
            n_num = num_of(n_disp)
            if n_num is None:
                break
            if n_raw != last_raw and n_num != last_num:
                slope = abs(n_num - last_num) / abs(n_raw - last_raw)
            last_raw, last_num, last_disp = n_raw, n_num, n_disp

        numeric = {}
        for r, d in seen.items():
            n = num_of(d)
            if n is not None:
                numeric[r] = n
        if numeric:
            closest = min(numeric, key=lambda r: abs(numeric[r] - target_num))
            for cand in (closest - 1, closest + 1, closest - 2, closest + 2):
                if lo <= cand <= hi and cand not in seen:
                    c_raw, c_disp = write_raw(cand)
                    if c_raw is None:
                        c_raw = cand
                    seen[c_raw] = c_disp
                    if _eq_display_equal(value_display, c_disp):
                        return _eq_ax_result(track_name, band, parameter, row_name, before_disp, before_raw, c_disp, c_raw, True, "display_exact")
        numeric = {}
        for r, d in seen.items():
            n = num_of(d)
            if n is not None:
                numeric[r] = (n, d)
        end_disp, end_raw = last_disp, last_raw
        if numeric:
            closest = min(numeric, key=lambda r: abs(numeric[r][0] - target_num))
            end_raw, end_disp = write_raw(closest)
        below = [v[0] for v in numeric.values() if v[0] < target_num]
        above = [v[0] for v in numeric.values() if v[0] > target_num]
        detail = (
            f"Requested {value_display!r} is not an exact Logic step; neighbouring reachable values: "
            f"{max(below) if below else None} and {min(above) if above else None} (left at {end_disp!r})"
        )
        return _eq_ax_result(track_name, band, parameter, row_name, before_disp, before_raw, end_disp, end_raw, False, detail)
    finally:
        pass


def _eq_ax_result(track, band, parameter, row_name, before_disp, before_raw, after_disp, after_raw, verified, detail):
    return {
        "track": track,
        "band": band,
        "parameter": parameter,
        "row": row_name,
        "before": {"display": before_disp, "raw": before_raw},
        "after": {"display": after_disp, "raw": after_raw},
        "verified": verified,
        "detail": detail,
        "route": "ax_controls",
    }

_SLOPE_ORDERS = {"6": 0, "12": 1, "18": 2, "24": 3, "36": 4, "48": 5}


def _switch_plugin_view(win: Any, item_title: str) -> None:
    meta = _plugin_window_meta(win)
    vb = meta.get("_view_btn")
    if vb is None:
        raise RuntimeError("Plugin window has no view menu")
    _press(vb)
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        menus = [c for c in _children(vb) if _attr(c, "AXRole") == "AXMenu"]
        if menus:
            for mi in _children(menus[0]):
                if (_attr(mi, "AXTitle") or "") == item_title:
                    _press(mi)
                    time.sleep(0.4)
                    return
        time.sleep(0.08)
    _close_open_menus(_get_logic_app(activate=False)[1])
    raise RuntimeError(f"View menu item {item_title!r} not found")


def _find_desc(el: Any, role: str, desc: str, depth: int = 0) -> Any | None:
    for c in _children(el):
        if _attr(c, "AXRole") == role and _attr(c, "AXDescription") == desc:
            return c
        if depth < 8:
            hit = _find_desc(c, role, desc, depth + 1)
            if hit is not None:
                return hit
    return None


def set_channel_eq_slope_editor(track_name: str, band: str, value_display: Any) -> dict[str, Any]:
    """Set Low Cut / High Cut slope through the Editor view's '<band> Order' slider.

    The Controls view slope popup lists only the current slope, so it cannot change it.
    The Editor slider is disabled while the band is off; the band is switched on for the
    write and restored afterwards. AX writes to the slider can land one step away, so the
    write is retried until the displayed slope equals the request exactly.
    """
    want = str(value_display).strip()
    m = re.match(r"^(\d+)", want)
    if m is None or m.group(1) not in _SLOPE_ORDERS:
        raise ValueError(f"Unsupported Channel EQ slope {value_display!r}. Valid: 6, 12, 18, 24, 36, 48 dB/Oct")
    order = _SLOPE_ORDERS[m.group(1)]
    open_plugin(track_name, "Channel EQ", controls_view=True)
    _, app = _get_logic_app(activate=False)

    def window() -> Any:
        wins = [w for w in _get_plugin_windows(app) if str(_attr(w, "AXTitle") or "").strip().lower() == track_name.strip().lower()]
        if not wins:
            wins = _get_plugin_windows(app)
        if not wins:
            raise RuntimeError("Channel EQ window not found")
        return wins[0]

    win = window()
    before_rows = _parse_controls_rows(win)
    before_row = next((r for r in before_rows if r["name"].strip().lower() == f"{band} slope".lower()), None)
    before = before_row["value"] if before_row else None
    _switch_plugin_view(win, "Editor")
    win = window()
    slider = _find_desc(win, "AXSlider", f"{band} Order")
    band_cb = _find_desc(win, "AXCheckBox", band)
    if slider is None or band_cb is None:
        _switch_to_controls_view(window())
        raise RuntimeError(f"Channel EQ Editor view does not expose {band} Order")
    was_on = bool(_attr(band_cb, "AXValue"))
    try:
        if not was_on:
            _press(band_cb)
            time.sleep(0.3)
            slider = _find_desc(window(), "AXSlider", f"{band} Order") or slider
        for _ in range(5):
            if _norm_space(str(_attr(slider, "AXValueDescription") or "")) == _norm_space(want) or \
                    _slope_num(_attr(slider, "AXValueDescription")) == int(m.group(1)):
                break
            _set_attr(slider, "AXValue", float(order))
            time.sleep(0.3)
        got_editor = _attr(slider, "AXValueDescription")
    finally:
        if not was_on:
            cb = _find_desc(window(), "AXCheckBox", band)
            if cb is not None and bool(_attr(cb, "AXValue")):
                _press(cb)
                time.sleep(0.2)
        _switch_to_controls_view(window())
    rows = _parse_controls_rows(window())
    row = next((r for r in rows if r["name"].strip().lower() == f"{band} slope".lower()), None)
    after = row["value"] if row else got_editor
    on_row = next((r for r in rows if r["name"].strip().lower() == f"{band} on/off".lower()), None)
    verified = _slope_num(after) == int(m.group(1))
    return {
        "track": track_name,
        "band": band,
        "parameter": "Slope",
        "route": "ax_editor_order_slider",
        "before": before,
        "after": after,
        "band_on_after": None if on_row is None else bool(on_row["value"]),
        "verified": verified,
    }


def _slope_num(text: Any) -> int | None:
    m = re.match(r"^\s*(\d+)", str(text or ""))
    return int(m.group(1)) if m else None


def set_channel_eq_band(
    track_name: str,
    band: str,
    parameter: str,
    value: float | None = None,
    value_display: str | float | None = None,
) -> dict[str, Any]:
    """Set a Channel EQ band parameter (Frequency, Q, or Gain) via TouchOSC page 4 silently or AX fallback.

    Not yet live-verified.
    """
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    from .osc_surface import canonical_eq_band
    from .routes import RouteResult, dispatch_route

    band = canonical_eq_band(band)
    if str(parameter or "").strip().lower() == "slope":
        if band not in ("Low Cut", "High Cut"):
            raise ValueError(f"Slope applies only to Low Cut and High Cut, not {band!r}")
        return set_channel_eq_slope_editor(track_name, band, value_display if value_display is not None else value)

    def _via_osc() -> RouteResult:
        if track_name.strip().lower() in ("stereo out", "output 1-2", "output"):
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="Stereo Out is not on the TouchOSC track surface")
        ctrl = _osc_controller_or_none()
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        return ctrl.set_channel_eq_band(
            track_name, band, parameter, value=value, value_display=value_display
        )

    def _via_ax() -> RouteResult:
        from .preconditions import get_pane_states, set_pane_state
        _, _app = _get_logic_app(activate=False)
        _panes_before = get_pane_states(_app, ("Mixer", "Editors"))
        try:
            if value_display is not None:
                data = set_channel_eq_band_ax_exact(track_name, band, parameter, value_display)
                return RouteResult(
                    route="ax_window",
                    status="confirmed" if data.get("verified") else "failed",
                    sent=True,
                    data=data,
                    detail=str(data.get("detail") or ""),
                )
            param_query = f"{band} {parameter}".strip()
            data = _set_plugin_param_ax(
                param_name=param_query,
                value=value,
                track_name=track_name,
                slot_or_name="Channel EQ",
                value_display=value_display,
            )
            return RouteResult(
                route="ax_window",
                status="confirmed" if data.get("verified", True) else "unverified",
                sent=True,
                data=data,
            )
        finally:
            try:
                now = get_pane_states(_app, ("Mixer", "Editors"))
                if _panes_before.get("Mixer") is False and now.get("Mixer") is True:
                    if _panes_before.get("Editors") is True:
                        set_pane_state(_app, "Editors", True)
                    else:
                        set_pane_state(_app, "Mixer", False)
            except Exception:
                pass

    return dispatch_route("eq.set_band", {"osc": _via_osc, "ax_window": _via_ax}).data
