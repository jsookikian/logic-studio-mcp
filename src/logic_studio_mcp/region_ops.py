"""Region editing tools for the Tracks area (zero keystrokes).

Tools (all NOT YET LIVE-VERIFIED):
- list_regions: every region with track, index, name, start/end bar (from the region AXHelp).
- select_regions: select regions by track(s), region index, bar range, or all regions.
- move_region: move a region in time (Region Inspector Position) and/or to another track (Quartz drag).
- trim_region: set a region's start and/or end (Region Inspector Position/Length).
- split_region_at_bar: select a region, move the playhead to a bar/beat, Edit > Split > Regions at Playhead.
- join_regions: Edit > Bounce or Join > Join (optionally per track).
- copy_regions / paste_regions / duplicate_regions (Edit > Copy, Edit > Paste, Edit > Repeat > Once).
- delete_regions: Edit > Delete.
- set_region_mute, set_region_loop: Region Inspector checkboxes.
- bounce_regions_in_place: File > Bounce > Regions in Place dialog.
- normalize_region_gain: Functions > Normalize Region Gain dialog.
- strip_silence: Remove Silence window, opened from the region's shortcut menu (Processing/Split > Remove Silence).

Region gain, fades and delay are already covered by regions.set_region_gain / set_region_fades /
regions.set_region_delay.

Safety: destructive tools (delete, join, strip silence, bounce in place, normalize, move, trim) default to a
dry run that returns a plan unless confirm=True. Every write reads the post-state back. No keystrokes.

Pure helpers (position parsing, selection planning, menu-path matching) are separated from UI code so they
can be unit-tested offline.
"""
from __future__ import annotations
from .preconditions import Preconditions, with_preconditions

import re
import time
from typing import Any, Iterable, Sequence

