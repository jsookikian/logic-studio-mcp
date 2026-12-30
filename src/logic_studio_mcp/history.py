"""Zero-keystroke Logic Pro 11.2.2 Undo / Redo status and execution via Edit menu bar AX."""
from __future__ import annotations

from .locale_strings import ui as _L, read_ax as _locale_ax

import time
from typing import Any

import ApplicationServices as AS

from .plugins import _get_logic_app


def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    return int(AS.AXUIElementPerformAction(el, "AXPress"))


def _norm(s: Any) -> str:
    return " ".join(str(s or "").strip().lower().split())


def _get_edit_menu_items(app_el: Any) -> list[Any]:
    mb = _attr(app_el, "AXMenuBar")
    edit_mbi = [m for m in _children(mb) if _attr(m, "AXTitle") == _L("Edit")][0]
    return _children(_children(edit_mbi)[0])


def _get_edit_undo_redo(app_el: Any) -> tuple[Any, Any]:
    items = _get_edit_menu_items(app_el)
    return items[0], items[1]


def _find_undo_history_window(app_el: Any) -> Any | None:
    wants = {_norm(_L("Undo History")), "undo history"}
    for w in list(_attr(app_el, "AXWindows") or []):
        title = _norm(_attr(w, "AXTitle"))
        if any(tok in title for tok in wants):
            return w
    return None


def _find_button(root: Any, label: str, max_depth: int = 6) -> Any | None:
    wants = {_norm(_L(label)), _norm(label)}
    stack: list[tuple[Any, int]] = [(root, 0)]
    while stack:
        el, depth = stack.pop()
        if _attr(el, "AXRole") == "AXButton":
            title = _norm(_attr(el, "AXTitle"))
            if title in wants:
                return el
        if depth < max_depth:
            for ch in reversed(_children(el)):
                stack.append((ch, depth + 1))
    return None


def _undo_redo_via_history_window(app_el: Any, action: str) -> bool:
    """Fallback when closed Edit menu has stale AXEnabled=False: use Edit > Undo History's live Undo/Redo button."""
    win = _find_undo_history_window(app_el)
    was_open = win is not None
    if win is None:
        items = _get_edit_menu_items(app_el)
        uh_wants = {_norm(_L("Undo History")), _norm(_L("Undo History...")), "undo history"}
        uh_mi = next(
            (mi for mi in items if any(tok in _norm(_attr(mi, "AXTitle")) for tok in uh_wants)),
            None,
        )
        if uh_mi is None:
            return False
        _press(uh_mi)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            win = _find_undo_history_window(app_el)
            if win is not None:
                break
            time.sleep(0.05)
        if win is None:
            return False

    try:
        btn = _find_button(win, action)
        if btn is None or not bool(_attr(btn, "AXEnabled")):
            return False
        _press(btn)
        time.sleep(0.15)
        return True
    finally:
        if not was_open and win is not None:
            cb = _attr(win, "AXCloseButton")
            if cb is not None:
                _press(cb)
                close_deadline = time.monotonic() + 0.5
                while time.monotonic() < close_deadline:
                    if _find_undo_history_window(app_el) is None:
                        break
                    time.sleep(0.04)


def get_undo_status() -> dict[str, Any]:
    """Read live Edit > Undo and Edit > Redo menu titles and enabled states via menu bar AX."""
    _, app_el = _get_logic_app(activate=False)
    undo_mi, redo_mi = _get_edit_undo_redo(app_el)
    return {
        "undo_title": str(_attr(undo_mi, "AXTitle") or ""),
        "can_undo": bool(_attr(undo_mi, "AXEnabled")),
        "redo_title": str(_attr(redo_mi, "AXTitle") or ""),
        "can_redo": bool(_attr(redo_mi, "AXEnabled")),
    }


def undo() -> dict[str, Any]:
    """Trigger Edit > Undo via menu bar AX (zero keystrokes) and return what was undone + updated stack."""
    _, app_el = _get_logic_app(activate=True)
    undo_mi, _ = _get_edit_undo_redo(app_el)
    title = str(_attr(undo_mi, "AXTitle") or "")
    enabled = bool(_attr(undo_mi, "AXEnabled"))
    if enabled:
        _press(undo_mi)
        time.sleep(0.25)
        return {"performed": True, "undone": title, "status": get_undo_status()}
    if _undo_redo_via_history_window(app_el, "Undo"):
        return {
            "performed": True,
            "undone": title or _L("Undo"),
            "method": "undo_history_button",
            "status": get_undo_status(),
        }
    return {"performed": False, "reason": title, "method": "undo_history_button", "status": get_undo_status()}


def redo() -> dict[str, Any]:
    """Trigger Edit > Redo via menu bar AX (zero keystrokes) and return what was redone + updated stack."""
    _, app_el = _get_logic_app(activate=True)
    _, redo_mi = _get_edit_undo_redo(app_el)
    title = str(_attr(redo_mi, "AXTitle") or "")
    enabled = bool(_attr(redo_mi, "AXEnabled"))
    if enabled:
        _press(redo_mi)
        time.sleep(0.25)
        return {"performed": True, "redone": title, "status": get_undo_status()}
    if _undo_redo_via_history_window(app_el, "Redo"):
        return {
            "performed": True,
            "redone": title or _L("Redo"),
            "method": "undo_history_button",
            "status": get_undo_status(),
        }
    return {"performed": False, "reason": title, "method": "undo_history_button", "status": get_undo_status()}
