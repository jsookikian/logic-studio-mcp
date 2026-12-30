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


def _get_edit_undo_redo(app_el: Any) -> tuple[Any, Any]:
    mb = _attr(app_el, "AXMenuBar")
    edit_mbi = [m for m in _children(mb) if _attr(m, "AXTitle") == _L("Edit")][0]
    items = _children(_children(edit_mbi)[0])
    return items[0], items[1]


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
    if not enabled:
        return {"performed": False, "reason": title, "status": get_undo_status()}
    _press(undo_mi)
    time.sleep(0.25)
    return {"performed": True, "undone": title, "status": get_undo_status()}


def redo() -> dict[str, Any]:
    """Trigger Edit > Redo via menu bar AX (zero keystrokes) and return what was redone + updated stack."""
    _, app_el = _get_logic_app(activate=True)
    _, redo_mi = _get_edit_undo_redo(app_el)
    title = str(_attr(redo_mi, "AXTitle") or "")
    enabled = bool(_attr(redo_mi, "AXEnabled"))
    if not enabled:
        return {"performed": False, "reason": title, "status": get_undo_status()}
    _press(redo_mi)
    time.sleep(0.25)
    return {"performed": True, "redone": title, "status": get_undo_status()}