LIVE_VERIFIED = False
NOT_VERIFIED = "not yet live-verified"


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def parse_position(value: Any) -> tuple[int, int, int, int] | None:
    """Parse a Logic musical position such as '5 1 1 1', '5.1.1.1' or '5 1' into (bar, beat, div, tick)."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 1:
        nums = [int(v) for v in value]
    else:
        s = str(value).strip()
        if not s:
            return None
        nums = [int(n) for n in re.findall(r"-?\d+", s)]
    if not nums:
        return None
    nums = (nums + [1, 1, 1, 1])[:4]
    return tuple(nums)  # type: ignore[return-value]


def position_to_bars(pos: Sequence[int] | None, beats_per_bar: int = 4, divs_per_beat: int = 4,
                     ticks_per_div: int = 240) -> float | None:
    """Convert (bar, beat, div, tick) to a fractional bar number (1-based), assuming 4/4 by default."""
    if pos is None:
        return None
    bar, beat, div, tick = (list(pos) + [1, 1, 1, 1])[:4]
    frac = (beat - 1) / beats_per_bar + (div - 1) / (beats_per_bar * divs_per_beat) \
        + (tick - 1) / (beats_per_bar * divs_per_beat * ticks_per_div)
    return round(bar + frac, 4)


def format_position(bar: int, beat: int = 1, div: int = 1, tick: int = 1) -> str:
    return f"{int(bar)} {int(beat)} {int(div)} {int(tick)}"


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def match_track(name: str, query: str) -> bool:
    n, q = _norm(name), _norm(query)
    return bool(q) and (n == q or q in n)


def plan_selection(
    regions: list[dict[str, Any]],
    tracks: Sequence[str] | None = None,
    region_indices: Sequence[int] | None = None,
    start_bar: float | None = None,
    end_bar: float | None = None,
    all_regions: bool = False,
    name_contains: str | None = None,
) -> list[dict[str, Any]]:
    """Return the regions matching the selection criteria.

    regions: dicts with track, region_index, name, start_bar, end_bar.
    - tracks: keep regions on tracks whose name equals or contains one of the queries.
    - region_indices: keep regions whose 0-based index within their track is listed (negative allowed).
    - start_bar/end_bar: keep regions overlapping [start_bar, end_bar).
    - name_contains: keep regions whose name contains the text.
    - all_regions: select everything (other filters still narrow it).
    Without any criterion, nothing is selected (raises ValueError).
    """
    if not (tracks or region_indices is not None or start_bar is not None or end_bar is not None
            or all_regions or name_contains):
        raise ValueError("Give at least one selection criterion: tracks, region_indices, start_bar/end_bar, "
                         "name_contains, or all_regions=True")
    if start_bar is not None and end_bar is not None and end_bar <= start_bar:
        raise ValueError("end_bar must be greater than start_bar")
    counts: dict[str, int] = {}
    for r in regions:
        counts[r["track"]] = counts.get(r["track"], 0) + 1
    out = []
    for r in regions:
        if tracks and not any(match_track(r["track"], t) for t in tracks):
            continue
        if region_indices is not None:
            n = counts[r["track"]]
            wanted = {int(i) + n if int(i) < 0 else int(i) for i in region_indices}
            if r["region_index"] not in wanted:
                continue
        if start_bar is not None or end_bar is not None:
            s, e = r.get("start_bar"), r.get("end_bar")
            if s is None:
                continue
            e = e if e is not None else s
            if start_bar is not None and e <= start_bar:
                continue
            if end_bar is not None and s >= end_bar:
                continue
        if name_contains and _norm(name_contains) not in _norm(r.get("name")):
            continue
        out.append(r)
    return out


def menu_title_matches(title: Any, wanted: str) -> bool:
    """Loose menu-title match: ignores case, ellipsis, trailing dots and surrounding whitespace."""
    def clean(s: Any) -> str:
        t = _norm(s).replace("\u2026", "").replace("...", "")
        return t.strip(" .")
    return clean(title) == clean(wanted)


def find_menu_candidate(available: Iterable[str], candidates: Sequence[Sequence[str]]) -> list[str] | None:
    """Pick the first candidate path whose last segment is among available titles (pure; for tests)."""
    avail = list(available)
    for c in candidates:
        if any(menu_title_matches(a, c[-1]) for a in avail):
            return list(c)
    return None


def compute_trim(start_bar: float | None, end_bar: float | None, new_start: float | None,
                 new_end: float | None) -> dict[str, Any]:
    """Validate a trim request and compute the resulting length in bars."""
    if new_start is None and new_end is None:
        raise ValueError("Give new_start_bar and/or new_end_bar")
    s = new_start if new_start is not None else start_bar
    e = new_end if new_end is not None else end_bar
    if s is not None and e is not None and e <= s:
        raise ValueError(f"Trim end ({e}) must be after trim start ({s})")
    return {"start_bar": s, "end_bar": e, "length_bars": (round(e - s, 4) if s is not None and e is not None else None)}


def split_inside(start_bar: float | None, end_bar: float | None, bar: float) -> bool:
    if start_bar is None or end_bar is None:
        return True  # unknown bounds: let Logic decide, verify afterwards
    return start_bar < bar < end_bar


# ---------------------------------------------------------------------------
# Live AX helpers
# ---------------------------------------------------------------------------

def _app(activate: bool = True) -> Any:
    from .plugins import _get_logic_app
    _, app = _get_logic_app(activate=activate)
    return app


def _attr(el: Any, name: str) -> Any:
    import ApplicationServices as AS
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return val if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    from .master_guard import safe_ax_perform
    return safe_ax_perform(el, "AXPress")


def _set(el: Any, name: str, value: Any) -> int:
    from .master_guard import safe_ax_set_attr
    return safe_ax_set_attr(el, name, value)


def _rect(el: Any) -> tuple[float, float, float, float] | None:
    from .regions import _rect_of
    return _rect_of(el)


def _region_name(el: Any) -> str:
    title = str(_attr(el, "AXTitle") or "").strip()
    desc = str(_attr(el, "AXDescription") or "").strip()
    return title or desc.split(",")[0].strip() or desc


def _snapshot_regions(app: Any) -> list[dict[str, Any]]:
    from .regions import _track_lanes, _lane_regions
    from .track_mapping import _parse_help_bars
    out: list[dict[str, Any]] = []
    for lane_name, lane in _track_lanes(app):
        for i, el in enumerate(_lane_regions(lane)):
            help_text = str(_attr(el, "AXHelp") or "")
            s, e = _parse_help_bars(help_text)
            rect = _rect(el)
            out.append({
                "track": lane_name,
                "region_index": i,
                "name": _region_name(el),
                "start_bar": s,
                "end_bar": e,
                "selected": bool(_attr(el, "AXSelected")),
                "muted": "muted" in (str(_attr(el, "AXDescription") or "") + help_text).lower(),
                "_el": el,
                "_rect": rect,
                "_lane": lane,
            })
    return out


def _public(r: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _key(r: dict[str, Any]) -> tuple[str, int]:
    return (r["track"], r["region_index"])


def _selected(snapshot: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_public(r) for r in snapshot if r["selected"]]


def _apply_selection(app: Any, targets: list[dict[str, Any]]) -> dict[str, Any]:
    """Select exactly the target regions. AXSelected on a region behaves as a toggle, so deselect first."""
    from .regions import _deselect_all_regions
    _deselect_all_regions(app)
    fresh = _snapshot_regions(app)
    by_key = {_key(r): r for r in fresh}
    for t in targets:
        cur = by_key.get(_key(t))
        if cur is None:
            continue
        if not bool(_attr(cur["_el"], "AXSelected")):
            _set(cur["_el"], "AXSelected", True)
            time.sleep(0.12)
    time.sleep(0.25)
    after = _snapshot_regions(app)
    sel = _selected(after)
    want = {_key(t) for t in targets}
    got = {(s["track"], s["region_index"]) for s in sel}
    return {"selected": sel, "verified": want == got, "requested_count": len(want)}


def _menu_item(app: Any, path: Sequence[str]) -> tuple[Any | None, list[str]]:
    """Find an app menu-bar item by path, opening parents with AXPress. Returns (item, titles at failing level)."""
    mb = _attr(app, "AXMenuBar")
    level = _children(mb)
    item = None
    opened: list[Any] = []
    for i, seg in enumerate(path):
        m = next((x for x in level if menu_title_matches(_attr(x, "AXTitle"), seg)), None)
        if m is None:
            avail = [str(_attr(x, "AXTitle") or "") for x in level if _attr(x, "AXTitle")]
            _cancel_menus(opened)
            return None, avail
        item = m
        if i < len(path) - 1:
            subs = _children(m)
            level = _children(subs[0]) if subs else []
            if not level and i > 0:
                _press(m)
                time.sleep(0.25)
                opened.append(m)
                subs = _children(m)
                level = _children(subs[0]) if subs else []
    return item, []


def _cancel_menus(opened: Iterable[Any]) -> None:
    import ApplicationServices as AS
    for o in reversed(list(opened)):
        try:
            AS.AXUIElementPerformAction(o, "AXCancel")
        except Exception:
            pass


def _close_menu_bar(app: Any) -> None:
    import ApplicationServices as AS
    mb = _attr(app, "AXMenuBar")
    for m in _children(mb):
        for sub in _children(m):
            try:
                AS.AXUIElementPerformAction(sub, "AXCancel")
            except Exception:
                pass


def _local_menu_bars(app: Any) -> list[Any]:
    """Menu bars inside the main window (Tracks area local menu bar), excluding the app menu bar."""
    from .plugins import _get_main_window
    try:
        win = _get_main_window(app)
    except Exception:
        return []
    found: list[Any] = []
    stack = [(win, 0)]
    budget = 4000
    deadline = time.monotonic() + 4.0
    while stack and budget > 0 and time.monotonic() < deadline:
        el, d = stack.pop()
        budget -= 1
        if _attr(el, "AXRole") == "AXMenuBar":
            found.append(el)
            continue
        if d < 8:
            stack.extend((c, d + 1) for c in _children(el))
    return found


def _local_menu_item(bar: Any, path: Sequence[str]) -> Any | None:
    level = _children(bar)
    item = None
    for i, seg in enumerate(path):
        m = next((x for x in level if menu_title_matches(_attr(x, "AXTitle"), seg)), None)
        if m is None:
            return None
        item = m
        if i < len(path) - 1:
            _press(m)
            time.sleep(0.25)
            subs = _children(m)
            level = _children(subs[0]) if subs else []
    return item


def press_menu(app: Any, candidates: Sequence[Sequence[str]]) -> dict[str, Any]:
    """Press the first menu path that exists, trying the app menu bar then local menu bars."""
    tried = []
    for path in candidates:
        item, avail = _menu_item(app, path)
        if item is None:
            tried.append({"path": list(path), "available": avail[:40]})
            continue
        title = str(_attr(item, "AXTitle") or "")
        enabled = _attr(item, "AXEnabled") is not False
        if not enabled:
            _close_menu_bar(app)
            return {"path": list(path), "title": title, "enabled": False, "pressed": False}
        _press(item)
        time.sleep(0.5)
        _close_menu_bar(app)
        return {"path": list(path), "title": title, "enabled": True, "pressed": True, "menu_bar": "app"}
    for bar in _local_menu_bars(app):
        for path in candidates:
            item = _local_menu_item(bar, path)
            if item is None:
                continue
            enabled = _attr(item, "AXEnabled") is not False
            if not enabled:
                _close_menu_bar(app)
                return {"path": list(path), "enabled": False, "pressed": False, "menu_bar": "local"}
            _press(item)
            time.sleep(0.5)
            return {"path": list(path), "enabled": True, "pressed": True, "menu_bar": "local"}
    raise RuntimeError(f"None of the menu paths {[list(c) for c in candidates]} was found. Tried: {tried}")


def _dialogs(app: Any) -> list[Any]:
    out = []
    for w in list(_attr(app, "AXWindows") or []):
        sub = str(_attr(w, "AXSubrole") or "")
        if sub in ("AXDialog", "AXSystemDialog", "AXFloatingWindow") or _attr(w, "AXModal"):
            out.append(w)
        for ch in _children(w):
            if _attr(ch, "AXRole") == "AXSheet":
                out.append(ch)
    return out


def _wait_dialog(app: Any, timeout: float = 6.0, title_contains: str | None = None,
                 exclude: Sequence[Any] = ()) -> Any | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for d in _dialogs(app):
            if any(d == e for e in exclude):
                continue
            if title_contains:
                t = _norm(_attr(d, "AXTitle")) + " " + _norm(_attr(d, "AXDescription"))
                if _norm(title_contains) not in t:
                    continue
            return d
        time.sleep(0.15)
    return None


def _walk(el: Any, depth: int = 8) -> list[Any]:
    out = [el]
    if depth <= 0:
        return out
    for c in _children(el):
        out.extend(_walk(c, depth - 1))
    return out


def _label(el: Any) -> str:
    return " ".join(str(x) for x in (_attr(el, "AXTitle"), _attr(el, "AXDescription"), _attr(el, "AXValue")
                                     if isinstance(_attr(el, "AXValue"), str) else None) if x)


def _press_dialog_button(dlg: Any, titles: Sequence[str]) -> str | None:
    for n in _walk(dlg):
        if _attr(n, "AXRole") == "AXButton" and any(menu_title_matches(_attr(n, "AXTitle"), t) for t in titles) \
                and _attr(n, "AXEnabled") is not False:
            _press(n)
            time.sleep(0.4)
            return str(_attr(n, "AXTitle") or "")
    return None


def _cancel_dialog(dlg: Any) -> None:
    import ApplicationServices as AS
    _press_dialog_button(dlg, ["Cancel"])
    try:
        AS.AXUIElementPerformAction(dlg, "AXCancel")
    except Exception:
        pass


def _dialog_controls(dlg: Any) -> list[dict[str, Any]]:
    out = []
    for n in _walk(dlg):
        role = str(_attr(n, "AXRole") or "")
        if role in ("AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXTextField", "AXSlider"):
            out.append({"role": role, "label": _label(n).strip(), "value": _attr(n, "AXValue")
                        if role != "AXButton" else None})
    return out


def _set_checkbox(dlg: Any, label: str, want: bool) -> bool | None:
    for n in _walk(dlg):
        if _attr(n, "AXRole") == "AXCheckBox" and _norm(label) in _norm(_label(n)):
            if bool(_attr(n, "AXValue")) != bool(want):
                _press(n)
                time.sleep(0.2)
            return bool(_attr(n, "AXValue"))
    return None


def _choose_radio(dlg: Any, label: str) -> bool:
    for n in _walk(dlg):
        if _attr(n, "AXRole") in ("AXRadioButton", "AXButton", "AXCheckBox") and menu_title_matches(_label(n), label):
            _press(n)
            time.sleep(0.2)
            return True
    return False


def _choose_popup(app: Any, dlg: Any, near_label: str, value: str) -> dict[str, Any] | None:
    """Choose a value in a dialog popup. Popups are matched by their current value/description."""
    from . import popup_menu as pm
    b = pm.AXBackend(app)
    for n in _walk(dlg):
        if _attr(n, "AXRole") != "AXPopUpButton":
            continue
        try:
            info = pm.read_popup(b, n, expand=False)
        except Exception:
            continue
        titles = [pm.path_str(p) if isinstance(p, list) else str(p) for p in []]
        items = info.get("items") or []
        names = [str(i.get("title") or "") for i in items if isinstance(i, dict)]
        if not any(menu_title_matches(x, value) for x in names):
            continue
        res = pm.select_popup_path(b, n, value)
        return {"popup_near": near_label, "result": res}
    return None


# ---------------------------------------------------------------------------
# Region Inspector helpers
# ---------------------------------------------------------------------------

def _ri_rows(app: Any) -> list[dict[str, Any]]:
    from .regions import _ri_rows as rows
    return rows(app)[1]


def _inspector_checkbox(app: Any, label: str, want: bool | None) -> dict[str, Any]:
    from .regions import _ensure_more, _more_state
    _, was = _more_state(app)
    if was is False:
        _ensure_more(app, True)
    try:
        row = next((r for r in _ri_rows(app) if _norm(r["key"]).startswith(_norm(label))
                    or _norm(r["label"]).startswith(_norm(label))), None)
        if row is None:
            raise RuntimeError(f"Region Inspector checkbox {label!r} not found (is a region selected?)")
        cb = row["control"]
        if _attr(cb, "AXRole") != "AXCheckBox":
            cb = next((c for c in _walk(row["control"], 3) + _walk(row["left"], 3)
                       if _attr(c, "AXRole") == "AXCheckBox"), None)
        if cb is None:
            raise RuntimeError(f"Region Inspector row {label!r} has no checkbox")
        before = bool(_attr(cb, "AXValue"))
        target = (not before) if want is None else bool(want)
        if before != target:
            _press(cb)
            time.sleep(0.25)
        after = bool(_attr(cb, "AXValue"))
    finally:
        if was is False:
            _ensure_more(app, False)
    return {"before": before, "after": after, "requested": target, "verified": after == target}


def _position_controls(app: Any, label: str) -> list[Any]:
    from .regions import _ensure_more, _more_state
    _, was = _more_state(app)
    if was is False:
        _ensure_more(app, True)
    row = next((r for r in _ri_rows(app) if _norm(r["key"]) == _norm(label)
                or _norm(r["label"]).startswith(_norm(label))), None)
    if row is None:
        return []
    ctls = [c for c in _walk(row["control"], 4) if _attr(c, "AXRole") in ("AXSlider", "AXTextField")]
    if _attr(row["control"], "AXRole") in ("AXSlider", "AXTextField"):
        ctls.insert(0, row["control"])
    return ctls


def _read_position_field(app: Any, label: str) -> dict[str, Any] | None:
    ctls = _position_controls(app, label)
    if not ctls:
        col = 2 if label.lower() == "position" else 5
        try:
            return _event_list_read_position(col)
        except Exception:
            return None
    by_desc = {str(_attr(c, "AXDescription") or "").lower(): c for c in ctls}
    if "bar" in by_desc:
        vals = []
        for k in ("bar", "beat", "division", "tick"):
            c = by_desc.get(k)
            v = _attr(c, "AXValue") if c is not None else 1
            vals.append(int(round(float(v))) if v is not None else 1)
        pos = tuple(vals)
    else:
        pos = parse_position(_attr(ctls[0], "AXValue"))
    return {"position": list(pos) if pos else None, "bars": position_to_bars(pos), "controls": len(ctls)}


def _write_position_field(app: Any, label: str, bar: int, beat: int = 1, div: int = 1, tick: int = 1) -> bool:
    ctls = _position_controls(app, label)
    if not ctls:
        col = 2 if label.lower() == "position" else 5
        return _event_list_write_segments(col, (float(bar), float(beat), float(div), float(tick)))
    by_desc = {str(_attr(c, "AXDescription") or "").lower(): c for c in ctls}
    if "bar" in by_desc:
        for k, v in (("bar", bar), ("beat", beat), ("division", div), ("tick", tick)):
            c = by_desc.get(k)
            if c is not None:
                _set(c, "AXValue", float(v))
                time.sleep(0.08)
        return True
    c = ctls[0]
    text = format_position(bar, beat, div, tick)
    if _set(c, "AXValue", text) != 0:
        _set(c, "AXValue", float(bar))
    time.sleep(0.25)
    return True


def _select_one(track: str, region_index: int) -> dict[str, Any]:
    from .regions import select_region
    return select_region(track, region_index)


def _find_region(snapshot: list[dict[str, Any]], track: str, region_index: int) -> dict[str, Any]:
    lanes = [r for r in snapshot if _norm(r["track"]) == _norm(track)] or \
        [r for r in snapshot if match_track(r["track"], track)]
    if not lanes:
        raise ValueError(f"Track {track!r} not found. Available: {sorted({r['track'] for r in snapshot})}")
    name = lanes[0]["track"]
    regs = [r for r in snapshot if r["track"] == name]
    idx = int(region_index)
    if idx < 0:
        idx += len(regs)
    if not 0 <= idx < len(regs):
        raise IndexError(f"region_index {region_index} out of range; {name!r} has {len(regs)} regions")
    return regs[idx]


def _resolve_targets(app: Any, tracks: Sequence[str] | str | None, region_indices: Sequence[int] | None,
                     start_bar: float | None, end_bar: float | None, all_regions: bool,
                     use_current_selection: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    snap = _snapshot_regions(app)
    if isinstance(tracks, str):
        tracks = [tracks]
    if use_current_selection and not (tracks or region_indices is not None or start_bar is not None
                                      or end_bar is not None or all_regions):
        return snap, [r for r in snap if r["selected"]], "current_selection"
    targets = plan_selection(snap, tracks, region_indices, start_bar, end_bar, all_regions)
    return snap, targets, "criteria"


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def list_regions(track: str | None = None, start_bar: float | None = None, end_bar: float | None = None) -> dict[str, Any]:
    """List Tracks-area regions with track, 0-based index within the track, name, start/end bar and selection.

    Optional filters: track name, and a bar range that regions must overlap. Read-only. Not yet live-verified.
    """
    app = _app(activate=False)
    snap = _snapshot_regions(app)
    regs = snap
    if track or start_bar is not None or end_bar is not None:
        regs = plan_selection(snap, [track] if track else None, None, start_bar, end_bar, all_regions=True)
    return {"region_count": len(regs), "regions": [_public(r) for r in regs],
            "selected": _selected(snap), "live_verified": LIVE_VERIFIED}


def select_regions(
    tracks: list[str] | str | None = None,
    region_indices: list[int] | None = None,
    start_bar: float | None = None,
    end_bar: float | None = None,
    all_regions: bool = False,
    name_contains: str | None = None,
) -> dict[str, Any]:
    """Select regions in the Tracks area by track(s), index within track, overlapping bar range, name, or all.

    Deselects first (Edit > Select > Deselect All), then sets AXSelected on each match, and verifies the
    resulting selection. Not yet live-verified.
    """
    app = _app(activate=True)
    snap = _snapshot_regions(app)
    if isinstance(tracks, str):
        tracks = [tracks]
    targets = plan_selection(snap, tracks, region_indices, start_bar, end_bar, all_regions, name_contains)
    before = _selected(snap)
    res = _apply_selection(app, targets)
    return {"before_selection": before, "matched": [_public(t) for t in targets], **res,
            "live_verified": LIVE_VERIFIED}


def _region_state(app: Any, track: str, region_index: int | None = None, name: str | None = None,
                  near_bar: float | None = None) -> dict[str, Any] | None:
    snap = _snapshot_regions(app)
    lanes = [r for r in snap if _norm(r["track"]) == _norm(track)] or [r for r in snap if match_track(r["track"], track)]
    if region_index is not None and 0 <= region_index < len(lanes) and near_bar is None:
        return _public(lanes[region_index])
    if near_bar is not None:
        cands = [r for r in lanes if r["start_bar"] is not None]
        if cands:
            best = min(cands, key=lambda r: abs(r["start_bar"] - near_bar))
            return _public(best)
    return None


def move_region(
    track: str,
    region_index: int = 0,
    to_bar: int | None = None,
    to_beat: int = 1,
    to_track: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Move a region to a new start position (to_bar/to_beat) and/or to another track (to_track).

    Time moves use the Region Inspector Position field (AXValue). Track moves drag the region vertically
    with Quartz mouse events onto the target track lane. Dry run unless confirm=True. Verified by re-reading
    the region's start from its AXHelp and its lane. Not yet live-verified.
    """
    if to_bar is None and to_track is None:
        raise ValueError("Give to_bar and/or to_track")
    if to_bar is not None and int(to_bar) < 1:
        raise ValueError("to_bar must be >= 1")
    app = _app(activate=True)
    snap = _snapshot_regions(app)
    reg = _find_region(snap, track, region_index)
    plan = {"region": _public(reg), "to": {"bar": to_bar, "beat": to_beat, "track": to_track},
            "routes": {"time": "Region Inspector Position field (AXValue)",
                       "track": "Quartz drag onto target track lane"}}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    sel = _select_one(reg["track"], reg["region_index"])
    result["selection"] = {"verified": sel.get("verified")}
    if to_bar is not None:
        before_field = _read_position_field(app, "Position")
        _write_position_field(app, "Position", int(to_bar), int(to_beat))
        result["position_field_before"] = before_field
        result["position_field_after"] = _read_position_field(app, "Position")
    if to_track is not None:
        result["track_move"] = _move_region_to_track_menu(reg["track"], to_track)
    time.sleep(0.3)
    target_bar = (to_bar + (to_beat - 1) / 4.0) if to_bar is not None else reg["start_bar"]
    dest_track = to_track or reg["track"]
    after = _region_state(app, dest_track, None if to_track else reg["region_index"], near_bar=target_bar)
    result["after"] = after
    checks = {}
    if to_bar is not None:
        checks["start"] = bool(after and after.get("start_bar") is not None and target_bar is not None
                               and abs(after["start_bar"] - target_bar) < 0.05)
    if to_track is not None:
        checks["track"] = bool(after and match_track(after["track"], to_track))
    result["checks"] = checks
    result["verified"] = bool(checks) and all(checks.values())
    return result


