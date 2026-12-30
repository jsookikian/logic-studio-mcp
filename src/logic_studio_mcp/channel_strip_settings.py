"""Locate the Setting menu control on a specific channel strip.

The control is an AXButton described as 'setting' until a setting or Library patch
is applied; afterwards it displays that setting's name. On the Inspector strip it
sits directly above the EQ and input controls.
"""
from __future__ import annotations

import re
from typing import Any

from .locale_strings import ui as _L

_BUTTONS = ("AXButton", "AXPopUpButton", "AXMenuButton")
_LABELS = {
    "setting", "settings", "setting button", "settings button", "select setting",
    "select setting button", "channel strip setting", "channel strip settings",
    "channel strip setting button",
}
_PREFIX = re.compile(r"^(?:setting|settings|channel strip setting|current setting|patch or channel strip setting name)\s*[:,]\s*.+$")
_SIGNATURE = {
    "copy channel strip setting", "paste channel strip setting",
    "save channel strip setting as...", "reset channel strip",
    "next channel strip setting", "previous channel strip setting",
}


def _norm(v: Any) -> str:
    if not isinstance(v, str):
        return ""
    return re.sub(r"\s+", " ", v.replace("\u2026", "...").strip()).lower()


def _nodes(strip: Any) -> list[Any]:
    from .architecture import _attr, _children
    out = []
    queue = [(c, 1) for c in _children(strip)]
    while queue and len(out) < 250:
        el, depth = queue.pop(0)
        role = _attr(el, "AXRole")
        if role in ("AXMenu", "AXMenuItem"):
            continue
        out.append(el)
        if depth < 3 and role in ("AXGroup", "AXButton", "AXPopUpButton", "AXMenuButton", "AXUnknown", "AXLayoutItem"):
            queue.extend((c, depth + 1) for c in _children(el))
    return out


def labeled_control(strip: Any) -> Any | None:
    from .architecture import _attr, _children, _find_strip_child
    direct = _find_strip_child(strip, _L("setting"), "AXButton")
    if direct is not None:
        return direct
    labels = _LABELS | {_norm(_L("setting"))}
    nodes = _nodes(strip)
    for el in nodes:
        if _attr(el, "AXRole") not in _BUTTONS:
            continue
        values = [_norm(_attr(el, a)) for a in ("AXDescription", "AXTitle", "AXIdentifier")]
        if any(v in labels or _PREFIX.match(v) for v in values if v):
            return el
    # Some Logic versions group the control with its displayed text.
    for el in nodes:
        if _attr(el, "AXRole") != "AXGroup":
            continue
        if _norm(_attr(el, "AXDescription")) in labels:
            buttons = [c for c in _children(el) if _attr(c, "AXRole") in _BUTTONS]
            if len(buttons) == 1:
                return buttons[0]
            continue
        buttons = [c for c in _children(el) if _attr(c, "AXRole") in _BUTTONS]
        if len(buttons) == 1 and any(
            _attr(c, "AXRole") == "AXStaticText" and _norm(_attr(c, "AXValue")) in labels
            for c in _children(el)
        ):
            return buttons[0]
    return None


def positional_control(strip: Any) -> Any | None:
    """Find the full-width control directly above EQ (or the input) on this strip."""
    from .architecture import _attr, _children, _rect
    children = list(_children(strip))
    eq, inputs = [], []
    for ch in children:
        role = _attr(ch, "AXRole")
        if role == "AXMenu":
            continue
        labels = [_norm(_attr(ch, a)) for a in ("AXDescription", "AXTitle")]
        r = _rect(ch)
        if r is None or r[2] <= 0 or r[3] <= 0:
            continue
        if any(v in ("eq", "eq thumbnail") for v in labels):
            eq.append(r[1])
        elif any(
            v in ("input", "no input", "input / instrument") or v.startswith("input ")
            or v.startswith("input:")
            for v in labels
        ):
            inputs.append(r[1])
    anchors = eq or inputs
    if not anchors:
        return None
    top = min(anchors)
    sr = _rect(strip)
    candidates = []
    for ch in children:
        role = _attr(ch, "AXRole")
        target = ch
        if role == "AXGroup":
            kids = _children(ch)
            buttons = [c for c in kids if _attr(c, "AXRole") in _BUTTONS]
            # Plugin slots contain open/bypass controls; never treat them as settings.
            if len(buttons) != 1 or any(
                _norm(_attr(c, "AXDescription")) in ("open", "bypass", "automation") for c in kids
            ):
                continue
            target = buttons[0]
        elif role not in _BUTTONS:
            continue
        r = _rect(ch)
        if r is None or r[2] <= 0 or r[3] < 10 or r[1] + r[3] > top + 2:
            continue
        label = " ".join(_norm(_attr(c, a)) for c in (ch,) for a in ("AXDescription", "AXTitle"))
        if any(x in label for x in ("library indicator", "previous", "next channel strip", "audio plug-in", "midi plug-in", "send button")):
            continue
        if sr is not None and sr[2] > 0 and r[2] < sr[2] * 0.55:
            continue
        candidates.append((r[1], target))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    return candidates[-1][1]


