"""Session Player tracks (Drummer, Bass Player, Keyboard Player) and Session Player Editor parameters.

Routes:
- Create: Track > New Tracks... opens the New Tracks dialog; choose the Session Player
  button (Drummer / Bass Player / Keyboard Player), optionally a Style in Details, then Create.
  Falls back to a direct Track menu item if one exists (e.g. Track > New Drummer Track).
- Parameters: select the Session Player region and read/set the Session Player Editor
  controls (Complexity, Intensity, Fill Amount, Fill Complexity, Swing, Feel, Dynamics,
  Humanize, pattern, style) by AX description. Values are normalized to 0..1 where the
  control exposes a numeric range.

Not yet live-verified.
"""
from __future__ import annotations

import re
import time
from typing import Any, Sequence

from . import popup_menu as pm

LIVE_VERIFIED = False

PLAYER_TYPES = {
    "drummer": "Drummer",
    "bass": "Bass Player",
    "bass_player": "Bass Player",
    "keyboard": "Keyboard Player",
    "keyboard_player": "Keyboard Player",
}

# Editor control name -> AX description fragments to match.
EDITOR_PARAMS: dict[str, list[str]] = {
    "complexity": ["complexity"],
    "intensity": ["intensity", "loudness"],
    "fill_amount": ["fill amount", "fills"],
    "fill_complexity": ["fill complexity"],
    "swing": ["swing"],
    "feel": ["feel"],
    "dynamics": ["dynamics"],
    "humanize": ["humanize"],
    "pattern": ["pattern"],
    "style": ["style"],
    "preset": ["preset"],
    "follow_chords": ["follow", "chord"],
}


def normalize_player_type(player: str) -> str:
    key = pm.norm(player).replace(" ", "_").replace("-", "_")
    if key in PLAYER_TYPES:
        return PLAYER_TYPES[key]
    raise ValueError(f"player must be one of drummer, bass_player, keyboard_player (got {player!r})")


def plan_session_player_track(player: str, name: str | None, style: str | None,
                              use_default_chord_progression: bool | None) -> dict[str, Any]:
    label = normalize_player_type(player)
    if name is not None and pm.norm(name) == "master":
        raise ValueError("Master is read-only")
    steps = ["Track > New Tracks...", f"Choose the Session Player button {label!r} in the New Tracks dialog"]
    if style:
        steps.append(f"Open Details and choose Style {style!r}")
    if use_default_chord_progression is not None:
        steps.append(f"Set 'Use Default Chord Progression for New Regions' to {bool(use_default_chord_progression)}")
    steps += ["Press Create", "Verify the track count increased by one"]
    if name:
        steps.append(f"Rename the new track to {name!r}")
    return {"player": label, "name": name, "style": style,
            "use_default_chord_progression": use_default_chord_progression, "steps": steps}


def _dialog_controls(b: pm.AXBackend, dlg: Any) -> list[dict[str, Any]]:
    from . import file_ops as fo
    out = []
    for n in fo._walk(b, dlg, 10):
        role = b.role(n)
        if role in ("AXButton", "AXRadioButton", "AXCheckBox", "AXPopUpButton", "AXMenuButton", "AXStaticText",
                    "AXDisclosureTriangle", "AXTextField"):
            label = str(b.title(n) or b.attr(n, "AXDescription") or b.attr(n, "AXValue") or "").strip()
            out.append({"role": role, "label": label, "_el": n})
    return out


def _find_control(controls: Sequence[dict[str, Any]], label: str, roles: Sequence[str] | None = None) -> dict[str, Any] | None:
    want = pm.norm(label)
    pool = [c for c in controls if roles is None or c["role"] in roles]
    return next((c for c in pool if pm.norm(c["label"]) == want), None) or \
        next((c for c in pool if want and want in pm.norm(c["label"])), None)


