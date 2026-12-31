"""Shared declarative precondition layer for Logic Pro MCP tools.

Every tool can declare the entry conditions it requires (transport stopped,
no blocking dialog or menu, main Tracks window focused, exact track selection,
required panes visible, automation view on/off, window preservation).

ensure_preconditions(spec) inspects Logic Pro live UI state, brings Logic
into the declared state from any reasonable starting state, and on exit
(including on error) restores ONLY what it changed—never closing windows,
panes, or automation views that the user already had open.
"""
from __future__ import annotations

import functools
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, TypeVar

from . import project_ui as ui

F = TypeVar("F", bound=Callable[..., Any])

_BOTTOM_PANES = ("Mixer", "Editors", "Smart Controls")


@dataclass(frozen=True)
class Preconditions:
    """Declarative entry state for a Logic Pro tool."""

    transport_stopped: bool = False
    restore_transport: bool = True
    dismiss_blocking_ui: bool = True
    focus_main_window: bool = False
    focus_tracks_area: bool = False
    selected_tracks: Sequence[str] | str | None = None
    restore_selection: bool = False
    panes: Mapping[str, bool] | None = None
    automation_view: bool | None = None
    preserve_windows: bool = True
    keep_plugin_windows: bool = False
    mcu_mixer_view: bool = False
    settle_s: float = 0.0


def _control_bar_controls(app: Any) -> dict[str, Any]:
    """Return {AXTitle: element} for Control Bar checkboxes and buttons."""
    from .regions import _attr, _children, _get_control_bar_and_lcd

    out: dict[str, Any] = {}
    try:
        cb, _ = _get_control_bar_and_lcd(app)
    except Exception:
        return out
    # Walk up to depth 2 so Logic 13 AXToolbar nested groups still expose Play/Stop/Mixer controls.
    stack: list[tuple[Any, int]] = [(c, 0) for c in reversed(_children(cb) or [])]
    while stack:
        c, depth = stack.pop()
        role = _attr(c, "AXRole")
        if role in ("AXCheckBox", "AXButton"):
            title = str(_attr(c, "AXTitle") or "")
            if title and title not in out:
                out[title] = c
        elif depth < 2 and role in ("AXGroup", "AXToolbar", "AXSegmentedControl"):
            for sub in reversed(_children(c) or []):
                stack.append((sub, depth + 1))
    return out


def _find_automation_checkbox(main_win: Any) -> Any | None:
    """Find the Tracks-area Show/Hide Automation checkbox (shallow BFS)."""
    from .regions import _attr, _children

    if main_win is None:
        return None
    stack = [(main_win, 0)]
    while stack:
        el, d = stack.pop()
        if _attr(el, "AXRole") == "AXCheckBox" and str(_attr(el, "AXDescription") or "") == "Show/Hide Automation":
            return el
        if d < 5:
            for ch in (_children(el) or []):
                stack.append((ch, d + 1))
    return None


def _find_tracks_header(main_win: Any) -> Any | None:
    """Find the Tracks header AXGroup in the main window."""
    from .regions import _attr, _children

    if main_win is None:
        return None
    stack = [(main_win, 0)]
    while stack:
        el, d = stack.pop()
        if _attr(el, "AXRole") == "AXGroup" and str(_attr(el, "AXDescription") or "") == "Tracks header":
            return el
        if d < 5:
            for ch in (_children(el) or []):
                stack.append((ch, d + 1))
    return None


def _get_selected_track_names(main_win: Any) -> list[str]:
    from .regions import _attr

    hdr = _find_tracks_header(main_win)
    if hdr is None:
        return []
    sels = _attr(hdr, "AXSelectedChildren") or []
    names: list[str] = []
    for h in sels:
        desc = str(_attr(h, "AXDescription") or "")
        nm = desc.split("\u201c", 1)[1].split("\u201d", 1)[0] if "\u201c" in desc else desc
        if nm:
            names.append(nm)
    return names


def is_transport_playing(app: Any) -> bool | None:
    """Return True/False for Logic Play button state, or None if unreadable."""
    from .regions import _attr

    ctrls = _control_bar_controls(app)
    play = ctrls.get("Play")
    if play is None:
        return None
    return bool(_attr(play, "AXValue"))


