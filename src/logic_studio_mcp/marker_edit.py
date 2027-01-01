"""Marker management on top of markers.list_markers (zero keystrokes; AX menus and AXValue only).

NOT YET LIVE-VERIFIED. Rename/move/resize/delete rely on Marker List cell editing and Logic menu
items whose exact AX behaviour has not been checked against a running Logic Pro.
No System Events keystrokes are used anywhere here.
"""
from __future__ import annotations

from .locale_strings import ui as _L

import time
from typing import Any

from . import markers as markers_mod

LIVE_VERIFIED = False


# ---------------------------------------------------------------------------
# Pure logic (unit-tested)
# ---------------------------------------------------------------------------

def resolve_marker(markers: list[dict[str, Any]], index_or_name: int | str) -> dict[str, Any]:
    """Resolve a 1-based index or a name (exact, case-insensitive, then unique substring)."""
    if isinstance(index_or_name, bool):
        raise ValueError("marker reference must be an index or a name")
    if isinstance(index_or_name, int) or (isinstance(index_or_name, str) and index_or_name.strip().isdigit()):
        idx = int(index_or_name)
        m = next((m for m in markers if m["index"] == idx), None)
        if m is None:
            raise ValueError(f"Marker index {idx} not found. Have {len(markers)} markers.")
        return m
    q = str(index_or_name).strip().lower()
    exact = [m for m in markers if str(m["name"]).strip().lower() == q]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValueError(f"Marker name {index_or_name!r} is ambiguous: indices {[m['index'] for m in exact]}. Use the index.")
    part = [m for m in markers if q and q in str(m["name"]).lower()]
    if len(part) == 1:
        return part[0]
    if len(part) > 1:
        raise ValueError(f"Marker name {index_or_name!r} matches several: {[(m['index'], m['name']) for m in part]}. Use the index.")
    raise ValueError(f"Marker {index_or_name!r} not found. Available: {[(m['index'], m['name']) for m in markers]}")


def select_markers_for_delete(
    markers: list[dict[str, Any]],
    indices_or_names: list[int | str] | None = None,
    start_bar: int | None = None,
    end_bar: int | None = None,
) -> list[dict[str, Any]]:
    """Return markers selected by explicit refs and/or an inclusive bar range [start_bar, end_bar]."""
    if not indices_or_names and start_bar is None and end_bar is None:
        raise ValueError("Give indices_or_names and/or start_bar/end_bar; refusing to select all markers implicitly.")
    chosen: dict[int, dict[str, Any]] = {}
    for ref in indices_or_names or []:
        m = resolve_marker(markers, ref)
        chosen[m["index"]] = m
    if start_bar is not None or end_bar is not None:
        lo = start_bar if start_bar is not None else -10**9
        hi = end_bar if end_bar is not None else 10**9
        if lo > hi:
            raise ValueError("start_bar must be <= end_bar")
        for m in markers:
            if lo <= int(m["bar"]) <= hi:
                chosen[m["index"]] = m
    return [chosen[k] for k in sorted(chosen)]


