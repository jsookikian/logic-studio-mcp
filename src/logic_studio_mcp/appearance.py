"""Zero-keystroke Logic Pro 11.2.2 track color and track icon control.

Findings on Logic Pro 11.2.2 (verified live):
- Track > Assign Track Color... opens a "Color" AXDialog with 97 AXButton swatches
  (one default swatch plus a 4 x 24 grid). The swatches carry no names. AXPress on a
  swatch returns success but does NOT change the color. A CGEvent mouse click (not a
  keystroke) on the swatch center, located from its AXPosition/AXSize, does apply it.
- Track > Assign Track Icon... opens an AXPopover: category AXOutline rows (Drums,
  Percussion, Bass, Guitar, Keyboards, Strings, Wind, Sound Effects, Other, Custom
  Icons) selectable with AXSelected, and icon cells whose AXImage descriptions name
  the icon (e.g. "Icon e guitar 1"). Selecting/pressing a cell via AX does not apply
  it; a double mouse click on the cell applies the icon and closes the popover.
- Track color/icon are not exposed as AX attributes, so verification reads pixels
  from a screenshot of the track header (Screen Recording permission required).
"""
from __future__ import annotations

from . import log as _log

from . import locale_strings as _locale

from .locale_strings import ui as _L, read_ax as _locale_ax

import subprocess
import tempfile
import time
from typing import Any

import ApplicationServices as AS
import Quartz

from .plugins import _get_logic_app, _get_main_window

# Grid geometry of the Color dialog: columns left->right, rows top->bottom.
_COL_X0 = -38.0
_COL_DX = 28.0
_ROW_Y = (-593.0, -573.0, -553.0, -533.0)

# Named colors -> (row, col) in the 4x24 grid, chosen on the second (medium) row.
NAMED_COLORS: dict[str, tuple[int, int]] = {
    "red": (1, 0),
    "orange": (1, 2),
    "yellow": (1, 4),
    "green": (1, 8),
    "teal": (1, 12),
    "blue": (1, 15),
    "purple": (1, 19),
    "pink": (1, 22),
}

ICON_CATEGORIES = [
    "Drums", "Percussion", "Bass", "Guitar", "Keyboards", "Strings", "Wind",
    "Sound Effects", "Other", "Custom Icons",
]


def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    return int(AS.AXUIElementPerformAction(el, "AXPress"))


def _rect(el: Any) -> tuple[float, float, float, float] | None:
    pos_v = _attr(el, "AXPosition")
    sz_v = _attr(el, "AXSize")
    if pos_v is None or sz_v is None:
        return None
    ok1, pt = AS.AXValueGetValue(pos_v, AS.kAXValueCGPointType, None)
    ok2, sz = AS.AXValueGetValue(sz_v, AS.kAXValueCGSizeType, None)
    if ok1 and ok2:
        return float(pt.x), float(pt.y), float(sz.width), float(sz.height)
    return None


def _click(x: float, y: float, clicks: int = 1) -> None:
    for i in range(1, clicks + 1):
        for t in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            ev = Quartz.CGEventCreateMouseEvent(None, t, (x, y), Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, i)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.05)
        time.sleep(0.08)


def _menu_item(app: Any, menu: str, title: str) -> Any:
    mb = _attr(app, "AXMenuBar")
    m = next(x for x in _children(mb) if _locale.exact(_attr(x, "AXTitle"), menu))
    for mi in _children(_children(m)[0]):
        if _locale.exact(str(_attr(mi, "AXTitle") or ""), title):
            return mi
    raise RuntimeError(f"Menu item {menu} > {title} not found")


def _menu_title(app: Any, menu: str, prefix: str) -> str | None:
    mb = _attr(app, "AXMenuBar")
    m = next(x for x in _children(mb) if _locale.exact(_attr(x, "AXTitle"), menu))
    for mi in _children(_children(m)[0]):
        t = str(_attr(mi, "AXTitle") or "")
        if prefix in t:
            return t
    return None


def _windows(app: Any) -> list[Any]:
    return list(_attr(app, "AXWindows") or [])