def set_transport_playing(app: Any, playing: bool, timeout: float = 1.0) -> bool:
    """Ensure transport is playing (True) or stopped (False) via Control Bar AX."""
    from .regions import _press

    cur = is_transport_playing(app)
    if cur is None:
        return False
    if cur == playing:
        return True
    ctrls = _control_bar_controls(app)
    btn = ctrls.get("Play") if playing else (ctrls.get("Stop") or ctrls.get("Play"))
    if btn is None:
        return False
    try:
        _press(btn)
    except Exception:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cur = is_transport_playing(app)
        if cur == playing:
            return True
        time.sleep(0.05)
    if not playing and ctrls.get("Play") is not None:
        try:
            _press(ctrls["Play"])
            time.sleep(0.1)
        except Exception:
            pass
    return is_transport_playing(app) == playing


def ensure_transport_stopped_or_raise(app: Any, timeout: float = 1.2) -> bool:
    """Stop playback if Logic is playing; return True if stopped, False if already stopped.

    Raises RuntimeError if playback is running and cannot be stopped.
    """
    cur = is_transport_playing(app)
    if cur is not True:
        return False
    if set_transport_playing(app, False, timeout=timeout):
        if is_transport_playing(app) is not True:
            return True
    raise RuntimeError(
        "Logic Pro is playing and could not be stopped; refusing to sweep plugin parameters during playback."
    )


def assert_transport_not_playing(app: Any) -> None:
    """Refuse to continue a parameter sweep if playback restarted."""
    if is_transport_playing(app) is True:
        raise RuntimeError(
            "Playback restarted during plugin parameter sweep; aborting sweep to protect meters/speakers."
        )


def get_pane_states(app: Any, names: Sequence[str] | None = None) -> dict[str, bool]:
    """Read Control Bar pane checkbox states."""
    from .regions import _attr

    ctrls = _control_bar_controls(app)
    out: dict[str, bool] = {}
    keys = names if names is not None else tuple(ctrls.keys())
    for k in keys:
        el = ctrls.get(k)
        if el is not None and _attr(el, "AXRole") == "AXCheckBox":
            out[k] = bool(_attr(el, "AXValue"))
    return out


def set_pane_state(app: Any, pane: str, visible: bool, timeout: float = 0.8) -> bool:
    """Ensure a Control Bar pane (Mixer, Inspector, Editors, Library, etc.) is visible/hidden."""
    from .regions import _attr, _press

    ctrls = _control_bar_controls(app)
    el = ctrls.get(pane)
    if el is None or _attr(el, "AXRole") != "AXCheckBox":
        return False
    if bool(_attr(el, "AXValue")) == visible:
        return True
    try:
        _press(el)
    except Exception:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if bool(_attr(el, "AXValue")) == visible:
            return True
        time.sleep(0.04)
    return bool(_attr(el, "AXValue")) == visible


def get_automation_view(main_win: Any) -> bool | None:
    """Read Tracks-area Automation view visibility."""
    from .regions import _attr

    cb = _find_automation_checkbox(main_win)
    if cb is None:
        return None
    return bool(_attr(cb, "AXValue"))


def set_automation_view(app: Any, main_win: Any, visible: bool, timeout: float = 0.8) -> bool:
    """Ensure Automation view is on (True) or off (False)."""
    from .regions import _attr, _press

    cb = _find_automation_checkbox(main_win)
    if cb is not None:
        if bool(_attr(cb, "AXValue")) == visible:
            return True
        try:
            _press(cb)
        except Exception:
            pass
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if bool(_attr(cb, "AXValue")) == visible:
                return True
            time.sleep(0.02)
        if bool(_attr(cb, "AXValue")) == visible:
            return True
    try:
        b = ui.connect()
        cur = get_automation_view(main_win)
        if cur != visible:
            ui.press_menu(b, [["Mix", "Show Automation"], ["Mix", "Show/Hide Automation"]])
            time.sleep(0.1)
    except Exception:
        return False
    return get_automation_view(main_win) == visible