def _names(strip: Any) -> set[str]:
    from .architecture import _attr, _children
    names = {_norm(_attr(strip, "AXDescription"))}
    for ch in _children(strip):
        if _attr(ch, "AXRole") == "AXTextField" and _norm(_attr(ch, "AXDescription")) == _norm(_L("name")):
            names.add(_norm(_attr(ch, "AXValue")))
    names.discard("")
    return names


def _alternates(app: Any, resolved: str) -> list[Any]:
    """Exact same-track strips in the Inspector, followed by the Mixer."""
    from . import architecture as a
    want = _norm(resolved)
    found = []

    def collect(root: Any) -> None:
        if root is None:
            return
        stack = [(root, 0)]
        seen = 0
        while stack and seen < 1500:
            el, depth = stack.pop()
            seen += 1
            if a._attr(el, "AXRole") == "AXLayoutItem":
                if want and want in _names(el):
                    found.append(el)
                continue
            if depth < 8:
                stack.extend((c, depth + 1) for c in reversed(list(a._children(el))))

    try:
        win = a._get_main_window(app)
        for ch in a._children(win):
            if a._attr(ch, "AXDescription") == _L("Inspector"):
                collect(ch)
    except Exception:
        pass
    try:
        mixer = a._get_mixer_layout_area(app)
        if mixer is not None:
            for ch in a._children(mixer):
                if a._attr(ch, "AXRole") == "AXLayoutItem" and want and want in _names(ch):
                    found.append(ch)
    except Exception:
        pass
    return found


def locate(track: str) -> tuple[Any, Any, str, bool]:
    """Return (app, control, resolved track, located_by_position)."""
    from . import architecture as a
    app, strip, resolved = a._get_strip_for_track(track)
    a._reject_master(resolved)
    direct = a._find_strip_child(strip, _L("setting"), "AXButton")

    # The shared Inspector lookup can return its first strip before the selected
    # track's strip appears. Never use that neighboring strip for these operations.
    names = _names(strip)
    actual = a._strip_name(strip)
    wrong = bool(names and _norm(resolved) not in names)
    alternates = None
    if direct is not None and not wrong:
        return app, direct, resolved, False

    alternates = _alternates(app, resolved)
    if wrong:
        if alternates:
            strips = alternates
        elif direct is not None:
            # Preserve the previous labeled-control behavior for Logic aliases.
            return app, direct, resolved, False
        else:
            raise RuntimeError(
                f"Inspector shows channel strip {actual!r}, not {resolved!r}; "
                f"'setting' button not found on channel strip for {resolved!r}"
            )
    else:
        found = labeled_control(strip)
        if found is not None:
            return app, found, resolved, False
        strips = [strip] + alternates

    for s in strips:
        a._reject_master(a._strip_name(s))
        found = labeled_control(s)
        if found is not None:
            return app, found, resolved, False
    for s in strips:
        found = positional_control(s)
        if found is not None:
            return app, found, resolved, True

    controls = []
    for s in strips[:2]:
        for ch in list(a._children(s))[:40]:
            role = a._attr(ch, "AXRole")
            if role in _BUTTONS or role == "AXGroup":
                controls.append((str(role), str(a._attr(ch, "AXDescription") or a._attr(ch, "AXTitle") or "")))
    raise RuntimeError(
        f"'setting' button not found on channel strip for {resolved!r}. "
        f"Controls on that strip: {controls}"
    )


def check_titles(titles: list[Any], resolved: str = "") -> None:
    normalized = {_norm(t) for t in titles}
    if not normalized & _SIGNATURE:
        where = f" for {resolved!r}" if resolved else ""
        raise RuntimeError(
            f"The control above the EQ/input{where} did not open the channel strip Setting menu. "
            f"Items: {[str(t) for t in titles[:20]]}"
        )


def backend(app: Any, control: Any, resolved: str, positional: bool) -> Any:
    from . import popup_menu as pm

    b = pm.AXBackend(app)
    if positional:
        def validate(menu: Any) -> None:
            titles = [b.attr(i, "AXTitle") for i in b.children(menu) if b.role(i) == "AXMenuItem"]
            try:
                check_titles(titles, resolved)
            except RuntimeError:
                pm.close_menus(b, [menu])
                raise
        b._popup_validator = (control, validate)
    return b


def open_for_save(track: str, b: Any, control: Any, resolved: str) -> tuple[Any, Any, Any]:
    """Open the Setting menu; if it failed, refresh the control and retry through Accessibility."""
    from . import popup_menu as pm
    try:
        menu, _ = pm.open_popup(b, control)
        return b, control, menu
    except pm.PopupMenuError as first:
        app, fresh, fresh_name, positional = locate(resolved)
        fresh_b = backend(app, fresh, fresh_name, positional)
        try:
            menu, _ = pm.open_popup(fresh_b, fresh, allow_click=False)
        except pm.PopupMenuError as second:
            raise pm.PopupMenuError(
                f"{first}; reopening the refreshed Setting control for {track!r} also failed: {second}"
            ) from second
        return fresh_b, fresh, menu
