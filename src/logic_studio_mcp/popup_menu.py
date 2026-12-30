"""Reusable popup-menu helper for Logic Pro controls (zero keystrokes).

Logic often hides a control's value from accessibility: the mixer Input/Output
slot buttons, for example, expose only a generic description. Clicking such a
control opens a standard NSMenu, and that menu exposes every option, with the
current choice marked through AXMenuItemMarkChar. This module implements that
pattern once, so tools can reuse it:

1. open the control: AXPress, then AXShowMenu, then a targeted Quartz click;
2. find the menu that opened (a child AXMenu of the control, the menu under the
   control's frame, or a newly appeared AXMenu);
3. walk the menu tree, expanding submenus, and read titles, enabled state and
   check marks (AXMenuItemMarkChar);
4. select an item by path (for example "Bus > Bus 5" or ["Input", "Input 3"]);
5. close the menu with AXCancel (never Escape or any keystroke);
6. verify by reopening the menu and reading the checked path again.

The AX access sits behind a small backend object, so the menu logic can be
unit-tested offline with a fake menu tree.

Not yet live-verified.
"""
from __future__ import annotations

from . import log as _log

from . import locale_strings as _locale

from .locale_strings import ui as _L, read_ax as _locale_ax

import re
import threading
import time
from typing import Any, Iterable, Sequence

LIVE_VERIFIED = False

_SKIP_WALK = frozenset({_L("Apple Loops"), _L("Library"), _L("Tracks")})
_CONTAINER_ROLES = frozenset(
    {"AXGroup", "AXLayoutArea", "AXScrollArea", "AXSplitGroup", "AXList", "AXOutline", "AXTable"}
)


class PopupMenuError(RuntimeError):
    """Raised when a popup menu cannot be opened, read, or navigated."""


# ---------------------------------------------------------------------------
# Pure helpers (no AX)
# ---------------------------------------------------------------------------

def norm(s: Any) -> str:
    """Normalize a menu title for comparison: collapse whitespace, lowercase, unify arrows."""
    t = str(s or "").replace("\u2192", ">").replace("\u203a", ">")
    t = t.replace("\u2026", "...")
    return re.sub(r"\s+", " ", t.strip()).lower()


def parse_path(path: str | Sequence[str]) -> list[str]:
    """Turn "Bus > Bus 5", "Bus/Bus 5" or ["Bus", "Bus 5"] into ["Bus", "Bus 5"]."""
    if isinstance(path, (list, tuple)):
        segs = [str(p).strip() for p in path]
    else:
        s = str(path or "").strip()
        if not s:
            return []
        if ">" in s:
            segs = [p.strip() for p in s.split(">")]
        elif "→" in s and not re.match(r"^bus\s+\d+\s*→", s, re.I):
            segs = [p.strip() for p in s.split("→")]
        elif "/" in s and not re.search(r"\d\s*/\s*\d", s):
            segs = [p.strip() for p in s.split("/")]
        else:
            segs = [s]
    return [p for p in segs if p]


def path_str(path: Sequence[str] | None) -> str | None:
    return " > ".join(path) if path else None


def _seg_matches(title: str, seg: str, loose: bool) -> bool:
    t, s = norm(title), norm(seg)
    if not s:
        return False
    if _locale.current_locale() != "en":
        t, s = norm(_locale.canonical(t)), norm(_locale.canonical(s))
    if t == s:
        return True
    if not loose:
        return False
    # "Bus 5" matches "Bus 5 (Reverb)"; "Input 3" matches "Input 3-4" only exactly, so
    # require a separator after the prefix.
    for sep in (" ", "(", ":", ">"):
        if t.startswith(s + sep):
            return True
    # bare number: "5" matches "Bus 5" / "Input 5"
    if s.isdigit() and re.fullmatch(r"[a-z ]+ " + s + r"(\b.*)?", t):
        return True
    return False