def _track_headers(app: Any) -> list[Any]:
    """Find the Tracks header container with a bounded walk.

    The unbounded DFS used before visited the Apple Loops browser first (100k+ AX nodes,
    10-20 s, occasionally minutes). Search the "Tracks" group first and cap nodes/depth/time.
    """
    win = _get_main_window(app)
    top = _children(win)
    roots = [c for c in top if _attr(c, "AXDescription") == _L("Tracks")] or [win]
    deadline = time.monotonic() + 8.0
    budget = 6000
    for root in roots:
        stack = [(root, 0)]
        while stack:
            e, d = stack.pop()
            budget -= 1
            if budget <= 0 or time.monotonic() > deadline:
                break
            if _attr(e, "AXDescription") == _L("Tracks header"):
                return [k for k in _children(e) if _attr(k, "AXRole") == "AXLayoutItem"]
            if d < 10:
                kids = _children(e)
                stack.extend((k, d + 1) for k in reversed(kids))
    raise RuntimeError("Tracks header not found (bounded AX search)")


def _find_header(app: Any, track: str) -> tuple[Any, str]:
    q = track.strip().lower()
    partial = None
    names = []
    for it in _track_headers(app):
        d = str(_attr(it, "AXDescription") or "")
        names.append(d)
        if "“" in d:
            nm = d.split("“", 1)[1].split("”", 1)[0]
        else:
            nm = d
        if nm.strip().lower() == q:
            return it, nm
        if partial is None and q in nm.lower():
            partial = (it, nm)
    if partial:
        return partial
    raise ValueError(f"Track {track!r} not found in track headers. Available: {names}")


def selected_tracks() -> list[str]:
    _, app = _get_logic_app(activate=False)
    out = []
    for it in _track_headers(app):
        if _attr(it, "AXSelected"):
            d = str(_attr(it, "AXDescription") or "")
            out.append(d.split("“", 1)[1].split("”", 1)[0] if "“" in d else d)
    return out


def _select_track_mcu(track: str) -> None:
    from . import routing as R
    from .mcu import LogicMcu
    mcu = R._BOUND_MCU
    own = mcu is None
    if own:
        mcu = LogicMcu("LogicMCP")
    try:
        mcu.connect()
        time.sleep(0.3)
        ch, _ = R._locate_mcu_channel(mcu, track)
        mcu._send_button(0x18 + ch - 1)
        time.sleep(0.4)
    finally:
        try:
            mcu._send_button(0x28)
            time.sleep(0.2)
            R._restore_mcu_view(mcu, 0)
        except Exception:
            pass
        if own:
            try:
                mcu.close()
            except Exception:
                pass


def _ensure_selected(app: Any, track: str) -> str:
    _, nm = _find_header(app, track)
    sel = selected_tracks()
    if not (len(sel) == 1 and sel[0].lower() == nm.lower()):
        try:
            from .architecture import _select_headers
            _select_headers(app, [nm])
        except Exception:
            pass
    sel = selected_tracks()
    if not (len(sel) == 1 and sel[0].lower() == nm.lower()):
        _select_track_mcu(nm)
    sel = selected_tracks()
    if not (len(sel) == 1 and sel[0].lower() == nm.lower()):
        raise RuntimeError(f"Could not make {nm!r} the single selected track (selected: {sel})")
    return nm


# ---------------- pixel sampling ----------------

class _Shot:
    def __init__(self, rect: tuple[float, float, float, float] | None = None) -> None:
        from AppKit import NSBitmapImageRep
        import os
        self.displays = []
        tmp = tempfile.mkdtemp(prefix="logic-appearance-")
        if rect is not None and rect[2] > 0 and rect[3] > 0:
            rx, ry, rw, rh = rect
            p = f"{tmp}/rect.png"
            _log.subprocess_run(
                ["screencapture", "-x", "-R", f"{int(rx)},{int(ry)},{int(rw)},{int(rh)}", p],
                capture_output=True,
                timeout=8,
            )
            if os.path.exists(p):
                rep = NSBitmapImageRep.imageRepWithContentsOfFile_(p)
                if rep is not None:
                    self.displays.append((rep, float(int(rx)), float(int(ry)), float(int(rw)), float(int(rh))))
                    return
        paths = [f"{tmp}/d{i}.png" for i in range(1, 4)]
        _log.subprocess_run(["screencapture", "-x", *paths], capture_output=True, timeout=15)
        from AppKit import NSScreen
        screens = list(NSScreen.screens() or [])
        for p, scr in zip(paths, screens):
            if not os.path.exists(p):
                continue
            rep = NSBitmapImageRep.imageRepWithContentsOfFile_(p)
            if rep is None:
                continue
            fr = scr.frame()
            primary_h = float(screens[0].frame().size.height)
            ox = float(fr.origin.x)
            oy = primary_h - (float(fr.origin.y) + float(fr.size.height))
            self.displays.append((rep, ox, oy, float(fr.size.width), float(fr.size.height)))

    def px(self, sx: float, sy: float) -> tuple[int, int, int] | None:
        for rep, ox, oy, w, h in self.displays:
            if ox <= sx < ox + w and oy <= sy < oy + h:
                scale = rep.pixelsWide() / w
                c = rep.colorAtX_y_(int((sx - ox) * scale), int((sy - oy) * scale))
                if c is None:
                    return None
                return tuple(int(round(v * 255)) for v in (c.redComponent(), c.greenComponent(), c.blueComponent()))
        return None