def _drag_region_to_track(app: Any, src_track: str, at_bar: float | None, to_track: str) -> dict[str, Any]:
    from .regions import _track_lanes
    from .advanced import _drag_mouse
    snap = _snapshot_regions(app)
    reg = None
    for r in snap:
        if r["selected"] and match_track(r["track"], src_track):
            reg = r
            break
    if reg is None:
        cands = [r for r in snap if match_track(r["track"], src_track)]
        if at_bar is not None and cands:
            reg = min(cands, key=lambda r: abs((r["start_bar"] or 0) - at_bar))
    if reg is None or not reg["_rect"]:
        raise RuntimeError("Could not locate the region to drag")
    lanes = _track_lanes(app)
    dst = next((la for n, la in lanes if _norm(n) == _norm(to_track)), None) or \
        next((la for n, la in lanes if match_track(n, to_track)), None)
    if dst is None:
        raise ValueError(f"Target track {to_track!r} not found. Available: {[n for n, _ in lanes]}")
    x, y, w, h = reg["_rect"]
    drect = _rect(dst)
    if drect is None:
        raise RuntimeError("Target lane has no frame")
    x0, y0 = x + min(w / 2.0, 40.0), y + h / 2.0
    y1 = drect[1] + drect[3] / 2.0
    _drag_mouse(x0, y0, x0, y1)
    time.sleep(0.4)
    return {"from": [x0, y0], "to": [x0, y1]}