def plan_bulk_create(markers: list[dict[str, Any]], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize [{bar, beat?, name?}] and flag items that already exist at the same bar."""
    plan = []
    existing_bars = {int(m["bar"]) for m in markers}
    seen: set[int] = set()
    for it in items:
        if "bar" not in it:
            raise ValueError(f"Marker item missing 'bar': {it}")
        bar = int(round(float(it["bar"])))
        if bar < 1:
            raise ValueError(f"bar must be >= 1, got {bar}")
        beat = int(it.get("beat", 1) or 1)
        entry = {"bar": bar, "beat": beat, "name": it.get("name")}
        if bar in existing_bars:
            entry["skip"] = "a marker already exists at this bar"
        elif bar in seen:
            entry["skip"] = "duplicate bar in request"
        seen.add(bar)
        plan.append(entry)
    return plan


def items_from_track_mapping(tm: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert track_mapping output takes into [{bar, name}] marker items."""
    items = []
    for t in tm.get("takes") or []:
        bar = t.get("active_start_bar", t.get("start_bar"))
        if bar is None:
            continue
        tk = t.get("take")
        name = f"Take {tk}" if tk is not None else t.get("region_name")
        items.append({"bar": int(round(float(bar))), "name": name})
    return items


# ---------------------------------------------------------------------------
# AX helpers
# ---------------------------------------------------------------------------

def _open_marker_list(app_el: Any) -> tuple[Any, bool]:
    from .markers import _attr, _children, _press

    win = next((w for w in list(_attr(app_el, "AXWindows") or []) if _L("marker") in str(_attr(w, "AXTitle") or "").lower()), None)
    if win is not None:
        return win, True
    mb = _attr(app_el, "AXMenuBar")
    nav = next(m for m in _children(mb) if _attr(m, "AXTitle") == _L("Navigate"))
    item = next(m for m in _children(_children(nav)[0]) if _attr(m, "AXTitle") == _L("Open Marker List"))
    _press(item)
    time.sleep(0.4)
    win = next((w for w in list(_attr(app_el, "AXWindows") or []) if _L("marker") in str(_attr(w, "AXTitle") or "").lower()), None)
    if win is None:
        raise RuntimeError("Marker List window did not open")
    return win, False


def _close_if_needed(win: Any, was_open: bool, app_el: Any | None = None) -> None:
    from .markers import _attr, _press

    if not was_open:
        cb = _attr(win, "AXCloseButton")
        if cb is not None:
            _press(cb)
            time.sleep(0.15)
    try:
        from .plugins import _get_logic_app, ensure_tracks_window_main
        if app_el is None:
            _, app_el = _get_logic_app(activate=False)
        ensure_tracks_window_main(app_el, raise_if_needed=True)
    except Exception:
        pass


def _rows(win: Any) -> list[Any]:
    from .markers import _attr, _children, _find_table

    tbl = _find_table(win)
    if tbl is None:
        return []
    return [r for r in _children(tbl) if _attr(r, "AXRole") == "AXRow"]


def _descendants(el: Any, depth: int = 4) -> list[Any]:
    from .markers import _children

    out = [el]
    if depth <= 0:
        return out
    for c in _children(el):
        out.extend(_descendants(c, depth - 1))
    return out


def _select_row(win: Any, index: int) -> Any:
    import ApplicationServices as AS
    from .markers import _find_table

    rows = _rows(win)
    if not 1 <= index <= len(rows):
        raise RuntimeError(f"Marker row {index} not found in Marker List ({len(rows)} rows)")
    row = rows[index - 1]
    tbl = _find_table(win)
    if tbl is not None:
        AS.AXUIElementSetAttributeValue(tbl, "AXSelectedRows", [row])
        AS.AXUIElementSetAttributeValue(tbl, "AXSelectedChildren", [row])
    AS.AXUIElementSetAttributeValue(row, "AXSelected", True)
    time.sleep(0.15)
    return row


def _set_cell_text(row: Any, predicate: Any, value: str) -> bool:
    """Try to set a cell's text through AXValue (directly or after focusing). Returns True if written."""
    import ApplicationServices as AS
    from .markers import _attr

    for e in _descendants(row):
        if predicate(e):
            err = AS.AXUIElementSetAttributeValue(e, "AXValue", value)
            time.sleep(0.2)
            if err == 0:
                return True
            # Some cells only become editable text fields after AXPress / AXConfirm.
            try:
                AS.AXUIElementPerformAction(e, "AXPress")
                time.sleep(0.2)
                for f in _descendants(row):
                    if _attr(f, "AXRole") == "AXTextField":
                        if AS.AXUIElementSetAttributeValue(f, "AXValue", value) == 0:
                            AS.AXUIElementPerformAction(f, "AXConfirm")
                            time.sleep(0.2)
                            return True
            except Exception:
                pass
    return False


def _menu_item(app_el: Any, path: list[str]) -> Any | None:
    from .markers import _attr, _children

    def norm(s: Any) -> str:
        return str(s or "").replace("\u2026", "...").strip().lower()

    level = _children(_attr(app_el, "AXMenuBar"))
    item = None
    for i, title in enumerate(path):
        item = next((m for m in level if norm(_attr(m, "AXTitle")) == norm(title)), None)
        if item is None:
            item = next((m for m in level if norm(_attr(m, "AXTitle")).startswith(norm(title))), None)
        if item is None:
            return None
        if i < len(path) - 1:
            subs = _children(item)
            level = _children(subs[0]) if subs else []
    return item


def _press_first_menu(app_el: Any, paths: list[list[str]]) -> str | None:
    from .markers import _attr, _press

    for p in paths:
        it = _menu_item(app_el, p)
        if it is not None and bool(_attr(it, "AXEnabled")):
            _press(it)
            time.sleep(0.3)
            return " > ".join(p)
    return None


def _snapshot(win: Any | None = None) -> list[dict[str, Any]]:
    if win is not None:
        return markers_mod.read_markers_from_window(win)
    return list(markers_mod.list_markers().get("markers") or [])


def _find_at(markers: list[dict[str, Any]], bar: int, beat: int) -> dict[str, Any] | None:
    return next((m for m in markers if int(m["bar"]) == bar and int(m["beat"]) == beat), None)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def _pos(m: dict[str, Any]) -> tuple[int, int, int, int]:
    return (int(m["bar"]), int(m.get("beat", 1)), int(m.get("div", 1)), int(m.get("tick", 1)))


def marker_changes(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare two marker snapshots by timeline position."""
    a = {_pos(m): str(m.get("name", "")) for m in before}
    b = {_pos(m): str(m.get("name", "")) for m in after}
    changes = []
    for p in sorted(set(a) | set(b)):
        if p not in a or p not in b or a[p].strip() != b[p].strip():
            changes.append({"bar": p[0], "beat": p[1], "before": a.get(p), "after": b.get(p)})
    return changes


def _row_position(row: Any) -> tuple[int, int, int, int] | None:
    from .markers import POS_RE, _attr, _children

    def walk(e: Any, depth: int) -> tuple[int, int, int, int] | None:
        if _attr(e, "AXRole") == "AXGroup":
            m = POS_RE.match(str(_attr(e, "AXDescription") or ""))
            if m:
                return tuple(int(m.group(i)) for i in range(1, 5))  # type: ignore[return-value]
        if depth < 3:
            for c in _children(e):
                found = walk(c, depth + 1)
                if found is not None:
                    return found
        return None

    return walk(row, 0)


def _select_position(win: Any, target: dict[str, Any]) -> Any:
    """Select the Marker List row whose own position is the requested marker's position."""
    import ApplicationServices as AS
    from .markers import _find_table

    want = _pos(target)
    rows = [r for r in _rows(win) if _row_position(r) == want]
    if len(rows) != 1:
        raise RuntimeError(f"Expected one Marker List row at bar {want[0]} beat {want[1]}, found {len(rows)}")
    row = rows[0]
    tbl = _find_table(win)
    if tbl is not None:
        AS.AXUIElementSetAttributeValue(tbl, "AXSelectedRows", [row])
    AS.AXUIElementSetAttributeValue(row, "AXSelected", True)
    return row


def _wait_for(check: Any, timeout: float = 1.5, interval: float = 0.05) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(interval)


def _editor_controls(win: Any) -> tuple[Any, Any]:
    from .markers import _attr, _children

    # Skip the table itself: editor controls sit beside it (Logic 11 uses AXButton/AXTextArea;
    # Logic 13 may use AXCheckBox for Edit or AXTextField / deeper AXScrollArea for the editor).
    found: dict[str, Any] = {}

    def _is_edit_btn(e: Any, role: str) -> bool:
        if role not in ("AXButton", "AXCheckBox"):
            return False
        t = str(_attr(e, "AXTitle") or _attr(e, "AXDescription") or "").strip()
        return t in (_L("Edit"), "Edit", "Edit Marker Text")

    def walk(e: Any, depth: int) -> None:
        role = str(_attr(e, "AXRole") or "")
        if role == "AXTable":
            return
        if _is_edit_btn(e, role):
            found.setdefault("edit", e)
        elif role == "AXTextArea":
            found["text"] = e
        elif role == "AXTextField" and "text" not in found:
            found["text"] = e
        if depth < 9:
            for c in _children(e):
                walk(c, depth + 1)

    walk(win, 0)
    if "edit" not in found or "text" not in found:
        for n in _descendants(win, 9):
            role = str(_attr(n, "AXRole") or "")
            if _is_edit_btn(n, role):
                found.setdefault("edit", n)
            elif role == "AXTextArea" and "text" not in found:
                found["text"] = n
    return found.get("edit"), found.get("text")


def _editor_text_matches(text: Any, name: str) -> bool:
    t = str(text or "").strip()
    n = str(name).strip()
    if t == n:
        return True
    # Logic exposes unnamed markers as a numbered placeholder in the text editor.
    import re
    return t == "Marker ##" and re.fullmatch(r"Marker \d+", n) is not None


def rename_marker(index_or_name: int | str | None, new_name: str, bar: int | None = None,
                  beat: int = 1) -> dict[str, Any]:
    """Rename a marker. With bar, address the marker at that bar; otherwise use index or name.

    Logic's Marker List text editor follows the playhead, not only the selected row.
    Move the playhead to the marker, confirm the editor shows that marker's name,
    write the new name, and verify the result by position.
    """
    import ApplicationServices as AS
    from .markers import _attr, _find_table
    from .plugins import _get_logic_app
    from .regions import get_playhead, set_playhead

    want = str(new_name).strip()
    if not want:
        raise ValueError("new_name is required")
    _, app_el = _get_logic_app(activate=True)
    win, was_open = _open_marker_list(app_el)
    wrote = False
    editing = False
    edit_btn = None
    failure = None
    original_playhead = None
    target: dict[str, Any] | None = None
    before: list[dict[str, Any]] = []
    after: list[dict[str, Any]] = []
    try:
        before = _snapshot(win)
        if bar is not None:
            matches = [m for m in before if int(m["bar"]) == int(bar) and int(m["beat"]) == int(beat)]
            if len(matches) != 1:
                raise ValueError(f"Expected one marker at bar {bar} beat {beat}, found {len(matches)}")
            target = matches[0]
        else:
            if index_or_name is None:
                raise ValueError("Give a marker index, name, or bar")
            target = resolve_marker(before, index_or_name)
        position = _pos(target)

        if str(target["name"]).strip() == want:
            after = _snapshot(win)
        else:
            original_playhead = get_playhead()
            current = original_playhead
            at_target = (int(current["bar"]), int(current["beat"]), int(current.get("div", 1)),
                         int(current.get("tick", 1))) == position
            if not at_target:
                moved = set_playhead(int(target["bar"]), int(target["beat"]))
                if not moved.get("verified"):
                    failure = f"Playhead did not move to bar {target['bar']} beat {target['beat']}; marker not renamed"
            if int(target.get("div", 1)) != 1 or int(target.get("tick", 1)) != 1:
                failure = "Marker is not on a beat boundary; cannot position the marker editor exactly"
            win, _ = _open_marker_list(app_el)
            AS.AXUIElementPerformAction(win, "AXRaise")
            AS.AXUIElementSetAttributeValue(win, "AXMain", True)

            if failure is None:
                row = _select_position(win, target)
                edit_btn, ta = _editor_controls(win)
                if edit_btn is not None and ta is None:
                    # On Logic 13 the text editor may appear only once Edit is toggled on.
                    AS.AXUIElementPerformAction(edit_btn, "AXPress")
                    time.sleep(0.25)
                    _, ta = _editor_controls(win)
                    if ta is not None:
                        AS.AXUIElementPerformAction(edit_btn, "AXPress")
                        time.sleep(0.15)
                if edit_btn is None or ta is None:
                    # Fallback: try an editable AXTextField directly inside the selected Marker List row.
                    row_tf = next(
                        (n for n in _descendants(row, 4) if _attr(n, "AXRole") == "AXTextField"),
                        None,
                    )
                    if row_tf is not None:
                        AS.AXUIElementSetAttributeValue(row_tf, "AXFocused", True)
                        err_v = AS.AXUIElementSetAttributeValue(row_tf, "AXValue", want)
                        if err_v == 0:
                            wrote = True
                        else:
                            failure = f"Marker List text editor not found and in-row edit failed (AX error {err_v})"
                    else:
                        failure = "Marker List text editor was not found; marker not renamed"
                else:
                    old_name = str(target["name"]).strip()

                    def editor_ready() -> bool:
                        _, area = _editor_controls(win)
                        return area is not None and _editor_text_matches(_attr(area, "AXValue"), old_name)

                    def selection_ok() -> bool:
                        tbl = _find_table(win)
                        selected = list(_attr(tbl, "AXSelectedRows") or []) if tbl is not None else []
                        return len(selected) == 1 and _row_position(selected[0]) == position

                    _wait_for(editor_ready, timeout=0.6)
                    # The editor may refresh only when editing begins; open it and check again.
                    AS.AXUIElementPerformAction(edit_btn, "AXPress")
                    editing = True
                    ready = _wait_for(lambda: editor_ready() and selection_ok(), timeout=1.2)
                    _, ta = _editor_controls(win)
                    if not ready:
                        shown = None if ta is None else str(_attr(ta, "AXValue") or "")
                        failure = (f"Marker editor does not match the marker at bar {target['bar']} "
                                   f"(expected {old_name!r}, editor shows {shown!r}); marker not renamed")
                    else:
                        AS.AXUIElementSetAttributeValue(ta, "AXFocused", True)
                        err_v = AS.AXUIElementSetAttributeValue(ta, "AXValue", want)
                        if err_v == 0:
                            wrote = True
                        else:
                            failure = f"Could not write the marker name (AX error {err_v})"
                    AS.AXUIElementPerformAction(edit_btn, "AXPress")
                    editing = False

            def changed_or_wrong() -> bool:
                snap = _snapshot(win)
                cur = next((m for m in snap if _pos(m) == position), None)
                other_changes = [c for c in marker_changes(before, snap)
                                 if (c["bar"], c["beat"]) != (position[0], position[1])]
                return bool(other_changes or (cur is not None and str(cur["name"]).strip() == want))

            if wrote:
                _wait_for(changed_or_wrong, timeout=1.5)
            after = _snapshot(win)
    finally:
        if editing and edit_btn is not None:
            try:
                AS.AXUIElementPerformAction(edit_btn, "AXPress")
            except Exception:
                pass
        _close_if_needed(win, was_open, app_el)
        if original_playhead is not None and target is not None:
            try:
                op = original_playhead
                if (int(op["bar"]), int(op["beat"])) != (int(target["bar"]), int(target["beat"])):
                    set_playhead(int(op["bar"]), int(op["beat"]))
            except Exception:
                pass

    assert target is not None
    # Independent fresh read after closing/restoring focus catches edits lost on close.
    after = _snapshot()
    changes = marker_changes(before, after)
    cur = next((m for m in after if _pos(m) == _pos(target)), None)
    unexpected = [c for c in changes if (c["bar"], c["beat"]) != (int(target["bar"]), int(target["beat"]))]
    ok = cur is not None and str(cur["name"]).strip() == want and not unexpected and failure is None
    from . import log as _log_d
    _log_d.decision(
        "marker.rename",
        f"rename marker at bar {target['bar']} -> {want!r} ok={ok} via playhead+AXTextArea",
        route="ax",
        expected=want,
        observed=None if cur is None else cur["name"],
    )
    return {
        "ok": ok,
        "verified": ok,
        "live_verified": ok,
        "ax_write_attempted_ok": wrote,
        "method": "marker_list_ax_textarea",
        "before": target,
        "after": cur,
        "changes": changes,
        "unexpected_changes": unexpected,
        "markers": after,
        "note": None if ok else (failure or "Marker read-back by position did not confirm the requested rename."),
    }


def create_marker(bar: int, beat: int = 1, name: str | None = None, length_bars: int | None = None) -> dict[str, Any]:
    """Create a marker at an explicit bar/beat: move the playhead (Go To Position), Navigate > Create Marker, then rename/resize."""
    from .regions import set_playhead

    bar = int(bar)
    beat = int(beat)
    if bar < 1 or beat < 1:
        raise ValueError("bar and beat must be >= 1")
    from .plugins import _get_logic_app
    _, app_el = _get_logic_app(activate=True)
    win, was_open = _open_marker_list(app_el)
    try:
        before = _snapshot(win)
        if _find_at(before, bar, beat) is not None:
            return {"ok": False, "created": False, "reason": f"A marker already exists at {bar} {beat}", "markers": before}
        moved = set_playhead(bar, beat)
        if not moved.get("verified"):
            return {"ok": False, "created": False, "reason": "Playhead did not reach the requested position; no marker created",
                    "playhead": moved, "markers": _snapshot()}
        created = markers_mod.create_marker_at_playhead()
        new = _wait_for(lambda: _find_at(_snapshot(), bar, beat), timeout=1.5)
        out: dict[str, Any] = {"live_verified": LIVE_VERIFIED, "playhead": moved, "create": created, "marker": new or None}
        if new and name:
            out["rename"] = rename_marker(None, name, bar=bar, beat=beat)
        if new and length_bars is not None:
            mid = _snapshot()
            current = _find_at(mid, bar, beat)
            if current is not None:
                out["resize"] = edit_marker(current["index"], new_length=length_bars)
        after = _snapshot()
        final = _find_at(after, bar, beat)
        out["marker"] = final
        out["markers"] = after
        out["created"] = final is not None
        out["ok"] = final is not None and (not name or str(final["name"]).strip() == str(name).strip())
        if length_bars is not None and not out.get("resize", {}).get("ok"):
            out["ok"] = False
        if final is not None and out.get("rename", {}).get("unexpected_changes"):
            out["ok"] = False
        return out
    finally:
        try:
            w2 = next((w for w in list(markers_mod._attr(app_el, "AXWindows") or [])
                       if _L("marker") in str(markers_mod._attr(w, "AXTitle") or "").lower()), None)
            if w2 is not None:
                _close_if_needed(w2, was_open, app_el)
        except Exception:
            pass


def edit_marker(
    index_or_name: int | str,
    new_bar: int | None = None,
    new_beat: int | None = None,
    new_length: int | None = None,
    new_name: str | None = None,
) -> dict[str, Any]:
    """Move (new_bar/new_beat), resize (new_length in bars) and/or rename a marker via Marker List cells. NOT YET LIVE-VERIFIED."""
    from .markers import POS_RE, _attr
    from .plugins import _get_logic_app

    if new_bar is None and new_beat is None and new_length is None and new_name is None:
        raise ValueError("Nothing to change: pass new_bar, new_beat, new_length or new_name")
    _, _em_app = _get_logic_app(activate=True)
    _em_win, _em_was = _open_marker_list(_em_app)
    before = _snapshot(_em_win)
    target = resolve_marker(before, index_or_name)
    writes: dict[str, bool] = {}
    if new_bar is not None or new_beat is not None or new_length is not None:
        _, app_el = _get_logic_app(activate=True)
        win, was_open = _open_marker_list(app_el)
        try:
            row = _select_row(win, target["index"])
            groups = [e for e in _descendants(row) if _attr(e, "AXRole") == "AXGroup" and POS_RE.match(str(_attr(e, "AXDescription") or "").strip())]
            def _set_seg(grp: Any, seg_idx: int, want: int) -> bool:
                import ApplicationServices as _AS
                from .markers import _children
                seg = next(
                    (c for c in _children(grp)
                     if _attr(c, "AXRole") == "AXSlider"
                     and str(_attr(c, "AXDescription") or "") == f"Segment {seg_idx}"),
                    None,
                )
                if seg is None:
                    return False
                # Logic AXSlider rule: AXIncrement/AXDecrement steps +/-10, AXValue steps +/-1 toward value
                for _ in range(25):
                    cur = _attr(seg, "AXValue")
                    try:
                        cur_i = int(round(float(cur)))
                    except Exception:
                        return False
                    diff = want - cur_i
                    if abs(diff) < 10:
                        break
                    from .master_guard import safe_ax_perform
                    safe_ax_perform(seg, "AXIncrement" if diff > 0 else "AXDecrement")
                    time.sleep(0.02)
                for _ in range(20):
                    cur = _attr(seg, "AXValue")
                    try:
                        cur_i = int(round(float(cur)))
                    except Exception:
                        return False
                    diff = want - cur_i
                    if diff == 0:
                        return True
                    from .master_guard import safe_ax_set_attr
                    safe_ax_set_attr(seg, "AXValue", float(cur_i + (1 if diff > 0 else -1)))
                    time.sleep(0.02)
                try:
                    return int(round(float(_attr(seg, "AXValue")))) == want
                except Exception:
                    return False

            if new_bar is not None or new_beat is not None:
                bar = int(new_bar if new_bar is not None else target["bar"])
                beat = int(new_beat if new_beat is not None else target["beat"])
                ok_p = False
                if groups:
                    ok_b = _set_seg(groups[0], 0, bar)
                    ok_bt = _set_seg(groups[0], 1, beat) if new_beat is not None else True
                    ok_p = ok_b and ok_bt
                if not ok_p:
                    ok_p = bool(groups) and _set_cell_text(row, lambda e: e is groups[0], f"{bar} {beat} 1 1")
                writes["position"] = ok_p
            if new_length is not None:
                ln = int(new_length)
                if ln < 0:
                    raise ValueError("new_length must be >= 0")
                ok_l = len(groups) > 1 and _set_seg(groups[1], 0, ln)
                if not ok_l:
                    ok_l = len(groups) > 1 and _set_cell_text(row, lambda e: e is groups[1], f"{ln} 0 0 0")
                writes["length"] = ok_l
        finally:
            _close_if_needed(win, was_open)
    final_bar = int(new_bar) if new_bar is not None else int(target["bar"])
    final_beat = int(new_beat) if new_beat is not None else int(target["beat"])
    if new_name is not None:
        writes["name"] = bool(rename_marker(None, new_name, bar=final_bar, beat=final_beat).get("ok"))
    after = _snapshot()
    _close_if_needed(_em_win, _em_was, _em_app)
    cur = _find_at(after, final_bar, final_beat)
    checks = []
    if new_bar is not None:
        checks.append(cur is not None and int(cur["bar"]) == int(new_bar))
    if new_beat is not None:
        checks.append(cur is not None and int(cur["beat"]) == int(new_beat))
    if new_name is not None:
        checks.append(cur is not None and str(cur["name"]).strip() == str(new_name).strip())
    if new_length is not None:
        checks.append(bool(writes.get("length")))
    return {
        "ok": bool(checks) and all(checks),
        "live_verified": LIVE_VERIFIED,
        "writes": writes,
        "before": target,
        "after": cur,
        "markers": after,
    }


def _delete_selected_marker(app_el: Any) -> str | None:
    return _press_first_menu(app_el, [
        [_L("Navigate"), _L("Other"), _L("Delete Marker")],
        [_L("Edit"), _L("Delete")],
    ])


def delete_marker(index_or_name: int | str) -> dict[str, Any]:
    """Delete one marker: select its Marker List row, then Navigate > Other > Delete Marker (or Edit > Delete). NOT YET LIVE-VERIFIED."""
    from .plugins import _get_logic_app

    _, app_el = _get_logic_app(activate=True)
    win, was_open = _open_marker_list(app_el)
    used = None
    try:
        before = _snapshot(win)
        target = resolve_marker(before, index_or_name)
        import ApplicationServices as _AS0
        from .plugins import _quartz_click as _qclick, _rect as _rrect
        _AS0.AXUIElementPerformAction(win, "AXRaise")
        _AS0.AXUIElementSetAttributeValue(win, "AXMain", True)
        time.sleep(0.08)
        row = _select_position(win, target)
        time.sleep(0.15)
        from .markers import _find_table
        table = _find_table(win)
        selected = list(markers_mod._attr(table, "AXSelectedRows") or []) if table is not None else []
        if len(selected) != 1 or _row_position(selected[0]) != _pos(target):
            raise RuntimeError(f"Could not select only the marker at bar {target['bar']}; nothing deleted")
        _rr = _rrect(row)
        if _rr is not None and _rr[2] > 10 and _rr[3] > 5:
            _qclick(_rr[0] + min(40.0, _rr[2] * 0.2), _rr[1] + _rr[3] * 0.5)
            time.sleep(0.1)
        try:
            _err, _acts = _AS0.AXUIElementCopyActionNames(row, None)
            _del_act = next((a for a in (_acts or []) if "Delete" in str(a)), None)
            if _del_act is not None and _AS0.AXUIElementPerformAction(row, _del_act) == 0:
                time.sleep(0.2)
                used = "ax_row_delete"
        except Exception:
            pass
        if used is None:
            used = _delete_selected_marker(app_el)
        time.sleep(0.15)
        after = _snapshot(win)
    finally:
        try:
            _close_if_needed(win, was_open, app_el)
        except Exception:
            pass
    expected = {_pos(m): m["name"] for m in before if _pos(m) != _pos(target)}
    actual = {_pos(m): m["name"] for m in after}
    # Logic automatically renumbers remaining default names ("Marker 10" -> "Marker 9").
    # Accept only that change; custom names and positions must remain identical.
    import re
    for pos, name in list(expected.items()):
        other = actual.get(pos)
        if other is not None and other != name and re.fullmatch(r"Marker \d+", str(name)) and re.fullmatch(r"Marker \d+", str(other)):
            expected[pos] = other
    return {
        "ok": expected == actual,
        "verified": expected == actual,
        "live_verified": LIVE_VERIFIED,
        "deleted": target,
        "menu_used": used,
        "markers": after,
    }


def delete_markers(
    indices_or_names: list[int | str] | None = None,
    start_bar: int | None = None,
    end_bar: int | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Bulk-delete markers by refs and/or inclusive bar range. confirm=False returns the plan only. NOT YET LIVE-VERIFIED."""
    from .plugins import _get_logic_app
    _, _dm_app = _get_logic_app(activate=True)
    _dm_win, _dm_was = _open_marker_list(_dm_app)
    before = _snapshot(_dm_win)
    targets = select_markers_for_delete(before, indices_or_names, start_bar, end_bar)
    if not confirm:
        _close_if_needed(_dm_win, _dm_was, _dm_app)
        return {"dry_run": True, "live_verified": LIVE_VERIFIED, "would_delete": targets, "markers": before}
    results = []
    # Delete highest index first so earlier indices stay valid.
    for t in sorted(targets, key=lambda m: m["index"], reverse=True):
        current = _snapshot(_dm_win)
        match = next((m for m in current if m["bar"] == t["bar"] and m["beat"] == t["beat"] and m["name"] == t["name"]), None)
        if match is None:
            results.append({"marker": t, "ok": False, "error": "marker no longer present"})
            continue
        r = delete_marker(match["index"])
        results.append({"marker": t, "ok": r["ok"], "menu_used": r["menu_used"]})
    after = _snapshot()
    return {"dry_run": False, "live_verified": LIVE_VERIFIED, "results": results, "markers": after, "ok": all(r["ok"] for r in results)}


def create_markers_from_map(items: list[dict[str, Any]], confirm: bool = True) -> dict[str, Any]:
    """Bulk-create markers from [{bar, beat?, name?}]. Existing markers at the same bar are skipped. NOT YET LIVE-VERIFIED."""
    before = _snapshot()
    plan = plan_bulk_create(before, items)
    if not confirm:
        return {"dry_run": True, "live_verified": LIVE_VERIFIED, "plan": plan, "markers": before}
    results = []
    for p in plan:
        if p.get("skip"):
            results.append({**p, "ok": False, "skipped": p["skip"]})
            continue
        try:
            r = create_marker(p["bar"], p.get("beat", 1), p.get("name"))
            entry = {**p, "ok": r.get("ok")}
            if r.get("rename"):
                rr = r["rename"]
                entry["rename"] = {k: rr.get(k) for k in ("ok", "note", "unexpected_changes")}
            if r.get("reason"):
                entry["reason"] = r["reason"]
            results.append(entry)
        except Exception as exc:
            results.append({**p, "ok": False, "error": str(exc)})
    return {"dry_run": False, "live_verified": LIVE_VERIFIED, "results": results, "markers": _snapshot()}
