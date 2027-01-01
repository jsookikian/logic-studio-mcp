"""Shared AX, keystroke, and cheap daemon Master-fader guards.

Refuses any AX write/action targeting Logic Pro's Control Bar "Master Volume"
slider or Mixer/Inspector "Master" channel strip, moves keyboard focus off any
Master element before posting keystrokes, and provides a cheap (~1-2 ms) daemon
state check to fail loudly if the Master fader moved during a write tool.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from .mcu import MasterFaderMovedError, MasterWriteRefusedError


def _norm(val: Any) -> str:
    return " ".join(str(val or "").strip().lower().split())


def _default_ax_attr(el: Any, name: str) -> Any:
    import ApplicationServices as AS
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return val if err == 0 else None


def is_master_ax_element(
    el: Any,
    *,
    max_depth: int = 5,
    attr_fn: Callable[[Any, str], Any] | None = None,
) -> tuple[bool, str]:
    """Return (True, reason) if el is the Control Bar Master Volume slider
    or an element inside the Mixer/Inspector Master channel strip."""
    if el is None:
        return False, ""
    get_attr = attr_fn or _default_ax_attr
    cur = el
    for depth in range(max_depth + 1):
        if cur is None:
            break
        try:
            role = str(get_attr(cur, "AXRole") or "")
            desc = _norm(get_attr(cur, "AXDescription"))
            title = _norm(get_attr(cur, "AXTitle"))
        except Exception:
            break

        # 1. Control Bar "Master Volume" slider (or its AXValueIndicator child)
        if depth <= 1 and role in ("AXSlider", "AXValueIndicator") and (
            desc == "master volume" or title == "master volume"
        ):
            return True, f"Control Bar Master Volume ({role})"

        # 2. Mixer / Inspector "Master" channel strip (AXLayoutItem / AXGroup)
        if role in ("AXLayoutItem", "AXGroup") and (desc == "master" or title == "master"):
            return True, f"Master channel strip ({role}, depth={depth})"

        try:
            cur = get_attr(cur, "AXParent")
        except Exception:
            break
    return False, ""


def assert_not_master_ax(
    el: Any,
    op: str = "AX write",
    *,
    attr_fn: Callable[[Any, str], Any] | None = None,
) -> None:
    """Raise MasterWriteRefusedError if el targets Master Volume or Master strip."""
    hit, reason = is_master_ax_element(el, attr_fn=attr_fn)
    if hit:
        raise MasterWriteRefusedError(
            f"Refused {op} on protected Master UI element: {reason}"
        )


def safe_ax_set_attr(el: Any, name: str, value: Any) -> int:
    """Guarded wrapper around AXUIElementSetAttributeValue."""
    assert_not_master_ax(el, f"AXUIElementSetAttributeValue({name})")
    import ApplicationServices as AS
    return int(AS.AXUIElementSetAttributeValue(el, name, value))


def safe_ax_perform(el: Any, action: str) -> int:
    """Guarded wrapper around AXUIElementPerformAction."""
    assert_not_master_ax(el, f"AXUIElementPerformAction({action})")
    import ApplicationServices as AS
    return int(AS.AXUIElementPerformAction(el, action))


def _find_tracks_focus_target(app_el: Any, attr_fn: Callable[[Any, str], Any]) -> Any | None:
    """Find a safe non-Master focus target (Tracks header or Tracks group) in Logic's main window."""
    windows = list(attr_fn(app_el, "AXWindows") or [])
    main_win = None
    for w in windows:
        sub = str(attr_fn(w, "AXSubrole") or "")
        title = str(attr_fn(w, "AXTitle") or "")
        if sub == "AXStandardWindow" and " - Tracks" in title:
            main_win = w
            break
    if main_win is None and windows:
        main_win = windows[0]
    if main_win is None:
        return None

    fallback_tracks = None
    stack: list[tuple[Any, int]] = [(main_win, 0)]
    while stack:
        node, depth = stack.pop()
        role = str(attr_fn(node, "AXRole") or "")
        desc = _norm(attr_fn(node, "AXDescription"))
        if role == "AXGroup" and desc == "tracks header":
            return node
        if fallback_tracks is None and role == "AXGroup" and desc == "tracks":
            fallback_tracks = node
        if depth < 5:
            for ch in list(attr_fn(node, "AXChildren") or []):
                stack.append((ch, depth + 1))
    return fallback_tracks