def _dismiss_blocking_ui(app: Any, main_win: Any) -> dict[str, int]:
    """Dismiss open menus and blocking sheets/alerts (never closing normal plugin windows)."""
    from ApplicationServices import AXUIElementPerformAction as _perform
    from .regions import _attr, _children, _press

    dismissed = {"menus": 0, "sheets": 0}
    try:
        for w in _children(app) or []:
            if _attr(w, "AXRole") == "AXMenu":
                try:
                    _perform(w, "AXCancel")
                    dismissed["menus"] += 1
                except Exception:
                    pass
            for ch in _children(w) or []:
                if _attr(ch, "AXRole") == "AXMenu":
                    try:
                        _perform(ch, "AXCancel")
                        dismissed["menus"] += 1
                    except Exception:
                        pass
    except Exception:
        pass
    if main_win is not None:
        try:
            for ch in _children(main_win) or []:
                role = str(_attr(ch, "AXRole") or "")
                sub = str(_attr(ch, "AXSubrole") or "")
                if role == "AXSheet" or sub in ("AXSheet", "AXSystemDialog"):
                    stack = [(ch, 0)]
                    pressed = False
                    from . import dialogs as _dialogs
                    from .logic_app import resolve_logic_app
                    from .outcome import Refusal

                    linfo = resolve_logic_app()
                    dinfo = _dialogs.inspect_dialog_element(ch, linfo.process_name, linfo.bundle_id, "sheet")
                    if dinfo.get("security_downgrade"):
                        _dialogs.cancel_security_dialog(dinfo)
                        raise Refusal(
                            "blocking_dialog",
                            f"Cancelled security-lowering dialog (never lowering security settings): {_dialogs.format_blocking_dialog(dinfo)}",
                        )
                    while stack and not pressed:
                        el, d = stack.pop()
                        if _attr(el, "AXRole") == "AXButton":
                            t = str(_attr(el, "AXTitle") or "").strip().lower()
                            if t in ("cancel", "close", "don't save") and not _dialogs.is_security_lowering_button(t, dinfo):
                                try:
                                    _press(el)
                                    dismissed["sheets"] += 1
                                    pressed = True
                                    time.sleep(0.08)
                                except Exception:
                                    pass
                        if d < 4 and not pressed:
                            for sub_el in (_children(el) or []):
                                stack.append((sub_el, d + 1))
        except Exception:
            pass
    return dismissed


def _focus_main_window(app: Any, main_win: Any, focus_tracks_area: bool = False) -> None:
    """Bring Logic main Tracks window to front and optionally focus the Tracks area."""
    from ApplicationServices import AXUIElementSetAttributeValue
    from ApplicationServices import AXUIElementPerformAction as _perform

    if main_win is None:
        return
    try:
        _perform(main_win, "AXRaise")
    except Exception:
        pass
    try:
        AXUIElementSetAttributeValue(main_win, "AXMain", True)
    except Exception:
        pass
    if focus_tracks_area:
        hdr = _find_tracks_header(main_win)
        if hdr is not None:
            try:
                AXUIElementSetAttributeValue(hdr, "AXFocused", True)
            except Exception:
                pass


