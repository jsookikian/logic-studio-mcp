"""Recording, metronome, count-in, cycle, autopunch and monitoring settings. Not yet live-verified."""
from __future__ import annotations

import re
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any, Iterator, Sequence

from . import popup_menu as pm
from . import project_ui as ui
from .locale_strings import ui as _L

COUNT_IN = ("None", "1 Bar", "2 Bars", "3 Bars", "4 Bars", "5 Bars", "6 Bars",
            "1/4", "2/4", "3/4", "4/4", "5/4", "6/4", "7/4", "8/4", "9/4",
            "1/8", "2/8", "3/8", "4/8", "5/8", "6/8", "7/8", "8/8", "9/8", "10/8", "11/8", "12/8")

METRONOME = {
    "simple_mode": ("Simple Mode",),
    "click_while_recording": ("Click While Recording",),
    "only_during_count_in": ("Only During Count-In",),
    "click_while_playing": ("Click While Playing",),
    "polyphonic": ("Polyphonic Clicks",),
    "audio_click": ("Audio Click (Klopfgeist)", "Software Click Instrument (Klopfgeist)", "Audio Click"),
    "bar": ("Bar",),
    "group": ("Group",),
    "beat": ("Beat",),
    "division": ("Division",),
}

MENU_TOGGLES = {
    "replace": [["Record", "Replace Mode"], ["Record", "Replace"]],
    "autopunch": [["Record", "Autopunch Mode"], ["Record", "Autopunch"]],
    "quick_punch": [["Record", "Allow Quick Punch-In"]],
    "auto_input_monitoring": [["Record", "Auto Input Monitoring"]],
}
CONTROL_TOGGLES = {
    "count_in": ("Count-in", "Count In"),
    "metronome": ("Metronome Click", "Metronome"),
    "cycle": ("Cycle", "Cycle Mode"),
    "replace": ("Replace", "Replace Mode"),
    "autopunch": ("Autopunch", "Autopunch Mode", "Auto Punch"),
    "low_latency": ("Low Latency Monitoring Mode", "Low Latency Mode"),
    "software_monitoring": ("Software Monitoring",),
    "auto_input_monitoring": ("Auto Input Monitoring",),
}
AUDIO_DEFAULTS = {
    "software_monitoring": ("Software Monitoring",),
    "input_monitoring_focused_track_only": (
        "Input monitoring only for the focused track, and only when input monitoring is enabled (as in GarageBand)",),
    "independent_monitoring_level": ("Independent monitoring level for record-enabled (R) channel strips",
                                     "Independent monitoring level for record-enabled channel strips"),
    "low_latency": ("Low Latency Monitoring Mode",),
}

AUDIO_CYCLE = ("Create Take Folder", "Create Tracks and Mute", "Create Track Alternatives")
MIDI_CYCLE = ("Create Take Folder", "Merge", "Merge Current Recording Only", "Create Tracks",
              "Create Tracks and Mute", "Create Track Alternatives")

SETTINGS: dict[str, tuple[tuple[str, ...], list[list[str]]]] = {
    "metronome": (("Metronome", "Project Settings - Metronome", "Project Settings: Metronome"),
                  [["File", "Project Settings", "Metronome"]]),
    "project_recording": (("Recording", "Project Settings - Recording", "Project Settings: Recording"),
                          [["File", "Project Settings", "Recording"]]),
    "audio": (("Audio", "General", "Audio Settings", "Settings"),
              [["Logic Pro", "Settings", "Audio"], ["Logic Pro", "Settings", "Audio", "General"]]),
}


@contextmanager
def _settings(b: Any, kind: str) -> Iterator[Any]:
    """Open a settings window and identify it by title or by a settings pane it contains."""
    if kind == "recording":
        titles = ("Recording", "Recording Settings")
        paths = [["Logic Pro", "Settings", "Recording"]]
    else:
        titles, paths = SETTINGS[kind]

    def find() -> Any | None:
        mw = ui.main_window(b)
        for w in b.windows():
            if ui.same(w, mw) or " - tracks" in ui.norm(b.title(w)):
                continue
            t = ui.norm(b.title(w))
            allowed = {ui.norm(x) for x in titles}
            if t in allowed or any(t.endswith(" - " + a) for a in allowed):
                if _is_kind(b, w, kind):
                    return w
        return None

    w = find()
    opened = w is None
    if w is None:
        before = list(b.windows())
        error = None
        for p in paths:
            try:
                ui.press_menu(b, [p])
                error = None
                break
            except RuntimeError as exc:
                error = exc
        if error:
            raise error
        w = ui.wait_for(b, find, 2.0)
        if w is None:
            # Some panes change the existing settings window's title or reuse one window.
            for cand in b.windows():
                if not ui.same(cand, ui.main_window(b)) and " - tracks" not in ui.norm(b.title(cand)) and _is_kind(b, cand, kind):
                    if not ui.contains(before, cand) or "settings" in ui.norm(b.title(cand)) or "preferences" in ui.norm(b.title(cand)):
                        w = cand
                        opened = not ui.contains(before, cand)
                        break
    if w is None:
        raise RuntimeError(f"Could not open {kind} settings")
    try:
        if kind == "audio":
            aud_tb = ui.find_control(b, w, ("Audio",), roles=("AXButton", "AXRadioButton", "AXTab"))
            if aud_tb is not None and ui.find_control(b, w, ("Low Latency Monitoring Mode", "Software Monitoring"), roles=("AXCheckBox",)) is None:
                ui.press(b, aud_tb)
                b.sleep(0.25)
            tab = ui.find_control(b, w, ("General",), roles=("AXButton", "AXRadioButton", "AXCheckBox", "AXTab"))
            if tab is not None and ui.find_control(b, w, ("Low Latency Monitoring Mode",), roles=("AXCheckBox",)) is None:
                ui.press(b, tab)
        yield w
    finally:
        if opened:
            ui.close_aux_window(b, w)


