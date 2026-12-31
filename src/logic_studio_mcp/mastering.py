"""Mastering Assistant and ChromaGlow tools. Not yet live-verified."""
from __future__ import annotations

import time
from typing import Any

from . import popup_menu as pm
from . import project_ui as ui
from .preconditions import Postcondition, Preconditions, attach_postcondition, verify_postcondition, with_preconditions

_MA_PRE = Preconditions(transport_stopped=True, focus_main_window=True, panes={'Mixer': True}, preserve_windows=True)

CHARACTERS = ("Clean", "Valve", "Punch", "Transparent")

# name -> (labels, type, minimum, maximum)
PARAMETERS: dict[str, tuple[tuple[str, ...], str, float | None, float | None]] = {
    "character": (("Character", "Character preset"), "choice", None, None),
    "loudness": (("Loudness", "Loudness knob"), "number", -100, 100),
    "eq": (("Custom EQ", "EQ"), "bool", None, None),
    "excite": (("Excite",), "bool_or_number", 0, 100),
    "width": (("Width", "Stereo Width", "Spread"), "number", -200, 200),
    "auto_eq": (("Auto EQ", "Auto EQ Amount", "Auto EQ slider"), "number", 0, 200),
    "loudness_compensation": (("Loudness Compensation",), "bool", None, None),
    "low_freq": (("Low Freq", "Low Frequency"), "number", 20, 200),
    "low_gain": (("Low Gain",), "number", -6, 6),
    "mid_freq": (("Mid Freq", "Mid Frequency"), "number", 200, 8000),
    "mid_gain": (("Mid Gain",), "number", -6, 6),
    "high_freq": (("High Freq", "High Frequency"), "number", 8000, 20000),
    "high_gain": (("High Gain",), "number", -6, 6),
}