def match_path(items: list[dict[str, Any]], path: str | Sequence[str]) -> dict[str, Any]:
    """Resolve a requested path against walked menu items.

    items: flat list of dicts with "path" (list of titles) and optionally "has_submenu".
    Returns the matched item. Raises ValueError when nothing matches or the match is
    ambiguous (several distinct items match equally well).
    """
    segs = parse_path(path)
    if not segs:
        raise ValueError("Empty menu path")
    leaves = [it for it in items if not it.get("has_submenu")]

    def full_match(it: dict[str, Any], loose: bool) -> bool:
        p = it["path"]
        return len(p) == len(segs) and all(_seg_matches(a, b, loose) for a, b in zip(p, segs))

    for loose in (False, True):
        hits = [it for it in items if full_match(it, loose)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            exact = [h for h in hits if [norm(x) for x in h["path"]] == [norm(x) for x in segs]]
            if len(exact) == 1:
                return exact[0]
            raise ValueError(f"Menu path {path_str(segs)!r} is ambiguous: {[path_str(h['path']) for h in hits]}")

    if len(segs) == 1:
        # Single segment: match any leaf whose last title matches, or whose full path ends with it.
        for loose in (False, True):
            hits = [it for it in leaves if _seg_matches(it["path"][-1], segs[0], loose)]
            uniq = {tuple(norm(x) for x in h["path"]) for h in hits}
            if len(uniq) == 1:
                return hits[0]
            if len(uniq) > 1:
                raise ValueError(
                    f"{segs[0]!r} matches several menu items: {[path_str(h['path']) for h in hits]}. "
                    "Pass the full path, e.g. 'Bus > Bus 5'."
                )
        # Maybe the single segment names a submenu entry that is itself selectable.
        hits = [it for it in items if _seg_matches(it["path"][-1], segs[0], False)]
        if len(hits) == 1:
            return hits[0]
    raise ValueError(
        f"Menu path {path_str(segs)!r} not found. Available: {[path_str(it['path']) for it in leaves][:80]}"
    )


def checked_paths(items: Iterable[dict[str, Any]]) -> list[list[str]]:
    return [list(it["path"]) for it in items if it.get("checked")]


def deepest_checked_paths(items: Iterable[dict[str, Any]]) -> list[list[str]]:
    """Checked paths, dropping a checked submenu parent when one of its children is checked too.

    Logic marks both the submenu that holds the current choice (e.g. "Input") and the
    chosen item inside it (e.g. "Input 3"), so the deepest path is the real assignment.
    """
    chk = checked_paths(items)
    out = []
    for p in chk:
        if any(len(q) > len(p) and q[: len(p)] == p for q in chk):
            continue
        out.append(p)
    return out


def paths_equal(a: Sequence[str] | None, b: Sequence[str] | None) -> bool:
    if a is None or b is None:
        return False
    return [norm(x) for x in a] == [norm(x) for x in b]


def leaf_matches(checked: Sequence[str] | None, target: Sequence[str] | None) -> bool:
    """True when the checked path is the target, or ends with the target's last segment."""
    if not checked or not target:
        return False
    if paths_equal(checked, target):
        return True
    if len(target) == 1:
        return _seg_matches(checked[-1], target[0], True)
    return len(checked) >= len(target) and all(
        _seg_matches(a, b, True) for a, b in zip(checked[-len(target):], target)
    )


# ---------------------------------------------------------------------------
# Backends
# ---------------------------------------------------------------------------

class AXBackend:
    """Live backend using PyObjC Accessibility and Quartz. Imports are lazy."""

    def __init__(self, app: Any):
        self.app = app

    @_log.ax_read
    def attr(self, el: Any, name: str) -> Any:
        import ApplicationServices as AS
        err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
        return _locale_ax(el, name, val, AS) if err == 0 else None

    def children(self, el: Any) -> list[Any]:
        return list(self.attr(el, "AXChildren") or [])

    def role(self, el: Any) -> str:
        return str(self.attr(el, "AXRole") or "")

    def title(self, el: Any) -> str:
        return str(self.attr(el, "AXTitle") or "")

    @_log.traced("ax", "ax.perform", args=(1,), method=True)
    def perform(self, el: Any, action: str, timeout: float = 4.0) -> int:
        """Perform an AX action on a worker thread (opening a menu can block the caller)."""
        from .master_guard import assert_not_master_ax
        assert_not_master_ax(el, f"AXUIElementPerformAction({action})")
        import ApplicationServices as AS
        res: list[int] = []
        t = threading.Thread(target=lambda: res.append(int(AS.AXUIElementPerformAction(el, action))), daemon=True)
        t.start()
        t.join(timeout)
        return res[0] if res else -1

    def actions(self, el: Any) -> list[str]:
        import ApplicationServices as AS
        err, names = AS.AXUIElementCopyActionNames(el, None)
        return list(names or []) if err == 0 else []

    def rect(self, el: Any) -> tuple[float, float, float, float] | None:
        import ApplicationServices as AS
        pos, sz = self.attr(el, "AXPosition"), self.attr(el, "AXSize")
        if pos is None or sz is None:
            return None
        ok1, pt = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
        ok2, s = AS.AXValueGetValue(sz, AS.kAXValueCGSizeType, None)
        if ok1 and ok2:
            return float(pt.x), float(pt.y), float(s.width), float(s.height)
        return None

    def click_at(self, x: float, y: float) -> None:
        import Quartz
        for ev_type, delay in (
            (Quartz.kCGEventMouseMoved, 0.03),
            (Quartz.kCGEventLeftMouseDown, 0.05),
            (Quartz.kCGEventLeftMouseUp, 0.04),
        ):
            ev = Quartz.CGEventCreateMouseEvent(None, ev_type, (float(x), float(y)), Quartz.kCGMouseButtonLeft)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(delay)

    def move_to(self, x: float, y: float) -> None:
        import Quartz
        ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (float(x), float(y)), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.05)

    def element_at(self, x: float, y: float) -> Any | None:
        import ApplicationServices as AS
        err, hit = AS.AXUIElementCopyElementAtPosition(self.app, float(x), float(y), None)
        return hit if err == 0 else None

    @_log.traced("ax", "ax.set", args=(1, 2), method=True)
    def set_attr(self, el: Any, name: str, value: Any) -> int:
        from .master_guard import safe_ax_set_attr
        return safe_ax_set_attr(el, name, value)

    def windows(self) -> list[Any]:
        return list(self.attr(self.app, "AXWindows") or [])

    def sleep(self, s: float) -> None:
        time.sleep(s)


