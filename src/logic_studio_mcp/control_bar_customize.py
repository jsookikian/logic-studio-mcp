"""Reveal hidden Logic Pro control-bar elements through Customize Control Bar and Display."""
from __future__ import annotations

from typing import Any, Sequence

from . import popup_menu as pm
from . import project_ui as ui
from .locale_strings import ui as _L


def _panels(b: Any) -> list[Any]:
    mw = ui.main_window(b)
    out = []
    for w in b.windows():
        for c in b.children(w):
            r = b.role(c)
            if r in ("AXSheet", "AXPopover") and not ui.contains(out, c):
                out.append(c)
            elif r == "AXGroup" and ui.norm(b.attr(c, "AXDescription")) == "control bar":
                for gc in b.children(c):
                    if b.role(gc) in ("AXSheet", "AXPopover") and not ui.contains(out, gc):
                        out.append(gc)
        if not ui.same(w, mw) and " - tracks" not in ui.norm(b.title(w)):
            out.append(w)
    return out


def find_panel(b: Any) -> Any | None:
    for w in _panels(b):
        nodes = ui.walk(b, w, depth=10, budget=1500)
        if (ui.find_control(b, nodes, (_L("Locators or Punch Locators"),), roles=("AXCheckBox",)) is not None
                and ui.find_control(b, nodes, (_L("Count In"), _L("Count-in")), roles=("AXCheckBox",)) is not None):
            return w
    return None


def _press_customize(b: Any, menu: Any) -> bool:
    wanted = {ui.norm(_L("Customize Control Bar and Display…")), ui.norm(_L("Customize Control Bar"))}
    for it in b.children(menu):
        if b.role(it) == "AXMenuItem" and ui.norm(b.title(it)) in wanted:
            if b.attr(it, "AXEnabled") is False:
                return False
            b.perform(it, "AXPress", timeout=1.0)
            return True
    return False


def _open_panel(b: Any, bar: Any, display: Any) -> Any:
    opened = False
    try:
        ui.press_menu(b, [["View", _L("Customize Control Bar and Display…")], ["View", "Customize Control Bar and Display..."]])
        if ui.wait_for(b, lambda: find_panel(b), 1.5) is not None:
            opened = True
    except Exception:
        pass
    if not opened and display is not None:
        menu = None
        try:
            menu, _ = pm.open_popup(b, display, allow_click=False)
            opened = _press_customize(b, menu)
        except pm.PopupMenuError:
            pass
        finally:
            if menu is not None and not opened:
                pm.close_menus(b, [menu])
    if not opened:
        # AXShowMenu is the accessibility equivalent of the control bar's shortcut menu.
        candidates = [bar] + b.children(bar)
        for el in candidates:
            if b.role(el) == "AXMenu" or "AXShowMenu" not in (b.actions(el) or []):
                continue
            if display is not None and ui.same(el, display):
                continue
            b.perform(el, "AXShowMenu", timeout=0.5)
            menu = pm._menu_under_control(b, el)
            if menu is None:
                ms = pm.find_open_menus(b, timeout=0.3)
                menu = ms[-1] if ms else None
            if menu is not None:
                try:
                    opened = _press_customize(b, menu)
                finally:
                    if not opened:
                        pm.close_menus(b, [menu])
            if opened:
                break
    if not opened:
        raise RuntimeError("Could not open Customize Control Bar and Display through the LCD Display Mode menu "
                           "or the control bar shortcut menu")
    panel = ui.wait_for(b, lambda: find_panel(b), 2.0)
    if panel is None:
        raise RuntimeError("Customize Control Bar and Display window did not appear")
    return panel


def _close_panel(b: Any, panel: Any) -> None:
    nodes = ui.walk(b, panel, depth=10, budget=1500)
    done = ui.find_control(b, nodes, ("Done", "OK", "Close"), roles=("AXButton",))
    if done is None:
        done = b.attr(panel, "AXCloseButton")
    if done is not None:
        b.perform(done, "AXPress", timeout=1.0)
    elif b.role(panel) == "AXPopover":
        try:
            b.perform(panel, "AXCancel", timeout=1.0)
        except Exception:
            pass
    else:
        raise RuntimeError("Could not close Customize Control Bar and Display: no Done or Close control")

    def closed() -> bool:
        return not ui.contains(_panels(b), panel)

    if not ui.wait_for(b, closed, 2.0):
        raise RuntimeError("Customize Control Bar and Display window remained open")


def set_visible(b: Any, bar: Any, display: Any, names: Sequence[Sequence[str]],
                visible: bool = True) -> list[str]:
    """Set customization checkboxes and return the labels whose values were changed."""
    panel = find_panel(b)
    owned = panel is None
    if panel is None:
        panel = _open_panel(b, bar, display)
    changed: list[str] = []
    try:
        nodes = ui.walk(b, panel, depth=10, budget=1500)
        targets = []
        for aliases in names:
            c = ui.find_control(b, nodes, aliases, roles=("AXCheckBox",))
            if c is None:
                raise RuntimeError(f"Customize Control Bar and Display has no checkbox for {aliases[0]!r}")
            value = ui.bool_value(b.attr(c, "AXValue"))
            if value is None:
                raise RuntimeError(f"Could not read the control-bar visibility checkbox {aliases[0]!r}")
            targets.append((aliases[0], c, value))
        for name, c, value in targets:
            if value != visible:
                ui.press(b, c)
                if ui.bool_value(b.attr(c, "AXValue")) != visible:
                    raise RuntimeError(f"Control-bar visibility checkbox {name!r} did not change")
                changed.append(name)
    finally:
        if owned:
            _close_panel(b, panel)
    return changed