def plan_mastering(settings: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in settings.items():
        if v is None:
            continue
        if k not in PARAMETERS:
            raise ValueError(f"Unknown Mastering Assistant setting {k!r}")
        _, typ, lo, hi = PARAMETERS[k]
        if typ == "choice":
            out[k] = ui.choice(v, CHARACTERS, k)
        elif typ == "bool" or (typ == "bool_or_number" and isinstance(v, bool)):
            out[k] = ui.require_bool(v, k)
        else:
            out[k] = ui.number(v, k, float(lo), float(hi))  # type: ignore[arg-type]
    if not out:
        raise ValueError("Pass at least one Mastering Assistant setting")
    return out


def _stereo_out(b: Any) -> tuple[Any, str]:
    from .plugins import _find_channel_strip
    last: Exception | None = None
    for name in ("Stereo Out", "Stereo Output", "Output 1-2", "Output"):
        try:
            strip, matched = _find_channel_strip(b.app, name, strict=True)
            if ui.norm(matched) in ("stereo out", "stereo output", "output 1-2", "output"):
                return strip, matched
        except ValueError as exc:
            last = exc
    raise RuntimeError(f"Stereo Out channel strip not found: {last}")


def _is_mastering_window(b: Any, w: Any, strip_name: str) -> bool:
    title = ui.norm(b.title(w))
    if "mastering assistant" in title:
        return title == "mastering assistant" or ui.norm(strip_name) in title
    if title != ui.norm(strip_name):
        return False
    for ch in b.children(w):
        vals = [b.attr(ch, "AXValue"), b.attr(ch, "AXDescription"), b.title(ch)]
        if any(isinstance(v, str) and "mastering assistant" in v.lower() for v in vals):
            return True
    return False


def _window(b: Any, strip_name: str) -> Any | None:
    return next((w for w in b.windows() if _is_mastering_window(b, w, strip_name)), None)


def _slot(b: Any, strip: Any) -> Any | None:
    nodes = ui.walk(b, strip, depth=3, budget=300)
    for n in nodes[1:]:
        ls = [ui.norm(b.attr(n, a)) for a in ("AXDescription", "AXTitle", "AXValue")]
        ls += [ui.norm(b.attr(n, "AXValueDescription"))] if isinstance(b.attr(n, "AXValueDescription"), str) else []
        if any(x in ("mastering assistant", "mastering") or x.startswith("mastering assistant,")
               or x.startswith("mastering,") or x.startswith("mastering:") for x in ls):
            return n
    return None


def _present(b: Any, name: str, slot: Any | None) -> bool:
    if _window(b, name) is not None:
        return True
    if slot is None:
        return False
    nodes = ui.walk(b, slot, depth=3, budget=60)
    for n in nodes:
        if b.role(n) == "AXCheckBox" and ui.norm(b.attr(n, "AXDescription")) == "bypass":
            return True
        if b.role(n) == "AXButton" and ui.norm(b.attr(n, "AXDescription")) == "open":
            return True
        for a in ("AXTitle", "AXValue", "AXValueDescription"):
            v = b.attr(n, a)
            if isinstance(v, str) and "mastering assistant" in v.lower():
                return True
        # A bare empty Stereo Out placeholder is an AXButton with only AXDescription="mastering assistant".
        if n is not slot:
            v = b.attr(n, "AXDescription")
            if isinstance(v, str) and "mastering assistant" in v.lower():
                return True
    return False


def _open(b: Any, allow_create: bool = False) -> Any:
    strip, name = _stereo_out(b)
    w = _window(b, name)
    if w is not None:
        return w
    slot = _slot(b, strip)
    if not _present(b, name, slot) and not allow_create:
        raise RuntimeError("Mastering Assistant is not enabled on Stereo Out")
    opened = False
    present_now = _present(b, name, slot)
    if slot is not None and present_now:
        op = next((n for n in ui.walk(b, slot, depth=3, budget=60)
                   if b.role(n) == "AXButton" and ui.norm(b.attr(n, "AXDescription")) == "open"
                   and b.attr(n, "AXEnabled") is not False), None)
        if op is not None:
            ui.press(b, op)
            opened = True
    if not opened:
        # The Mix menu command opens the existing instance or creates one.
        if not allow_create and not present_now:
            raise RuntimeError("Mastering Assistant is not present; pass allow_create=True to insert it")
        ui.press_menu(b, [["Mix", "Mastering Assistant"]])
    w = ui.wait_for(b, lambda: _window(b, name), 4.0)
    if w is None:
        raise RuntimeError("Mastering Assistant window did not open")
    return w


def _control_rows(w: Any) -> list[dict[str, Any]]:
    from . import plugins
    try:
        return plugins._parse_controls_rows(w)
    except Exception:
        return []


def _find_param(b: Any, w: Any, key: str, nodes: list[Any] | None = None) -> Any | None:
    names = PARAMETERS[key][0]
    typ = PARAMETERS[key][1]
    roles: tuple[str, ...]
    if typ == "choice":
        roles = ("AXPopUpButton", "AXMenuButton", "AXButton", "AXRadioGroup", "AXSlider")
    elif typ == "bool":
        roles = ("AXCheckBox", "AXButton", "AXRadioButton", "AXSlider")
    elif typ == "bool_or_number":
        roles = ("AXCheckBox", "AXButton", "AXSlider", "AXRadioButton")
    else:
        roles = ("AXSlider", "AXTextField", "AXIncrementor", "AXPopUpButton")
    if nodes is None:
        nodes = ui.walk(b, w, depth=12, budget=3000)
    # Prefer the main editor; then Controls-view rows; then adjacent static labels.
    c = ui.find_control(b, nodes, names, roles=roles)
    if c is not None:
        return c
    wants = {ui.norm(n) for n in names}
    for r in _control_rows(w):
        if ui.norm(r["name"]) in wants:
            return r["_control"]
    c = ui.find_control(b, nodes, names, roles=roles, adjacent=True)
    if c is not None:
        return c
    if key == "character":
        radios = [ui.find_control(b, nodes, (ch,), roles=("AXRadioButton",)) for ch in CHARACTERS]
        if all(r is not None for r in radios):
            return b.attr(radios[0], "AXParent")
    return None


def _read_param(b: Any, w: Any, key: str, nodes: list[Any] | None = None) -> Any:
    c = _find_param(b, w, key, nodes=nodes)
    if c is None:
        return None
    return _read_control(b, c, key)


def _read_control(b: Any, c: Any, key: str) -> Any:
    role = b.role(c)
    typ = PARAMETERS[key][1]
    if key == "character":
        if role == "AXRadioGroup" or role == "AXGroup":
            for r in ui.walk(b, c, depth=2):
                if b.role(r) == "AXRadioButton" and ui.bool_value(b.attr(r, "AXValue")):
                    return next((ch for ch in CHARACTERS if ui.norm(ch) in ui.labels(b, r)), None)
            return None
        if role == "AXSlider":
            v = ui.display(b, c)
            return next((ch for ch in CHARACTERS if ui.norm(ch) == ui.norm(v)), ui.plain(v))
        raw = ui.display(b, c)
        if raw:
            tokens = [ui.norm(tok) for tok in str(raw).split(",") if tok.strip()]
            hit = next((ch for ch in CHARACTERS if ui.norm(ch) in tokens), None)
            if hit is not None:
                return hit
        if role == "AXButton":
            return ui.plain(raw)
        return ui.popup_value(b, c, CHARACTERS)
    if role in ("AXCheckBox", "AXRadioButton"):
        return ui.bool_value(b.attr(c, "AXValue"))
    if typ in ("bool", "bool_or_number") and role == "AXButton":
        for a in ("AXValue", "AXSelected"):
            v = ui.bool_value(b.attr(c, a))
            if v is not None:
                return v
        return None
    v = ui.display(b, c)
    if isinstance(v, str) and ui.parse_number(v) is not None and typ not in ("choice",):
        return ui.parse_number(v)
    return v


def matches(key: str, actual: Any, wanted: Any) -> bool:
    if actual is None:
        return False
    if isinstance(wanted, bool):
        return actual is wanted
    if isinstance(wanted, (float, int)):
        a = ui.parse_number(actual)
        return a is not None and abs(a - float(wanted)) <= max(0.05, abs(float(wanted)) * 0.005)
    return ui.norm(actual) == ui.norm(wanted)


def _write_param(b: Any, w: Any, key: str, value: Any) -> None:
    c = _find_param(b, w, key)
    if c is None:
        raise RuntimeError(f"Mastering Assistant control {key!r} is not exposed")
    if matches(key, _read_control(b, c, key), value):
        return
    role = b.role(c)
    if key == "character":
        if role in ("AXPopUpButton", "AXMenuButton", "AXButton"):
            ui.press_popup_item(b, c, [value])
            return
        if role in ("AXRadioGroup", "AXGroup"):
            r = ui.find_control(b, c, [value], roles=("AXRadioButton",))
            ui.press(b, r)
            return
        raise RuntimeError("Character control exposes no selectable choices")
    if isinstance(value, bool):
        if role == "AXCheckBox":
            ui.press(b, c)
            return
        if role == "AXButton":
            if _read_control(b, c, key) is None:
                raise RuntimeError(f"Cannot read the state of {key!r}; refusing to toggle it blindly")
            ui.press(b, c)
            return
        raise RuntimeError(f"{key!r} is not a switch")
    if role in ("AXCheckBox", "AXButton"):
        raise RuntimeError(f"{key!r} is an on/off control; pass true or false")
    if role != "AXSlider":
        if not ui.write_value(b, c, value):
            raise RuntimeError(f"Could not write {key!r}")
        return
    vd = b.attr(c, "AXValueDescription")
    lo, hi = b.attr(c, "AXMinValue"), b.attr(c, "AXMaxValue")
    original = b.attr(c, "AXValue")
    if vd is None or not str(vd).strip():
        if lo is not None and hi is not None and not float(lo) <= float(value) <= float(hi):
            raise ValueError(f"{key} must be within Logic's range {lo} to {hi}")
        b.set_attr(c, "AXValue", float(value))
        b.sleep(0.2)
        return
    if lo is None or hi is None:
        b.set_attr(c, "AXValue", float(value))
        b.sleep(0.2)
        return
    from .plugins import _solve_slider_raw_for_display
    try:
        res = _solve_slider_raw_for_display(
            lambda: b.attr(c, "AXValueDescription"),
            lambda raw: b.set_attr(c, "AXValue", float(raw)),
            float(lo), float(hi), float(value),
            current_raw=float(original) if original is not None else None,
            tolerance=0.05 if key.endswith("_gain") or key == "loudness" else None,
        )
        if not res.get("converged"):
            raise RuntimeError(f"Could not set {key!r} to {value}")
        b.sleep(0.15)
    except Exception:
        if original is not None:
            b.set_attr(c, "AXValue", original)
        raise


def _bypass(b: Any) -> dict[str, Any]:
    strip, name = _stereo_out(b)
    slot = _slot(b, strip)
    nodes = ui.walk(b, slot, depth=3, budget=60) if slot is not None else []
    for n in nodes:
        if b.role(n) == "AXCheckBox" and ui.norm(b.attr(n, "AXDescription")) == "bypass":
            active = ui.bool_value(b.attr(n, "AXValue"))
            if b.attr(n, "AXEnabled") is False and active is None:
                continue
            # Logic reports this slot checkbox as AXEnabled=False even while its value is readable
            # (seen on Stereo Out 'Output'); the value still reflects the bypass state.
            return {"element": n, "active": active, "active_when": True, "source": "stereo_out_slot",
                    "enabled": b.attr(n, "AXEnabled")}
    w = _window(b, name)
    if w is not None:
        for n in ui.walk(b, w, depth=6, budget=1500):
            if b.role(n) != "AXCheckBox" or b.attr(n, "AXEnabled") is False:
                continue
            # The direct header child named "bypass" is Logic's blue power button.
            if ui.contains(b.children(w), n) and b.attr(n, "AXDescription") == "bypass":
                return {"element": n, "active": ui.bool_value(b.attr(n, "AXValue")),
                        "active_when": True, "source": "plugin_header"}
            if "bypass" in [ui.norm(b.title(n))] or b.attr(n, "AXDescription") == "Bypass":
                by = ui.bool_value(b.attr(n, "AXValue"))
                return {"element": n, "active": None if by is None else not by,
                        "active_when": False, "source": "mastering_bypass"}
    return {"element": None, "active": None, "active_when": None, "source": None}


@with_preconditions(_MA_PRE)
def get_mastering_assistant() -> dict[str, Any]:
    """Read Mastering Assistant state and settings on Stereo Out. Does not create it if absent."""
    b = ui.connect()
    strip, name = _stereo_out(b)
    slot = _slot(b, strip)
    if not _present(b, name, slot):
        return {"ok": True, "track": name, "present": False, "enabled": False, "live_verified": False}
    w = _open(b)
    by = _bypass(b)
    nodes = ui.walk(b, w, depth=12, budget=3000)
    settings = {k: _read_param(b, w, k, nodes=nodes) for k in PARAMETERS}
    return {"ok": True, "track": name, "present": True, "enabled": by["active"], "settings": settings,
            "unavailable": [k for k, v in settings.items() if v is None], "live_verified": False}


@with_preconditions(_MA_PRE)
def set_mastering_assistant_enabled(enabled: bool, confirm: bool = False) -> dict[str, Any]:
    """Enable or bypass Mastering Assistant on Stereo Out. Enabling adds it through Mix > Mastering Assistant if absent, which starts analysis. Disabling bypasses it without removing it. Dry run unless confirm=True."""
    ui.require_bool(enabled, "enabled")
    ui.require_bool(confirm, "confirm")
    b = ui.connect()
    strip, name = _stereo_out(b)
    _ma_was_open = _window(b, name) is not None
    present = _present(b, name, _slot(b, strip))
    before = _bypass(b)
    state = {"present": present, "enabled": before["active"] if present else False}
    if not confirm:
        return ui.preview("set_mastering_assistant_enabled",
                          {"track": name, "enabled": enabled,
                           "action": "create" if enabled and not present else ("none" if not present else "toggle or keep")},
                          state)
    if not present:
        if not enabled:
            return ui.result("set_mastering_assistant_enabled", True, track=name, changed=False, after=state)
        _open(b, allow_create=True)
    by = _bypass(b)
    if by["element"] is None:
        _open(b)
        by = _bypass(b)
    if by["active"] is None:
        return ui.result("set_mastering_assistant_enabled", False, track=name,
                         error="Mastering Assistant bypass state could not be read")
    if by["active"] != enabled:
        if by.get("enabled") is False:
            # The Stereo Out Mastering slot checkbox can report AXEnabled=False while AXPress still works.
            import ApplicationServices as _AS
            _AS.AXUIElementPerformAction(by["element"], "AXPress")
            time.sleep(0.3)
        else:
            ui.press(b, by["element"])
    pc = verify_postcondition(Postcondition(
        name="set_mastering_assistant_enabled",
        expected=bool(enabled),
        reader=lambda: _bypass(b).get("active"),
        source="mastering_bypass_ax",
        timeout_s=1.0,
        poll_s=0.05,
    ))
    res = ui.result("set_mastering_assistant_enabled", pc["verified"], track=name,
                    before=state, after={"present": True, "enabled": pc["actual"]})
    attach_postcondition(res, pc)
    # Close the Mastering Assistant window if this call opened it (after the readback).
    if not _ma_was_open:
        try:
            w = _window(b, name)
            if w is not None:
                ui.close_aux_window(b, w)
            res["closed_mastering_window"] = _window(b, name) is None
        except Exception as exc:
            res["closed_mastering_window"] = False
            res["close_error"] = str(exc)
    return res


@with_preconditions(_MA_PRE)
def set_mastering_assistant(
    character: str | None = None,
    loudness: float | None = None,
    eq: bool | None = None,
    excite: bool | float | None = None,
    width: float | None = None,
    auto_eq: float | None = None,
    loudness_compensation: bool | None = None,
    low_freq: float | None = None,
    low_gain: float | None = None,
    mid_freq: float | None = None,
    mid_gain: float | None = None,
    high_freq: float | None = None,
    high_gain: float | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Change Mastering Assistant on Stereo Out. character: Clean, Valve, Punch or Transparent. loudness and width use the values Logic displays. eq toggles Custom EQ; auto_eq is a percentage. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    plan = plan_mastering({
        "character": character, "loudness": loudness, "eq": eq, "excite": excite, "width": width,
        "auto_eq": auto_eq, "loudness_compensation": loudness_compensation,
        "low_freq": low_freq, "low_gain": low_gain, "mid_freq": mid_freq, "mid_gain": mid_gain,
        "high_freq": high_freq, "high_gain": high_gain,
    })
    b = ui.connect()
    w = _open(b)
    nodes = ui.walk(b, w, depth=12, budget=3000)
    before = {k: _read_param(b, w, k, nodes=nodes) for k in plan}
    missing = [k for k in plan if _find_param(b, w, k, nodes=nodes) is None]
    if not confirm:
        out = ui.preview("set_mastering_assistant", plan, before)
        if missing:
            out["ok"] = False
            out["error"] = f"Controls not exposed: {missing}"
        return out
    if missing:
        raise RuntimeError(f"Controls not exposed: {missing}; nothing was changed")
    error = None
    try:
        # Character is a full processing preset, so apply it before individual adjustments.
        for k, v in plan.items():
            _write_param(b, w, k, v)
    except Exception as exc:
        error = str(exc)
    after = {k: _read_param(b, w, k) for k in plan}
    bad = [k for k, v in plan.items() if not matches(k, after[k], v)]
    out = ui.result("set_mastering_assistant", not bad and error is None, before=before, after=after, mismatched=bad)
    if error:
        out["error"] = error
    return out


def _analysis_state(b: Any, w: Any) -> dict[str, Any]:
    nodes = ui.walk(b, w, depth=12, budget=3000)
    button = ui.find_control(b, nodes, ("Reanalyze", "Re-analyze", "Reanalyze Section", "Analyze", "Analyse",
                                        "Analyze Section"), roles=("AXButton", "AXCheckBox"))
    progress = any(b.role(n) == "AXProgressIndicator" for n in nodes)
    analyzing_text = False
    for n in nodes:
        if b.role(n) == "AXStaticText":
            t = ui.norm(b.attr(n, "AXValue"))
            if "analyzing" in t or "analysing" in t:
                analyzing_text = True
    return {"button": button, "button_title": (b.title(button) or str(b.attr(button, "AXDescription") or "")) if button is not None else None,
            "analyzing": progress or analyzing_text,
            "button_enabled": None if button is None else b.attr(button, "AXEnabled") is not False}


@with_preconditions(_MA_PRE)
def analyze_mastering_assistant(timeout_seconds: float = 120, confirm: bool = False) -> dict[str, Any]:
    """Analyze or reanalyze the project with Mastering Assistant on Stereo Out. Uses the cycle range if Logic has one set. This recalculates mastering settings. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    timeout = ui.number(timeout_seconds, "timeout_seconds", 1, 600)
    b = ui.connect()
    w = _open(b)
    st = _analysis_state(b, w)
    public = {k: v for k, v in st.items() if k != "button"}
    if not confirm:
        return ui.preview("analyze_mastering_assistant", {"button": st["button_title"], "timeout_seconds": timeout}, public)
    if st["analyzing"]:
        raise RuntimeError("Mastering Assistant is already analyzing")
    if st["button"] is None or not st["button_enabled"]:
        # If Mastering Assistant is bypassed, Logic disables Reanalyze; enable the plugin first.
        for n in ui.walk(b, w, depth=6, budget=200):
            if b.role(n) == "AXCheckBox" and "plug-in on/off" in str(b.attr(n, "AXHelp") or "").lower():
                if b.attr(n, "AXValue") == 0:
                    ui.press(b, n)
                    b.sleep(0.5)
                    st = _analysis_state(b, w)
                break
    if st["button"] is None or not st["button_enabled"]:
        raise RuntimeError("Mastering Assistant analysis button is unavailable")
    ui.press(b, st["button"])
    start = time.monotonic()
    saw_analysis = False
    while time.monotonic() - start < timeout:
        cur = _analysis_state(b, w)
        if cur["analyzing"] or cur["button_enabled"] is False:
            saw_analysis = True
        elif saw_analysis and cur["button"] is not None:
            return ui.result("analyze_mastering_assistant", True, completed=True,
                             elapsed_seconds=round(time.monotonic() - start, 2),
                             after={k: _read_param(b, w, k) for k in PARAMETERS})
        b.sleep(0.4)
    return ui.result("analyze_mastering_assistant", False, completed=False if saw_analysis else None,
                     error="Analysis completion was not observed" if not saw_analysis else "Analysis timed out",
                     after={k: v for k, v in _analysis_state(b, w).items() if k != "button"})


METER_LABELS = {
    "momentary_lufs": ("Momentary", "Momentary Loudness", "M", "LUFS M", "Momentary LUFS"),
    "short_term_lufs": ("Short-term", "Short Term", "Short-term Loudness", "S", "LUFS S", "Short-term LUFS"),
    "integrated_lufs": ("Integrated", "Integrated Loudness", "I", "LUFS I", "Integrated LUFS"),
    "loudness_range_lu": ("LU Range", "Loudness Range", "LRA"),
    "true_peak_dbtp": ("True Peak", "True Peak Meter", "True Peak Max", "dBTP"),
    "correlation": ("Correlation", "Correlation Meter"),
}


def read_loudness_meter(open_mastering_assistant: bool = False) -> dict[str, Any]:
    """Read loudness values exposed by an open Loudness Meter or Mastering Assistant window. Set open_mastering_assistant=True to open the existing Mastering Assistant. Does not start playback or create plugins."""
    ui.require_bool(open_mastering_assistant, "open_mastering_assistant")
    b = ui.connect()
    windows: list[tuple[str, Any]] = []
    plugins_title = None
    from . import plugins
    for w in plugins._get_plugin_windows(b.app):
        meta = plugins._plugin_window_meta(w)
        plugins_title = str(meta.get("plugin_name") or "")
        if "loudness meter" in plugins_title.lower():
            windows.append(("Loudness Meter - " + str(meta.get("window_title") or ""), w))
    if open_mastering_assistant:
        _open(b)
    for w in b.windows():
        if "mastering assistant" in ui.norm(b.title(w)) or any(
                isinstance(v, str) and ui.norm(v) == "mastering assistant"
                for ch in b.children(w) for v in (b.attr(ch, "AXValue"),)):
            windows.append(("Mastering Assistant", w))
    readings = []
    for title, w in windows:
        nodes = ui.walk(b, w, depth=12, budget=3000)
        values: dict[str, Any] = {}
        for key, names in METER_LABELS.items():
            # Single-letter labels are meaningful only when immediately followed by a value.
            c = ui.find_control(b, nodes, names)
            if c is not None:
                if b.role(c) == "AXStaticText":
                    # A static text equal to the label is unlikely to be the value; use the following field.
                    c = None
                else:
                    values[key] = ui.parse_number(ui.display(b, c))
            if values.get(key) is None:
                for n in nodes:
                    if b.role(n) != "AXStaticText" or ui.norm(b.attr(n, "AXValue")) not in {ui.norm(x) for x in names}:
                        continue
                    parent = b.attr(n, "AXParent")
                    sib = b.children(parent) if parent is not None else []
                    idx = next((i for i, x in enumerate(sib) if ui.same(x, n)), None)
                    if idx is not None and idx + 1 < len(sib):
                        nxt = sib[idx + 1]
                        if b.role(nxt) in ("AXStaticText", "AXTextField", "AXValueIndicator", "AXLevelIndicator", "AXSlider"):
                            values[key] = ui.parse_number(ui.display(b, nxt))
                            break
        if any(v is not None for v in values.values()):
            readings.append({"window": title, "values": {k: meter_json(v) for k, v in values.items()}})
    return {"ok": bool(readings), "available": bool(readings), "readings": readings,
            "note": None if readings else "No readable loudness meter is open. Open Logic's Loudness Meter plugin or Mastering Assistant.",
            "live_verified": False}


def meter_json(v: Any) -> Any:
    if isinstance(v, float) and (v == float("-inf") or v == float("inf")):
        return "-inf" if v < 0 else "inf"
    return v


def plan_chromaglow(track_name: str, existing: list[dict[str, Any]], parameters: dict[str, Any] | None,
                    allow_duplicate: bool = False) -> dict[str, Any]:
    ui.reject_master(track_name)
    if parameters is not None:
        if not isinstance(parameters, dict):
            raise ValueError("parameters must map ChromaGlow parameter names to values")
        for k, v in parameters.items():
            if not isinstance(k, str) or not k.strip() or v is None or isinstance(v, (dict, list, tuple)):
                raise ValueError(f"Invalid ChromaGlow parameter {k!r}")
    found = [p for p in existing if ui.norm(p.get("name")) == "chromaglow"]
    if found and not allow_duplicate:
        slot = _mono_slot(existing, found)
        return {"track": track_name, "action": "reuse", "plugin": "ChromaGlow", "slot": slot,
                "parameters": parameters or {}}
    return {"track": track_name, "action": "insert", "plugin": "ChromaGlow", "slot": None,
            "parameters": parameters or {}}


def _mono_slot(existing: list[dict[str, Any]], found: list[dict[str, Any]]) -> int:
    if len(found) > 1:
        raise ValueError("Several ChromaGlow inserts exist; set parameters with set_plugin_param and a specific slot")
    return int(found[0]["slot"])


def insert_chromaglow(track_name: str, parameters: dict[str, str | float | bool] | None = None,
                      allow_duplicate: bool = False, confirm: bool = False) -> dict[str, Any]:
    """Insert the stock ChromaGlow saturation plugin into an empty Audio FX slot on any track, reusing an existing instance unless allow_duplicate=True, and optionally set its parameters. Master is blocked. Dry run unless confirm=True."""
    from . import plugins
    ui.reject_master(track_name)
    ui.require_bool(confirm, "confirm")
    ui.require_bool(allow_duplicate, "allow_duplicate")
    plan_chromaglow(track_name, [], parameters, allow_duplicate)
    b = ui.connect()
    strip, name = _strict_track(b, track_name)
    before = plugins.list_track_plugins(name)["plugins"]
    plan = plan_chromaglow(name, before, parameters, allow_duplicate)
    if not confirm:
        return ui.preview("insert_chromaglow", plan, before)
    inserted = None
    if plan["action"] == "insert":
        inserted = plugins.insert_plugin(name, "Distortion > ChromaGlow")
        after = plugins.list_track_plugins(name)["plugins"]
        new = [p for p in after if ui.norm(p["name"]) == "chromaglow"]
        old_count = len([p for p in before if ui.norm(p["name"]) == "chromaglow"])
        if len(new) <= old_count or len(after) <= len(before):
            return ui.result("insert_chromaglow", False, track=name, insert=inserted,
                             error="ChromaGlow insertion was not verified")
        old_slots = [p["slot"] for p in before if ui.norm(p["name"]) == "chromaglow"]
        added = [p for p in new if p["slot"] not in old_slots]
        if len(added) != 1:
            return ui.result("insert_chromaglow", False, track=name, insert=inserted, error="Could not identify the new ChromaGlow insert")
        slot = int(added[0]["slot"])
    else:
        slot = int(plan["slot"])

    changes: dict[str, Any] = {}
    error = None
    try:
        for k, v in (parameters or {}).items():
            if isinstance(v, bool):
                changes[k] = plugins.set_plugin_param(param_name=k, value=v, track_name=name, slot_or_name=slot)
            else:
                changes[k] = plugins.set_plugin_param(param_name=k, track_name=name, slot_or_name=slot, value_display=v)
    except Exception as exc:
        error = str(exc)
    after = plugins.list_track_plugins(name)["plugins"]
    present = any(p["slot"] == slot and ui.norm(p["name"]) == "chromaglow" for p in after)
    params_after: dict[str, Any] = {}
    params_ok = True
    if parameters and present:
        data = plugins.get_plugin_params(name, slot)
        params_after = {p["name"]: (p["value_description"] if p.get("value_description") is not None else p["value"])
                        for p in data["params"]}
        for k, v in parameters.items():
            actual = next((val for pn, val in params_after.items() if ui.norm(pn) == ui.norm(k)), None)
            if isinstance(v, bool):
                good = actual is v or ui.bool_value(actual) is v
            elif isinstance(v, (int, float)):
                good = matches(k, actual, float(v))
            else:
                good = ui.norm(actual) == ui.norm(v)
            params_ok = params_ok and good
    out = ui.result("insert_chromaglow", present and params_ok and error is None, track=name, slot=slot,
                    action=plan["action"], parameters=params_after, insert=inserted)
    if error:
        out["error"] = error
    return out


def _strict_track(b: Any, track: str) -> tuple[Any, str]:
    from .plugins import _find_channel_strip
    strip, name = _find_channel_strip(b.app, track, strict=True)
    ui.reject_master(name)
    return strip, name
