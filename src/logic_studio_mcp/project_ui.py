"""Shared bounded Accessibility helpers for global, automation, mastering and recording tools."""
from __future__ import annotations

from . import log as _log

import math
import re
import time
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Sequence

from . import popup_menu as pm

BUTTONS = ("AXButton", "AXMenuButton", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXDisclosureTriangle")
POPUPS = ("AXPopUpButton", "AXMenuButton", "AXButton")
CONTROLS = ("AXTextField", "AXSlider", "AXPopUpButton", "AXMenuButton", "AXCheckBox", "AXRadioButton",
            "AXIncrementor", "AXComboBox", "AXButton")
SKIP = frozenset({"apple loops", "library", "all files", "project audio"})


def norm(s: Any) -> str:
    t = pm.norm(s).replace("’", "'").replace("–", "-").replace("−", "-")
    if t.endswith("..."):
        t = t[:-3]
    return t.strip().rstrip(":").strip()


def require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be true or false")
    return value


def number(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number")
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{name} must be between {lo:g} and {hi:g}")
    return v


def integer(value: Any, name: str, lo: int = 1, hi: int = 99999) -> int:
    v = number(value, name, lo, hi)
    if v != int(v):
        raise ValueError(f"{name} must be a whole number")
    return int(v)


def position(bar: int, beat: int = 1) -> tuple[int, int, int, int]:
    return integer(bar, "bar"), integer(beat, "beat", 1, 64), 1, 1


def choice(value: Any, options: Sequence[str], name: str) -> str:
    for o in options:
        if norm(value) == norm(o):
            return o
    raise ValueError(f"{name} must be one of {list(options)}, got {value!r}")


def reject_master(track: str) -> str:
    if not isinstance(track, str) or not track.strip():
        raise ValueError("track_name is required")
    n = norm(track)
    if n in ("master", "master track", "master channel"):
        raise ValueError("Master channel is strictly read-only")
    return track.strip()


def preview(operation: str, plan: dict[str, Any], before: Any = None) -> dict[str, Any]:
    return {"ok": True, "dry_run": True, "operation": operation, "before": before, "plan": plan,
            "live_verified": False, "note": "Nothing was changed. Pass confirm=True to apply."}


def result(operation: str, verified: bool | None, **data: Any) -> dict[str, Any]:
    return {"ok": bool(verified), "dry_run": False, "operation": operation, "verified": verified,
            "live_verified": False, **data}


def connect() -> Any:
    from .plugins import _get_logic_app
    _, app = _get_logic_app(activate=True)
    return pm.AXBackend(app)


def main_window(b: Any) -> Any:
    from .plugins import _get_main_window
    return _get_main_window(b.app)


def same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return False
    try:
        return bool(a == b)
    except Exception:
        return a is b


def contains(items: Iterable[Any], el: Any) -> bool:
    return any(same(x, el) for x in items)


def plain(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    try:
        return float(v)
    except (TypeError, ValueError):
        return str(v)


def parse_number(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("−", "-")
    if re.match(r"^-(∞|inf)", s, re.I):
        return float("-inf")
    m = re.search(r"[+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)", s)
    if not m:
        return None
    n = float(m.group(0).replace(",", "."))
    if re.match(r"\s*khz", s[m.end():], re.I):
        n *= 1000
    return n


def walk(b: Any, root: Any, depth: int = 10, budget: int = 5000, timeout: float = 4.0,
         skip: Iterable[str] = SKIP, include_menus: bool = False) -> list[Any]:
    """Breadth-first bounded walk. Never enters menus unless requested."""
    out: list[Any] = []
    if root is None:
        return out
    skipped = set(skip)
    queue = [(root, 0)]
    end = time.monotonic() + timeout
    i = 0
    while i < len(queue) and len(out) < budget and time.monotonic() < end:
        el, d = queue[i]
        i += 1
        role = b.role(el)
        if role in ("AXMenu", "AXMenuBar") and not include_menus:
            continue
        if d > 0 and role in ("AXGroup", "AXScrollArea", "AXLayoutArea", "AXSplitGroup", "AXList") \
                and norm(b.attr(el, "AXDescription")) in skipped:
            continue
        out.append(el)
        if d < depth:
            queue.extend((c, d + 1) for c in b.children(el))
    return out


def labels(b: Any, el: Any) -> list[str]:
    out: list[str] = []
    for a in ("AXTitle", "AXDescription", "AXIdentifier"):
        v = b.attr(el, a)
        if isinstance(v, str) and v.strip():
            out.append(norm(v))
    titled = b.attr(el, "AXTitleUIElement")
    if titled is not None:
        for a in ("AXValue", "AXTitle"):
            v = b.attr(titled, a)
            if isinstance(v, str) and v.strip():
                out.append(norm(v))
                break
    return out


def display(b: Any, el: Any) -> Any:
    vd = b.attr(el, "AXValueDescription")
    if vd is not None and str(vd).strip():
        return plain(vd)
    v = b.attr(el, "AXValue")
    if v is not None and (not isinstance(v, str) or v.strip()):
        return plain(v)
    t = b.attr(el, "AXTitle")
    return plain(t) if t else None


def texts(b: Any, root: Any, depth: int = 4) -> list[str]:
    """Distinct visible text of a row or cell, in document order."""
    out: list[str] = []

    def visit(el: Any, d: int) -> None:
        role = b.role(el)
        if role in ("AXMenu", "AXMenuBar"):
            return
        vals: list[Any] = []
        if role in ("AXStaticText", "AXTextField", "AXSlider", "AXPopUpButton", "AXMenuButton"):
            vd = b.attr(el, "AXValueDescription")
            v = b.attr(el, "AXValue")
            if vd is not None and str(vd).strip():
                vals = [vd]
            elif v is not None and str(v).strip():
                vals = [v]
            elif b.title(el):
                vals = [b.title(el)]
        elif role in ("AXGroup", "AXCell", "AXCheckBox"):
            for a in ("AXValue", "AXDescription", "AXTitle"):
                v = b.attr(el, a)
                if isinstance(v, str) and v.strip():
                    vals = [v.strip()]
                    break
        for v in vals:
            s = re.sub(r"\s+", " ", str(plain(v))).strip()
            if s and s not in out:
                out.append(s)
        if d < depth and role not in ("AXPopUpButton", "AXMenuButton"):
            # A group whose own text is a complete position already represents its segments.
            if role == "AXGroup" and vals and re.fullmatch(r"-?\d+\s+\d+\s+\d+\s+\d+", str(vals[0]).strip()):
                return
            for c in b.children(el):
                visit(c, d + 1)

    visit(root, 0)
    return out


def find_control(b: Any, root: Any, names: Sequence[str], roles: Sequence[str] | None = None,
                 adjacent: bool = False) -> Any | None:
    """Find a control by exact label. With adjacent=True, also pair a preceding static label."""
    nodes = root if isinstance(root, list) else walk(b, root)
    wanted = [norm(n) for n in names]
    cache: list[tuple[Any, list[str]]] = []
    for n in nodes:
        if roles is None or b.role(n) in roles:
            cache.append((n, labels(b, n)))
    for w in wanted:
        hits = [n for n, ls in cache if w in ls]
        if hits:
            return hits[0]
    if adjacent:
        for w in wanted:
            for n in nodes:
                if b.role(n) != "AXStaticText" or norm(b.attr(n, "AXValue")) != w:
                    continue
                parent = b.attr(n, "AXParent")
                if parent is None:
                    continue
                sib = b.children(parent)
                idx = next((i for i, x in enumerate(sib) if same(x, n)), None)
                if idx is None:
                    continue
                for x in sib[idx + 1:idx + 3]:
                    if b.role(x) == "AXStaticText":
                        break
                    if b.role(x) in (roles or CONTROLS):
                        return x
    return None


def bool_value(v: Any) -> bool | None:
    if v is None:
        return None
    if isinstance(v, str):
        n = norm(v)
        if n in ("1", "on", "true", "yes", "enabled"):
            return True
        if n in ("0", "off", "false", "no", "disabled"):
            return False
        return None
    try:
        if int(v) in (0, 1):
            return bool(int(v))
    except (TypeError, ValueError):
        pass
    return None


def popup_value(b: Any, el: Any, known: Sequence[str] | None = None) -> str | None:
    """Read a popup's value, opening its menu when the exposed value is missing or unrecognizable."""
    candidates = [display(b, el), b.attr(el, "AXTitle")]
    if known is None:
        for c in candidates[:1]:
            if c is not None and str(c).strip():
                return str(c).strip()
    else:
        ks = {norm(k) for k in known}
        for c in candidates:
            if c is not None and norm(c) in ks:
                return str(c).strip()
    data = pm.read_popup(b, el)
    chk = data.get("checked_paths") or []
    if len(chk) == 1:
        return str(chk[0][-1])
    return None


def press_popup_item(b: Any, control: Any, path: Sequence[str] | str,
                     even_if_checked: bool = False) -> dict[str, Any]:
    """Press an exact popup path. Handles options of equal titles in different submenus strictly."""
    segs = [path] if isinstance(path, str) else list(path)
    menu, _ = pm.open_popup(b, control)
    try:
        items = pm.walk_menu(b, menu, max_depth=4, probe_submenus=False)
        leaves = [i for i in items if not i.get("has_submenu")]
        if len(segs) > 1:
            hits = [i for i in leaves if [norm(x) for x in i["path"]] == [norm(x) for x in segs]]
        else:
            hits = [i for i in leaves if norm(i["title"]) == norm(segs[0])]
        if len(hits) > 1 and len({tuple(norm(x) for x in h["path"]) for h in hits}) == 1:
            hits = hits[:1]
        if len(hits) != 1:
            avail = [pm.path_str(i["path"]) for i in leaves][:100]
            raise ValueError(f"Popup item {' > '.join(segs)!r} {'is ambiguous' if hits else 'not found'}. Available: {avail}")
        hit = hits[0]
        if not hit.get("enabled", True):
            raise RuntimeError(f"Popup item {hit['title']!r} is disabled")
        if hit.get("checked") and not even_if_checked:
            return {"changed": False, "path": hit["path"]}
        b.perform(hit["_el"], "AXPress")
        b.sleep(0.3)
        return {"changed": True, "path": hit["path"]}
    finally:
        pm.close_menus(b)


def press(b: Any, el: Any) -> None:
    if el is None:
        raise RuntimeError("Control not found")
    if b.attr(el, "AXEnabled") is False:
        raise RuntimeError(f"Control {labels(b, el)!r} is disabled")
    b.perform(el, "AXPress")
    b.sleep(0.25)


def menu_key(s: Any) -> str:
    return norm(s)


@contextmanager
def menu(b: Any, path: Sequence[str]) -> Iterator[Any | None]:
    """Open the menu bar parents of an exact path, yield the item (or None), always close."""
    mb = b.attr(b.app, "AXMenuBar")
    level = b.children(mb) if mb is not None else []
    opened: list[Any] = []
    try:
        item = None
        for i, seg in enumerate(path):
            item = next((x for x in level if menu_key(b.title(x)) == menu_key(seg)), None)
            if item is None:
                yield None
                return
            if i < len(path) - 1:
                sub = pm._submenu_of(b, item)
                if sub is None and i > 0:
                    sub = pm.expand_submenu(b, item, timeout=0.3)
                if sub is None:
                    yield None
                    return
                level = b.children(sub)
        yield item
    finally:
        for o in reversed(opened):
            for sub in b.children(o):
                if b.role(sub) == "AXMenu":
                    try:
                        b.perform(sub, "AXCancel", timeout=1.0)
                    except Exception:
                        pass


def menu_state(b: Any, paths: Sequence[Sequence[str]]) -> dict[str, Any] | None:
    for p in paths:
        with menu(b, p) as it:
            if it is not None:
                return {"path": list(p), "title": b.title(it),
                        "checked": bool(b.attr(it, "AXMenuItemMarkChar")),
                        "enabled": b.attr(it, "AXEnabled") is not False}
    return None


@_log.traced("menu", "menu.press", args=(1,))
def press_menu(b: Any, paths: Sequence[Sequence[str]]) -> str:
    for p in paths:
        with menu(b, p) as it:
            if it is None:
                continue
            if b.attr(it, "AXEnabled") is False:
                raise RuntimeError(f"Menu {' > '.join(p)} is disabled")
            b.perform(it, "AXPress")
            b.sleep(0.35)
            return " > ".join(p)
    raise RuntimeError("None of these menus were found: " + "; ".join(" > ".join(p) for p in paths))


def submenu_items(b: Any, path: Sequence[str]) -> list[dict[str, Any]]:
    with menu(b, path) as it:
        if it is None:
            return []
        sub = pm.expand_submenu(b, it, timeout=0.3)
        if sub is None:
            return []
        return [
            {"path": list(path) + [b.title(x)], "title": b.title(x),
             "checked": bool(b.attr(x, "AXMenuItemMarkChar")),
             "enabled": b.attr(x, "AXEnabled") is not False,
             "has_submenu": any(b.role(c) == "AXMenu" for c in b.children(x))}
            for x in b.children(sub) if b.role(x) == "AXMenuItem" and b.title(x)
        ]


def dialogs(b: Any) -> list[Any]:
    out = []
    for w in b.windows():
        for ch in b.children(w):
            if b.role(ch) == "AXSheet":
                out.append(ch)
        if str(b.attr(w, "AXSubrole") or "") in ("AXDialog", "AXSystemDialog"):
            out.append(w)
    return out


@_log.traced("ax", "ax.wait_for", none_timeout=True)
def wait_for(b: Any, fn: Any, timeout: float = 3.0) -> Any:
    end = time.monotonic() + timeout
    while True:
        v = fn()
        if v is not None and v is not False:
            return v
        if time.monotonic() >= end:
            return None
        b.sleep(0.04)


def new_dialog(b: Any, before_windows: Sequence[Any], before_dialogs: Sequence[Any], timeout: float = 3.0) -> Any | None:
    def find() -> Any | None:
        for d in dialogs(b):
            if not contains(before_dialogs, d):
                return d
        for w in b.windows():
            if not contains(before_windows, w):
                return w
        return None
    return wait_for(b, find, timeout)


def find_window(b: Any, patterns: Sequence[str]) -> Any | None:
    for w in b.windows():
        t = norm(b.title(w))
        for p in patterns:
            q = norm(p)
            if t == q or t.endswith(" - " + q) or t.startswith(q + " - ") or t.startswith(q + ":"):
                return w
    return None


def close_aux_window(b: Any, win: Any) -> None:
    """Close an auxiliary editor/settings window only. Never closes a project window."""
    if win is None:
        return
    try:
        mw = main_window(b)
    except Exception:
        mw = None
    if same(win, mw) or " - tracks" in norm(b.title(win)):
        return
    cb = b.attr(win, "AXCloseButton")
    if cb is not None:
        b.perform(cb, "AXPress")
        b.sleep(0.15)


@contextmanager
def settings_window(b: Any, title_patterns: Sequence[str], paths: Sequence[Sequence[str]]) -> Iterator[Any]:
    win = find_window(b, title_patterns)
    opened = win is None
    if win is None:
        before = list(b.windows())
        press_menu(b, paths)
        win = wait_for(b, lambda: find_window(b, title_patterns), 3.0)
        if win is None:
            raise RuntimeError(f"Settings window {title_patterns[0]!r} did not open; new windows: "
                               f"{[b.title(w) for w in b.windows() if not contains(before, w)]}")
    try:
        yield win
    finally:
        if opened:
            close_aux_window(b, win)


def write_value(b: Any, el: Any, value: Any) -> bool:
    """Write AXValue and commit. Returns whether the AX write itself succeeded."""
    if el is None:
        return False
    role = b.role(el)
    cur = b.attr(el, "AXValue")
    out = value
    if role == "AXSlider":
        n = parse_number(value)
        if n is not None:
            out = float(n)
    elif role in ("AXTextField", "AXStaticText", "AXComboBox"):
        out = fmt(value)
    elif isinstance(cur, str):
        out = fmt(value)
    err = b.set_attr(el, "AXValue", out)
    if err != 0 and role != "AXTextField":
        # Some cells become editable only after pressing them.
        actions = b.actions(el)
        if "AXPress" in actions or "AXShowMenu" in actions:
            if "AXPress" in actions:
                b.perform(el, "AXPress")
                b.sleep(0.2)
        parent = b.attr(el, "AXParent")
        candidates = walk(b, el, depth=3, budget=50) + (walk(b, parent, depth=2, budget=50) if parent is not None and b.role(parent) == "AXCell" else [])
        for c in candidates:
            if b.role(c) == "AXTextField":
                el = c
                err = b.set_attr(c, "AXValue", fmt(value))
                break
    if err == 0:
        if b.role(el) == "AXTextField" and "AXConfirm" in b.actions(el):
            b.perform(el, "AXConfirm")
        b.sleep(0.2)
        return True
    return False


def fmt(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def select_track(b: Any, track: str) -> tuple[Any, str]:
    """Select exactly one arrange track by exact name and verify the selection."""
    from .appearance import _track_headers, selected_tracks
    reject_master(track)
    matches = []
    for h in _track_headers(b.app):
        d = str(b.attr(h, "AXDescription") or "")
        nm = d.split("“", 1)[1].split("”", 1)[0] if "“" in d else d
        if norm(nm) == norm(track):
            matches.append((h, nm))
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one track named {track!r}, found {len(matches)}")
    h, nm = matches[0]
    reject_master(nm)
    if [norm(x) for x in selected_tracks()] != [norm(nm)]:
        parent = b.attr(h, "AXParent")
        if parent is None:
            raise RuntimeError("Track header has no parent")
        b.set_attr(parent, "AXSelectedChildren", [h])
        b.sleep(0.12)
        if [norm(x) for x in selected_tracks()] != [norm(nm)]:
            # Logic's AXSelectedChildren toggles already-selected headers; send the XOR delta!
            delta = []
            for hh in _track_headers(b.app):
                dd = str(b.attr(hh, "AXDescription") or "")
                nn = dd.split("“", 1)[1].split("”", 1)[0] if "“" in dd else dd
                is_sel = bool(b.attr(hh, "AXSelected"))
                if (norm(nn) == norm(nm)) != is_sel:
                    delta.append(hh)
            if delta:
                b.set_attr(parent, "AXSelectedChildren", delta)
                b.sleep(0.12)
    if [norm(x) for x in selected_tracks()] != [norm(nm)]:
        try:
            from .regions import select_track as _regions_select_track
            _regions_select_track(nm)
            b.sleep(0.1)
        except Exception:
            pass
    if [norm(x) for x in selected_tracks()] != [norm(nm)]:
        raise RuntimeError(f"Could not select only track {nm!r}; nothing else was done")
    return h, nm


def restore_playhead(before: dict[str, Any]) -> None:
    from .regions import set_playhead
    set_playhead(int(before["bar"]), int(before["beat"]))


def move_playhead(bar: int, beat: int = 1) -> None:
    from .regions import set_playhead
    moved = set_playhead(bar, beat)
    if not moved.get("verified"):
        raise RuntimeError(f"Playhead did not move to {bar} {beat}")


def double_click(b: Any, el: Any) -> None:
    import Quartz
    r = b.rect(el)
    if not r or r[2] <= 0 or r[3] <= 0:
        raise RuntimeError("Element has no visible position")
    x, y = r[0] + r[2] / 2, r[1] + r[3] / 2
    hit = b.element_at(x, y)
    # Refuse to click if another element covers the target.
    if hit is not None:
        chain = []
        cur = hit
        for _ in range(8):
            if cur is None:
                break
            chain.append(cur)
            cur = b.attr(cur, "AXParent")
        if not contains(chain, el) and not contains(walk(b, el, depth=3, budget=60), hit):
            raise RuntimeError("The target is covered by another UI element; scroll it into view first")
    for count in (1, 2):
        for typ in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            ev = Quartz.CGEventCreateMouseEvent(None, typ, (x, y), Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, count)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            b.sleep(0.05)
    b.sleep(0.3)


def context_menu(b: Any, el: Any) -> Any:
    """Open an element's shortcut menu with AXShowMenu, or a targeted right click."""
    pm.close_menus(b)
    if "AXShowMenu" in b.actions(el):
        b.perform(el, "AXShowMenu", timeout=1.5)
        m = pm._menu_under_control(b, el)
        if m is None:
            ms = pm.find_open_menus(b)
            m = ms[-1] if ms else None
        if m is not None:
            return m
    import Quartz
    r = b.rect(el)
    if not r:
        raise RuntimeError("Element has no visible position")
    x, y = r[0] + r[2] / 2, r[1] + r[3] / 2
    hit = b.element_at(x, y)
    chain = []
    for _ in range(8):
        if hit is None:
            break
        chain.append(hit)
        hit = b.attr(hit, "AXParent")
    if not contains(chain, el):
        raise RuntimeError("The target is not visible or is covered; scroll it into view first")
    for typ in (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp):
        ev = Quartz.CGEventCreateMouseEvent(None, typ, (x, y), Quartz.kCGMouseButtonRight)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        b.sleep(0.08)
    m = wait_for(b, lambda: (pm.find_open_menus(b) or [None])[-1], 2.0)
    if m is None:
        raise RuntimeError("Shortcut menu did not open")
    return m


def press_context(b: Any, el: Any, paths: Sequence[Sequence[str]]) -> str:
    m = context_menu(b, el)
    try:
        items = pm.walk_menu(b, m, max_depth=3)
        # Logic shortcut menus sometimes populate submenus lazily; expand only the wanted ones.
        for p in paths:
            level = m
            found = None
            for i, seg in enumerate(p):
                found = next((x for x in b.children(level) if b.role(x) == "AXMenuItem" and norm(b.title(x)) == norm(seg)), None)
                if found is None:
                    break
                if i < len(p) - 1:
                    level = pm.expand_submenu(b, found)
                    if level is None:
                        found = None
                        break
            if found is not None:
                if b.attr(found, "AXEnabled") is False:
                    raise RuntimeError(f"Shortcut command {' > '.join(p)} is disabled")
                b.perform(found, "AXPress")
                b.sleep(0.35)
                return " > ".join(p)
        raise RuntimeError("Shortcut command not found: " + "; ".join(" > ".join(p) for p in paths)
                           + f". Available: {[pm.path_str(i['path']) for i in items][:80]}")
    finally:
        pm.close_menus(b)


from contextlib import contextmanager as _contextmanager


@_contextmanager
def preserve_ui_windows(app_el: Any = None, *, close_dialogs: bool = True, close_menus: bool = True, settle_s: float = 0.0,
                        keep_plugin_windows: bool = False):
    """Snapshot open Logic windows/dialogs before a tool runs; in finally (including on error),
    close ONLY windows/dialogs/menus that were NOT already open before the tool started.
    Never closes windows the user already had open. Do not wrap intentional openers like open_plugin."""
    import ApplicationServices as _AS
    from .regions import _get_logic_app, _children, _attr, _close_open_menus

    if app_el is None:
        try:
            _, app_el = _get_logic_app(activate=False)
        except Exception:
            app_el = None

    def _win_keys(app: Any) -> list[tuple[Any, str, str]]:
        out: list[tuple[Any, str, str]] = []
        if app is None:
            return out
        for w in _children(app):
            role = str(_attr(w, "AXRole") or "")
            if role not in ("AXWindow", "AXSheet", "AXDialog"):
                continue
            title = str(_attr(w, "AXTitle") or "")
            sub = str(_attr(w, "AXSubrole") or "")
            out.append((w, title, sub))
        return out

    def _is_plugin_window_el(w: Any) -> bool:
        try:
            from .plugins import _is_plugin_window
            return bool(_is_plugin_window(w))
        except Exception:
            return False

    before_keys = {(t, s) for _, t, s in _win_keys(app_el)}
    kept_plugin_windows = False
    try:
        yield before_keys
    finally:
        if app_el is not None:
            if settle_s > 0:
                if keep_plugin_windows:
                    kept_plugin_windows = any(
                        (t, sb) not in before_keys and _is_plugin_window_el(w) for w, t, sb in _win_keys(app_el)
                    )
                if not kept_plugin_windows:
                    time.sleep(settle_s)
            if close_menus:
                try:
                    _close_open_menus(app_el)
                except Exception:
                    pass
            # Close any newly opened windows/dialogs/sheets that were NOT in before_keys
            try:
                for w, title, sub in _win_keys(app_el):
                    if (title, sub) in before_keys:
                        continue
                    if sub == "AXStandardWindow" and " - Tracks" in title:
                        continue
                    if keep_plugin_windows and _is_plugin_window_el(w):
                        continue
                    # First check for a Cancel/Close button on dialogs/sheets (e.g. Save/Open panel)
                    dismissed = False
                    if close_dialogs and sub in ("AXDialog", "AXSheet", "AXSystemDialog"):
                        # Press AXCloseButton for Logic plugin windows (which have subrole AXDialog),
                        # or Cancel button for Save/Open panels.
                        cbtn = _attr(w, "AXCloseButton")
                        if cbtn is not None:
                            err = _AS.AXUIElementPerformAction(cbtn, "AXPress")
                            if err == 0:
                                dismissed = True
                        if not dismissed:
                            stack = [(w, 0)]
                            while stack and not dismissed:
                                el, d = stack.pop()
                                if _attr(el, "AXRole") == "AXButton" and str(_attr(el, "AXTitle") or "").strip() in ("Cancel", "Close", "Don’t Save", "Don't Save"):
                                    _AS.AXUIElementPerformAction(el, "AXPress")
                                    dismissed = True
                                    break
                                if d < 6:
                                    for ch in (_children(el) or []):
                                        stack.append((ch, d + 1))
                    if not dismissed:
                        cbtn = _attr(w, "AXCloseButton")
                        if cbtn is not None:
                            try:
                                _AS.AXUIElementPerformAction(cbtn, "AXPress")
                            except Exception:
                                pass
            except Exception:
                pass