def trim_region(
    track: str,
    region_index: int = 0,
    new_start_bar: int | None = None,
    new_start_beat: int = 1,
    new_end_bar: int | None = None,
    new_end_beat: int = 1,
    confirm: bool = False,
) -> dict[str, Any]:
    """Trim a region's start and/or end to bar positions through the Region Inspector Position and Length fields.

    Changing the start sets Position; the end is set through Length (end - start). Dry run unless confirm=True.
    Verified from the region's AXHelp start/end. Not yet live-verified.
    """
    app = _app(activate=True)
    snap = _snapshot_regions(app)
    reg = _find_region(snap, track, region_index)
    ns = (new_start_bar + (new_start_beat - 1) / 4.0) if new_start_bar is not None else None
    ne = (new_end_bar + (new_end_beat - 1) / 4.0) if new_end_bar is not None else None
    trim = compute_trim(reg["start_bar"], reg["end_bar"], ns, ne)
    plan = {"region": _public(reg), "result": trim,
            "route": "Region Inspector Position (start) and Length (end - start) fields"}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    _select_one(reg["track"], reg["region_index"])
    if new_start_bar is not None:
        _write_position_field(app, "Position", int(new_start_bar), int(new_start_beat))
    if trim["length_bars"] is not None and (new_end_bar is not None or new_start_bar is not None):
        length = trim["length_bars"]
        bars = int(length)
        rem = length - bars
        beats = int(round(rem * 4))
        if beats >= 4:
            bars, beats = bars + 1, 0
        _write_length_field(app, bars, beats + 1)
    time.sleep(0.3)
    after = _region_state(app, reg["track"], None, near_bar=trim["start_bar"])
    checks = {}
    if trim["start_bar"] is not None:
        checks["start"] = bool(after and after.get("start_bar") is not None
                               and abs(after["start_bar"] - trim["start_bar"]) < 0.05)
    if trim["end_bar"] is not None:
        checks["end"] = bool(after and after.get("end_bar") is not None
                             and abs(after["end_bar"] - trim["end_bar"]) < 0.05)
    return {"dry_run": False, "plan": plan, "after": after, "checks": checks,
            "verified": bool(checks) and all(checks.values()), "live_verified": LIVE_VERIFIED}