# ---------------------------------------------------------------------------
# Menu operations
# ---------------------------------------------------------------------------

def _is_menu(b: Any, el: Any) -> bool:
    return b.role(el) == "AXMenu"


def find_open_menus(b: Any, max_depth: int = 12, budget: int = 12000, timeout: float = 4.0) -> list[Any]:
    """Bounded walk for open AXMenu elements. Skips big browsers (Apple Loops, Library, Tracks)."""
    found: list[Any] = []
    left = [budget]
    deadline = time.monotonic() + timeout

    def walk(el: Any, d: int) -> None:
        if d > max_depth or left[0] <= 0 or time.monotonic() > deadline:
            return
        left[0] -= 1
        role = b.role(el)
        if role == "AXMenu":
            found.append(el)
            return
        if d > 1 and role in _CONTAINER_ROLES and str(b.attr(el, "AXDescription") or "") in _SKIP_WALK:
            return
        for k in b.children(el):
            walk(k, d + 1)

    for w in b.windows():
        walk(w, 0)
    # Menus can also hang off the application element directly.
    for k in b.children(b.app) if hasattr(b, "app") else []:
        if b.role(k) == "AXMenu":
            found.append(k)
    return found


def _menu_under_control(b: Any, control: Any) -> Any | None:
    for k in b.children(control):
        if _is_menu(b, k):
            return k
    r = b.rect(control)
    if r is None:
        return None
    cx, cy = r[0] + r[2] / 2.0, r[1] + r[3] / 2.0
    for dy in (0.0, r[3] + 6.0, -(r[3] + 6.0), 14.0, -14.0):
        hit = b.element_at(cx, cy + dy)
        if hit is None:
            continue
        role = b.role(hit)
        if role == "AXMenu":
            return hit
        if role == "AXMenuItem":
            par = b.attr(hit, "AXParent")
            if par is not None and _is_menu(b, par):
                return par
    return None


@_log.traced("menu", "menu.close")
def close_menus(b: Any, menus: Iterable[Any] | None = None) -> int:
    """Close open menus with AXCancel. Returns how many menus remain open."""
    for _ in range(3):
        ms = list(menus) if menus is not None else find_open_menus(b)
        menus = None
        if not ms:
            return 0
        for m in ms:
            try:
                b.perform(m, "AXCancel", timeout=0.25)
            except Exception:
                pass
        b.sleep(0.06)
    return len(find_open_menus(b))