def create_session_player_track(player: str = "drummer", name: str | None = None, style: str | None = None,
                                use_default_chord_progression: bool | None = None,
                                confirm: bool = False) -> dict[str, Any]:
    """Create a Session Player track: player = 'drummer', 'bass_player' or 'keyboard_player'; optional style and name.

    Dry run unless confirm=True. Not yet live-verified.
    """
    plan = plan_session_player_track(player, name, style, use_default_chord_progression)
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    from . import file_ops as fo
    from .midi_compose import track_names

    before = track_names()
    b, _ = fo._app()
    res: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    menu = fo.find_menu_bar_path(b, [["Track", "New Tracks"], ["Track", "New Tracks..."], ["Track", "New Tracks…"]])
    dlg = None
    if menu is not None:
        res["menu"] = fo.press_menu_bar_path(b, menu)
        dlg = fo._wait_dialog(b)
    if dlg is None:
        direct = fo.find_menu_bar_path(b, [["Track", f"New {plan['player']} Track"]])
        if direct is None:
            raise RuntimeError("Neither Track > New Tracks... nor a direct Session Player track menu item was found")
        res["menu"] = fo.press_menu_bar_path(b, direct)
    else:
        try:
            controls = _dialog_controls(b, dlg)
            res["dialog_controls"] = [f"{c['role']}:{c['label']}" for c in controls if c["label"]][:80]
            btn = _find_control(controls, plan["player"], ("AXButton", "AXRadioButton", "AXCheckBox"))
            if btn is None:
                raise RuntimeError(f"Session Player button {plan['player']!r} not found in the New Tracks dialog")
            b.perform(btn["_el"], "AXPress")
            b.sleep(0.4)
            if style or use_default_chord_progression is not None:
                controls = _dialog_controls(b, dlg)
                det = _find_control(controls, "Details", ("AXDisclosureTriangle", "AXButton"))
                if det is not None and not bool(b.attr(det["_el"], "AXValue")):
                    b.perform(det["_el"], "AXPress")
                    b.sleep(0.4)
                controls = _dialog_controls(b, dlg)
            if style:
                sp = _find_control(controls, "Style", ("AXPopUpButton", "AXMenuButton"))
                if sp is None:
                    popups = [c for c in controls if c["role"] in ("AXPopUpButton", "AXMenuButton")]
                    sp = popups[0] if len(popups) == 1 else None
                if sp is None:
                    raise RuntimeError("Style pop-up not found in the New Tracks dialog Details area")
                res["style"] = pm.select_popup_path(b, sp["_el"], style)
            if use_default_chord_progression is not None:
                cb = _find_control(controls, "Default Chord Progression", ("AXCheckBox",))
                if cb is not None:
                    cur = bool(b.attr(cb["_el"], "AXValue"))
                    if cur != bool(use_default_chord_progression):
                        b.perform(cb["_el"], "AXPress")
                        b.sleep(0.2)
                    res["default_chord_progression"] = bool(b.attr(cb["_el"], "AXValue"))
            pressed = fo._press_button(b, dlg, ["Create"])
            if pressed is None:
                raise RuntimeError("Create button not found in the New Tracks dialog")
        except Exception:
            fo._cancel_dialog(b, dlg)
            raise
    deadline = time.monotonic() + 6
    after = before
    while time.monotonic() < deadline:
        after = track_names()
        if len(after) > len(before):
            break
        time.sleep(0.15)
    from collections import Counter as _Counter
    _diff = _Counter(after) - _Counter(before)
    new = list(_diff.elements())
    res["track_count_before"], res["track_count_after"] = len(before), len(after)
    if not new:
        res.update({"ok": False, "verified": False, "error": "no new track appeared"})
        return res
    created = new[-1]
    res["created"] = created
    current = created
    if name and name.strip():
        from .routing import rename_track
        ren = rename_track(created, name.strip())
        current = ren.get("after") or name.strip()
        res["rename"] = ren
    res["track"] = current
    try:
        from .midi_compose import lane_regions
        res["regions"] = lane_regions(current)
    except Exception as e:
        res["regions_error"] = str(e)
    res["verified"] = len(after) > len(before)
    res["ok"] = res["verified"]
    return res