@contextmanager
def ensure_preconditions(spec: Preconditions) -> Iterator[dict[str, Any]]:
    """Bring Logic Pro into spec declared state and restore ONLY what was changed on exit."""
    from .regions import _get_logic_app

    _, app = _get_logic_app(activate=bool(spec.focus_main_window or spec.focus_tracks_area or spec.selected_tracks is not None))
    main_win = None
    try:
        from .plugins import _get_main_window
        main_win = _get_main_window(app)
    except Exception:
        main_win = None

    was_playing: bool | None = None
    stopped_transport = False
    bottom_before: dict[str, bool] = {}
    changed_panes: list[tuple[str, bool]] = []
    auto_before: bool | None = None
    changed_auto = False
    prev_selected: list[str] | None = None
    changed_selection = False
    info: dict[str, Any] = {"changed": {}}

    win_cm = (ui.preserve_ui_windows(app, settle_s=spec.settle_s, keep_plugin_windows=spec.keep_plugin_windows)
              if spec.preserve_windows else None)
    if win_cm is not None:
        win_cm.__enter__()

    try:
        if spec.dismiss_blocking_ui:
            d = _dismiss_blocking_ui(app, main_win)
            if d["menus"] or d["sheets"]:
                info["changed"]["dismissed"] = d

        if spec.transport_stopped:
            was_playing = is_transport_playing(app)
            if was_playing is True:
                if set_transport_playing(app, False):
                    stopped_transport = True
                    info["changed"]["transport_stopped"] = True

        if spec.focus_main_window or spec.focus_tracks_area:
            _focus_main_window(app, main_win, focus_tracks_area=spec.focus_tracks_area)

        if spec.panes:
            bottom_before = get_pane_states(app, _BOTTOM_PANES)
            for pane, desired in spec.panes.items():
                cur_map = get_pane_states(app, [pane])
                cur = cur_map.get(pane)
                if cur is not None and cur != bool(desired):
                    if set_pane_state(app, pane, bool(desired)):
                        changed_panes.append((pane, cur))
            if changed_panes:
                info["changed"]["panes"] = changed_panes

        if spec.automation_view is not None and main_win is not None:
            auto_before = get_automation_view(main_win)
            if auto_before is not None and auto_before != bool(spec.automation_view):
                if set_automation_view(app, main_win, bool(spec.automation_view)):
                    changed_auto = True
                    info["changed"]["automation_view"] = (auto_before, bool(spec.automation_view))

        if spec.mcu_mixer_view:
            try:
                from . import _runtime
                from .routing import _is_mcu_mixer_names, _ensure_mcu_mixer_names
                m = _runtime._SINGLETONS.get("mcu") if hasattr(_runtime, "_SINGLETONS") else None
                if m is None:
                    from . import server as _srv
                    m = getattr(_srv, "_mcu", None)
                if m is not None:
                    st0 = m.get_mixer_state(wait_s=0.3)
                    if not _is_mcu_mixer_names(st0):
                        st1 = _ensure_mcu_mixer_names(m, wait_s=0.4)
                        info["changed"]["mcu_mixer_view"] = {
                            "recovered": _is_mcu_mixer_names(st1),
                            "before_row2": st0.get("lcd_row2"),
                            "after_row1": st1.get("lcd_row1"),
                        }
            except Exception as _exc:
                info["changed"]["mcu_mixer_view_error"] = f"{type(_exc).__name__}: {_exc}"

        if spec.selected_tracks is not None:
            targets = [spec.selected_tracks] if isinstance(spec.selected_tracks, str) else list(spec.selected_tracks)
            if targets:
                prev_selected = _get_selected_track_names(main_win)
                if {t.strip().lower() for t in prev_selected} != {t.strip().lower() for t in targets}:
                    from .architecture import _select_headers
                    _select_headers(app, targets)
                    changed_selection = True
                    info["changed"]["selected_tracks"] = (prev_selected, targets)

        yield info
    finally:
        if changed_selection and spec.restore_selection and prev_selected:
            try:
                from .architecture import _select_headers
                _select_headers(app, prev_selected)
            except Exception:
                pass

        if changed_auto and auto_before is not None and main_win is not None:
            try:
                set_automation_view(app, main_win, auto_before)
            except Exception:
                pass

        if changed_panes:
            try:
                touched_bottom = any(p in _BOTTOM_PANES for p, _ in changed_panes)
                for pane, old_val in reversed(changed_panes):
                    if pane not in _BOTTOM_PANES:
                        set_pane_state(app, pane, old_val)
                if touched_bottom:
                    orig_open = [p for p, v in bottom_before.items() if v]
                    if orig_open:
                        set_pane_state(app, orig_open[0], True)
                    else:
                        for pane, old_val in reversed(changed_panes):
                            if pane in _BOTTOM_PANES:
                                set_pane_state(app, pane, old_val)
            except Exception:
                pass

        if win_cm is not None:
            try:
                win_cm.__exit__(None, None, None)
            except Exception:
                pass

        if stopped_transport and spec.restore_transport and was_playing is True:
            try:
                set_transport_playing(app, True)
            except Exception:
                pass