def _is_kind(b: Any, w: Any, kind: str) -> bool:
    nodes = ui.walk(b, w, depth=10, budget=1500)
    ls: set[str] = set()
    for n in nodes:
        ls.update(ui.labels(b, n))
        if b.role(n) == "AXStaticText":
            ls.add(ui.norm(b.attr(n, "AXValue")))

    def has(*xs: str) -> bool:
        return any(any(ui.norm(x) in l for l in ls) for x in xs)

    if kind == "metronome":
        return has("Polyphonic clicks", "Click while playing", "Audio Click (Klopfgeist)", "Software Click Instrument")
    if kind == "project_recording":
        return has("Allow tempo change recording", "Automatically colorize takes", "Audio Recording Path")
    if kind == "recording":
        return has("Overlapping Track Recordings", "Auto Record Enable")
    if kind == "audio":
        return has("Low Latency Monitoring Mode", "Software Monitoring", "Plug-in Latency", "Output Device", "Input Device", "I/O Buffer Size", "Core Audio")
    return False


def _control_bar(b: Any) -> Any:
    from .regions import _get_control_bar_and_lcd
    return _get_control_bar_and_lcd(b.app)[0]


def _toggle_state(b: Any, key: str) -> dict[str, Any]:
    names = CONTROL_TOGGLES.get(key, ())
    if names:
        try:
            c = ui.find_control(b, _control_bar(b), names, roles=("AXCheckBox", "AXButton", "AXRadioButton"))
        except RuntimeError:
            c = None
        if c is not None:
            v = ui.bool_value(b.attr(c, "AXValue")) if b.role(c) != "AXButton" or b.attr(c, "AXValue") is not None else None
            if v is not None:
                return {"value": v, "source": "control_bar", "element": c}
    for p in MENU_TOGGLES.get(key, []):
        st = ui.menu_state(b, [p])
        if st is not None:
            return {"value": st["checked"], "source": "menu", "path": p}
    return {"value": None, "source": None}


def _set_toggle(b: Any, key: str, enabled: bool) -> None:
    st = _toggle_state(b, key)
    if st["value"] is None:
        raise RuntimeError(f"Could not read the {key} state; nothing was toggled")
    if st["value"] == enabled:
        return
    if st["source"] == "control_bar":
        ui.press(b, st["element"])
    else:
        ui.press_menu(b, [st["path"]])


def _checkbox_set(b: Any, c: Any, value: bool, name: str) -> None:
    if c is None:
        raise RuntimeError(f"Checkbox {name!r} is not exposed")
    cur = ui.bool_value(b.attr(c, "AXValue"))
    if cur is None:
        raise RuntimeError(f"Could not read checkbox {name!r}")
    if cur != value:
        ui.press(b, c)