def _rgb_dist(a: tuple[int, int, int] | None, b: tuple[int, int, int] | None) -> float:
    if a is None or b is None:
        return 999.0
    return float(abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2]))


def _median_rgb(samples: list[tuple[int, int, int]]) -> tuple[int, int, int] | None:
    if not samples:
        return None
    rs = sorted(p[0] for p in samples)
    gs = sorted(p[1] for p in samples)
    bs = sorted(p[2] for p in samples)
    mid = len(samples) // 2
    return (rs[mid], gs[mid], bs[mid])


def read_track_appearance(track: str) -> dict[str, Any]:
    """Read a track's header color bar and icon region from a screenshot using child AX rects."""
    _, app = _get_logic_app(activate=False)
    it, nm = _find_header(app, track)
    x, y, w, h = _rect(it)
    focus_rect = None
    right_edge_min = None
    for ch in _children(it):
        r = _attr(ch, "AXRole")
        d = str(_attr(ch, "AXDescription") or "")
        cr = _rect(ch)
        if cr is None:
            continue
        if r == "AXRadioButton" and ("focus" in d.lower() or cr[2] <= 28.0):
            focus_rect = cr
        elif r in ("AXCheckBox", "AXTextField") and cr[0] > x + 28.0:
            if right_edge_min is None or cr[0] < right_edge_min:
                right_edge_min = cr[0]

    shot = _Shot((x, y, w, h))
    # Color bar lies inside the 'Has Focus' child rect (typically x+10..x+30); take median of 3x3 grid to ignore track number text.
    if focus_rect is not None:
        fx, fy, fw, fh = focus_rect
        bar_pts = [
            shot.px(fx + fw * ux, fy + fh * uy)
            for ux in (0.25, 0.55, 0.80)
            for uy in (0.18, 0.50, 0.82)
        ]
    else:
        bar_pts = [
            shot.px(x + dx, y + h * uy)
            for dx in (12.0, 16.0, 20.0)
            for uy in (0.20, 0.50, 0.80)
        ]
    bar_valid = [p for p in bar_pts if p is not None]
    bar = _median_rgb(bar_valid) or shot.px(x + 16, y + h / 2)

    # Icon sits between the color bar right edge and Mute/name left edge, vertically centered in the header.
    ix0 = (focus_rect[0] + focus_rect[2] + 4.0) if focus_rect is not None else (x + 32.0)
    ix1 = (right_edge_min - 4.0) if (right_edge_min is not None and right_edge_min > ix0 + 12.0) else (ix0 + 40.0)
    iw = max(8.0, ix1 - ix0)
    icon_grid: list[tuple[int, int, int] | None] = [
        shot.px(ix0 + iw * ux, y + h * uy)
        for uy in (0.20, 0.35, 0.50, 0.65, 0.80)
        for ux in (0.15, 0.32, 0.50, 0.68, 0.85)
    ]
    valid_icon = [p for p in icon_grid if p is not None]
    # Pick the pixel furthest from header background gray (most saturated / distinct icon pixel)
    bg = shot.px(ix0 + 1.0, y + 4.0) or (115, 115, 115)
    icon = max(valid_icon, key=lambda p: (max(p) - min(p)) + 0.5 * _rgb_dist(p, bg)) if valid_icon else shot.px(ix0 + iw * 0.5, y + h * 0.5)
    return {
        "track": nm,
        "color_bar_rgb": bar,
        "icon_rgb": icon,
        "icon_grid": icon_grid,
        "header_rect": (x, y, w, h),
    }


def _close_color_window(app: Any) -> bool:
    closed = False
    for w in _windows(app):
        if _attr(w, "AXTitle") == _L("Color"):
            cb = next((k for k in _children(w) if _attr(k, "AXDescription") == _L("close")), None)
            if cb is not None:
                _press(cb)
                closed = True
                time.sleep(0.5)
    return closed