def with_preconditions(spec: Preconditions) -> Callable[[F], F]:
    """Decorator applying a static Preconditions spec around a tool function."""

    def deco(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with ensure_preconditions(spec):
                return fn(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return deco


_TRACKED_PANES = ("Library", "Inspector", "Quick Help", "Toolbar", "Smart Controls", "Mixer", "Editors", "List Editors", "Note Pads", "Loop Browser", "Browsers")
_SAVED_SNAPSHOTS: dict[str, dict[str, Any]] = {}


def get_ui_state() -> dict[str, Any]:
    """Inspect Logic Pro live UI state: windows, plugin windows, dialogs, open menus, panes (incl. Automation), transport_playing, selected_tracks."""
    from .regions import _attr, _children, _get_logic_app
    snap: dict[str, Any] = {
        "ok": True,
        "windows": [],
        "plugin_windows": [],
        "dialogs": [],
        "open_menus": 0,
        "panes": {},
        "transport_playing": None,
        "selected_tracks": [],
    }
    _, app = _get_logic_app(activate=False)
    main_win = None
    open_m = 0
    for w in _children(app) or []:
        role = str(_attr(w, "AXRole") or "")
        if role == "AXMenu":
            open_m += 1
            continue
        if role not in ("AXWindow", "AXSheet", "AXDialog"):
            continue
        title = str(_attr(w, "AXTitle") or "")
        sub = str(_attr(w, "AXSubrole") or "")
        snap["windows"].append({"title": title, "subrole": sub})
        if role in ("AXSheet", "AXDialog") or sub in ("AXDialog", "AXSheet", "AXSystemDialog"):
            snap["dialogs"].append(title or sub)
        elif sub == "AXFloatingWindow" or (sub == "AXStandardWindow" and " - Tracks" not in title and title):
            snap["plugin_windows"].append(title)
        if main_win is None and sub == "AXStandardWindow" and " - Tracks" in title:
            main_win = w
        for ch in _children(w) or []:
            cr = str(_attr(ch, "AXRole") or "")
            if cr in ("AXSheet", "AXDialog"):
                snap["dialogs"].append(str(_attr(ch, "AXTitle") or cr))
            elif cr == "AXMenu":
                open_m += 1
    snap["open_menus"] = open_m
    snap["panes"] = get_pane_states(app, _TRACKED_PANES)
    snap["transport_playing"] = is_transport_playing(app)
    if main_win is not None:
        auto = get_automation_view(main_win)
        if auto is not None:
            snap["panes"]["Automation"] = auto
        snap["selected_tracks"] = _get_selected_track_names(main_win)
    return snap


def prepare_ui_state(
    transport_stopped: bool = False,
    dismiss_blocking_ui: bool = True,
    focus_main_window: bool = False,
    focus_tracks_area: bool = False,
    selected_tracks: list[str] | str | None = None,
    panes: dict[str, bool] | None = None,
    automation_view: bool | None = None,
) -> dict[str, Any]:
    """Bring Logic Pro into the declared UI entry state, verify it, and return a snapshot_id for restore_ui_state()."""
    import uuid
    from .regions import _get_logic_app

    _, app = _get_logic_app(activate=bool(focus_main_window or focus_tracks_area or selected_tracks is not None))
    main_win = None
    try:
        from .plugins import _get_main_window
        main_win = _get_main_window(app)
    except Exception:
        main_win = None

    before = get_ui_state()
    changed: dict[str, Any] = {}
    record: dict[str, Any] = {
        "stopped_transport": False,
        "bottom_before": get_pane_states(app, _BOTTOM_PANES),
        "changed_panes": [],
        "changed_auto": False,
        "auto_before": None,
        "changed_selection": False,
        "prev_selected": None,
    }

    if dismiss_blocking_ui:
        d = _dismiss_blocking_ui(app, main_win)
        if d["menus"] or d["sheets"]:
            changed["dismissed"] = d
    if transport_stopped:
        if is_transport_playing(app) is True:
            if set_transport_playing(app, False):
                record["stopped_transport"] = True
                changed["transport_stopped"] = True
    if focus_main_window or focus_tracks_area:
        _focus_main_window(app, main_win, focus_tracks_area=focus_tracks_area)
        changed["focused_main_window"] = True
    if panes:
        for pane, desired in panes.items():
            cur = get_pane_states(app, [pane]).get(pane)
            if cur is not None and cur != bool(desired):
                if set_pane_state(app, pane, bool(desired)):
                    record["changed_panes"].append((pane, cur))
        if record["changed_panes"]:
            changed["panes"] = record["changed_panes"]
    if automation_view is not None and main_win is not None:
        ab = get_automation_view(main_win)
        record["auto_before"] = ab
        if ab is not None and ab != bool(automation_view):
            if set_automation_view(app, main_win, bool(automation_view)):
                record["changed_auto"] = True
                changed["automation_view"] = [ab, bool(automation_view)]
    if selected_tracks is not None:
        targets = [selected_tracks] if isinstance(selected_tracks, str) else list(selected_tracks)
        if targets:
            prev_sel = _get_selected_track_names(main_win)
            record["prev_selected"] = prev_sel
            if {t.strip().lower() for t in prev_sel} != {t.strip().lower() for t in targets}:
                from .architecture import _select_headers
                _select_headers(app, targets)
                record["changed_selection"] = True
                changed["selected_tracks"] = [prev_sel, targets]

    after = get_ui_state()
    verified = True
    if transport_stopped and after.get("transport_playing") is True:
        verified = False
    if panes:
        for p, v in panes.items():
            if after.get("panes", {}).get(p) is not None and after["panes"][p] != bool(v):
                verified = False
    if automation_view is not None and after.get("panes", {}).get("Automation") is not None:
        if after["panes"]["Automation"] != bool(automation_view):
            verified = False

    snap_id = uuid.uuid4().hex[:12]
    _SAVED_SNAPSHOTS[snap_id] = record
    return {"ok": verified, "verified": verified, "snapshot_id": snap_id, "changed": changed, "before": before, "after": after}


def restore_ui_state(snapshot_id: str, restore_transport: bool = True, restore_selection: bool = True) -> dict[str, Any]:
    """Restore ONLY the UI state changes made by a prior prepare_ui_state(snapshot_id) call."""
    from .regions import _get_logic_app

    record = _SAVED_SNAPSHOTS.pop(snapshot_id, None)
    if record is None:
        return {"ok": False, "error": f"Unknown or already restored snapshot_id: {snapshot_id!r}"}
    _, app = _get_logic_app(activate=False)
    main_win = None
    try:
        from .plugins import _get_main_window
        main_win = _get_main_window(app)
    except Exception:
        main_win = None

    restored: list[str] = []
    if restore_selection and record.get("changed_selection") and record.get("prev_selected"):
        try:
            from .architecture import _select_headers
            _select_headers(app, record["prev_selected"])
            restored.append("selected_tracks")
        except Exception:
            pass
    if record.get("changed_auto") and record.get("auto_before") is not None and main_win is not None:
        if set_automation_view(app, main_win, bool(record["auto_before"])):
            restored.append("automation_view")
    if record.get("changed_panes"):
        changed_panes = record["changed_panes"]
        bottom_before = record.get("bottom_before") or {}
        touched_bottom = any(p in _BOTTOM_PANES for p, _ in changed_panes)
        for pane, old_val in reversed(changed_panes):
            if pane not in _BOTTOM_PANES:
                set_pane_state(app, pane, old_val)
                restored.append(f"pane:{pane}")
        if touched_bottom:
            orig_open = [p for p, v in bottom_before.items() if v]
            if orig_open:
                set_pane_state(app, orig_open[0], True)
                restored.append(f"pane:{orig_open[0]}")
            else:
                for pane, old_val in reversed(changed_panes):
                    if pane in _BOTTOM_PANES:
                        set_pane_state(app, pane, old_val)
                        restored.append(f"pane:{pane}")
    if restore_transport and record.get("stopped_transport"):
        if set_transport_playing(app, True):
            restored.append("transport_playing")
    return {"ok": True, "snapshot_id": snapshot_id, "restored": restored, "after": get_ui_state()}


@dataclass(frozen=True)
class Postcondition:
    """Declarative postcondition verified fresh from Logic before cleanup."""

    name: str
    expected: Any
    reader: Callable[[], Any]
    matcher: Callable[[Any, Any], bool] | None = None
    source: str = "live_readback"
    timeout_s: float = 1.2
    poll_s: float = 0.05


def verify_postcondition(pc: Postcondition) -> dict[str, Any]:
    """Poll pc.reader() fresh from Logic until matcher(actual, expected) passes or timeout_s expires."""
    from . import log as _log

    matcher = pc.matcher or (lambda a, e: a == e)
    t0 = time.perf_counter()
    deadline = t0 + max(0.05, float(pc.timeout_s))
    actual: Any = None
    polls = 0
    matched = False
    last_err: str | None = None
    while True:
        polls += 1
        try:
            actual = pc.reader()
            last_err = None
            if matcher(actual, pc.expected):
                matched = True
                break
        except Exception as exc:
            last_err = str(exc)
        if time.perf_counter() >= deadline:
            break
        time.sleep(max(0.02, float(pc.poll_s)))
    elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
    out: dict[str, Any] = {
        "verified": matched,
        "name": pc.name,
        "source": pc.source,
        "expected": pc.expected,
        "actual": actual,
        "elapsed_ms": elapsed_ms,
        "polls": polls,
    }
    if last_err:
        out["read_error"] = last_err
    if not matched:
        try:
            _log.get_logger().warning(
                "postcondition_mismatch %s (%s): expected=%r actual=%r elapsed_ms=%d polls=%d",
                pc.name, pc.source, pc.expected, actual, elapsed_ms, polls,
            )
        except Exception:
            pass
    return out


def attach_postcondition(result: dict[str, Any], pc_res: dict[str, Any]) -> dict[str, Any]:
    """Attach postcondition result to a tool dict; fail clearly with expected vs actual on mismatch."""
    result["postcondition"] = pc_res
    if pc_res.get("verified") is True:
        result["verified"] = True
    else:
        result["verified"] = False
        result["ok"] = False
        result["error"] = (
            f"Postcondition mismatch ({pc_res.get('source', pc_res.get('name'))}): "
            f"expected {pc_res.get('expected')!r}, got {pc_res.get('actual')!r}"
        )
    return result