def _write_length_field(app: Any, bars: int, beat: int = 1) -> bool:
    """Length is shown as bars beats div ticks; a length of N bars is 'N 0 0 0' in Logic's length display."""
    ctls = _position_controls(app, "Length")
    if not ctls:
        return _event_list_write_segments(5, (float(bars), float(max(0, beat - 1)), 0.0, 0.0))
    by_desc = {str(_attr(c, "AXDescription") or "").lower(): c for c in ctls}
    if "bar" in by_desc:
        for k, v in (("bar", bars), ("beat", beat - 1), ("division", 0), ("tick", 0)):
            c = by_desc.get(k)
            if c is not None:
                _set(c, "AXValue", float(v))
                time.sleep(0.08)
        return True
    _set(ctls[0], "AXValue", f"{bars} {beat - 1} 0 0")
    time.sleep(0.25)
    return True


def split_region_at_bar(track: str, region_index: int = 0, bar: int = 1, beat: int = 1) -> dict[str, Any]:
    """Split one region at a bar/beat: select it, move the playhead there, Edit > Split > Regions at Playhead.

    Verifies that the track gained a region and that a region boundary now sits at the split point.
    Not yet live-verified.
    """
    from .regions import set_playhead, split_at_playhead, get_playhead
    app = _app(activate=True)
    snap = _snapshot_regions(app)
    reg = _find_region(snap, track, region_index)
    target = bar + (beat - 1) / 4.0
    if not split_inside(reg["start_bar"], reg["end_bar"], target):
        raise ValueError(f"Split point {target} is not inside region {reg['start_bar']}..{reg['end_bar']}")
    before_count = len([r for r in snap if r["track"] == reg["track"]])
    ph_before = get_playhead()
    sel = _select_one(reg["track"], reg["region_index"])
    ph = set_playhead(int(bar), int(beat))
    sp = split_at_playhead()
    time.sleep(0.4)
    after = _snapshot_regions(app)
    lane = [r for r in after if r["track"] == reg["track"]]
    boundary = any(r["start_bar"] is not None and abs(r["start_bar"] - target) < 0.05 for r in lane) and \
        any(r["end_bar"] is not None and abs(r["end_bar"] - target) < 0.05 for r in lane)
    return {
        "region": _public(reg), "selection": {"verified": sel.get("verified")}, "playhead_before": ph_before,
        "playhead": ph, "split": sp, "regions_before": before_count, "regions_after": len(lane),
        "regions_on_track": [_public(r) for r in lane],
        "verified": bool(sp.get("triggered")) and len(lane) == before_count + 1 and boundary,
        "live_verified": LIVE_VERIFIED,
    }