def _color_window(app: Any) -> Any | None:
    return next((w for w in _windows(app) if _attr(w, "AXTitle") == _L("Color")), None)


def _open_color_window(app: Any) -> Any:
    w = _color_window(app)
    if w is None:
        _press(_menu_item(app, _L("Track"), _L("Assign Track Color…")))
        for _ in range(20):
            time.sleep(0.15)
            w = _color_window(app)
            if w is not None:
                break
    if w is None:
        raise RuntimeError("Logic Color window did not open")
    return w


def _swatches(w: Any) -> list[tuple[tuple[float, float, float, float], Any]]:
    out = []
    stack = [w]
    while stack:
        e = stack.pop()
        if _attr(e, "AXRole") == "AXButton" and _attr(e, "AXDescription") != _L("close"):
            r = _rect(e)
            if r:
                out.append((r, e))
        stack.extend(_children(e))
    return out


def list_track_colors() -> dict[str, Any]:
    """List supported color names and the palette grid layout (4 rows x 24 columns, plus default)."""
    return {
        "named_colors": {k: {"row": v[0], "col": v[1]} for k, v in NAMED_COLORS.items()},
        "grid": {"rows": 4, "cols": 24, "row_order": "top_to_bottom", "col_order": "left_to_right"},
        "default_swatch": "color='default' selects the leftmost default/auto swatch",
        "note": "Palette swatches expose no AX names; positions come from the AXButton frames.",
    }


def _resolve_color(color: str | int, row: int | None, col: int | None) -> tuple[str, int | None, int | None]:
    if isinstance(color, str) and color.strip().lower() == "default":
        return "default", None, None
    if row is not None and col is not None:
        return "grid", int(row), int(col)
    if isinstance(color, str) and "," in color:
        a, b = color.split(",", 1)
        return "grid", int(a), int(b)
    if isinstance(color, int) or (isinstance(color, str) and color.strip().isdigit()):
        i = int(color)
        return "grid", i // 24, i % 24
    key = str(color).strip().lower()
    if key in NAMED_COLORS:
        r, c = NAMED_COLORS[key]
        return key, r, c
    raise ValueError(f"Unknown color {color!r}. Use one of {list(NAMED_COLORS)}, 'default', an index 0..95, or 'row,col'.")


def set_track_color(track: str, color: str | int, row: int | None = None, col: int | None = None) -> dict[str, Any]:
    """Set a track's color via Track > Assign Track Color and a mouse click on the AX-located swatch.

    color: name ('red','orange','yellow','green','teal','blue','purple','pink'), 'default',
    palette index 0..95, or 'row,col'. Closes the Color window afterwards.
    """
    if track.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    label, r, c = _resolve_color(color, row, col)
    appns, app = _get_logic_app(activate=True)
    nm = _ensure_selected(app, track)
    before = read_track_appearance(nm)
    was_open = _color_window(app) is not None
    target_rgb = None
    error = None
    try:
        w = _open_color_window(app)
        sw = _swatches(w)
        target = None
        for (x, y, bw, bh), b in sw:
            if label == "default":
                if x < _COL_X0 - 5:
                    target = (x, y, bw, bh)
            elif r is not None and 0 <= r < 4 and 0 <= c < 24:
                if abs(y - _ROW_Y[r]) < 3 and abs(x - (_COL_X0 + _COL_DX * c)) < 3:
                    target = (x, y, bw, bh)
        if target is None:
            raise RuntimeError(f"Swatch for {label} row={r} col={c} not found among {len(sw)} swatches")
        x, y, bw, bh = target
        target_rgb = _Shot((x, y, max(bw, 4.0), max(bh, 4.0))).px(x + bw / 2, y + bh / 2)
        _click(x + bw / 2, y + bh / 2)
        time.sleep(0.6)
    except Exception as exc:
        error = str(exc)
    finally:
        _close_color_window(app)
    after = read_track_appearance(nm)
    changed = before["color_bar_rgb"] != after["color_bar_rgb"]
    out = {
        "track": nm,
        "requested_color": color,
        "resolved": {"name": label, "row": r, "col": c},
        "swatch_rgb": target_rgb,
        "before": before,
        "after": after,
        "changed": changed,
        "method": "track_menu_color_window_mouse_click_on_ax_swatch",
        "color_window_was_open": was_open,
        "color_window_closed": _color_window(app) is None,
        "verified": bool(error is None and (changed or (target_rgb is not None and _rgb_dist(after["color_bar_rgb"], target_rgb) <= 60.0))),
        "note": "verified means the swatch was located and clicked and the Color window closed; compare before/after color_bar_rgb to confirm the visual change.",
    }
    if error:
        out["error"] = error
    return out