@_log.traced("menu", "menu.open_popup")
def open_popup(b: Any, control: Any, timeout: float = 2.0, allow_click: bool = True) -> tuple[Any, str]:
    """Open a control's popup menu. Returns (menu, method_used)."""
    validator = getattr(b, "_popup_validator", None)
    if isinstance(validator, tuple) and len(validator) == 2 and validator[0] == control:
        menu, method = _open_popup(b, control, timeout=timeout, allow_click=allow_click)
        validator[1](menu)
        return menu, method
    return _open_popup(b, control, timeout=timeout, allow_click=allow_click)


def _open_popup(b: Any, control: Any, timeout: float = 2.0, allow_click: bool = True) -> tuple[Any, str]:
    rem = close_menus(b)
    before = {id(m) for m in find_open_menus(b)} if rem else set()

    def poll(t: float) -> Any | None:
        deadline = time.monotonic() + t
        while True:
            m = _menu_under_control(b, control)
            if m is not None:
                return m
            new = [m for m in find_open_menus(b) if id(m) not in before]
            if new:
                return new[0]
            if time.monotonic() >= deadline:
                return None
            b.sleep(0.07)

    def _fire(act: str) -> Any:
        try:
            return b.perform(control, act, timeout=0.08)
        except TypeError:
            return b.perform(control, act)

    attempts: list[tuple[str, Any]] = [("AXPress", lambda: _fire("AXPress"))]
    if "AXShowMenu" in (b.actions(control) or []):
        attempts.append(("AXShowMenu", lambda: _fire("AXShowMenu")))
    for index, (name, fn) in enumerate(attempts):
        if index:
            _log.note_retry()
            _log.note_fallback("popup.open", attempts[index - 1][0], name)
        fn()
        m = poll(timeout * 0.6)
        if m is not None:
            return m, name
    if allow_click:
        r = b.rect(control)
        if r and r[2] > 0 and r[3] > 0:
            _log.note_fallback("popup.open", attempts[-1][0], "quartz_click")
            b.click_at(r[0] + r[2] / 2.0, r[1] + r[3] / 2.0)
            m = poll(timeout)
            if m is not None:
                return m, "quartz_click"
    raise PopupMenuError("Popup menu did not open (AXPress, AXShowMenu and click all failed)")


def _submenu_of(b: Any, item: Any) -> Any | None:
    for ch in b.children(item):
        if _is_menu(b, ch):
            return ch
    return None


def expand_submenu(b: Any, item: Any, timeout: float = 0.35, allow_hover: bool = True) -> Any | None:
    """Return an item's submenu, expanding it lazily (pure AXSelected first; hover fallback only if needed)."""
    m = _submenu_of(b, item)
    if m is not None:
        return m
    try:
        b.set_attr(item, "AXSelected", True)
    except Exception:
        pass
    ax_deadline = time.monotonic() + min(0.18, timeout)
    while time.monotonic() < ax_deadline:
        m = _submenu_of(b, item)
        if m is not None:
            return m
        b.sleep(0.04)
    if allow_hover:
        r = b.rect(item)
        if r and r[2] > 0 and r[3] > 0:
            b.move_to(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
        deadline = time.monotonic() + max(0.15, timeout - 0.18)
        while time.monotonic() < deadline:
            m = _submenu_of(b, item)
            if m is not None:
                return m
            b.sleep(0.05)
    return None

def walk_menu(b: Any, menu: Any, prefix: Sequence[str] = (), max_depth: int = 4,
              expand: bool = True, probe_submenus: bool = False,
              target_prefix: Sequence[str] | None = None,
              only_checked_submenus: bool = False) -> list[dict[str, Any]]:
    """Walk a menu tree. Each entry: path, title, checked, enabled, has_submenu, depth, _el."""
    out: list[dict[str, Any]] = []
    depth = len(prefix)
    for it in b.children(menu):
        if b.role(it) != "AXMenuItem":
            continue
        title = str(b.attr(it, "AXTitle") or "").strip()
        if not title:
            continue  # separator
        mark = b.attr(it, "AXMenuItemMarkChar")
        want_expand = expand and depth < max_depth
        if want_expand and only_checked_submenus and not mark:
            want_expand = False
        if want_expand and target_prefix is not None:
            if depth + 1 >= len(target_prefix):
                want_expand = False
            else:
                tp = str(target_prefix[depth]).strip().lower()
                tl = title.strip().lower()
                want_expand = (tl == tp or tp in tl or tl in tp)
        sub = _submenu_of(b, it) if want_expand else None
        if (sub is None and want_expand
                and (_looks_like_submenu(b, it) or (probe_submenus and not prefix) or target_prefix is not None)):
            is_known_sub = _looks_like_submenu(b, it)
            sub = expand_submenu(
                b, item=it,
                timeout=0.35 if is_known_sub else 0.18,
                allow_hover=is_known_sub or bool(mark) or (target_prefix is not None),
            )
        path = list(prefix) + [title]
        enabled = b.attr(it, "AXEnabled")
        out.append({
            "path": path,
            "title": title,
            "checked": bool(mark),
            "mark": str(mark) if mark else None,
            "enabled": True if enabled is None else bool(enabled),
            "has_submenu": sub is not None,
            "_el": it,
        })
        if sub is not None and depth < max_depth:
            kids = walk_menu(
                b, sub, path, max_depth, expand,
                probe_submenus=False,
                target_prefix=target_prefix,
                only_checked_submenus=only_checked_submenus,
            )
            out.extend(kids)
    return out


def _looks_like_submenu(b: Any, item: Any) -> bool:
    # Items with submenus usually expose AXChildren lazily; try cheap checks first.
    # Only items that already expose a child AXMenu, or say so in their role description,
    # are treated as submenus, so leaf items are never hovered needlessly.
    if any(_is_menu(b, c) for c in b.children(item)):
        return True
    d = str(b.attr(item, "AXRoleDescription") or "").lower()
    return "submenu" in d


def public_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in it.items() if k != "_el"} | {"path_str": path_str(it["path"])} for it in items]


