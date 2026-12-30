"""Zero-keystroke Logic Pro 11.2.2 Multi-Tune Marker List & Navigation via PyObjC AX."""
from __future__ import annotations

from .locale_strings import ui as _L, read_ax as _locale_ax

import re
import time
from typing import Any

import ApplicationServices as AS

from .plugins import _get_logic_app
from .regions import get_playhead, set_playhead

POS_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")


def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    return int(AS.AXUIElementPerformAction(el, "AXPress"))


def _find_table(el: Any, max_depth: int = 6, _d: int = 0) -> Any | None:
    if _attr(el, "AXRole") == "AXTable":
        return el
    if _d >= max_depth:
        return None
    for ch in _children(el):
        r = _find_table(ch, max_depth, _d + 1)
        if r is not None:
            return r
    return None


def list_markers() -> dict[str, Any]:
    """Read all markers (index, name, bar/beat/div/tick position, length) via Navigate > Open Marker List (zero keystrokes)."""
    _, app_el = _get_logic_app(activate=True)
    was_open = any(_L("marker") in (str(_attr(w, "AXTitle") or "")).lower() for w in list(_attr(app_el, "AXWindows") or []))

    if not was_open:
        mb = _attr(app_el, "AXMenuBar")
        nav_mbi = [m for m in _children(mb) if _attr(m, "AXTitle") == _L("Navigate")][0]
        open_ml = [m for m in _children(_children(nav_mbi)[0]) if _attr(m, "AXTitle") == _L("Open Marker List")][0]
        _press(open_ml)
        time.sleep(0.4)

    ml_win = next(
        (w for w in list(_attr(app_el, "AXWindows") or []) if _L("marker") in (str(_attr(w, "AXTitle") or "")).lower()),
        None,
    )
    if ml_win is None:
        raise RuntimeError("Marker List window did not open")

    markers: list[dict[str, Any]] = []
    try:
        tbl = _find_table(ml_win)
        if tbl is not None:
            for row in _children(tbl):
                if _attr(row, "AXRole") != "AXRow":
                    continue
                pos_str = None
                len_str = None
                texts: list[str] = []

                def grab(e: Any, d: int = 0) -> None:
                    nonlocal pos_str, len_str
                    r = _attr(e, "AXRole") or ""
                    if r == "AXGroup":
                        desc = str(_attr(e, "AXDescription") or "").strip()
                        if POS_RE.match(desc):
                            if pos_str is None:
                                pos_str = desc
                            elif len_str is None:
                                len_str = desc
                    elif r == "AXCell":
                        desc = str(_attr(e, "AXDescription") or "").strip()
                        if desc and not POS_RE.match(desc):
                            texts.append(desc)
                    elif r in ("AXStaticText", "AXTextField"):
                        v = str(_attr(e, "AXValue") or "").strip()
                        if v:
                            texts.append(v)
                    if d < 3:
                        for k in _children(e):
                            grab(k, d + 1)

                grab(row)
                if pos_str is None:
                    continue
                m = POS_RE.match(pos_str)
                assert m is not None
                idx = len(markers) + 1
                name = texts[0] if texts else f"Marker {idx}"
                markers.append(
                    {
                        "index": idx,
                        "name": name,
                        "bar": int(m.group(1)),
                        "beat": int(m.group(2)),
                        "div": int(m.group(3)),
                        "tick": int(m.group(4)),
                        "position": pos_str,
                        "length": len_str,
                    }
                )
    finally:
        if not was_open:
            cb = _attr(ml_win, "AXCloseButton")
            if cb is not None:
                _press(cb)
                time.sleep(0.15)
        try:
            from .plugins import ensure_tracks_window_main
            ensure_tracks_window_main(app_el, raise_if_needed=True)
        except Exception:
            pass

    return {"count": len(markers), "markers": markers}


def create_marker_at_playhead(name: str | None = None) -> dict[str, Any]:
    """Create a marker at the current playhead via Navigate > Create Marker (zero keystrokes)."""
    _, app_el = _get_logic_app(activate=True)
    ph = get_playhead()
    mb = _attr(app_el, "AXMenuBar")
    nav_mbi = [m for m in _children(mb) if _attr(m, "AXTitle") == _L("Navigate")][0]
    create_mi = [m for m in _children(_children(nav_mbi)[0]) if _attr(m, "AXTitle") == _L("Create Marker")][0]
    if not bool(_attr(create_mi, "AXEnabled")):
        return {"created": False, "reason": "Navigate > Create Marker is disabled", "playhead": ph["formatted"]}
    _press(create_mi)
    time.sleep(0.25)
    after = list_markers()
    return {
        "created": True,
        "playhead": ph["formatted"],
        "requested_name": name,
        "note": "Created via Navigate > Create Marker (Logic Marker List rows do not expose inline AXTextField for zero-keystroke rename)." if name else None,
        "marker_count": after["count"],
    }


def jump_to_marker(index_or_name: int | str) -> dict[str, Any]:
    """Jump playhead directly to a marker's bar/beat position by 1-based index or name."""
    ml = list_markers()
    markers = ml["markers"]
    if not markers:
        raise ValueError("Project has no markers")

    target = None
    if isinstance(index_or_name, int) or (isinstance(index_or_name, str) and index_or_name.strip().isdigit()):
        idx = int(index_or_name)
        target = next((m for m in markers if m["index"] == idx), None)
    else:
        q = str(index_or_name).strip().lower()
        target = next((m for m in markers if m["name"].lower() == q or q in m["name"].lower()), None)

    if target is None:
        raise ValueError(f"Marker {index_or_name!r} not found. Available: {[(m['index'], m['name'], m['position']) for m in markers]}")

    moved = set_playhead(target["bar"], target["beat"])
    return {
        "marker": target,
        "playhead": moved,
    }