# ---------------- icons ----------------

def _find_popover(app: Any) -> Any | None:
    def walk(el: Any, d: int = 0) -> Any | None:
        if _attr(el, "AXRole") == "AXPopover":
            return el
        if d > 12:
            return None
        for k in _children(el):
            r = walk(k, d + 1)
            if r is not None:
                return r
        return None
    for w in _windows(app):
        r = walk(w)
        if r is not None:
            return r
    return None


def _popover_categories(pop: Any) -> list[tuple[str, Any]]:
    out = []
    for sa in _children(pop):
        for o in _children(sa):
            if _attr(o, "AXRole") == "AXOutline":
                for row in _children(o):
                    if _attr(row, "AXRole") != "AXRow":
                        continue
                    txt = None
                    st = [row]
                    while st and txt is None:
                        e = st.pop()
                        v = _attr(e, "AXValue")
                        if isinstance(v, str) and v:
                            txt = v
                        st.extend(_children(e))
                    if txt:
                        out.append((txt, row))
    return out


def _popover_icons(pop: Any) -> list[tuple[str, Any]]:
    out = []
    stack = [pop]
    while stack:
        e = stack.pop()
        if _attr(e, "AXRole") == "AXImage":
            out.append((str(_attr(e, "AXDescription") or ""), e))
        stack.extend(_children(e))
    return out


def _open_icon_popover(app: Any) -> Any:
    pop = _find_popover(app)
    if pop is None:
        _press(_menu_item(app, _L("Track"), _L("Assign Track Icon…")))
        for _ in range(25):
            time.sleep(0.15)
            pop = _find_popover(app)
            if pop is not None:
                break
    if pop is None:
        raise RuntimeError("Logic track icon popover did not open")
    return pop


def _close_icon_popover(app: Any) -> bool:
    pop = _find_popover(app)
    if pop is None:
        return True
    AS.AXUIElementPerformAction(pop, "AXCancel")
    time.sleep(0.5)
    return _find_popover(app) is None


def _norm_icon(s: str) -> str:
    s = s.strip().lower()
    if s.startswith("icon "):
        s = s[5:]
    return " ".join(s.replace("_", " ").replace("-", " ").split())


def list_track_icons(category: str | None = None) -> dict[str, Any]:
    """Open the track icon popover, enumerate categories and named icons, then close it."""
    appns, app = _get_logic_app(activate=True)
    result: dict[str, Any] = {}
    try:
        pop = _open_icon_popover(app)
        cats = _popover_categories(pop)
        result["categories"] = [n for n, _ in cats]
        targets = [category] if category else [n for n, _ in cats if n != "Custom Icons"]
        icons: dict[str, list[str]] = {}
        for cat in targets:
            row = next((rw for n, rw in _popover_categories(pop) if n.lower() == cat.lower()), None)
            if row is None:
                icons[cat] = []
                continue
            AS.AXUIElementSetAttributeValue(row, "AXSelected", True)
            time.sleep(0.6)
            pop = _find_popover(app) or pop
            icons[cat] = [n for n, _ in _popover_icons(pop) if n]
        result["icons"] = icons
    finally:
        result["popover_closed"] = _close_icon_popover(app)
    return result