def ensure_focus_not_on_master(
    app_el: Any | None = None,
    *,
    attr_fn: Callable[[Any, str], Any] | None = None,
    set_attr_fn: Callable[[Any, str, Any], int] | None = None,
) -> dict[str, Any]:
    """Ensure Logic Pro's AXFocusedUIElement is not Master Volume or inside Master strip.

    If focus is currently on a Master element, moves focus to the Tracks header/area
    and re-checks. Raises MasterWriteRefusedError if focus cannot be moved off Master.
    """
    get_attr = attr_fn or _default_ax_attr
    if app_el is None:
        from .plugins import _get_logic_app
        _, app_el = _get_logic_app(activate=False)

    focused = get_attr(app_el, "AXFocusedUIElement")
    hit, reason = is_master_ax_element(focused, attr_fn=get_attr)
    if not hit:
        return {"moved": False, "previous": None}

    if set_attr_fn is None:
        import ApplicationServices as AS
        def _raw_set(el: Any, name: str, val: Any) -> int:
            return int(AS.AXUIElementSetAttributeValue(el, name, val))
        set_attr_fn = _raw_set

    target = _find_tracks_focus_target(app_el, get_attr)
    if target is not None:
        try:
            set_attr_fn(target, "AXFocused", True)
            time.sleep(0.04)
        except Exception:
            pass

    after = get_attr(app_el, "AXFocusedUIElement")
    still_hit, still_reason = is_master_ax_element(after, attr_fn=get_attr)
    if still_hit:
        raise MasterWriteRefusedError(
            f"Refused keystroke: AXFocusedUIElement remained on protected Master element ({still_reason})"
        )
    return {"moved": True, "previous": reason}


def safe_send_keystroke(
    keycode: int,
    flags: int = 0,
    *,
    app_el: Any | None = None,
    key_delay: float = 0.02,
) -> dict[str, Any]:
    """Move focus off any Master element, then post keyDown + keyUp via Quartz."""
    focus_info = ensure_focus_not_on_master(app_el=app_el)
    import Quartz as _Q
    for down in (True, False):
        ev = _Q.CGEventCreateKeyboardEvent(None, int(keycode), down)
        if flags:
            _Q.CGEventSetFlags(ev, flags)
        _Q.CGEventPost(_Q.kCGHIDEventTap, ev)
        time.sleep(key_delay)
    return focus_info


def read_master_raw_cheap(*, timeout: float = 0.5) -> int | None:
    """Cheap (~1-2 ms) fresh read of Master fader raw value from mcu_daemon.

    Returns None when the daemon is not running or has no Master reading yet.
    """
    try:
        from .mcu_daemon import daemon_rpc
        st = daemon_rpc({"cmd": "state"}, timeout=timeout)
        if not isinstance(st, dict):
            return None
        mr = st.get("master_readonly")
        if not isinstance(mr, dict):
            return None
        raw = mr.get("fader_raw")
        return int(raw) if raw is not None else None
    except Exception:
        return None


def assert_master_unchanged_cheap(
    before_raw: int | None,
    context: str,
    *,
    tolerance_raw: int = 256,
    timeout: float = 0.5,
) -> int | None:
    """Fail loudly with MasterFaderMovedError if Master moved during context.

    Never silently moves Master back.
    """
    if before_raw is None:
        return None
    after_raw = read_master_raw_cheap(timeout=timeout)
    if after_raw is None:
        return None
    if (before_raw > 0 and after_raw == 0) or abs(after_raw - before_raw) > tolerance_raw:
        raise MasterFaderMovedError(
            f"Master fader moved during {context}: raw {before_raw} -> {after_raw} "
            "(Master is strictly read-only; not silently reverting)"
        )
    return after_raw


def assert_time_group(grp: Any, context: str = "_set_time_group", *, attr_fn: Callable[[Any, str], Any] | None = None) -> list[Any]:
    """Refuse unless grp is a Logic segmented time group (LCD locator / Go To / bounce Start-End).

    Requires: AXGroup whose AXValue is a tab-separated 'bar beat div tick' string, with
    exactly 4 AXSlider children, none of which (nor the group) is Master Volume or inside
    the Master strip. Returns the 4 segment sliders.
    """
    get_attr = attr_fn or _default_ax_attr
    assert_not_master_ax(grp, context, attr_fn=get_attr)
    role = str(get_attr(grp, "AXRole") or "")
    val = get_attr(grp, "AXValue")
    if role != "AXGroup" or not isinstance(val, str) or not val.startswith("	"):
        raise MasterWriteRefusedError(
            f"Refused {context}: target is not a Logic time group (role={role!r}, value={val!r})"
        )
    parts = [p for p in val.strip().split("	") if p.strip().lstrip("-") .isdigit()]
    kids = list(get_attr(grp, "AXChildren") or [])
    segs = [k for k in kids if str(get_attr(k, "AXRole") or "") == "AXSlider"]
    if len(parts) < 4 or len(segs) not in (4, 5) or len(kids) != len(segs):
        raise MasterWriteRefusedError(
            f"Refused {context}: expected 4 or 5 segment sliders in a time group, found {len(kids)} children ({len(segs)} sliders)"
        )
    for s in segs:
        d = _norm(get_attr(s, "AXDescription"))
        if d == "master volume":
            raise MasterWriteRefusedError(f"Refused {context}: segment is the Master Volume slider")
        assert_not_master_ax(s, context, attr_fn=get_attr)
    return segs[:4]