@_log.traced("menu", "menu.read_popup")
def read_popup(b: Any, control: Any, expand: bool = True, probe_submenus: bool = False,
               target_prefix: Sequence[str] | None = None,
               only_checked_submenus: bool = False) -> dict[str, Any]:
    """Open a control's menu, read all items and checked paths, then close it."""
    menu, method = open_popup(b, control)
    try:
        items = walk_menu(
            b, menu, expand=expand, probe_submenus=probe_submenus,
            target_prefix=target_prefix, only_checked_submenus=only_checked_submenus,
        )
    finally:
        remaining = close_menus(b, [menu])
    chk = deepest_checked_paths(items)
    return {
        "opened_via": method,
        "items": public_items(items),
        "checked_paths": chk,
        "checked_path": chk[0] if chk else None,
        "menu_closed": remaining == 0,
    }


@_log.traced("menu", "menu.select_popup_path", args=(1,))
def select_popup_path(b: Any, control: Any, path: str | Sequence[str], verify: bool = True,
                      probe_submenus: bool = False, force: bool = False) -> dict[str, Any]:
    """Open a control's menu, press the item at path, close leftovers, and verify the checked path."""
    segs = parse_path(path)
    menu, method = open_popup(b, control)
    before: list[list[str]] = []
    target: dict[str, Any] | None = None
    pressed = False
    try:
        items = walk_menu(b, menu, probe_submenus=probe_submenus, target_prefix=segs)
        before = checked_paths(items)
        try:
            target = match_path(items, segs)
        except ValueError:
            if len(segs) == 1:
                items = walk_menu(b, menu, probe_submenus=probe_submenus)
                before = checked_paths(items)
                target = match_path(items, segs)
            else:
                raise
        if target.get("has_submenu"):
            raise ValueError(f"{path_str(target['path'])!r} is a submenu, not a selectable item")
        if not target.get("enabled", True):
            raise ValueError(f"Menu item {path_str(target['path'])!r} is disabled")
        already = (not force) and any(paths_equal(c, target["path"]) for c in before)
        if already:
            close_menus(b, [menu])
        else:
            b.perform(target["_el"], "AXPress", timeout=0.35)
            pressed = True
            b.sleep(0.25)
    finally:
        if not pressed:
            close_menus(b, [menu])
    result: dict[str, Any] = {
        "opened_via": method,
        "requested": path_str(segs),
        "matched_path": list(target["path"]) if target else None,
        "before_checked": before,
        "changed": not any(paths_equal(c, target["path"]) for c in before) if target else False,
    }
    if verify:
        after = read_popup(b, control, probe_submenus=probe_submenus, target_prefix=target["path"] if target else segs)
        result["after_checked"] = after["checked_paths"]
        result["verified"] = any(leaf_matches(c, target["path"]) for c in after["checked_paths"]) if target else False
        result["menu_closed"] = after["menu_closed"]
    return result