def _finish(operation: str, b: Any, keys_values: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    after = {k: _toggle_state(b, k)["value"] for k in keys_values}
    return ui.result(operation, all(after[k] == v for k, v in keys_values.items()), after=after, **(extra or {}))


def _reveal_control_bar(b: Any, names: Sequence[Sequence[str]]) -> list[str]:
    from . import control_bar_customize as custom
    return custom.set_visible(b, _control_bar(b), _display_mode(b)[1], names, visible=True)


def normalize_count_in(duration: str | int) -> str:
    if isinstance(duration, bool):
        raise ValueError("duration must be bars or a beats fraction such as '2/4'")
    if isinstance(duration, int):
        if duration == 0:
            return "None"
        if 1 <= duration <= 6:
            return "1 Bar" if duration == 1 else f"{duration} Bars"
        raise ValueError("count-in bars must be between 0 and 6")
    s = str(duration).strip()
    for c in COUNT_IN:
        if ui.norm(c) == ui.norm(s):
            return c
    if re.fullmatch(r"\d", s):
        return normalize_count_in(int(s))
    if ui.norm(s) in ("1 bars",):
        return "1 Bar"
    raise ValueError(f"Unsupported count-in {duration!r}; use None, 1-6 bars, or a fraction such as '2/4'")


def _count_in_duration(b: Any) -> dict[str, Any]:
    items = ui.submenu_items(b, ["Record", "Count-in"])
    checked = [i for i in items if i["checked"]]
    return {"duration": checked[0]["title"] if len(checked) == 1 else None,
            "available": [i["title"] for i in items if not i["has_submenu"]]}


def get_recording_settings() -> dict[str, Any]:
    """Read control-bar and Record menu states: count-in, metronome, cycle, replace, autopunch, quick punch, low latency and monitoring, plus autopunch locators. None means the control is hidden or unreadable."""
    b = ui.connect()
    values: dict[str, Any] = {}
    for k in sorted(set(CONTROL_TOGGLES) | set(MENU_TOGGLES)):
        st = _toggle_state(b, k)
        values[k] = st["value"]
    values["count_in_duration"] = _count_in_duration(b)["duration"]
    values["autopunch_locators"] = _read_punch(b)
    return {"ok": True, "settings": values, "live_verified": False}


def _duration_offered(before: dict[str, Any], dur: str) -> bool:
    count = 0
    for t in before["available"]:
        try:
            count += int(normalize_count_in(t) == dur)
        except ValueError:
            pass
    return count == 1


def set_count_in(enabled: bool | None = None, duration: str | None = None, confirm: bool = False) -> dict[str, Any]:
    """Turn count-in on/off using the control bar's Count In button and/or set its duration ('1 Bar' to '6 Bars', or beats like '2/4', or 'None') via Record > Count-in. If the button is hidden, a confirmed call shows it through Customize Control Bar and Display. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    if enabled is None and duration is None:
        raise ValueError("Pass enabled and/or duration")
    if enabled is not None:
        ui.require_bool(enabled, "enabled")
    dur = normalize_count_in(duration) if duration is not None else None
    b = ui.connect()
    before = {"enabled": _toggle_state(b, "count_in")["value"], **_count_in_duration(b)}
    plan = {"enabled": enabled, "duration": dur}
    if not confirm:
        return ui.preview("set_count_in", plan, before)
    revealed: list[str] = []
    if enabled is not None and before["enabled"] is None:
        # Validate the requested duration before changing the control bar.
        if dur is None or _duration_offered(before, dur):
            revealed = _reveal_control_bar(b, [(_L("Count In"), _L("Count-in"))])
            st = ui.wait_for(b, lambda: _toggle_state(b, "count_in")["value"] is not None, 1.0)
            if not st:
                raise RuntimeError("Could not read the count_in state from the control bar; nothing was toggled")
            before["enabled"] = _toggle_state(b, "count_in")["value"]
    if dur is not None:
        matches = []
        for t in before["available"]:
            try:
                if normalize_count_in(t) == dur:
                    matches.append(t)
            except ValueError:
                pass
        if len(matches) != 1:
            raise RuntimeError(f"Record > Count-in does not offer {dur!r}: {before['available']}")
        if ui.norm(before["duration"]) != ui.norm(matches[0]):
            ui.press_menu(b, [["Record", "Count-in", matches[0]]])
    if enabled is not None:
        _set_toggle(b, "count_in", enabled)
    after = {"enabled": _toggle_state(b, "count_in")["value"], "duration": _count_in_duration(b)["duration"]}
    ok = (enabled is None or after["enabled"] == enabled)
    if dur is not None:
        try:
            ok = ok and after["duration"] is not None and normalize_count_in(after["duration"]) == dur
        except ValueError:
            ok = False
    extra = {"revealed_controls": revealed} if revealed else {}
    return ui.result("set_count_in", ok, before=before, after=after, **extra)


def plan_metronome(enabled: bool | None, settings: dict[str, bool] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if enabled is not None:
        out["enabled"] = ui.require_bool(enabled, "enabled")
    if settings is not None:
        if not isinstance(settings, dict) or not settings:
            raise ValueError("settings must be a non-empty mapping")
        clean = {}
        for k, v in settings.items():
            if k not in METRONOME and k not in ("tone", "volume"):
                raise ValueError(f"Unknown metronome setting {k!r}. Valid: {[*METRONOME, 'tone', 'volume']}")
            if k in ("tone", "volume"):
                clean[k] = ui.number(v, k, -144 if k == "volume" else 0, 127)
            else:
                clean[k] = ui.require_bool(v, k)
        out["settings"] = clean
    if not out:
        raise ValueError("Pass enabled and/or settings")
    return out


def _read_metronome(b: Any, w: Any) -> dict[str, Any]:
    nodes = ui.walk(b, w)
    out: dict[str, Any] = {}
    for k, names in METRONOME.items():
        c = ui.find_control(b, nodes, names, roles=("AXCheckBox",))
        out[k] = ui.bool_value(b.attr(c, "AXValue")) if c is not None else None
    for k, name in (("tone", "Tone"), ("volume", "Volume")):
        c = ui.find_control(b, nodes, (name,), roles=("AXSlider",), adjacent=True)
        out[k] = ui.display(b, c) if c is not None else None
    return out


def get_metronome_settings() -> dict[str, Any]:
    """Read the metronome button and File > Project Settings > Metronome."""
    b = ui.connect()
    with _settings(b, "metronome") as w:
        data = _read_metronome(b, w)
    return {"ok": True, "enabled": _toggle_state(b, "metronome")["value"], "settings": data, "live_verified": False}


def set_metronome(enabled: bool | None = None, settings: dict[str, bool | float] | None = None,
                  confirm: bool = False) -> dict[str, Any]:
    """Turn the metronome on/off and/or change metronome settings: simple_mode, click_while_recording, only_during_count_in, click_while_playing, polyphonic, audio_click, bar, group, beat, division, tone, volume. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    plan = plan_metronome(enabled, settings)  # type: ignore[arg-type]
    b = ui.connect()
    wanted: dict[str, Any] = plan.get("settings", {})
    with ExitStack() as stack:
        w = stack.enter_context(_settings(b, "metronome")) if wanted else None
        before = {"enabled": _toggle_state(b, "metronome")["value"],
                  "settings": _read_metronome(b, w) if w is not None else None}
        if not confirm:
            return ui.preview("set_metronome", plan, before)
        if w is not None:
            nodes = ui.walk(b, w)
            controls: dict[str, Any] = {}
            for k in wanted:
                if k in METRONOME:
                    controls[k] = ui.find_control(b, nodes, METRONOME[k], roles=("AXCheckBox",))
                else:
                    controls[k] = ui.find_control(b, nodes, (k.title(),), roles=("AXSlider",), adjacent=True)
            missing = [k for k, c in controls.items() if c is None]
            if missing:
                raise RuntimeError(f"Metronome controls not exposed: {missing}; nothing was changed")
            # Simple mode disables other metronome options, so apply it first.
            order = sorted(wanted, key=lambda k: 0 if k == "simple_mode" else 1)
            for k in order:
                c, v = controls[k], wanted[k]
                if k in METRONOME:
                    _checkbox_set(b, c, bool(v), k)
                else:
                    _set_numeric_slider(b, c, float(v), k)
    if enabled is not None:
        _set_toggle(b, "metronome", enabled)
    after_enabled = _toggle_state(b, "metronome")["value"] if enabled is not None else None
    after_settings = None
    if wanted:
        with _settings(b, "metronome") as w2:
            after_settings = _read_metronome(b, w2)
    ok = enabled is None or after_enabled == enabled
    for k, v in wanted.items():
        a = after_settings[k] if after_settings else None
        if k in ("tone", "volume"):
            n = ui.parse_number(a)
            ok = ok and n is not None and abs(n - float(v)) <= 0.1
        else:
            ok = ok and a == v
    return ui.result("set_metronome", ok, before=before, after={"enabled": _toggle_state(b, "metronome")["value"],
                                                                  "settings": after_settings})


def _set_numeric_slider(b: Any, c: Any, value: float, name: str) -> None:
    lo, hi = b.attr(c, "AXMinValue"), b.attr(c, "AXMaxValue")
    vd = b.attr(c, "AXValueDescription")
    if vd is not None and str(vd).strip() and lo is not None and hi is not None:
        from .plugins import _solve_slider_raw_for_display
        original = b.attr(c, "AXValue")
        res = _solve_slider_raw_for_display(
            lambda: b.attr(c, "AXValueDescription"),
            lambda raw: b.set_attr(c, "AXValue", float(raw)),
            float(lo), float(hi), value,
            current_raw=float(original) if original is not None else None, tolerance=0.1)
        if not res.get("converged"):
            if original is not None:
                b.set_attr(c, "AXValue", original)
            raise RuntimeError(f"Could not set {name} to {value}")
        return
    if lo is not None and hi is not None and not float(lo) <= value <= float(hi):
        raise ValueError(f"{name} must be within {lo} to {hi}")
    b.set_attr(c, "AXValue", float(value))
    b.sleep(0.2)


def _overlap_controls(b: Any, w: Any) -> dict[str, Any]:
    """Find the four overlapping-recording popups, separating the MIDI and Audio sections."""
    nodes = ui.walk(b, w, depth=14, budget=2500)
    out: dict[str, Any] = {}
    section: str | None = None
    pending: str | None = None
    for n in nodes:
        role = b.role(n)
        txts = []
        if role in ("AXStaticText", "AXGroup"):
            for a in ("AXValue", "AXDescription", "AXTitle"):
                v = b.attr(n, a)
                if isinstance(v, str) and v.strip():
                    txts.append(ui.norm(v))
        for t in txts:
            if "overlapping track recordings" in t or "overlapping recordings" in t:
                if t.endswith("midi") or ": midi" in t:
                    section = "midi"
                elif t.endswith("audio") or ": audio" in t:
                    section = "audio"
        if role == "AXStaticText":
            t = ui.norm(b.attr(n, "AXValue"))
            if t in ("cycle on", "cycle off"):
                pending = t.split()[1]
                continue
            if t == "replace":
                pending = "replace"
                continue
        if role in ("AXPopUpButton", "AXMenuButton"):
            ls = ui.labels(b, n)
            cycle = pending
            for l in ls:
                if l in ("cycle on", "cycle off"):
                    cycle = l.split()[1]
            local = section
            # Prefer enclosing group labels when available.
            parent = b.attr(n, "AXParent")
            for _ in range(3):
                if parent is None:
                    break
                pl = " ".join(ui.labels(b, parent))
                if "overlapping" in pl:
                    if pl.endswith("midi") or ": midi" in pl:
                        local = "midi"
                    elif pl.endswith("audio") or ": audio" in pl:
                        local = "audio"
                parent = b.attr(parent, "AXParent")
            if cycle in ("on", "off") and local:
                out.setdefault(f"{local}_cycle_{cycle}", n)
            elif cycle == "replace":
                out.setdefault("midi_replace", n)
            pending = None
    return out


def get_cycle_recording() -> dict[str, Any]:
    """Read Cycle and Replace states and the overlapping-recording modes in Logic Pro > Settings > Recording."""
    b = ui.connect()
    with _settings(b, "recording") as w:
        modes = {k: ui.popup_value(b, c) for k, c in _overlap_controls(b, w).items()}
    return {"ok": True, "cycle": _toggle_state(b, "cycle")["value"],
            "replace": _toggle_state(b, "replace")["value"], "modes": modes, "live_verified": False}


def plan_cycle(enabled: bool | None, start_bar: int | None, end_bar: int | None,
               audio_mode: str | None, midi_mode: str | None, replace: bool | None) -> dict[str, Any]:
    plan: dict[str, Any] = {}
    if enabled is not None:
        plan["enabled"] = ui.require_bool(enabled, "enabled")
    if start_bar is not None or end_bar is not None:
        if start_bar is None or end_bar is None:
            raise ValueError("Pass both start_bar and end_bar")
        s, e = ui.integer(start_bar, "start_bar"), ui.integer(end_bar, "end_bar")
        if e <= s:
            raise ValueError("end_bar must be greater than start_bar")
        plan.update(start_bar=s, end_bar=e)
    if audio_mode is not None:
        plan["audio_mode"] = ui.choice(audio_mode, AUDIO_CYCLE, "audio_mode")
    if midi_mode is not None:
        plan["midi_mode"] = ui.choice(midi_mode, MIDI_CYCLE, "midi_mode")
    if replace is not None:
        plan["replace"] = ui.require_bool(replace, "replace")
    if not plan:
        raise ValueError("Pass at least one cycle recording setting")
    return plan


def set_cycle_recording(enabled: bool | None = None, start_bar: int | None = None, end_bar: int | None = None,
                        audio_mode: str | None = None, midi_mode: str | None = None,
                        replace: bool | None = None, confirm: bool = False) -> dict[str, Any]:
    """Set Cycle, its bar range, audio and MIDI behavior for overlapping cycle recordings, and Replace mode. Does not start recording. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    plan = plan_cycle(enabled, start_bar, end_bar, audio_mode, midi_mode, replace)
    b = ui.connect()
    before = {"cycle": _toggle_state(b, "cycle")["value"], "replace": _toggle_state(b, "replace")["value"]}
    modes = {k: plan[k.replace("audio_mode", "audio_mode")] for k in ("audio_mode", "midi_mode") if k in plan}
    if not confirm:
        if modes:
            with _settings(b, "recording") as w:
                cs = _overlap_controls(b, w)
                before["modes"] = {k: ui.popup_value(b, c) for k, c in cs.items() if k.endswith("_on")}
        return ui.preview("set_cycle_recording", plan, before)

    checks: list[bool] = []
    if modes:
        with _settings(b, "recording") as w:
            cs = _overlap_controls(b, w)
            targets = {k.split("_")[0] + "_cycle_on": v for k, v in modes.items()}
            missing = [k for k in targets if k not in cs]
            if missing:
                raise RuntimeError(f"Overlapping recording controls not exposed: {missing}; nothing was changed")
            for k in targets:
                data = pm.read_popup(b, cs[k])
                if not any(ui.norm(i["title"]) == ui.norm(targets[k]) and i["enabled"] for i in data["items"]):
                    raise RuntimeError(f"{targets[k]!r} is not available for {k}")
            for k, v in targets.items():
                ui.press_popup_item(b, cs[k], [v])
            for k, v in targets.items():
                checks.append(ui.norm(ui.popup_value(b, _overlap_controls(b, w)[k])) == ui.norm(v))
    cycle_result = None
    if "start_bar" in plan:
        from .regions import set_cycle_range
        target_enabled = enabled if enabled is not None else before["cycle"]
        if target_enabled is None:
            raise RuntimeError("Cycle state is unknown; pass enabled explicitly")
        cycle_result = set_cycle_range(plan["start_bar"], plan["end_bar"], bool(target_enabled))
        checks.append(bool(cycle_result.get("verified")))
    elif enabled is not None:
        _set_toggle(b, "cycle", enabled)
    if enabled is not None:
        checks.append(_toggle_state(b, "cycle")["value"] == enabled)
    if replace is not None:
        _set_toggle(b, "replace", replace)
        checks.append(_toggle_state(b, "replace")["value"] == replace)
    return ui.result("set_cycle_recording", bool(checks) and all(checks), plan=plan,
                     after={"cycle": _toggle_state(b, "cycle")["value"], "replace": _toggle_state(b, "replace")["value"],
                            "cycle_range": cycle_result})


# ---------------------------------------------------------------------------
# Autopunch locators
# ---------------------------------------------------------------------------

PUNCH_LABELS = {
    "in": ("Punch In Locator", "COM_012_PunchInLocator", "Punch In", "Autopunch Left Locator", "Left Autopunch Locator",
           "Autopunch In", "Autopunch Start", "Left Punch Locator"),
    "out": ("Punch Out Locator", "COM_013_PunchOutLocator", "Punch Out", "Autopunch Right Locator", "Right Autopunch Locator",
            "Autopunch Out", "Autopunch End", "Right Punch Locator"),
}


_PUNCH_HINTS = {
    "in": ("drag to edit the start point of the autopunch area",),
    "out": ("drag to edit the end point of the autopunch area",),
}
_discovered: ContextVar[dict[str, Any] | None] = ContextVar("discovered_punch_locators", default=None)


def _is_position_group(b: Any, n: Any) -> bool:
    if b.role(n) != "AXGroup":
        return False
    segs = {ui.norm(b.attr(k, "AXDescription")) for k in b.children(n)}
    return "bar" in segs and "beat" in segs


def _lcd_positions(b: Any) -> list[Any]:
    """Position groups under the control bar, excluding the playhead."""
    out = []
    for n in ui.walk(b, _control_bar(b), depth=8, budget=1000):
        if _is_position_group(b, n):
            labels = [ui.norm(b.attr(n, a)) for a in ("AXDescription", "AXTitle")]
            if not any(x.startswith("playhead") for x in labels):
                out.append(n)
    return out


def _punch_groups(b: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    nodes = ui.walk(b, _control_bar(b), depth=8, budget=1000)
    for key, names in PUNCH_LABELS.items():
        wanted = {ui.norm(n) for n in names}
        for n in nodes:
            if b.role(n) in ("AXGroup", "AXTextField") and any(l in wanted for l in ui.labels(b, n)):
                out[key] = n
                break

    # Cycle locators in Logic's LCD carry numeric descriptions. Punch locators may
    # likewise expose their identity only through the help text of the group or its segments.
    if len(out) < 2:
        for n in nodes:
            if not _is_position_group(b, n):
                continue
            parts = [n] + b.children(n)
            hints = set()
            for part in parts:
                for attr in ("AXHelp", "AXValueDescription", "AXTitleUIElement"):
                    v = b.attr(part, attr)
                    if attr == "AXTitleUIElement" and v is not None:
                        v = b.attr(v, "AXValue") or b.attr(v, "AXTitle")
                    if isinstance(v, str) and v:
                        hints.add(ui.norm(v).rstrip("."))
                if part is not n:
                    ident = b.attr(part, "AXIdentifier")
                    if isinstance(ident, str):
                        hints.add(ui.norm(ident))
            help_n = ui.norm(b.attr(n, "AXHelp"))
            for key, prefix in (("in", "punch in locator"), ("out", "punch out locator")):
                if key not in out and (
                    hints.intersection(_PUNCH_HINTS[key])
                    or hints.intersection(ui.norm(x) for x in PUNCH_LABELS[key])
                    or help_n.startswith(prefix)
                ):
                    out[key] = n

    if len(out) < 2:
        # Enclosing "Autopunch" group containing two locator groups, left then right.
        enclosing = ("autopunch range", "autopunch locators", "autopunch", "punch range",
                     "punch locators", "punch in/out locator display", "com_011_autopuncharea")
        for n in nodes:
            if b.role(n) != "AXGroup":
                continue
            help_text = ui.norm(b.attr(n, "AXHelp"))
            named = any(ui.norm(b.attr(n, a)) in enclosing for a in ("AXDescription", "AXTitle", "AXIdentifier"))
            if named or help_text.startswith("indicates the autopunch area start and end points shown in the ruler"):
                groups = [g for g in b.children(n) if _is_position_group(b, g)]
                if len(groups) == 2:
                    out = {"in": groups[0], "out": groups[1]}
                    break

    if len(out) < 2:
        discovered = _discovered.get() or {}
        if discovered and all(ui.contains(nodes, discovered[k]) for k in ("in", "out")):
            out = dict(discovered)
    return out


def _punch_readable(b: Any) -> bool:
    gs = _punch_groups(b)
    return all(_read_group(b, gs.get(k)) is not None for k in ("in", "out"))


def _discover_new_punch(b: Any, previous: list[Any]) -> bool:
    """Identify punch fields only when exactly two new position groups appeared."""
    if _punch_readable(b):
        return True
    current = _lcd_positions(b)
    new = [n for n in current if not ui.contains(previous, n)]
    # If Logic rebuilt existing groups, the old and new sets differ; don't guess.
    if len(new) == 2 and all(ui.contains(current, n) for n in previous):
        rects = [b.rect(n) for n in new] if hasattr(b, "rect") else [None, None]
        if all(rects):
            new = [n for _, n in sorted(zip(rects, new), key=lambda pair: pair[0][0])]
        store = _discovered.get()
        if store is not None:
            store.clear()
            store.update(dict(zip(("in", "out"), new)))
    return _punch_readable(b)


def _read_group(b: Any, g: Any) -> dict[str, int] | None:
    if g is None:
        return None
    segs = {ui.norm(b.attr(k, "AXDescription")): k for k in b.children(g)}
    if "bar" in segs and "beat" in segs:
        vals = {}
        for k in ("bar", "beat", "division", "tick"):
            if k in segs:
                v = b.attr(segs[k], "AXValue")
                if v is not None:
                    vals[k] = int(round(float(v)))
        return vals
    m = re.search(r"(-?\d+)\s+(\d+)\s+(\d+)\s+(\d+)", str(ui.display(b, g) or ""))
    if m:
        return dict(zip(("bar", "beat", "division", "tick"), (int(x) for x in m.groups())))
    return None


def _display_mode(b: Any) -> tuple[Any, Any, str]:
    from .regions import _get_control_bar_and_lcd
    _, lcd = _get_control_bar_and_lcd(b.app)
    dm = next((c for c in b.children(lcd) if b.role(c) == "AXPopUpButton"
               and b.attr(c, "AXDescription") == "Display Mode"), None)
    return lcd, dm, str(b.attr(dm, "AXValue") or "") if dm is not None else ""


@contextmanager
def _custom_lcd(b: Any) -> Iterator[None]:
    from .regions import _set_display_mode
    lcd, dm, original = _display_mode(b)
    changed = False
    try:
        if len(_punch_groups(b)) < 2 and dm is not None and original != "Custom":
            _set_display_mode(lcd, "Custom")
            changed = True
            b.sleep(0.2)
        yield
    finally:
        if changed:
            _set_display_mode(lcd, original)


def _read_punch(b: Any) -> dict[str, Any]:
    with _custom_lcd(b):
        gs = _punch_groups(b)
        return {"in": _read_group(b, gs.get("in")), "out": _read_group(b, gs.get("out"))}


def plan_autopunch(enabled: bool | None, start_bar: int | None, end_bar: int | None,
                   start_beat: int = 1, end_beat: int = 1, quick_punch: bool | None = None) -> dict[str, Any]:
    plan: dict[str, Any] = {}
    if enabled is not None:
        plan["enabled"] = ui.require_bool(enabled, "enabled")
    if quick_punch is not None:
        plan["quick_punch"] = ui.require_bool(quick_punch, "quick_punch")
    if start_bar is not None or end_bar is not None:
        if start_bar is None or end_bar is None:
            raise ValueError("Pass both start_bar and end_bar")
        s, e = ui.position(start_bar, start_beat), ui.position(end_bar, end_beat)
        if e <= s:
            raise ValueError("Punch out must be after punch in")
        plan["in"] = {"bar": s[0], "beat": s[1]}
        plan["out"] = {"bar": e[0], "beat": e[1]}
    elif start_beat != 1 or end_beat != 1:
        raise ValueError("Beats require start_bar and end_bar")
    if not plan:
        raise ValueError("Pass enabled, a punch range, and/or quick_punch")
    return plan


def _with_punch_discovery(fn: Any) -> Any:
    @wraps(fn)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        token = _discovered.set({})
        try:
            return fn(*args, **kwargs)
        finally:
            _discovered.reset(token)
    return wrapped


@_with_punch_discovery
def set_autopunch(enabled: bool | None = None, start_bar: int | None = None, end_bar: int | None = None,
                  start_beat: int = 1, end_beat: int = 1, quick_punch: bool | None = None,
                  confirm: bool = False) -> dict[str, Any]:
    """Set Autopunch mode and its punch-in/punch-out locators, and optionally Allow Quick Punch-In. Hidden punch locators are shown through Customize Control Bar and Display > Locators or Punch Locators on a confirmed call. Does not start recording. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    plan = plan_autopunch(enabled, start_bar, end_bar, start_beat, end_beat, quick_punch)
    b = ui.connect()
    with _custom_lcd(b):
        gs = _punch_groups(b)
        before = {"enabled": _toggle_state(b, "autopunch")["value"],
                  "quick_punch": _toggle_state(b, "quick_punch")["value"],
                  "in": _read_group(b, gs.get("in")), "out": _read_group(b, gs.get("out"))}
        if not confirm:
            out = ui.preview("set_autopunch", plan, before)
            if "in" in plan and len(gs) < 2:
                out["warning"] = ("Autopunch locator fields are hidden. A confirmed call shows them through "
                                  "Customize Control Bar and Display in Custom LCD mode.")
            return out
        if enabled is not None and before["enabled"] is None:
            raise RuntimeError("Autopunch state is unknown. Add the Autopunch button by customizing the control bar.")
        revealed: list[str] = []
        temporarily_enabled = False
        if "in" in plan and (len(gs) < 2 or before["in"] is None or before["out"] is None):
            def restore() -> None:
                if temporarily_enabled:
                    _set_toggle(b, "autopunch", bool(before["enabled"]))

            try:
                previous = _lcd_positions(b)
                revealed = _reveal_control_bar(b, [(_L("Locators or Punch Locators"),)])
                ui.wait_for(b, lambda: _discover_new_punch(b, previous), 0.6)
                if not _punch_readable(b) and before["enabled"] is False:
                    # Logic can hide the punch locators while Autopunch mode is off.
                    previous = _lcd_positions(b)
                    _set_toggle(b, "autopunch", True)
                    temporarily_enabled = True
                    ui.wait_for(b, lambda: _discover_new_punch(b, previous), 1.0)
                if not _punch_readable(b):
                    visible = []
                    for n in ui.walk(b, _control_bar(b), depth=8, budget=1000):
                        if _is_position_group(b, n) or b.role(n) in ("AXTextField",):
                            visible.append({"role": b.role(n), "title": b.title(n),
                                            "description": b.attr(n, "AXDescription"),
                                            "help": b.attr(n, "AXHelp")})
                    raise RuntimeError("Autopunch locator fields are not exposed after enabling "
                                       f"Customize Control Bar and Display > Locators or Punch Locators. "
                                       f"Position fields seen: {visible}. No punch locators were changed.")
            except Exception as exc:
                try:
                    restore()
                except Exception as restore_exc:
                    raise RuntimeError(f"{exc}. Restoring Autopunch mode also failed: {restore_exc}") from exc
                raise
            gs = _punch_groups(b)
            before["in"] = _read_group(b, gs.get("in"))
            before["out"] = _read_group(b, gs.get("out"))
        if "in" in plan:
            from .regions import _set_lcd_locator
            left, right = plan["in"], plan["out"]
            cur_right = (before["out"]["bar"], before["out"]["beat"])
            # Move the right locator first when extending, otherwise move the left one first.
            order = ("out", "in") if (right["bar"], right["beat"]) > cur_right else ("in", "out")
            for k in order:
                target = left if k == "in" else right
                g = _punch_groups(b).get(k)
                if g is None:
                    raise RuntimeError("Autopunch locator disappeared")
                if b.role(g) == "AXTextField":
                    ui.write_value(b, g, f"{target['bar']} {target['beat']} 1 1")
                else:
                    _set_lcd_locator(g, target["bar"], target["beat"])
        punch_after = {k: _read_group(b, _punch_groups(b).get(k)) for k in ("in", "out")}
        if enabled is not None:
            _set_toggle(b, "autopunch", enabled)
        elif temporarily_enabled:
            _set_toggle(b, "autopunch", bool(before["enabled"]))
        if quick_punch is not None:
            _set_toggle(b, "quick_punch", quick_punch)
        gs = _punch_groups(b)
        after = {"enabled": _toggle_state(b, "autopunch")["value"],
                 "quick_punch": _toggle_state(b, "quick_punch")["value"],
                 "in": _read_group(b, gs.get("in")), "out": _read_group(b, gs.get("out"))}
        for k in ("in", "out"):
            if after[k] is None and after["enabled"] is False and punch_after[k] is not None:
                after[k] = punch_after[k]
    if revealed:
        return ui.result("set_autopunch", _punch_matches(plan, after), before=before, after=after,
                         revealed_controls=revealed)
    return ui.result("set_autopunch", _punch_matches(plan, after), before=before, after=after)


def _punch_matches(plan: dict[str, Any], after: dict[str, Any]) -> bool:
    ok = True
    for k in ("enabled", "quick_punch"):
        if k in plan:
            ok = ok and after[k] == plan[k]
    for k in ("in", "out"):
        if k in plan:
            a = after[k]
            ok = ok and a is not None and a["bar"] == plan[k]["bar"] and a["beat"] == plan[k]["beat"]                 and a.get("division", 1) == 1 and a.get("tick", 1) == 1
    return ok



def _audio_read(b: Any, w: Any) -> dict[str, Any]:
    nodes = ui.walk(b, w, depth=12)
    out = {}
    for k, names in AUDIO_DEFAULTS.items():
        c = ui.find_control(b, nodes, names, roles=("AXCheckBox",))
        if c is None and k == "input_monitoring_focused_track_only":
            hits = [n for n in nodes if b.role(n) == "AXCheckBox" and
                    any(l.startswith("input monitoring only for the focused track") for l in ui.labels(b, n))]
            c = hits[0] if len(hits) == 1 else None
        if c is None and k == "independent_monitoring_level":
            hits = [n for n in nodes if b.role(n) == "AXCheckBox" and
                    any(l.startswith("independent monitoring level") for l in ui.labels(b, n))]
            c = hits[0] if len(hits) == 1 else None
        out[k] = c
    return out


def get_monitoring_settings() -> dict[str, Any]:
    """Read low-latency and input-monitoring defaults from Logic Pro > Settings > Audio > General and Record > Auto Input Monitoring."""
    b = ui.connect()
    with _settings(b, "audio") as w:
        cs = _audio_read(b, w)
        data = {k: ui.bool_value(b.attr(c, "AXValue")) if c is not None else None for k, c in cs.items()}
        lim = ui.find_control(b, w, ("Limit",), roles=("AXSlider",), adjacent=True)
        data["low_latency_limit_ms"] = ui.parse_number(ui.display(b, lim)) if lim is not None else None
    data["auto_input_monitoring"] = _toggle_state(b, "auto_input_monitoring")["value"]
    return {"ok": True, "settings": data, "live_verified": False}


def set_monitoring_settings(
    software_monitoring: bool | None = None,
    auto_input_monitoring: bool | None = None,
    input_monitoring_focused_track_only: bool | None = None,
    independent_monitoring_level: bool | None = None,
    low_latency: bool | None = None,
    low_latency_limit_ms: float | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Set default input monitoring and Low Latency Monitoring mode (Logic Pro > Settings > Audio > General). These software preferences apply beyond the current project. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    raw = {"software_monitoring": software_monitoring,
           "input_monitoring_focused_track_only": input_monitoring_focused_track_only,
           "independent_monitoring_level": independent_monitoring_level,
           "low_latency": low_latency}
    plan: dict[str, Any] = {k: ui.require_bool(v, k) for k, v in raw.items() if v is not None}
    if auto_input_monitoring is not None:
        plan["auto_input_monitoring"] = ui.require_bool(auto_input_monitoring, "auto_input_monitoring")
    if low_latency_limit_ms is not None:
        plan["low_latency_limit_ms"] = ui.number(low_latency_limit_ms, "low_latency_limit_ms", 0, 30)
    if not plan:
        raise ValueError("Pass at least one monitoring setting")
    b = ui.connect()
    if set(plan) <= {"software_monitoring", "low_latency"}:
        states = {k: _toggle_state(b, k) for k in plan}
        if all(st["source"] == "control_bar" and st["value"] is not None for st in states.values()):
            before = {k: st["value"] for k, st in states.items()}
            if not confirm:
                return ui.preview("set_monitoring_settings", plan, before)
            for k, v in plan.items():
                _set_toggle(b, k, v)
            after = {k: _toggle_state(b, k)["value"] for k in plan}
            return ui.result("set_monitoring_settings", all(after[k] == v for k, v in plan.items()),
                             before=before, after=after)
    with _settings(b, "audio") as w:
        cs = _audio_read(b, w)
        lim = ui.find_control(b, w, ("Limit",), roles=("AXSlider",), adjacent=True)

        def read_all() -> dict[str, Any]:
            out: dict[str, Any] = {}
            for k in plan:
                if k == "auto_input_monitoring":
                    out[k] = _toggle_state(b, k)["value"]
                elif k == "low_latency_limit_ms":
                    out[k] = ui.parse_number(ui.display(b, lim)) if lim is not None else None
                else:
                    out[k] = ui.bool_value(b.attr(cs[k], "AXValue")) if cs.get(k) is not None else None
            return out

        before = read_all()
        if not confirm:
            return ui.preview("set_monitoring_settings", plan, before)
        missing = [k for k, v in before.items() if v is None]
        if missing:
            raise RuntimeError(f"Monitoring controls could not be read: {missing}; nothing was changed")
        for k, v in plan.items():
            if k == "auto_input_monitoring":
                _set_toggle(b, k, v)
            elif k == "low_latency_limit_ms":
                _set_numeric_slider(b, lim, float(v), k)
            else:
                _checkbox_set(b, cs[k], v, k)
        after = read_all()
    ok = all(
        (after[k] is not None and abs(float(after[k]) - float(v)) <= 0.1) if k == "low_latency_limit_ms"
        else after[k] == v for k, v in plan.items())
    return ui.result("set_monitoring_settings", ok, before=before, after=after)


def set_low_latency_mode(enabled: bool, confirm: bool = False) -> dict[str, Any]:
    """Turn Low Latency Monitoring mode on or off. Dry run unless confirm=True."""
    ui.require_bool(enabled, "enabled")
    ui.require_bool(confirm, "confirm")
    b = ui.connect()
    st = _toggle_state(b, "low_latency")
    if st["value"] is not None:
        if not confirm:
            return ui.preview("set_low_latency_mode", {"enabled": enabled}, {"enabled": st["value"]})
        _set_toggle(b, "low_latency", enabled)
        return _finish("set_low_latency_mode", b, {"low_latency": enabled})
    return set_monitoring_settings(low_latency=enabled, confirm=confirm)