def set_track_icon(track: str, icon: str, category: str | None = None) -> dict[str, Any]:
    """Set a track icon via Track > Assign Track Icon: select category (AXSelected), double-click the icon cell.

    icon: icon name as exposed by AXImage description, e.g. 'guitar 1', 'Icon e guitar 2', 'audio track'.
    """
    if track.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    appns, app = _get_logic_app(activate=True)
    nm = _ensure_selected(app, track)
    before = read_track_appearance(nm)
    want = _norm_icon(icon)
    error = None
    matched = None
    searched: dict[str, list[str]] = {}
    closed = None
    try:
        pop = _open_icon_popover(app)
        cats = [n for n, _ in _popover_categories(pop)]
        order = [category] if category else [c for c in cats if c != "Custom Icons"]
        for cat in order:
            row = next((rw for n, rw in _popover_categories(pop) if n.lower() == cat.lower()), None)
            if row is None:
                continue
            AS.AXUIElementSetAttributeValue(row, "AXSelected", True)
            time.sleep(0.6)
            pop = _find_popover(app) or pop
            icons = _popover_icons(pop)
            searched[cat] = [n for n, _ in icons if n]
            hit = next((e for n, e in icons if n and _norm_icon(n) == want), None)
            if hit is None:
                hit = next((e for n, e in icons if n and want in _norm_icon(n)), None)
            if hit is not None:
                x, y, w, h = _rect(hit)
                matched = {"category": cat, "icon": _attr(hit, "AXDescription")}
                _click(x + w / 2, y + h / 2, clicks=2)
                time.sleep(0.8)
                break
        if matched is None:
            raise RuntimeError(f"Icon {icon!r} not found. Visible icons: {searched}")
    except Exception as exc:
        error = str(exc)
    finally:
        closed = _close_icon_popover(app)
    after = read_track_appearance(nm)
    out = {
        "track": nm,
        "requested_icon": icon,
        "matched": matched,
        "before": before,
        "after": after,
        "changed": (before.get("icon_grid") != after.get("icon_grid")) or (before["icon_rgb"] != after["icon_rgb"]),
        "method": "track_menu_icon_popover_category_axselected_double_mouse_click",
        "popover_closed": closed,
        "verified": bool(error is None and matched is not None and ((before.get("icon_grid") != after.get("icon_grid")) or (before["icon_rgb"] != after["icon_rgb"]))),
    }
    if error:
        out["error"] = error
        out["icons_seen"] = searched
    return out


def _header_names(app: Any) -> list[str]:
    out = []
    for it in _track_headers(app):
        d = str(_attr(it, "AXDescription") or "")
        out.append(d.split("“", 1)[1].split("”", 1)[0] if "“" in d else d)
    return out


def _focused_rename_field(app: Any) -> Any | None:
    f = _attr(app, "AXFocusedUIElement")
    if f is None or _attr(f, "AXRole") != "AXTextField":
        return None
    parent = _attr(f, "AXParent")
    if parent is None or _attr(parent, "AXDescription") != _L("Tracks header"):
        return None
    return f


def _cancel_rename(app: Any) -> None:
    f = _focused_rename_field(app)
    if f is not None:
        AS.AXUIElementPerformAction(f, "AXCancel")
        time.sleep(0.4)


def rename_track(track: str, new_name: str) -> dict[str, Any]:
    """Rename a track with zero keystrokes.

    Verified on Logic Pro 11.2.2: Track > Rename Track opens the live track-header name
    editor (AXTextField inside "Tracks header", AXValue settable, exposes AXConfirm).
    Setting AXValue and performing AXConfirm commits the new name. No keystrokes or
    clipboard are used.
    """
    if track.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    new_name = str(new_name)
    if not new_name.strip():
        raise ValueError("new_name must not be empty")
    appns, app = _get_logic_app(activate=True)
    nm = _ensure_selected(app, track)
    before_names = _header_names(app)
    method = "track_menu_rename_ax_set_value_ax_confirm"
    error = None
    field_before = None
    try:
        if not _attr(app, "AXFrontmost"):
            appns.activateWithOptions_(1 << 1)
            time.sleep(0.4)
        _press(_menu_item(app, _L("Track"), _L("Rename Track")))
        f = None
        for _ in range(20):
            time.sleep(0.15)
            f = _focused_rename_field(app)
            if f is not None:
                break
        if f is None:
            raise RuntimeError("Rename editor did not become the focused track-header text field")
        field_before = _attr(f, "AXValue")
        if str(field_before or "").strip() != nm.strip():
            raise RuntimeError(f"Focused rename field shows {field_before!r}, expected {nm!r}; aborting")
        err = int(AS.AXUIElementSetAttributeValue(f, "AXValue", new_name))
        time.sleep(0.25)
        if str(_attr(f, "AXValue")) != new_name:
            raise RuntimeError(f"AXValue write did not stick (err={err}, value={_attr(f, 'AXValue')!r})")
        cerr = int(AS.AXUIElementPerformAction(f, "AXConfirm"))
        time.sleep(0.7)
        if cerr != 0:
            raise RuntimeError(f"AXConfirm failed ({cerr})")
    except Exception as exc:
        error = str(exc)
    finally:
        _cancel_rename(app)
    after_names = _header_names(app)
    renamed = new_name in after_names and (nm not in after_names or nm == new_name)
    out = {
        "track": nm,
        "new_name": new_name,
        "field_before": field_before,
        "renamed": bool(renamed),
        "verified": bool(renamed) and error is None,
        "method": method,
        "keystrokes_used": 0,
        "track_names_after": after_names,
    }
    if error:
        out["error"] = error
    return out