# ---------------------------------------------------------------------------
# Session Player Editor
# ---------------------------------------------------------------------------

def _editor_roots(b: pm.AXBackend) -> list[Any]:
    from .plugins import _get_main_window
    roots = []
    win = _get_main_window(b.app)
    for c in b.children(win):
        d = pm.norm(b.attr(c, "AXDescription") or b.title(c))
        if "editor" in d or "session player" in d:
            roots.append(c)
    for w in b.windows():
        if w != win and "session player" in pm.norm(b.title(w)):
            roots.append(w)
    return roots


def ensure_editor_open(b: pm.AXBackend) -> tuple[list[Any], bool]:
    from . import file_ops as fo
    roots = _editor_roots(b)
    if roots and any(_editor_controls(b, r) for r in roots):
        return roots, False
    for path in (["View", "Show Editor"], ["Window", "Open Session Player"]):
        if fo.find_menu_bar_path(b, [path]) is not None:
            fo.press_menu_bar_path(b, path)
            b.sleep(0.6)
            roots = _editor_roots(b)
            if roots:
                return roots, True
    return roots, False


def _editor_controls(b: pm.AXBackend, root: Any) -> list[dict[str, Any]]:
    from . import file_ops as fo
    out = []
    count = 0
    for n in fo._walk(b, root, 12):
        count += 1
        if count > 6000:
            break
        role = b.role(n)
        if role in ("AXSlider", "AXPopUpButton", "AXMenuButton", "AXCheckBox", "AXButton", "AXRadioButton"):
            label = str(b.attr(n, "AXDescription") or b.title(n) or b.attr(n, "AXHelp") or "").strip()
            if not label:
                continue
            out.append({"label": label, "role": role, "value": b.attr(n, "AXValue"),
                        "min": b.attr(n, "AXMinValue"), "max": b.attr(n, "AXMaxValue"), "_el": n})
    return out


def match_editor_param(controls: Sequence[dict[str, Any]], param: str) -> dict[str, Any] | None:
    """Find the control for a parameter name. Pure helper."""
    key = pm.norm(param).replace(" ", "_")
    frags = EDITOR_PARAMS.get(key, [pm.norm(param)])
    for frag in frags:
        f = pm.norm(frag)
        exact = [c for c in controls if pm.norm(c["label"]) == f]
        if exact:
            return exact[0]
    for frag in frags:
        f = pm.norm(frag)
        hits = [c for c in controls if f in pm.norm(c["label"])]
        if key == "complexity":
            hits = [c for c in hits if "fill" not in pm.norm(c["label"])] or hits
        if key == "fill_amount":
            hits = [c for c in hits if "complexity" not in pm.norm(c["label"])] or hits
        if hits:
            return hits[0]
    return None


def normalize_control_value(value: Any, lo: Any, hi: Any) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    try:
        lo_f, hi_f = float(lo), float(hi)
        if hi_f > lo_f:
            return round((v - lo_f) / (hi_f - lo_f), 4)
    except (TypeError, ValueError):
        pass
    return v


def denormalize_control_value(target: float, lo: Any, hi: Any) -> float:
    t = float(target)
    try:
        lo_f, hi_f = float(lo), float(hi)
        if hi_f > lo_f and 0.0 <= t <= 1.0:
            return lo_f + t * (hi_f - lo_f)
    except (TypeError, ValueError):
        pass
    return t


def _select_region_if_given(track_name: str | None, region_index: int) -> Any:
    if track_name is None:
        return None
    if pm.norm(track_name) == "master":
        raise ValueError("Master is read-only")
    from .regions import select_region
    return select_region(track_name, int(region_index))


