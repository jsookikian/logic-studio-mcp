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

def rename_marker(index_or_name: int | str, new_name: str) -> dict[str, Any]:
    """Rename a marker via Marker List AXSelectedRows + Edit + AXTextArea AXValue (zero mouse, zero keystrokes)."""
    import ApplicationServices as AS
    from .markers import _attr
    from .plugins import _get_logic_app

    want = str(new_name).strip()
    if not want:
        raise ValueError("new_name is required")
    _, app_el = _get_logic_app(activate=True)
    win, was_open = _open_marker_list(app_el)
    wrote = False
    try:
        before = _snapshot(win)
        target = resolve_marker(before, index_or_name)
        AS.AXUIElementPerformAction(win, "AXRaise")
        AS.AXUIElementSetAttributeValue(win, "AXMain", True)
        time.sleep(0.12)
        _select_row(win, target["index"])

        all_nodes = _descendants(win, 7)
        edit_btn = next(
            (n for n in all_nodes if _attr(n, "AXRole") == "AXButton" and str(_attr(n, "AXTitle") or "").strip() == "Edit"),
            None,
        )
        if edit_btn is not None:
            fe0 = _attr(app_el, "AXFocusedUIElement")
            if fe0 is None or _attr(fe0, "AXRole") != "AXTextArea":
                AS.AXUIElementPerformAction(edit_btn, "AXPress")
                time.sleep(0.15)
            ta = next((n for n in _descendants(win, 7) if _attr(n, "AXRole") == "AXTextArea"), None)
            if ta is not None:
                AS.AXUIElementSetAttributeValue(ta, "AXFocused", True)
                err_v = AS.AXUIElementSetAttributeValue(ta, "AXValue", want)
                time.sleep(0.12)
                if err_v == 0:
                    wrote = True
                AS.AXUIElementPerformAction(edit_btn, "AXPress")
                time.sleep(0.15)
        after = _snapshot(win)
    finally:
        _close_if_needed(win, was_open, app_el)
    ok = any(m["index"] == target["index"] and str(m["name"]).strip() == want for m in after)
    from . import log as _log_d
    _log_d.decision(
        "marker.rename",
        f"rename marker {target['index']} -> {want!r} ok={ok} via AXSelectedRows+AXTextArea",
        route="ax",
        expected=want,
        observed=next((m["name"] for m in after if m["index"] == target["index"]), None),
    )
    return {
        "ok": ok,
        "verified": ok,
        "live_verified": ok,
        "ax_write_attempted_ok": wrote,
        "method": "marker_list_ax_textarea",
        "before": target,
        "markers": after,
        "note": None if ok else "Marker name did not change after Marker List AXTextArea write.",
    }


def create_marker(bar: int, beat: int = 1, name: str | None = None, length_bars: int | None = None) -> dict[str, Any]:
    """Create a marker at an explicit bar/beat: move the playhead (Go To Position), Navigate > Create Marker, then rename/resize.

    NOT YET LIVE-VERIFIED.
    """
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
        created = markers_mod.create_marker_at_playhead()
        mid = _snapshot(win)
        new = _find_at(mid, bar, beat)
        if new is None:
            new_ones = [m for m in mid if m["index"] not in {b["index"] for b in before} or m not in before]
            new = new_ones[0] if len(mid) == len(before) + 1 and new_ones else None
        out: dict[str, Any] = {"live_verified": LIVE_VERIFIED, "playhead": moved, "create": created, "marker": new}
        if new is not None and name:
            out["rename"] = rename_marker(new["index"], name)
        if new is not None and length_bars is not None:
            out["resize"] = edit_marker(new["index"], new_length=length_bars)
        after = _snapshot(win)
        out["markers"] = after
        out["ok"] = _find_at(after, bar, beat) is not None
        return out
    finally:
        _close_if_needed(win, was_open, app_el)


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
    if new_name is not None:
        writes["name"] = bool(rename_marker(target["index"], new_name).get("ok"))
    after = _snapshot(_em_win)
    _close_if_needed(_em_win, _em_was, _em_app)
    cur = next((m for m in after if m["index"] == target["index"]), None)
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
        row = _select_row(win, target["index"])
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
    return {
        "ok": len(after) == len(before) - 1,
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
            results.append({**p, "ok": r.get("ok")})
        except Exception as exc:
            results.append({**p, "ok": False, "error": str(exc)})
    return {"dry_run": False, "live_verified": LIVE_VERIFIED, "results": results, "markers": _snapshot()}