def join_regions(
    tracks: list[str] | str | None = None,
    region_indices: list[int] | None = None,
    start_bar: float | None = None,
    end_bar: float | None = None,
    per_track: bool = False,
    confirm: bool = False,
    use_current_selection: bool = True,
) -> dict[str, Any]:
    """Join selected regions into one per track (Edit > Bounce or Join > Join, or Join per Tracks).

    Selects by criteria, or uses the current selection when no criteria are given. Dry run unless
    confirm=True. Verified by the region count dropping. Not yet live-verified.
    """
    app = _app(activate=True)
    snap, targets, source = _resolve_targets(app, tracks, region_indices, start_bar, end_bar, False,
                                             use_current_selection)
    plan = {"selection_source": source, "regions": [_public(t) for t in targets],
            "menu": "Edit > Bounce or Join > " + ("Join per Tracks" if per_track else "Join")}
    if len(targets) < 2:
        plan["blocker"] = "Joining needs at least two selected regions"
    if not confirm:
        return {"ok": "blocker" not in plan, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    if "blocker" in plan:
        return {"ok": False, "dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if source == "criteria":
        _apply_selection(app, targets)
    before = len(snap)
    leaf = "Join per Tracks" if per_track else "Join"
    menu = press_menu(app, [
        ["Edit", "Bounce and Join", leaf],
        ["Edit", "Bounce or Join", leaf],
        ["Edit", "Join", "Regions"],
    ])
    time.sleep(0.5)
    after = _snapshot_regions(app)
    return {"dry_run": False, "plan": plan, "menu": menu, "regions_before": before, "regions_after": len(after),
            "verified": bool(menu.get("pressed")) and len(after) < before, "live_verified": LIVE_VERIFIED}


def copy_regions(
    tracks: list[str] | str | None = None,
    region_indices: list[int] | None = None,
    start_bar: float | None = None,
    end_bar: float | None = None,
    use_current_selection: bool = True,
) -> dict[str, Any]:
    """Copy regions to the clipboard (Edit > Copy). Selects by criteria or uses the current selection.

    Not yet live-verified.
    """
    app = _app(activate=True)
    snap, targets, source = _resolve_targets(app, tracks, region_indices, start_bar, end_bar, False,
                                             use_current_selection)
    if not targets:
        raise RuntimeError("No regions selected to copy")
    sel = _apply_selection(app, targets) if source == "criteria" else {"selected": _selected(snap)}
    menu = press_menu(app, [["Edit", "Copy"]])
    return {"regions": [_public(t) for t in targets], "selection": sel, "menu": menu,
            "verified": bool(menu.get("pressed")), "live_verified": LIVE_VERIFIED}


def paste_regions(track: str | None = None, bar: int | None = None, beat: int = 1) -> dict[str, Any]:
    """Paste clipboard regions (Edit > Paste) onto a track at a bar/beat (or at the playhead).

    Verifies that the region count increased. Not yet live-verified.
    """
    from .regions import set_playhead
    from .architecture import _select_headers
    app = _app(activate=True)
    before = _snapshot_regions(app)
    info: dict[str, Any] = {}
    if track:
        info["selected_track"] = _select_headers(app, [track])
    if bar is not None:
        info["playhead"] = set_playhead(int(bar), int(beat))
    menu = press_menu(app, [["Edit", "Paste"]])
    time.sleep(0.5)
    after = _snapshot_regions(app)
    new = [(_public(r)) for r in after if r["selected"]]
    return {**info, "menu": menu, "regions_before": len(before), "regions_after": len(after),
            "selected_after": new, "verified": len(after) > len(before), "live_verified": LIVE_VERIFIED}


def duplicate_regions(
    tracks: list[str] | str | None = None,
    region_indices: list[int] | None = None,
    start_bar: float | None = None,
    end_bar: float | None = None,
    copies: int = 1,
    use_current_selection: bool = True,
) -> dict[str, Any]:
    """Duplicate regions to the right on the same track (Edit > Repeat > Once), repeated 'copies' times.

    Not yet live-verified.
    """
    if copies < 1:
        raise ValueError("copies must be >= 1")
    app = _app(activate=True)
    snap, targets, source = _resolve_targets(app, tracks, region_indices, start_bar, end_bar, False,
                                             use_current_selection)
    if not targets:
        raise RuntimeError("No regions selected to duplicate")
    if source == "criteria":
        _apply_selection(app, targets)
    before = len(snap)
    menus = []
    for _ in range(int(copies)):
        menus.append(press_menu(app, [["Edit", "Repeat", "Once"], ["Edit", "Repeat"]]))
        time.sleep(0.3)
    after = _snapshot_regions(app)
    return {"regions": [_public(t) for t in targets], "menus": menus, "regions_before": before,
            "regions_after": len(after), "verified": len(after) >= before + len(targets) * copies,
            "live_verified": LIVE_VERIFIED}


def delete_regions(
    tracks: list[str] | str | None = None,
    region_indices: list[int] | None = None,
    start_bar: float | None = None,
    end_bar: float | None = None,
    confirm: bool = False,
    use_current_selection: bool = True,
) -> dict[str, Any]:
    """Delete regions (Edit > Delete). Selects by criteria or uses the current selection.

    Dry run unless confirm=True: the dry run lists exactly which regions would be deleted.
    Verified by the regions disappearing. Undo is available with the undo tool. Not yet live-verified.
    """
    app = _app(activate=True)
    snap, targets, source = _resolve_targets(app, tracks, region_indices, start_bar, end_bar, False,
                                             use_current_selection)
    plan = {"selection_source": source, "regions_to_delete": [_public(t) for t in targets], "menu": "Edit > Delete"}
    if not targets:
        plan["blocker"] = "No regions matched"
    if not confirm:
        return {"ok": "blocker" not in plan, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    if "blocker" in plan:
        return {"ok": False, "dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if source == "criteria":
        sel = _apply_selection(app, targets)
        if not sel["verified"]:
            return {"ok": False, "dry_run": False, "plan": plan, "selection": sel,
                    "error": "Selection did not match the plan; nothing deleted", "live_verified": LIVE_VERIFIED}
    before = len(snap)
    menu = press_menu(app, [["Edit", "Delete"]])
    time.sleep(0.5)
    after = _snapshot_regions(app)
    return {"dry_run": False, "plan": plan, "menu": menu, "regions_before": before, "regions_after": len(after),
            "verified": len(after) == before - len(targets), "live_verified": LIVE_VERIFIED}


def set_region_mute(track: str, region_index: int = 0, muted: bool | None = None) -> dict[str, Any]:
    """Mute/unmute one region (Region Inspector Mute checkbox). muted=None toggles. Verified by read-back.

    Not yet live-verified.
    """
    app = _app(activate=True)
    snap = _snapshot_regions(app)
    reg = _find_region(snap, track, region_index)
    _select_one(reg["track"], reg["region_index"])
    res = _inspector_checkbox(app, "Mute", muted)
    return {"region": _public(reg), **res, "live_verified": LIVE_VERIFIED}


def set_region_loop(track: str, region_index: int = 0, loop: bool | None = None) -> dict[str, Any]:
    """Turn region looping on/off (Region Inspector Loop checkbox). loop=None toggles. Verified by read-back.

    Not yet live-verified.
    """
    app = _app(activate=True)
    snap = _snapshot_regions(app)
    reg = _find_region(snap, track, region_index)
    _select_one(reg["track"], reg["region_index"])
    res = _inspector_checkbox(app, "Loop", loop)
    return {"region": _public(reg), **res, "live_verified": LIVE_VERIFIED}


def bounce_regions_in_place(
    tracks: list[str] | str | None = None,
    region_indices: list[int] | None = None,
    start_bar: float | None = None,
    end_bar: float | None = None,
    destination: str = "new_track",
    source: str = "leave",
    name: str | None = None,
    bypass_effect_plugins: bool | None = None,
    include_volume_pan_automation: bool | None = None,
    normalize: str | None = None,
    confirm: bool = False,
    use_current_selection: bool = True,
) -> dict[str, Any]:
    """Bounce selected regions in place (File > Bounce > Regions in Place).

    destination: 'new_track' (default, non-destructive) or 'selected_track' (replaces the source regions).
    source: 'leave', 'mute' or 'delete' (only applies with new_track). Dry run unless confirm=True.
    Verified by new regions appearing. Not yet live-verified.
    """
    dest = _norm(destination).replace(" ", "_")
    src = _norm(source)
    if dest not in ("new_track", "selected_track"):
        raise ValueError("destination must be 'new_track' or 'selected_track'")
    if src not in ("leave", "mute", "delete"):
        raise ValueError("source must be 'leave', 'mute' or 'delete'")
    if normalize is not None and _norm(normalize) not in ("off", "overload protection only", "on"):
        raise ValueError("normalize must be 'off', 'overload protection only' or 'on'")
    app = _app(activate=True)
    snap, targets, sel_source = _resolve_targets(app, tracks, region_indices, start_bar, end_bar, False,
                                                 use_current_selection)
    plan = {"selection_source": sel_source, "regions": [_public(t) for t in targets],
            "menu": "File > Bounce > Regions in Place", "destination": dest, "source": src, "name": name,
            "replaces_source_regions": dest == "selected_track" or src == "delete"}
    if not targets:
        plan["blocker"] = "No regions selected"
    if not confirm:
        return {"ok": "blocker" not in plan, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    if "blocker" in plan:
        return {"ok": False, "dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if sel_source == "criteria":
        _apply_selection(app, targets)
    before_tracks = {r["track"] for r in snap}
    before = len(snap)
    menu = press_menu(app, [["File", "Bounce", "Regions in Place"]])
    dlg = _wait_dialog(app, 8.0)
    if dlg is None:
        raise RuntimeError("Bounce Regions In Place dialog did not appear")
    info: dict[str, Any] = {"menu": menu, "dialog_controls": _dialog_controls(dlg)}
    try:
        if name:
            field = next((n for n in _walk(dlg) if _attr(n, "AXRole") == "AXTextField"), None)
            if field is not None:
                _set(field, "AXValue", name)
        info["destination_set"] = _choose_radio(dlg, "New Track" if dest == "new_track" else "Selected Track")
        if dest == "new_track":
            info["source_set"] = _choose_radio(dlg, src.capitalize())
        if bypass_effect_plugins is not None:
            info["bypass_effect_plugins"] = _set_checkbox(dlg, "Bypass Effect", bypass_effect_plugins)
        if include_volume_pan_automation is not None:
            info["include_volume_pan_automation"] = _set_checkbox(dlg, "Volume/Pan", include_volume_pan_automation)
        if normalize is not None:
            info["normalize"] = _choose_popup(app, dlg, "Normalize", normalize)
        pressed = _press_dialog_button(dlg, ["OK", "Bounce"])
        if pressed is None:
            raise RuntimeError("OK button not found in Bounce Regions In Place dialog")
        info["accept_button"] = pressed
    except Exception:
        _cancel_dialog(dlg)
        raise
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and _wait_dialog(app, 0.3) is not None:
        time.sleep(0.5)
    time.sleep(0.5)
    after = _snapshot_regions(app)
    new_tracks = sorted({r["track"] for r in after} - before_tracks)
    return {"dry_run": False, "plan": plan, **info, "regions_before": before, "regions_after": len(after),
            "new_tracks": new_tracks, "verified": len(after) > before or bool(new_tracks) or dest == "selected_track",
            "live_verified": LIVE_VERIFIED}


@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, focus_tracks_area=True, panes={'Mixer': False, 'Editors': False}, preserve_windows=True))
def normalize_region_gain(
    tracks: list[str] | str | None = None,
    region_indices: list[int] | None = None,
    start_bar: float | None = None,
    end_bar: float | None = None,
    process: str | None = None,
    method: str | None = None,
    target_level: float | None = None,
    confirm: bool = False,
    use_current_selection: bool = True,
) -> dict[str, Any]:
    """Normalize region gain non-destructively (Functions > Normalize Region Gain, or the region shortcut menu).

    process: 'All Equally', 'Per Track Equally' or 'Regions Individually'. method: 'Peak' or 'Loudness'.
    target_level: dB (Peak) or LUFS (Loudness). Dry run unless confirm=True. Verifies by reading the Region
    Inspector gain afterwards. Not yet live-verified.
    """
    if process is not None and _norm(process) not in ("all equally", "per track equally", "regions individually"):
        raise ValueError("process must be 'All Equally', 'Per Track Equally' or 'Regions Individually'")
    if method is not None and _norm(method) not in ("peak", "loudness"):
        raise ValueError("method must be 'Peak' or 'Loudness'")
    app = _app(activate=True)
    snap, targets, sel_source = _resolve_targets(app, tracks, region_indices, start_bar, end_bar, False,
                                                 use_current_selection)
    plan = {"selection_source": sel_source, "regions": [_public(t) for t in targets],
            "menu": "Functions > Normalize Region Gain", "process": process, "method": method,
            "target_level": target_level}
    if not targets:
        plan["blocker"] = "No regions selected"
    if not confirm:
        return {"ok": "blocker" not in plan, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    if "blocker" in plan:
        return {"ok": False, "dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if sel_source == "criteria":
        _apply_selection(app, targets)
    from .regions import _ri_snapshot
    gain_before = None
    try:
        gain_before = _ri_snapshot(app).get("gain_db")
    except Exception:
        pass
    try:
        menu = _tracks_local_menu_choose(app, "Functions", [["Normalize Region Gain…"], ["Normalize Region Gain"]])
    except RuntimeError:
        try:
            menu = press_menu(app, [["Functions", "Normalize Region Gain"]])
        except RuntimeError:
            menu = _context_menu_choose(app, targets[0], [["Normalize Region Gain"], ["Processing", "Normalize Region Gain"]])
    dlg = _wait_dialog(app, 8.0)
    if dlg is None:
        raise RuntimeError("Normalize Gain dialog did not appear")
    info: dict[str, Any] = {"menu": menu, "dialog_controls": _dialog_controls(dlg)}
    try:
        if process:
            info["process"] = _choose_popup(app, dlg, "Process", process)
        if method:
            info["method"] = _choose_popup(app, dlg, "Method", method)
        if target_level is not None:
            sliders = [n for n in _walk(dlg) if _attr(n, "AXRole") in ("AXSlider", "AXTextField")]
            if sliders:
                _set(sliders[0], "AXValue", float(target_level))
                time.sleep(0.2)
                info["target_level_set"] = _attr(sliders[0], "AXValue")
        pressed = _press_dialog_button(dlg, ["Apply", "OK"])
        if pressed is None:
            raise RuntimeError("Apply button not found in Normalize Gain dialog")
        info["accept_button"] = pressed
    except Exception:
        _cancel_dialog(dlg)
        raise
    time.sleep(0.5)
    gain_after = None
    try:
        gain_after = _ri_snapshot(app).get("gain_db")
    except Exception:
        pass
    return {"dry_run": False, "plan": plan, **info, "gain_before_db": gain_before, "gain_after_db": gain_after,
            "verified": gain_after is not None, "live_verified": LIVE_VERIFIED}


def _tracks_local_menu_choose(app: Any, button_desc: str, paths: Sequence[Sequence[str]]) -> dict[str, Any]:
    """Open a local Tracks-area AXMenuButton (e.g. 'Functions') via pure AXPress and press a matching item."""
    import threading
    from . import popup_menu as pm
    from .regions import _focus_tracks_area
    _focus_tracks_area(app)
    b = pm.AXBackend(app)
    wins = _attr(app, "AXWindows") or []
    btn = None
    want_desc = button_desc.strip().lower()
    from collections import deque
    for w in wins:
        if "Tracks" in str(_attr(w, "AXTitle") or ""):
            q = deque([(w, 0)])
            while q:
                el, d = q.popleft()
                if _attr(el, "AXRole") == "AXMenuButton":
                    desc = str(_attr(el, "AXDescription") or _attr(el, "AXTitle") or "").strip().lower()
                    if desc == want_desc:
                        btn = el
                        break
                if d < 6:
                    for k in (_attr(el, "AXChildren") or []):
                        q.append((k, d + 1))
            if btn is not None:
                break
    if btn is None:
        raise RuntimeError(f"Tracks local menu button {button_desc!r} not found")
    t = threading.Thread(target=lambda: b.perform(btn, "AXPress"), daemon=True)
    t.start()
    menu_el = None
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        kids = _attr(btn, "AXChildren") or []
        menu_el = next((k for k in kids if _attr(k, "AXRole") == "AXMenu"), None)
        if menu_el is not None:
            break
        time.sleep(0.05)
    if menu_el is None:
        t.join(0.5)
        raise RuntimeError(f"Tracks local menu {button_desc!r} did not open")
    items = pm.walk_menu(b, menu_el)
    for p in paths:
        m = pm.match_path(items, list(p))
        if m and m.get("_el") is not None:
            if m.get("enabled") is False:
                b.perform(menu_el, "AXCancel")
                t.join(0.5)
                raise RuntimeError(f"Menu item {list(p)} in {button_desc!r} is disabled")
            b.perform(m["_el"], "AXPress")
            t.join(0.8)
            time.sleep(0.25)
            return {"local_menu": button_desc, "path": list(p), "pressed": True}
    b.perform(menu_el, "AXCancel")
    t.join(0.5)
    raise RuntimeError(f"None of {[list(p) for p in paths]} found in Tracks {button_desc!r} menu")


def _context_menu_choose(app: Any, region: dict[str, Any], paths: Sequence[Sequence[str]]) -> dict[str, Any]:
    """Open a region's shortcut menu (AXShowMenu first, then Quartz right-click fallback) and press an item path."""
    import Quartz
    from . import popup_menu as pm
    from .regions import _focus_tracks_area
    _focus_tracks_area(app)
    snap = _snapshot_regions(app)
    cur = next((r for r in snap if _key(r) == _key(region)), None)
    if cur is None or not cur["_rect"]:
        raise RuntimeError("Region not found for shortcut menu")
    b = pm.AXBackend(app)
    el = cur.get("_el")
    menus: list[Any] = []
    if el is not None:
        try:
            b.perform(el, "AXScrollToVisible")
            time.sleep(0.1)
        except Exception:
            pass
        try:
            if b.perform(el, "AXShowMenu") == 0:
                time.sleep(0.35)
                menus = pm.find_open_menus(b)
        except Exception:
            menus = []
    if not menus:
        snap = _snapshot_regions(app)
        cur = next((r for r in snap if _key(r) == _key(region)), cur)
        x, y, w, h = cur["_rect"]
        cx, cy = x + min(w / 2.0, 40.0), y + h / 2.0
        for t, btn in ((Quartz.kCGEventRightMouseDown, Quartz.kCGMouseButtonRight),
                       (Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight)):
            ev = Quartz.CGEventCreateMouseEvent(None, t, (cx, cy), btn)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.08)
        time.sleep(0.5)
        menus = pm.find_open_menus(b)
    if not menus:
        raise RuntimeError("Region shortcut menu did not open")
    items = pm.walk_menu(b, menus[0])
    for p in paths:
        m = pm.match_path(items, list(p))
        if m and m.get("_el") is not None:
            b.perform(m["_el"], "AXPress")
            time.sleep(0.5)
            return {"context_menu": True, "path": list(p), "pressed": True}
    pm.close_menus(b)
    raise RuntimeError(f"None of {[list(p) for p in paths]} found in the region shortcut menu")


def strip_silence(
    track: str,
    region_index: int = 0,
    threshold_percent: float | None = None,
    min_silence_s: float | None = None,
    pre_attack_ms: float | None = None,
    post_release_ms: float | None = None,
    search_zero_crossings: bool | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Remove silent passages from an audio region (Strip Silence / Remove Silence).

    Opens the region's shortcut menu with a right-click and chooses Split/Processing > Remove Silence,
    sets the Remove Silence window parameters that are given, clicks OK, and clicks Replace if asked.
    Dry run unless confirm=True. Verified by the track's region count. Not yet live-verified.
    """
    app = _app(activate=True)
    snap = _snapshot_regions(app)
    reg = _find_region(snap, track, region_index)
    plan = {"region": _public(reg), "route": "right-click region > Split > Remove Silence from Audio Region",
            "params": {"threshold_percent": threshold_percent, "min_silence_s": min_silence_s,
                       "pre_attack_ms": pre_attack_ms, "post_release_ms": post_release_ms,
                       "search_zero_crossings": search_zero_crossings}}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    _select_one(reg["track"], reg["region_index"])
    before = len([r for r in snap if r["track"] == reg["track"]])
    try:
        opened = _tracks_local_menu_choose(app, "Functions", [["Remove Silence from Audio Region…"],
                                                              ["Remove Silence from Audio Region"],
                                                              ["Remove Silence"]])
    except RuntimeError:
        opened = _context_menu_choose(app, reg, [["Split", "Remove Silence from Audio Region"],
                                                 ["Remove Silence from Audio Region"], ["Remove Silence"],
                                                 ["Processing", "Remove Silence"]])
    win = _wait_dialog(app, 8.0, title_contains="silence") or _wait_dialog(app, 1.0)
    if win is None:
        raise RuntimeError("Remove Silence window did not appear")
    info: dict[str, Any] = {"opened": opened, "window_controls": _dialog_controls(win)}
    try:
        fields = [n for n in _walk(win) if _attr(n, "AXRole") in ("AXSlider", "AXTextField")]
        wanted = [threshold_percent, min_silence_s, pre_attack_ms, post_release_ms]
        for val, fld in zip(wanted, fields):
            if val is not None:
                _set(fld, "AXValue", float(val))
                time.sleep(0.15)
        if search_zero_crossings is not None:
            info["search_zero_crossings"] = _set_checkbox(win, "Zero Crossings", search_zero_crossings)
        pressed = _press_dialog_button(win, ["OK"])
        if pressed is None:
            raise RuntimeError("OK button not found in Remove Silence window")
    except Exception:
        _cancel_dialog(win)
        raise
    time.sleep(0.6)
    ask = _wait_dialog(app, 1.5, exclude=[])
    if ask is not None:
        info["replace_prompt"] = _press_dialog_button(ask, ["Replace"])
    time.sleep(0.5)
    after = _snapshot_regions(app)
    count = len([r for r in after if r["track"] == reg["track"]])
    return {"dry_run": False, "plan": plan, **info, "regions_before": before, "regions_after": count,
            "verified": count != before, "live_verified": LIVE_VERIFIED}


TOOLS = {
    "list_regions": list_regions,
    "select_regions": select_regions,
    "move_region": move_region,
    "trim_region": trim_region,
    "split_region_at_bar": split_region_at_bar,
    "join_regions": join_regions,
    "copy_regions": copy_regions,
    "paste_regions": paste_regions,
    "duplicate_regions": duplicate_regions,
    "delete_regions": delete_regions,
    "set_region_mute": set_region_mute,
    "set_region_loop": set_region_loop,
    "bounce_regions_in_place": bounce_regions_in_place,
    "normalize_region_gain": normalize_region_gain,
    "strip_silence": strip_silence,
}


# ---------------------------------------------------------------------------
# Event List (Region-level) pure-AX fallback for Logic 11.2.2 Position/Length
# ---------------------------------------------------------------------------

def _open_region_event_list() -> tuple[Any, Any, Any, bool]:
    """Open Window > Open Event List, step up via Leave Folder to Region level, and return (b, ev_win, tbl, opened_here)."""
    from . import project_ui as ui
    b = ui.connect()
    ev_win = next((w for w in b.windows() if "event list" in str(b.title(w) or "").lower()), None)
    opened_here = False
    if ev_win is None:
        ui.press_menu(b, [["Window", "Open Event List"]])
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            ev_win = next((w for w in b.windows() if "event list" in str(b.title(w) or "").lower()), None)
            if ev_win is not None:
                break
            time.sleep(0.08)
        if ev_win is None:
            raise RuntimeError("Event List window did not open via Window > Open Event List")
        opened_here = True
    tbl = None
    for _ in range(4):
        nodes = ui.walk(b, ev_win, depth=8, budget=500)
        tbl = next((n for n in nodes if b.role(n) == "AXTable"), tbl)
        up = next(
            (n for n in nodes if b.role(n) == "AXButton" and str(b.attr(n, "AXDescription") or "") == "Leave Folder"),
            None,
        )
        if up is not None and b.attr(up, "AXEnabled") is not False:
            b.perform(up, "AXPress")
            time.sleep(0.18)
            tbl = None
        else:
            break
    if tbl is None:
        nodes = ui.walk(b, ev_win, depth=8, budget=500)
        tbl = next((n for n in nodes if b.role(n) == "AXTable"), None)
    return b, ev_win, tbl, opened_here


def _close_event_list(b: Any, ev_win: Any, opened_here: bool) -> None:
    if not opened_here or ev_win is None:
        return
    try:
        cb = b.attr(ev_win, "AXCloseButton")
        if cb is not None:
            b.perform(cb, "AXPress")
            time.sleep(0.1)
    except Exception:
        pass


def _event_list_selected_sliders(b: Any, ev_win: Any, tbl: Any, col_index: int) -> list[Any]:
    """Return the 4 Segment AXSliders from the selected row's cell at col_index (2=Position, 5=Length)."""
    from . import project_ui as ui
    if tbl is None:
        nodes = ui.walk(b, ev_win, depth=8, budget=500)
        tbl = next((n for n in nodes if b.role(n) == "AXTable"), None)
    if tbl is None:
        return []
    sel = list(b.attr(tbl, "AXSelectedRows") or [])
    if not sel:
        return []
    cells = b.children(sel[0])
    if col_index >= len(cells):
        return []
    return [x for x in ui.walk(b, cells[col_index], depth=3, budget=24) if b.role(x) == "AXSlider"]


def _event_list_read_position(col_index: int) -> dict[str, Any] | None:
    b, ev_win, tbl, opened_here = _open_region_event_list()
    try:
        sliders = _event_list_selected_sliders(b, ev_win, tbl, col_index)
        if not sliders:
            return None
        vals: list[int] = []
        for s in sliders[:4]:
            v = b.attr(s, "AXValue")
            vals.append(int(round(float(v))) if isinstance(v, (int, float)) else 0)
        while len(vals) < 4:
            vals.append(0)
        pos = tuple(vals)
        return {"position": list(pos), "bars": position_to_bars(pos), "controls": len(sliders), "source": "event_list"}
    finally:
        _close_event_list(b, ev_win, opened_here)


def _event_list_write_segments(col_index: int, targets: tuple[float, float, float, float]) -> bool:
    from . import global_tracks as gt
    b, ev_win, tbl, opened_here = _open_region_event_list()
    try:
        sliders = _event_list_selected_sliders(b, ev_win, tbl, col_index)
        if len(sliders) < 2:
            raise RuntimeError(f"Event List selected region row did not expose sliders in column {col_index}")
        for seg_idx, target in enumerate(targets[:len(sliders)]):
            def _refetch(si: int = seg_idx) -> Any:
                for _ in range(4):
                    fresh = _event_list_selected_sliders(b, ev_win, tbl, col_index)
                    if si < len(fresh):
                        return fresh[si]
                    time.sleep(0.05)
                return None
            for _attempt in range(2):
                cur_el = _refetch()
                if cur_el is None:
                    break
                cur_val = b.attr(cur_el, "AXValue")
                if isinstance(cur_val, (int, float)) and abs(float(cur_val) - float(target)) <= 0.01:
                    break
                gt._set_slider_number(b, cur_el, float(target), tolerance=0.01, refetch=_refetch)
                time.sleep(0.08)
        time.sleep(0.15)
        return True
    finally:
        _close_event_list(b, ev_win, opened_here)


def _move_region_to_track_menu(src_track: str, to_track: str) -> dict[str, Any]:
    """Move the currently selected region to another track via pure-AX Edit > Cut + select track + Edit > Paste at Original Position."""
    from . import project_ui as ui, regions as trk
    b = ui.connect()
    ui.press_menu(b, [["Edit", "Cut"]])
    time.sleep(0.25)
    sel_res = trk.select_track(to_track)
    time.sleep(0.25)
    ui.press_menu(b, [["Edit", "Paste at Original Position"]])
    time.sleep(0.3)
    return {"method": "edit_cut_paste_original_position", "from": src_track, "to": to_track, "select_track": sel_res}