def get_session_player_params(track_name: str | None = None, region_index: int = 0) -> dict[str, Any]:
    """Read Session Player Editor controls for the selected Session Player region (selects it first if track given).

    Not yet live-verified.
    """
    from . import file_ops as fo
    sel = _select_region_if_given(track_name, region_index)
    b, _ = fo._app()
    roots, opened = ensure_editor_open(b)
    controls: list[dict[str, Any]] = []
    for r in roots:
        controls += _editor_controls(b, r)
    params = {}
    for key in EDITOR_PARAMS:
        c = match_editor_param(controls, key)
        if c is not None:
            params[key] = {"label": c["label"], "role": c["role"], "value": c["value"],
                           "normalized": normalize_control_value(c["value"], c["min"], c["max"])
                           if c["role"] == "AXSlider" else None}
    return {"selection": sel, "editor_opened": opened, "params": params,
            "controls": [{"label": c["label"], "role": c["role"], "value": c["value"]} for c in controls][:200],
            "live_verified": LIVE_VERIFIED}


def plan_session_player_params(track_name: str | None, region_index: int, values: dict[str, Any]) -> dict[str, Any]:
    clean = {}
    for k, v in values.items():
        if v is None:
            continue
        key = pm.norm(k).replace(" ", "_")
        if key not in EDITOR_PARAMS:
            raise ValueError(f"Unknown Session Player parameter {k!r}. Known: {list(EDITOR_PARAMS)}")
        clean[key] = v
    if not clean:
        raise ValueError("Nothing to change")
    return {"track": track_name, "region_index": int(region_index), "values": clean,
            "steps": ["Select the Session Player region" if track_name else "Use the current selection",
                      "Open the Session Player Editor if hidden",
                      "Set: " + ", ".join(f"{k} = {v}" for k, v in clean.items()),
                      "Read the controls back"]}


def set_session_player_params(track_name: str | None = None, region_index: int = 0,
                              complexity: float | None = None, intensity: float | None = None,
                              fill_amount: float | None = None, fill_complexity: float | None = None,
                              swing: float | None = None, feel: float | None = None,
                              dynamics: float | None = None, humanize: float | None = None,
                              pattern: str | None = None, style: str | None = None, preset: str | None = None,
                              follow_chords: bool | None = None, confirm: bool = False) -> dict[str, Any]:
    """Set Session Player Editor parameters. Slider values are 0..1 (mapped onto the control's range).

    pattern/style/preset are menu choices; follow_chords toggles a chord-follow checkbox/menu where exposed.
    Dry run unless confirm=True. Not yet live-verified.
    """
    plan = plan_session_player_params(track_name, region_index, {
        "complexity": complexity, "intensity": intensity, "fill_amount": fill_amount,
        "fill_complexity": fill_complexity, "swing": swing, "feel": feel, "dynamics": dynamics,
        "humanize": humanize, "pattern": pattern, "style": style, "preset": preset, "follow_chords": follow_chords})
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    from . import file_ops as fo
    res: dict[str, Any] = {"dry_run": False, "plan": plan, "changes": {}, "live_verified": LIVE_VERIFIED}
    res["selection"] = _select_region_if_given(track_name, region_index)
    b, _ = fo._app()
    roots, opened = ensure_editor_open(b)
    res["editor_opened"] = opened

    def controls() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in _editor_roots(b) or roots:
            out += _editor_controls(b, r)
        return out

    for key, want in plan["values"].items():
        c = match_editor_param(controls(), key)
        if c is None:
            res["changes"][key] = {"ok": False, "error": "control not exposed in the Session Player Editor"}
            continue
        ch: dict[str, Any] = {"label": c["label"], "role": c["role"], "before": c["value"]}
        try:
            if c["role"] == "AXSlider":
                target = denormalize_control_value(float(want), c["min"], c["max"])
                b.set_attr(c["_el"], "AXValue", float(target))
                b.sleep(0.4)
            elif c["role"] in ("AXPopUpButton", "AXMenuButton") or key in ("pattern", "style", "preset"):
                if key == "follow_chords":
                    want_label = "Follow" if want else None
                    if want_label is None:
                        raise RuntimeError("Turning chord follow off needs the menu's exact 'off' item; read it with get_session_player_params")
                pm.select_popup_path(b, c["_el"], str(want) if key != "follow_chords" else "Follow")
            elif c["role"] in ("AXCheckBox", "AXButton", "AXRadioButton"):
                cur = bool(c["value"]) if not isinstance(c["value"], str) else pm.norm(c["value"]) in ("1", "on", "true")
                if cur != bool(want):
                    b.perform(c["_el"], "AXPress")
                    b.sleep(0.3)
            else:
                raise RuntimeError(f"Unsupported control role {c['role']}")
        except Exception as e:
            ch["error"] = str(e)
        c2 = match_editor_param(controls(), key)
        ch["after"] = c2["value"] if c2 else None
        if c["role"] == "AXSlider" and c2 is not None:
            got = normalize_control_value(c2["value"], c2["min"], c2["max"])
            ch["after_normalized"] = got
            ch["ok"] = "error" not in ch and got is not None and abs(got - float(want)) <= 0.03
        elif c["role"] in ("AXCheckBox",):
            ch["ok"] = "error" not in ch and bool(ch["after"]) == bool(want)
        else:
            ch["ok"] = "error" not in ch and ch["after"] != ch["before"] or (
                "error" not in ch and pm.norm(str(want)) in pm.norm(str(ch["after"])))
        res["changes"][key] = ch
    res["verified"] = all(c.get("ok") for c in res["changes"].values())
    res["ok"] = res["verified"]
    return res


def list_session_player_styles(player: str | None = None) -> dict[str, Any]:
    """List Session Player types and the styles offered in the New Tracks dialog Details area, then cancel the dialog.

    Opens and cancels the New Tracks dialog; creates nothing. Not yet live-verified.
    """
    from . import file_ops as fo
    b, _ = fo._app()
    menu = fo.find_menu_bar_path(b, [["Track", "New Tracks"], ["Track", "New Tracks..."], ["Track", "New Tracks…"]])
    if menu is None:
        raise RuntimeError("Track > New Tracks... not found")
    fo.press_menu_bar_path(b, menu)
    dlg = fo._wait_dialog(b)
    if dlg is None:
        raise RuntimeError("New Tracks dialog did not appear")
    out: dict[str, Any] = {"live_verified": LIVE_VERIFIED}
    try:
        controls = _dialog_controls(b, dlg)
        out["players"] = [c["label"] for c in controls if c["role"] in ("AXButton", "AXRadioButton") and c["label"]]
        styles: dict[str, list[str]] = {}
        labels = [normalize_player_type(player)] if player else list(dict.fromkeys(PLAYER_TYPES.values()))
        for label in labels:
            btn = _find_control(controls, label, ("AXButton", "AXRadioButton", "AXCheckBox"))
            if btn is None:
                continue
            b.perform(btn["_el"], "AXPress")
            b.sleep(0.3)
            controls = _dialog_controls(b, dlg)
            det = _find_control(controls, "Details", ("AXDisclosureTriangle", "AXButton"))
            if det is not None and not bool(b.attr(det["_el"], "AXValue")):
                b.perform(det["_el"], "AXPress")
                b.sleep(0.3)
                controls = _dialog_controls(b, dlg)
            sp = _find_control(controls, "Style", ("AXPopUpButton", "AXMenuButton"))
            if sp is not None:
                info = pm.read_popup(b, sp["_el"])
                styles[label] = [it["path_str"] for it in info["items"]]
        out["styles"] = styles
    finally:
        fo._cancel_dialog(b, dlg)
    out["dialog_cancelled"] = fo._wait_dialog(b, timeout=0.5) is None
    return out
