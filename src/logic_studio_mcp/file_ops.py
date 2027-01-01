"""File-level Logic operations built from menu-bar AX presses and dialog AX: zero keystrokes.

- import_audio_file(path, track_name=None, bar=None, beat=1, confirm=False):
  select the track, move the playhead, then File > Import > Audio File... and
  choose the file in the open panel.
- export_all_tracks(output_dir, start_bar=None, end_bar=None, ...):
  optionally set the cycle range, then File > Export > All Tracks as Audio Files...
- save_channel_strip_setting(track_name, name, confirm=False) and
  load_channel_strip_setting(track_name, setting, confirm=False) through the
  channel strip Setting menu.
- list_undo_history(): open Edit > Undo History, read its rows, close it.

All state-changing tools default to a dry run (confirm=False) that returns the
plan. Existing files are never overwritten unless overwrite=True, and then they
are backed up first. Master is rejected.

Not yet live-verified.
"""
from __future__ import annotations

from . import locale_strings as _locale

from .locale_strings import ui as _L

import shutil
import time
from pathlib import Path
from typing import Any, Sequence

from . import popup_menu as pm

LIVE_VERIFIED = False
AUDIO_EXTS = {".wav", ".wave", ".aif", ".aiff", ".mp3", ".m4a", ".caf", ".flac"}
BACKUP_DIR = Path("~/logic-mcp-backups/file-ops")


# ---------------------------------------------------------------------------
# Pure planning helpers
# ---------------------------------------------------------------------------

def validate_audio_path(path: str) -> Path:
    p = Path(str(path)).expanduser()
    if p.suffix.lower() not in AUDIO_EXTS:
        raise ValueError(f"Not a supported audio file ({sorted(AUDIO_EXTS)}): {p.name}")
    if not p.is_file():
        raise FileNotFoundError(f"Audio file not found: {p}")
    return p.resolve()


def plan_import(path: str, track_name: str | None, bar: int | None, beat: int = 1) -> dict[str, Any]:
    p = validate_audio_path(path)
    if bar is not None and int(bar) < 1:
        raise ValueError("bar must be >= 1")
    if int(beat) < 1:
        raise ValueError("beat must be >= 1")
    steps = []
    if track_name:
        if pm.norm(track_name) == "master":
            raise ValueError("Master is read-only")
        steps.append(f"Select track {track_name!r}")
    if bar is not None:
        steps.append(f"Move playhead to bar {int(bar)} beat {int(beat)} (Navigate > Go To > Position)")
    steps += [
        "File > Import > Audio File...",
        f"Choose {p.name!r} in the open panel and press Open/Import",
        "Dismiss any follow-up dialog (e.g. tempo information) with its default non-destructive button",
        "Verify a new region named after the file appears on the target track",
    ]
    return {"file": str(p), "track": track_name, "bar": bar, "beat": beat, "steps": steps}


def plan_export_tracks(output_dir: str, start_bar: int | None, end_bar: int | None,
                       start_beat: int = 1, end_beat: int = 1) -> dict[str, Any]:
    d = Path(str(output_dir)).expanduser()
    if (start_bar is None) != (end_bar is None):
        raise ValueError("Give both start_bar and end_bar, or neither")
    if start_bar is not None:
        if int(start_bar) < 1 or (int(end_bar), int(end_beat)) <= (int(start_bar), int(start_beat)):
            raise ValueError("Export range must start at bar >= 1 and end after it starts")
    existing = sorted(x.name for x in d.glob("*") if x.suffix.lower() in AUDIO_EXTS) if d.is_dir() else []
    steps = []
    if start_bar is not None:
        steps.append(f"Set cycle range to bars {start_bar}.{start_beat} - {end_bar}.{end_beat}")
    steps += [
        "File > Export > All Tracks as Audio Files...",
        "Set the destination folder in the save panel" if True else "",
        "Enable 'Export Cycle Range Only' when a range is given" if start_bar is not None else "Export the full project length",
        "Press Save/Export and wait for the files",
        "Verify new audio files exist in the output folder",
    ]
    return {"output_dir": str(d), "range": None if start_bar is None else
            {"start_bar": int(start_bar), "start_beat": int(start_beat), "end_bar": int(end_bar), "end_beat": int(end_beat)},
            "existing_audio_files": existing, "steps": [s for s in steps if s]}


def backup_existing(paths: Sequence[Path], tag: str) -> list[str]:
    dest = BACKUP_DIR.expanduser() / f"{tag}-{int(time.time())}"
    out = []
    for p in paths:
        if p.exists():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest / p.name)
            out.append(str(dest / p.name))
    return out


# ---------------------------------------------------------------------------
# Live AX helpers
# ---------------------------------------------------------------------------

def _app() -> tuple[pm.AXBackend, Any]:
    from .plugins import _get_logic_app
    _, app = _get_logic_app(activate=True)
    return pm.AXBackend(app), app


def _menu_children(b: pm.AXBackend, owner: Any, fallback: bool = False) -> list[Any]:
    """Read the AXMenu attached to a menu-bar item or nested menu item."""
    children = b.children(owner)
    if not fallback:
        direct = b.children(children[0]) if children else []
        if direct:
            return direct
        return []
    menus = [c for c in children if b.role(c) == "AXMenu"]
    found: list[Any] = []
    for m in menus or children[:1]:
        found.extend(b.children(m) or b.attr(m, "AXVisibleChildren") or [])
    return found


def _load_nested_menu(b: pm.AXBackend, m: Any, opened: list[Any], attempts: list[str]) -> list[Any]:
    """Load an empty nested submenu using AX only; never presses a top-level menu-bar item."""
    level = _menu_children(b, m, fallback=True)
    if any(b.title(x) for x in level):
        return level
    if b.attr(m, "AXEnabled") is False:
        attempts.append("disabled")
        return []

    def poll() -> list[Any]:
        # Counted polling works with both the live backend and offline clocks.
        for _ in range(12):
            got = _menu_children(b, m, fallback=True)
            if any(b.title(x) for x in got):
                return got
            b.sleep(0.05)
        return _menu_children(b, m, fallback=True)

    opened.append(m)
    set_attr = getattr(b, "set_attr", None)
    if set_attr is not None:
        attempts.append("AXSelected")
        try:
            rc = set_attr(m, "AXSelected", True)
        except Exception:
            rc = -1
        if rc in (None, 0):
            level = poll()
            if any(b.title(x) for x in level):
                return level

    actions_fn = getattr(b, "actions", None)
    try:
        actions = list(actions_fn(m) or []) if actions_fn is not None else []
    except Exception:
        actions = []
    for action in ("AXShowMenu", "AXPress"):
        if action == "AXShowMenu" and action not in actions:
            continue
        attempts.append(action)
        try:
            b.perform(m, action, timeout=0.5)
        except Exception:
            continue
        level = poll()
        if any(b.title(x) for x in level):
            return level
    return level


def _cancel_loaded_menus(b: pm.AXBackend, opened: list[Any]) -> None:
    """Close only nested submenus loaded by this lookup."""
    for m in reversed(opened):
        targets = [c for c in b.children(m) if b.role(c) == "AXMenu"] or [m]
        for t in targets:
            try:
                b.perform(t, "AXCancel", timeout=0.25)
            except Exception:
                pass
        selected = getattr(b, "set_attr", None)
        if selected is not None:
            try:
                if b.attr(m, "AXSelected"):
                    selected(m, "AXSelected", False)
            except Exception:
                pass
    opened.clear()


def _lookup_menu_bar(b: pm.AXBackend, path: Sequence[str],
                     keep_open: list[Any] | None = None) -> tuple[Any | None, list[str], str]:
    mb = b.attr(b.app, "AXMenuBar")
    level = b.children(mb) if mb is not None else []
    item = None
    opened: list[Any] = []
    loading: dict[int, list[str]] = {}
    try:
        for i, seg in enumerate(path):
            want = pm.norm(seg)
            m = next((x for x in level if pm.norm(b.title(x)) == want or _locale.exact(b.title(x), seg)), None)
            if m is None:
                m = next((x for x in level if pm.norm(b.title(x)).startswith(want)), None)
            if m is None:
                avail = [b.title(x) for x in level if b.title(x)]
                where = " > ".join(path[:i]) if i else "menu bar"
                detail = f"Looking for {seg!r} under {where!r}; {len(level)} element(s) exposed there."
                if mb is None:
                    detail += " Logic Pro AXMenuBar is unavailable."
                if i - 1 in loading:
                    detail += f" Nested submenu load attempts: {loading[i - 1]}."
                import logging
                from . import log as _log
                _log.emit(logging.WARNING, "menu.lookup_failed", f"Menu item {' > '.join(path)} not found. {detail}")
                return None, avail, detail
            item = m
            if i < len(path) - 1:
                level = _menu_children(b, m)
                if not level or (i > 0 and not any(b.title(x) for x in level)):
                    if i > 0:
                        attempts: list[str] = []
                        loading[i] = attempts
                        loaded = _load_nested_menu(b, m, opened, attempts)
                        level = loaded or level
                    else:
                        # Top-level menus are read only: opening them can wedge Logic in menu tracking.
                        level = _menu_children(b, m, fallback=True) or level
        if keep_open is not None:
            keep_open.extend(opened)
            opened.clear()
        return item, [], ""
    finally:
        if opened:
            _cancel_loaded_menus(b, opened)


def _menu_bar_item(b: pm.AXBackend, path: Sequence[str]) -> tuple[Any | None, list[str]]:
    """Find a menu-bar item by path. Nested empty submenus are loaded through AX; top-level menus stay closed."""
    item, avail, _ = _lookup_menu_bar(b, path)
    return item, avail


def _close_menu_bar(b: pm.AXBackend) -> None:
    # No-op: _menu_bar_item reads AXMenu children without opening top-level menus,
    # avoiding macOS menu-tracking mode and AXCancel storms across all 12 menus.
    return None


def press_menu_bar_path(b: pm.AXBackend, path: Sequence[str]) -> dict[str, Any]:
    opened: list[Any] = []
    try:
        item, avail, detail = _lookup_menu_bar(b, path, keep_open=opened)
        if item is None:
            raise RuntimeError(f"Menu item {' > '.join(path)} not found. Available: {avail}. {detail}")
        title = b.title(item)
        if b.attr(item, "AXEnabled") is False:
            _close_menu_bar(b)
            return {"path": list(path), "title": title, "enabled": False, "pressed": False}
        b.perform(item, "AXPress")
        b.sleep(0.5)
        _close_menu_bar(b)
        # The selected command normally closes its menus. Clear only our remaining loaded menus
        # if they are still exposed as selected.
        remaining = [m for m in opened if b.attr(m, "AXSelected")]
        if remaining:
            _cancel_loaded_menus(b, remaining)
        opened.clear()
        return {"path": list(path), "title": title, "enabled": True, "pressed": True}
    finally:
        if opened:
            _cancel_loaded_menus(b, opened)


def find_menu_bar_path(b: pm.AXBackend, candidates: Sequence[Sequence[str]]) -> list[str] | None:
    for c in candidates:
        item, _ = _menu_bar_item(b, c)
        _close_menu_bar(b)
        if item is not None:
            return list(c)
    return None


def _dialogs(b: pm.AXBackend) -> list[Any]:
    out = []
    for w in b.windows():
        sub = str(b.attr(w, "AXSubrole") or "")
        ident = str(b.attr(w, "AXIdentifier") or "")
        if sub in ("AXDialog", "AXSystemDialog") or ident in ("open-panel", "save-panel"):
            out.append(w)
        for ch in b.children(w):
            if b.role(ch) == "AXSheet":
                out.append(ch)
    return out


def _wait_dialog(
    b: pm.AXBackend,
    timeout: float = 6.0,
    exclude: Sequence[Any] = (),
    stop_when_closed: Any | None = None,
) -> Any | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        dlgs = _dialogs(b)
        for d in dlgs:
            if not any(d == e for e in exclude):
                return d
        if stop_when_closed is not None and not any(d == stop_when_closed for d in dlgs):
            b.sleep(0.08)
            for d in _dialogs(b):
                if not any(d == e for e in exclude):
                    return d
            return None
        b.sleep(0.08)
    return None


_SKIP_BROWSER_ROLES = ("AXBrowser", "AXOutline", "AXTable", "AXMenu")


def _walk(b: pm.AXBackend, el: Any, depth: int = 10, *, skip_roles: tuple[str, ...] = ()) -> list[Any]:
    out = [el]
    if depth <= 0:
        return out
    if skip_roles and b.role(el) in skip_roles:
        return out
    for c in b.children(el):
        out.extend(_walk(b, c, depth - 1, skip_roles=skip_roles))
    return out


def _buttons(b: pm.AXBackend, dlg: Any) -> list[tuple[str, Any]]:
    return [(b.title(n), n) for n in _walk(b, dlg, skip_roles=_SKIP_BROWSER_ROLES) if b.role(n) == "AXButton"]


def _press_button(b: pm.AXBackend, dlg: Any, titles: Sequence[str]) -> str | None:
    want = [pm.norm(t) for t in titles] + [pm.norm(_locale.canonical(t)) for t in titles]
    for t, n in _buttons(b, dlg):
        if pm.norm(_locale.canonical(t)) in want and b.attr(n, "AXEnabled") is not False:
            b.perform(n, "AXPress")
            b.sleep(0.4)
            return t
    return None


def _cancel_dialog(b: pm.AXBackend, dlg: Any) -> None:
    _press_button(b, dlg, [_L("Cancel")])
    try:
        b.perform(dlg, "AXCancel", timeout=1.0)
    except Exception:
        pass


def _find_named_row(b: pm.AXBackend, dlg: Any, filename: str) -> Any | None:
    want = pm.norm(filename)
    stem = pm.norm(Path(filename).stem)
    rows = []
    for n in _walk(b, dlg, 12):
        if b.role(n) in ("AXRow", "AXCell", "AXTextField", "AXStaticText", "AXImage"):
            vals = [b.attr(n, "AXValue"), b.title(n), b.attr(n, "AXDescription")]
            txt = [pm.norm(v) for v in vals if isinstance(v, str)]
            if want in txt or stem in txt:
                rows.append(n)
    return rows[0] if rows else None



def _select_row_by_name(b: pm.AXBackend, container: Any, target_name: str) -> Any | None:
    """Find and select an AXRow whose text matches target_name inside an outline/table/column."""
    want = target_name.strip().lower()
    for n in _walk(b, container, 6):
        if b.role(n) != "AXRow":
            continue
        txts = []
        for c in _walk(b, n, 4):
            if b.role(c) in ("AXStaticText", "AXTextField", "AXCell"):
                for v in (b.attr(c, "AXValue"), b.title(c), b.attr(c, "AXDescription")):
                    if isinstance(v, str) and v.strip():
                        txts.append(v.strip().lower())
        if want in txts or any(t == want for t in txts):
            b.set_attr(n, "AXSelected", True)
            b.sleep(0.25)
            return n
    return None



def _row_label(b: pm.AXBackend, row: Any) -> tuple[str, Any]:
    """Return (lowercased_name, label_or_row_el) for an AXList row in NSOpenPanel."""
    r = b.role(row)
    if r in ("AXTextField", "AXStaticText"):
        return str(b.attr(row, "AXValue") or b.title(row) or "").strip().lower(), row
    # Fast shallow check (depth 1-2) for the filename text child
    for ch in b.children(row):
        cr = b.role(ch)
        if cr in ("AXTextField", "AXStaticText"):
            return str(b.attr(ch, "AXValue") or b.title(ch) or "").strip().lower(), ch
        if cr in ("AXCell", "AXGroup"):
            for gch in b.children(ch):
                if b.role(gch) in ("AXTextField", "AXStaticText"):
                    return str(b.attr(gch, "AXValue") or b.title(gch) or "").strip().lower(), gch
    return str(b.attr(row, "AXValue") or b.title(row) or "").strip().lower(), row


def _find_in_ax_list(b: pm.AXBackend, lst: Any, want: str) -> Any | None:
    """Fast O(log N) lookup in a large NSOpenPanel AXList (visible rows -> binary search -> reverse/linear)."""
    vis = list(b.attr(lst, "AXVisibleChildren") or [])
    for row in vis:
        nm, _ = _row_label(b, row)
        if nm == want:
            return row
    rows = list(b.children(lst) or [])
    n = len(rows)
    if n == 0:
        return None
    if n >= 16:
        first_nm, _ = _row_label(b, rows[0])
        if first_nm == want:
            return rows[0]
        last_nm, _ = _row_label(b, rows[-1])
        if last_nm == want:
            return rows[-1]
        # Try binary search when column appears sorted ascending or descending by name
        asc = first_nm < last_nm
        desc = first_nm > last_nm
        if asc or desc:
            lo, hi = 1, n - 2
            while lo <= hi:
                mid = (lo + hi) // 2
                mid_nm, _ = _row_label(b, rows[mid])
                if mid_nm == want:
                    return rows[mid]
                if (asc and mid_nm < want) or (desc and mid_nm > want):
                    lo = mid + 1
                else:
                    hi = mid - 1
    # Fallback linear scan (check tail first if want > 'm', else head first)
    seq = reversed(rows) if want >= "m" else rows
    for row in seq:
        nm, _ = _row_label(b, row)
        if nm == want:
            return row
    return None


def _navigate_column_view(b: pm.AXBackend, dlg: Any, path: Path) -> bool:
    """Navigate macOS NSOpenPanel ColumnView to path with zero keystrokes."""
    resolved = path.expanduser().resolve()
    home = Path.home().resolve()
    nodes = _walk(b, dlg, 9, skip_roles=_SKIP_BROWSER_ROLES)
    sidebar = next((n for n in nodes if b.role(n) == "AXOutline" and str(b.attr(n, "AXDescription") or "").lower() == "sidebar"), None)
    browser = next((n for n in nodes if b.role(n) == "AXBrowser"), None)
    if browser is None:
        return False

    anchors: list[tuple[str, Path]] = [
        ("Bounces", home / "Music" / "Logic" / "Bounces"),
        ("Logic", home / "Music" / "Logic"),
        ("Music", home / "Music"),
        ("Desktop", home / "Desktop"),
        ("Documents", home / "Documents"),
        ("Downloads", home / "Downloads"),
        (home.name, home),
    ]
    rel_parts: tuple[str, ...] | None = None
    anchored = False
    for sb_label, anchor_path in anchors:
        try:
            rel = resolved.relative_to(anchor_path.resolve())
        except ValueError:
            continue
        if sidebar is not None and _select_row_by_name(b, sidebar, sb_label) is not None:
            rel_parts = rel.parts
            anchored = True
            b.sleep(0.18)
            break

    if not anchored:
        wp = next((n for n in nodes if b.role(n) == "AXPopUpButton" and str(b.attr(n, "AXIdentifier") or "") == "where popup"), None)
        if wp is not None:
            candidates: list[tuple[str, tuple[str, ...]]] = []
            try:
                candidates.append((home.name, resolved.relative_to(home).parts))
            except ValueError:
                pass
            candidates.append(("Macintosh HD", tuple(p for p in resolved.parts if p != "/")))
            for label, parts in candidates:
                try:
                    pm.select_popup_path(b, wp, [label])
                    rel_parts = parts
                    anchored = True
                    b.sleep(0.4)
                    break
                except Exception:
                    continue

    if not anchored or rel_parts is None:
        return False
    if not rel_parts:
        return True

    # Re-fetch browser after anchoring (sidebar/where-popup change can refresh AXBrowser children)
    browser = next((n for n in _walk(b, dlg, 9, skip_roles=_SKIP_BROWSER_ROLES) if b.role(n) == "AXBrowser"), browser)

    for idx, part in enumerate(rel_parts):
        want = part.strip().lower()
        candidates: list[tuple[float, Any, Any | None]] = []
        for _attempt in range(5):
            candidates.clear()
            # Prefer rightmost AXScrollArea/AXColumn inside AXBrowser (avoids walking 300+ items in earlier columns)
            cols = [c for c in (b.attr(browser, "AXColumns") or b.children(browser) or [])
                    if b.role(c) in ("AXScrollArea", "AXColumn", "AXList", "AXGroup")]
            scan_roots = [cols[-1]] if cols else [browser]
            if _attempt >= 2 and cols:
                scan_roots = list(reversed(cols))
            for root in scan_roots:
                # Fast path: find AXList inside the column without walking hundreds of rows
                ax_list = None
                if b.role(root) == "AXList":
                    ax_list = root
                else:
                    for ch in b.children(root):
                        if b.role(ch) == "AXList":
                            ax_list = ch
                            break
                        for gch in b.children(ch):
                            if b.role(gch) == "AXList":
                                ax_list = gch
                                break
                        if ax_list is not None:
                            break
                if ax_list is not None:
                    hit = _find_in_ax_list(b, ax_list, want)
                    if hit is not None:
                        pos = b.attr(hit, "AXPosition")
                        x = 0.0
                        if pos is not None:
                            try:
                                import re as _re
                                m = _re.search(r"x:([-\d.]+)", str(pos))
                                if m:
                                    x = float(m.group(1))
                            except Exception:
                                pass
                        candidates.append((x, hit, ax_list))
                        break
                for n in _walk(b, root, 8):
                    if b.role(n) not in ("AXTextField", "AXStaticText"):
                        continue
                    val = str(b.attr(n, "AXValue") or b.title(n) or "").strip().lower()
                    if val != want:
                        continue
                    p1 = b.attr(n, "AXParent")
                    p2 = b.attr(p1, "AXParent") if p1 is not None else None
                    list_parent = None
                    item = n
                    if p1 is not None and p2 is not None and b.role(p2) == "AXList":
                        item, list_parent = p1, p2
                    else:
                        cur = n
                        for _ in range(5):
                            cur = b.attr(cur, "AXParent")
                            if cur is None:
                                break
                            if b.role(cur) == "AXRow":
                                item = cur
                                break
                    pos = b.attr(item, "AXPosition")
                    x = 0.0
                    if pos is not None:
                        try:
                            import re as _re
                            m = _re.search(r"x:([-\d.]+)", str(pos))
                            if m:
                                x = float(m.group(1))
                        except Exception:
                            pass
                    candidates.append((x, item, list_parent))
                    break
                if candidates:
                    break
            if candidates:
                break
            b.sleep(0.25)
        from . import log as _log_d
        if not candidates:
            _log_d.decision("open_panel.column_nav", f"segment {part!r} not found in AXBrowser", route="ax", expected=part, observed=None)
            return False
        candidates.sort(key=lambda t: t[0], reverse=True)
        _, chosen, list_parent = candidates[0]
        err = -1
        if list_parent is not None:
            err = b.set_attr(list_parent, "AXSelectedChildren", [chosen])
            if err != 0:
                err = b.set_attr(chosen, "AXSelected", True)
        else:
            err = b.set_attr(chosen, "AXSelected", True)
        _log_d.decision("open_panel.column_select", f"select {part!r} err={err}", route="ax", action="AXSelectedChildren", ax_error=err, expected=part)
        if err != 0:
            # NSBrowser ColumnView returns -25205 on AXSelectedChildren for file items EVEN WHEN
            # selection succeeded and enabled the Open button! Only fall back to clicking if no accept button is enabled.
            b.sleep(0.1)
            accept_enabled = any(
                pm.norm(_locale.canonical(t)) in ("open", "import", "add", "choose")
                and b.attr(btn, "AXEnabled") is True
                for t, btn in _buttons(b, dlg)
            )
            if accept_enabled:
                b.sleep(0.15)
                continue
            try:
                b.perform(dlg, "AXRaise")
                b.perform(chosen, "AXScrollToVisible")
                b.sleep(0.12)
            except Exception:
                pass
            from .plugins import _quartz_click, _rect
            r = _rect(chosen)
            if r is not None and r[2] > 4 and r[3] > 4:
                _quartz_click(r[0] + min(30.0, r[2] * 0.4), r[1] + r[3] * 0.5)
                b.sleep(0.15)
        b.sleep(0.22 if idx < len(rel_parts) - 1 else 0.15)
    return True

def _expand_save_panel_browser(b: pm.AXBackend, dlg: Any) -> Any | None:
    """If an NSSavePanel is collapsed (no AXBrowser), press its disclosure button to reveal ColumnView."""
    nodes = _walk(b, dlg, 9, skip_roles=_SKIP_BROWSER_ROLES)
    browser = next((n for n in nodes if b.role(n) == "AXBrowser"), None)
    if browser is not None:
        return browser
    for n in nodes:
        role = b.role(n)
        sub = str(b.attr(n, "AXSubrole") or "")
        desc = pm.norm(b.attr(n, "AXDescription") or b.title(n) or "")
        ident = str(b.attr(n, "AXIdentifier") or "")
        if (role == "AXDisclosureTriangle"
                or (role == "AXCheckBox" and (sub == "AXDisclosureTriangle" or "disclos" in desc or "show" in desc or ident in ("expand", "disclosure")))):
            if not bool(b.attr(n, "AXValue")):
                b.perform(n, "AXPress")
                b.sleep(0.35)
                browser = next((x for x in _walk(b, dlg, 9, skip_roles=_SKIP_BROWSER_ROLES) if b.role(x) == "AXBrowser"), None)
                if browser is not None:
                    return browser
    return None


def navigate_save_panel_dir(b: pm.AXBackend, dlg: Any, dest_dir: Path) -> dict[str, Any]:
    """Navigate an NSSavePanel to dest_dir with zero keystrokes (PathTextField or ColumnView)."""
    resolved = dest_dir.expanduser().resolve()
    nodes = _walk(b, dlg, 12, skip_roles=_SKIP_BROWSER_ROLES)
    path_field = next((n for n in nodes if b.role(n) in ("AXTextField", "AXComboBox")
                       and str(b.attr(n, "AXIdentifier") or "") == "PathTextField"), None)
    if path_field is not None:
        b.set_attr(path_field, "AXValue", str(resolved))
        b.perform(path_field, "AXConfirm")
        b.sleep(0.45)
        return {"folder_method": "path_field", "navigated": True}
    _expand_save_panel_browser(b, dlg)
    if _navigate_column_view(b, dlg, resolved):
        b.sleep(0.25)
        return {"folder_method": "column_view", "navigated": True}
    where = next((n for n in _walk(b, dlg, 10, skip_roles=_SKIP_BROWSER_ROLES) if b.role(n) == "AXPopUpButton"
                  and str(b.attr(n, "AXIdentifier") or "") in ("where popup", "WherePopup")), None)
    return {
        "folder_method": "where_popup" if where is not None else "panel_default",
        "where_value": b.attr(where, "AXValue") if where is not None else None,
        "navigated": False,
    }


_SKIP_ACCEPT_ROLES = frozenset(_SKIP_BROWSER_ROLES) | {"AXOutline", "AXTable", "AXList", "AXBrowser", "AXScrollArea"}


def _find_accept_button_fresh(b: pm.AXBackend, accept: Sequence[str], fallback_dlg: Any = None) -> tuple[Any | None, Any | None, str | None]:
    """Find the accept button in a fresh copy of the open panel without walking the file browser."""
    dlgs = _dialogs(b)
    panel = dlgs[0] if dlgs else fallback_dlg
    if panel is None:
        return None, None, None
    want = [pm.norm(t) for t in accept]
    # Walk only panel chrome (skip AXBrowser/AXOutline/AXTable/AXList/AXScrollArea)
    nodes = _walk(b, panel, 6, skip_roles=_SKIP_ACCEPT_ROLES)
    for w in want:
        for n in nodes:
            if b.role(n) == "AXButton" and pm.norm(b.title(n) or b.attr(n, "AXDescription") or "") == w:
                return panel, n, str(b.title(n) or w)
    # Fallback: panel's AXDefaultButton
    def_btn = b.attr(panel, "AXDefaultButton")
    if def_btn is not None and b.role(def_btn) == "AXButton":
        dt = str(b.title(def_btn) or "")
        if not want or pm.norm(dt) in want:
            return panel, def_btn, dt
    return panel, None, None


def _go_to_folder_in_panel(b: pm.AXBackend, dlg: Any, target_path: Path) -> bool:
    """Open macOS Go to Folder sheet (Cmd+Shift+G), set AXValue to target_path, and confirm."""
    from .logic_app import is_logic_frontmost
    if not is_logic_frontmost():
        return False
    import Quartz

    resolved = str(target_path.expanduser().resolve())
    flags = Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskShift
    # Keycode 5 = 'g' on US macOS keyboard
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(None, 5, down)
        Quartz.CGEventSetFlags(ev, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        b.sleep(0.04)
    b.sleep(0.35)

    # Find the Go to Folder sheet or text field in a fresh copy of the panel
    dlgs = _dialogs(b)
    search_roots = list(dlgs) if dlgs else [dlg]
    sheet_field = None
    for root in search_roots:
        for ch in b.children(root):
            if b.role(ch) == "AXSheet":
                for n in _walk(b, ch, 6, skip_roles=_SKIP_ACCEPT_ROLES):
                    if b.role(n) in ("AXTextField", "AXComboBox"):
                        sheet_field = n
                        break
            if sheet_field is not None:
                break
        if sheet_field is not None:
            break
    if sheet_field is None:
        # macOS 14+/27 Go to Folder popover/window
        for root in search_roots:
            for n in _walk(b, root, 6, skip_roles=_SKIP_ACCEPT_ROLES):
                if b.role(n) in ("AXTextField", "AXComboBox") and str(b.attr(n, "AXIdentifier") or "") != "SearchField":
                    sheet_field = n
                    break
            if sheet_field is not None:
                break
    if sheet_field is None:
        return False

    b.set_attr(sheet_field, "AXFocused", True)
    b.set_attr(sheet_field, "AXValue", resolved)
    b.sleep(0.15)
    b.perform(sheet_field, "AXConfirm")
    b.sleep(0.2)
    # Also press Return (keycode 36) if the sheet stayed open
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(None, 36, down)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        b.sleep(0.03)
    b.sleep(0.45)
    return True


def choose_file_in_panel(b: pm.AXBackend, dlg: Any, path: Path, accept: Sequence[str]) -> dict[str, Any]:
    """Select a file in an open panel (filename field -> ColumnView -> Go to Folder Cmd+Shift+G),
    then locate and press the enabled accept button in a fresh copy of the panel.

    Bounded to 2 attempts; returns manual instructions on failure.
    """
    resolved = path.expanduser().resolve()
    last_err = "Could not select file in open panel"
    for attempt in range(2):
        method = None
        nodes = _walk(b, dlg, 10, skip_roles=_SKIP_ACCEPT_ROLES)
        field = next((n for n in nodes if b.role(n) in ("AXTextField", "AXComboBox")
                      and str(b.attr(n, "AXIdentifier") or "") in ("PathTextField",)), None)
        if field is None:
            field = next((n for n in nodes if b.role(n) == "AXTextField"
                          and pm.norm(b.attr(n, "AXDescription") or "") in (_L("filename"), _L("name"), _L("path"))), None)
        if field is not None and attempt == 0:
            b.set_attr(field, "AXValue", str(resolved))
            b.perform(field, "AXConfirm")
            b.sleep(0.4)
            method = "filename_field"
        elif attempt == 0 and _navigate_column_view(b, dlg, resolved):
            method = "column_view"
        else:
            if _go_to_folder_in_panel(b, dlg, resolved):
                method = "go_to_folder"
            else:
                row = _find_named_row(b, dlg, resolved.name)
                if row is not None:
                    target = row
                    if b.role(row) == "AXCell":
                        par = b.attr(row, "AXParent")
                        target = par if par is not None and b.role(par) == "AXRow" else row
                    b.set_attr(target, "AXSelected", True)
                    b.sleep(0.3)
                    method = "browser_row"
        if method is None:
            last_err = f"Attempt {attempt + 1}: could not select {resolved.name!r} in open panel"
            continue

        # Find the accept button in a fresh copy of the panel (never walks the file browser)
        panel, btn, btn_title = _find_accept_button_fresh(b, accept, fallback_dlg=dlg)
        if btn is None:
            last_err = f"Attempt {attempt + 1}: none of buttons {list(accept)} found in fresh panel"
            continue
        # Confirm the accept button is enabled (Logic disables Open when 'No audio file selected')
        enabled = bool(b.attr(btn, "AXEnabled"))
        if not enabled:
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline and not enabled:
                b.sleep(0.1)
                _, btn2, _ = _find_accept_button_fresh(b, accept, fallback_dlg=panel)
                if btn2 is not None:
                    btn = btn2
                    enabled = bool(b.attr(btn, "AXEnabled"))
        if not enabled:
            last_err = f"Attempt {attempt + 1}: accept button {btn_title!r} stayed disabled (file not selected)"
            continue
        b.perform(btn, "AXPress")
        b.sleep(0.35)
        return {"selection_method": method, "accept_button": btn_title, "attempts": attempt + 1}

    _cancel_dialog(b, dlg)
    raise pm.PopupMenuError(
        f"{last_err} after 2 attempts. Manual instructions: drag and drop '{resolved}' "
        f"from Finder directly onto the target track in Logic Pro at the desired bar."
    )


def detect_split_stereo_files(paths: Sequence[str | Path]) -> dict[str, Any]:
    """Detect split-stereo (.L/.R, _L/_R, -L/-R) naming patterns and potential duplicate stereo merges."""
    import re as _re

    pat = _re.compile(r"^(?P<base>.+?)(?P<sep>[._\- ])(?P<ch>[LR])$", _re.IGNORECASE)
    by_base: dict[str, dict[str, list[str]]] = {}
    for p in paths:
        pp = Path(p)
        m = pat.match(pp.stem)
        if m:
            key = f"{pp.parent}::{m.group('base').lower()}"
            ch = m.group("ch").upper()
            by_base.setdefault(key, {"L": [], "R": []})[ch].append(str(pp))
    pairs: list[dict[str, Any]] = []
    warnings: list[str] = []
    for key, sides in by_base.items():
        if sides["L"] and sides["R"]:
            base = key.split("::", 1)[1]
            pairs.append({"base": base, "left": sides["L"], "right": sides["R"]})
            warnings.append(
                f"Split-stereo pair detected for {base!r} ({Path(sides['L'][0]).name} + {Path(sides['R'][0]).name}): "
                "Logic Pro can merge .L/.R into a stereo file on each track—check for duplicate stereo tracks and mute the duplicate."
            )
    return {"split_stereo_pairs": pairs, "warnings": warnings}


def check_copy_audio_into_project() -> dict[str, Any]:
    """Check whether the open Logic project has 'Copy audio files into project' enabled."""
    try:
        from .save import get_open_project
        import plistlib
        info = get_open_project(timeout_s=2.0)
        proj = info.get("project_path") if isinstance(info, dict) else None
        if not proj:
            return {
                "checked": False,
                "copy_audio_files": None,
                "warning": "Project path is unknown (unsaved project); verify File > Project Settings > Assets > 'Copy audio files into project' is checked.",
            }
        pp = Path(str(proj))
        for cand in [pp / "Resources" / "ProjectInformation.plist", *sorted(pp.glob("Alternatives/*/MetaData.plist"))]:
            if cand.is_file():
                try:
                    data = plistlib.loads(cand.read_bytes())
                    for k in ("CopyAudioFiles", "CopyAudioFilesIntoProject", "AssetCopyAudioFiles"):
                        if k in data:
                            val = bool(data[k])
                            return {
                                "checked": True,
                                "copy_audio_files": val,
                                "warning": None if val else (
                                    "Project setting 'Copy audio files into project' appears OFF; "
                                    "imported files may stay external and break if moved. Enable it in File > Project Settings > Assets."
                                ),
                            }
                except Exception:
                    continue
        return {
            "checked": False,
            "copy_audio_files": None,
            "warning": "Could not confirm 'Copy audio files into project' from project metadata; verify it is enabled in File > Project Settings > Assets.",
        }
    except Exception:
        return {"checked": False, "copy_audio_files": None, "warning": None}


def _regions_on_track(track: str | None) -> list[str]:
    try:
        from .regions import _attr, _get_logic_app, _lane_regions, _track_lanes
        _, app_el = _get_logic_app(activate=False)
        lanes = _track_lanes(app_el)
    except Exception:
        return []
    names: list[str] = []
    want = pm.norm(track) if track else None
    for tname, la in lanes:
        if want and pm.norm(tname) != want and want not in pm.norm(tname):
            continue
        for r in _lane_regions(la):
            names.append(str(_attr(r, "AXDescription") or _attr(r, "AXTitle") or ""))
    return names


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def import_audio_file(path: str, track_name: str | None = None, bar: int | None = None, beat: int = 1,
                      confirm: bool = False, sample_rate_mismatch: str = "ask") -> dict[str, Any]:
    """Import an audio file onto a track at a bar position (File > Import > Audio File...).

    Dry run unless confirm=True. Never presses 'Convert File' on a sample rate mismatch
    unless sample_rate_mismatch='convert' is explicitly passed.
    """
    plan = plan_import(path, track_name, bar, beat)
    file_p = Path(plan["file"])
    sibling_paths = [file_p]
    if file_p.parent.is_dir():
        try:
            sibling_paths = [p for p in file_p.parent.iterdir() if p.is_file() and p.suffix.lower() == file_p.suffix.lower()]
        except Exception:
            sibling_paths = [file_p]
    split_info = detect_split_stereo_files(sibling_paths)
    asset_info = check_copy_audio_into_project()
    warnings: list[str] = list(split_info["warnings"])
    if asset_info.get("warning"):
        warnings.append(str(asset_info["warning"]))
    if not confirm:
        return {
            "ok": True,
            "dry_run": True,
            "plan": plan,
            "warnings": warnings,
            "split_stereo": split_info["split_stereo_pairs"],
            "copy_audio_into_project": asset_info,
            "live_verified": LIVE_VERIFIED,
        }
    b, _app_el = _app()
    result: dict[str, Any] = {
        "dry_run": False,
        "plan": plan,
        "warnings": warnings,
        "split_stereo": split_info["split_stereo_pairs"],
        "copy_audio_into_project": asset_info,
        "live_verified": LIVE_VERIFIED,
    }
    try:
        from .server import get_mcu_state, transport as _mcu_transport
        st = get_mcu_state()
        if (st.get("transport") or {}).get("playing"):
            _mcu_transport("stop")
            b.sleep(0.25)
    except Exception:
        pass
    if track_name:
        try:
            from .regions import select_track as _select_track
            result["selected"] = _select_track(track_name)
        except Exception:
            from .architecture import _select_headers
            result["selected"] = _select_headers(b.app, [track_name])
    if bar is not None:
        from .regions import set_playhead
        result["playhead"] = set_playhead(int(bar), int(beat))
    before = _regions_on_track(track_name)
    # Focus the main Tracks area so File > Import > Audio File... is enabled (Mixer focus disables it)
    from .preconditions import _focus_main_window
    from .plugins import _get_main_window
    try:
        _mw = _get_main_window(b.app)
        _focus_main_window(b.app, _mw, focus_tracks_area=True)
        b.sleep(0.15)
    except Exception:
        for _w in (b.attr(b.app, "AXWindows") or []):
            if " - tracks" in str(b.title(_w) or "").lower():
                try:
                    b.perform(_w, "AXRaise")
                except Exception:
                    pass
                break
    menu = find_menu_bar_path(b, [[_L("File"), _L("Import"), _L("Audio File")], [_L("File"), _L("Import"), _L("Audio File...")]])
    if menu is None:
        raise RuntimeError("File > Import > Audio File... not found")
    result["menu"] = press_menu_bar_path(b, menu)
    if not result["menu"].get("pressed"):
        # Retry once after refocusing Tracks area
        try:
            _focus_main_window(b.app, _get_main_window(b.app), focus_tracks_area=True)
            b.sleep(0.2)
            result["menu"] = press_menu_bar_path(b, menu)
        except Exception:
            pass
    if not result["menu"].get("pressed"):
        raise RuntimeError(f"File > Import > Audio File... is disabled: {result['menu']}")
    dlg = _wait_dialog(b, timeout=3.5)
    if dlg is None:
        # Refocus Tracks area, re-read menu fresh, and retry File > Import > Audio File... once
        try:
            from .preconditions import set_pane_state
            set_pane_state(b.app, "List Editors", False)
            _focus_main_window(b.app, _get_main_window(b.app), focus_tracks_area=True)
            b.sleep(0.3)
            menu2 = find_menu_bar_path(b, [[_L("File"), _L("Import"), _L("Audio File")], [_L("File"), _L("Import"), _L("Audio File...")]])
            if menu2 is not None:
                press_menu_bar_path(b, menu2)
            dlg = _wait_dialog(b, timeout=4.5)
        except Exception:
            dlg = None
    if dlg is None:
        raise RuntimeError("Import open panel did not appear")
    result["panel"] = choose_file_in_panel(b, dlg, Path(plan["file"]), [_L("Open"), _L("Import"), _L("Add"), _L("Choose")])
    # Handle follow-up dialogs safely: NEVER press 'Convert File' on a sample rate mismatch without asking.
    b.sleep(0.5)
    from . import dialogs as _dialogs
    from .logic_app import resolve_logic_app
    _linfo = resolve_logic_app()
    for _ in range(4):
        follow = None
        for w in (b.attr(b.app, "AXWindows") or []):
            if b.attr(w, "AXSubrole") == "AXDialog" or b.role(w) == "AXSheet":
                follow = w
                break
        if follow is None:
            break
        dinfo = _dialogs.inspect_dialog_element(follow, _linfo.process_name, _linfo.bundle_id, "dialog")
        if dinfo.get("security_downgrade"):
            _dialogs.cancel_security_dialog(dinfo)
            result["ok"] = False
            result["verified"] = False
            result["error"] = f"Cancelled security-lowering dialog during import: {_dialogs.format_blocking_dialog(dinfo)}"
            return result
        combined_low = " ".join([dinfo.get("title", ""), *dinfo.get("text", []), *dinfo.get("buttons", [])]).lower()
        is_sr_mismatch = ("sample rate" in combined_low) or any("convert file" in bt.lower() for bt in dinfo.get("buttons", []))
        if is_sr_mismatch:
            sr_mode = str(sample_rate_mismatch or "ask").strip().lower()
            if sr_mode == "convert":
                pressed_follow = _press_button(b, follow, ["Convert File", "Convert"])
            elif sr_mode == "change_project":
                pressed_follow = _press_button(b, follow, ["Change Project", "Use File's Sample Rate", "Change"])
            else:
                _press_button(b, follow, ["Cancel", "Close"])
                result["ok"] = False
                result["verified"] = False
                result["needs_confirmation"] = True
                result["reason"] = "sample_rate_mismatch"
                result["dialog"] = _dialogs.public_dialog_info(dinfo)
                result["message"] = (
                    "Sample rate mismatch dialog appeared; cancelled instead of choosing 'Convert File' without asking. "
                    "Re-run with sample_rate_mismatch='convert' or sample_rate_mismatch='change_project' after confirming."
                )
                return result
        else:
            # e.g. "Import tempo information?" - decline so project tempo stays untouched.
            pressed_follow = _press_button(
                b,
                follow,
                ["Don't Import", "Don’t Import", "Keep Project", "No", "Cancel"],
            )
        if pressed_follow is None:
            break
        result.setdefault("followup_dialogs", []).append(pressed_follow)
        b.sleep(0.6)
    follow = _wait_dialog(b, timeout=2.0)
    if follow is not None:
        # e.g. "Import tempo information?" - decline so the project tempo is untouched.
        result["follow_up_button"] = _press_button(b, follow, [_L("No"), _L("Don't Import"), _L("Cancel"), _L("OK")])
    b.sleep(0.8)
    after = _regions_on_track(track_name)
    stem = pm.norm(Path(plan["file"]).stem)
    result["regions_before"] = len(before)
    result["regions_after"] = len(after)
    result["verified"] = len(after) > len(before) or any(stem in pm.norm(n) for n in after)
    result["ok"] = result["verified"]
    return result


def import_audio_files(
    paths: Sequence[str],
    bar: int | None = None,
    beat: int = 1,
    track_name: str | None = None,
    confirm: bool = False,
    sample_rate_mismatch: str = "ask",
) -> dict[str, Any]:
    """Import several audio files at one bar position in one step, checking split-stereo pairs and project asset settings."""
    file_list = [str(Path(p).expanduser().resolve()) for p in paths]
    if not file_list:
        raise ValueError("paths must contain at least one audio file")
    missing = [p for p in file_list if not Path(p).is_file()]
    if missing:
        raise FileNotFoundError(f"Audio files not found: {missing}")

    split_info = detect_split_stereo_files(file_list)
    asset_info = check_copy_audio_into_project()
    warnings: list[str] = list(split_info["warnings"])
    if asset_info.get("warning"):
        warnings.append(str(asset_info["warning"]))

    if not confirm:
        return {
            "ok": True,
            "dry_run": True,
            "files": file_list,
            "count": len(file_list),
            "bar": bar,
            "beat": beat,
            "track_name": track_name,
            "warnings": warnings,
            "split_stereo": split_info["split_stereo_pairs"],
            "copy_audio_into_project": asset_info,
            "live_verified": LIVE_VERIFIED,
        }

    results: list[dict[str, Any]] = []
    imported_count = 0
    for idx, fp in enumerate(file_list):
        # Position playhead once on the first file (and re-assert bar on each subsequent file so all align)
        r = import_audio_file(
            path=fp,
            track_name=track_name,
            bar=bar,
            beat=beat,
            confirm=True,
            sample_rate_mismatch=sample_rate_mismatch,
        )
        results.append({"file": fp, "ok": bool(r.get("ok")), "verified": bool(r.get("verified")), "result": r})
        if r.get("ok"):
            imported_count += 1
        if r.get("needs_confirmation"):
            return {
                "ok": False,
                "dry_run": False,
                "needs_confirmation": True,
                "reason": r.get("reason"),
                "imported_count": imported_count,
                "total": len(file_list),
                "results": results,
                "warnings": warnings,
                "split_stereo": split_info["split_stereo_pairs"],
                "copy_audio_into_project": asset_info,
            }
    return {
        "ok": imported_count == len(file_list),
        "dry_run": False,
        "imported_count": imported_count,
        "total": len(file_list),
        "bar": bar,
        "beat": beat,
        "results": results,
        "warnings": warnings,
        "split_stereo": split_info["split_stereo_pairs"],
        "copy_audio_into_project": asset_info,
        "live_verified": LIVE_VERIFIED,
    }


def export_all_tracks(output_dir: str, start_bar: int | None = None, end_bar: int | None = None,
                      start_beat: int = 1, end_beat: int = 1, confirm: bool = False,
                      overwrite: bool = False) -> dict[str, Any]:
    """Export every track as an audio file (File > Export > All Tracks as Audio Files...), optionally for a bar range.

    Dry run unless confirm=True. Existing audio files in output_dir block the export unless
    overwrite=True, in which case they are backed up first. Not yet live-verified.
    """
    plan = plan_export_tracks(output_dir, start_bar, end_bar, start_beat, end_beat)
    out_dir = Path(plan["output_dir"])
    if plan["existing_audio_files"] and not overwrite:
        plan["blockers"] = ["output_dir already contains audio files; pass overwrite=True to back them up and continue"]
    if not confirm:
        return {"ok": "blockers" not in plan, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    if "blockers" in plan:
        return {"ok": False, "dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    backups = []
    if plan["existing_audio_files"]:
        backups = backup_existing([out_dir / n for n in plan["existing_audio_files"]], "export-tracks")
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "backups": backups, "live_verified": LIVE_VERIFIED}
    if start_bar is not None:
        from .regions import set_cycle_range
        result["cycle"] = set_cycle_range(int(start_bar), int(end_bar), enabled=True)
    b, _ = _app()
    menu = find_menu_bar_path(b, [[_L("File"), _L("Export"), _L("All Tracks as Audio Files")],
                                  [_L("File"), _L("Export"), _L("All Tracks as Audio Files...")]])
    if menu is None:
        raise RuntimeError("File > Export > All Tracks as Audio Files... not found")
    before = {p.name for p in out_dir.iterdir()}
    result["menu"] = press_menu_bar_path(b, menu)
    dlg = _wait_dialog(b)
    if dlg is None:
        raise RuntimeError("Export dialog did not appear")
    try:
        nodes = _walk(b, dlg, 14, skip_roles=_SKIP_BROWSER_ROLES)
        if start_bar is not None:
            rng_pop = next((n for n in nodes if b.role(n) == "AXPopUpButton"
                            and any(tok in str(b.attr(n, "AXValue") or "").casefold()
                                    for tok in ("trim silence", "cycle", "project end", "extend file length"))), None)
            if rng_pop is not None:
                items = pm.read_popup(b, rng_pop)["items"]
                cyc_item = next((i["title"] for i in items if not i["has_submenu"] and "cycle" in i["title"].casefold()), None)
                if cyc_item is not None:
                    pm.select_popup_path(b, rng_pop, [cyc_item], verify=False)
                    b.sleep(0.15)
                    result["range_popup"] = str(b.attr(rng_pop, "AXValue") or "")
            else:
                for n in nodes:
                    if b.role(n) == "AXCheckBox" and _L("cycle") in pm.norm(b.title(n) or b.attr(n, "AXDescription")):
                        if not bool(b.attr(n, "AXValue")):
                            b.perform(n, "AXPress")
                            b.sleep(0.2)
                        result["cycle_only_checkbox"] = bool(b.attr(n, "AXValue"))
                        break
        field = next((n for n in nodes if b.role(n) in ("AXTextField", "AXComboBox")
                      and str(b.attr(n, "AXIdentifier") or "") == "PathTextField"), None)
        if field is not None:
            b.set_attr(field, "AXValue", str(out_dir))
            b.perform(field, "AXConfirm")
            b.sleep(0.4)
            result["destination_method"] = "path_field"
        else:
            nav = navigate_save_panel_dir(b, dlg, out_dir)
            if nav.get("navigated"):
                b.sleep(0.25)
                result["destination_method"] = "navigate_save_panel_dir"
            else:
                result["destination_method"] = "panel_default (path field not exposed)"
        pressed = _press_button(b, dlg, [_L("Save"), _L("Export"), _L("OK")])
        if pressed is None:
            raise pm.PopupMenuError("Save/Export button not found in export dialog")
        result["accept_button"] = pressed
    except Exception:
        _cancel_dialog(b, dlg)
        raise
    deadline = time.monotonic() + 180.0
    while time.monotonic() < deadline:
        if not _dialogs(b):
            break
        b.sleep(0.5)
    new = sorted(p.name for p in out_dir.iterdir() if p.name not in before and p.suffix.lower() in AUDIO_EXTS)
    result["new_files"] = new
    result["verified"] = bool(new)
    result["ok"] = bool(new)
    return result


# ---------------- Channel strip settings ----------------

def _setting_button(track_name: str) -> tuple[pm.AXBackend, Any, str]:
    from .architecture import _reject_master
    from . import channel_strip_settings as css
    _reject_master(track_name)
    app, btn, resolved, positional = css.locate(track_name)
    _reject_master(resolved)
    return css.backend(app, btn, resolved, positional), btn, resolved


def list_channel_strip_settings(track_name: str) -> dict[str, Any]:
    """List the channel strip Setting menu (commands and saved settings) for a track. Read-only. Not yet live-verified."""
    b, btn, resolved = _setting_button(track_name)
    r = pm.read_popup(b, btn, probe_submenus=False)
    return {"track": resolved, "items": r["items"], "checked": [pm.path_str(p) for p in r["checked_paths"]],
            "menu_closed": r["menu_closed"], "live_verified": LIVE_VERIFIED}


def load_channel_strip_setting(track_name: str, setting: str | Sequence[str], confirm: bool = False) -> dict[str, Any]:
    if not confirm:
        return _load_channel_strip_setting_inner(track_name, setting, confirm=False)
    from .project_ui import preserve_ui_windows as _preserve_ui_windows
    with _preserve_ui_windows(settle_s=0.15):
        return _load_channel_strip_setting_inner(track_name, setting, confirm=True)


def _load_channel_strip_setting_inner(track_name: str, setting: str | Sequence[str], confirm: bool = False) -> dict[str, Any]:
    """Load a saved Channel Strip Setting by its menu path in the strip's Setting menu.

    Dry run unless confirm=True. Verifies by comparing the insert chain before and after.
    Not yet live-verified.
    """
    b, btn, resolved = _setting_button(track_name)
    from .advanced import _read_plugin_names
    before_plugins = _read_plugin_names(resolved)
    if not confirm:
        r = pm.read_popup(b, btn, probe_submenus=False)
        matched, err = None, None
        try:
            matched = pm.path_str(pm.match_path(r["items"], setting)["path"])
        except ValueError as exc:
            err = str(exc)
        return {"track": resolved, "dry_run": True, "requested": setting, "matched": matched, "error": err,
                "available": [it["path_str"] for it in r["items"]], "plugins_before": before_plugins,
                "live_verified": LIVE_VERIFIED}
    sel = pm.select_popup_path(b, btn, setting, verify=False, probe_submenus=False, force=True)
    b.sleep(0.25)
    after_plugins = _read_plugin_names(resolved)
    return {"track": resolved, "dry_run": False, "requested": setting, "matched": pm.path_str(sel.get("matched_path")),
            "plugins_before": before_plugins, "plugins_after": after_plugins,
            "changed": before_plugins != after_plugins, "live_verified": LIVE_VERIFIED,
            "note": "Insert chain read back; an unchanged chain can still be correct if the setting has the same plugins."}


def _saved_strip_files(name: str) -> dict[str, tuple[int, int]]:
    root = Path("~/Music/Audio Music Apps/Channel Strip Settings").expanduser()
    out: dict[str, tuple[int, int]] = {}
    if not root.is_dir():
        return out
    for p in root.rglob("*"):
        if p.is_file() and pm.norm(p.name) == pm.norm(name + ".cst"):
            try:
                st = p.stat()
            except FileNotFoundError:
                continue
            out[str(p)] = (st.st_mtime_ns, st.st_size)
    return out


def save_channel_strip_setting(track_name: str, name: str, confirm: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Save a track's channel strip as a Channel Strip Setting (Setting menu > Save Channel Strip Setting As...).

    Dry run unless confirm=True. Not yet live-verified.
    """
    name = str(name).strip()
    if not name or "/" in name or ":" in name:
        raise ValueError("Setting name must be non-empty and contain no '/' or ':'")
    b, btn, resolved = _setting_button(track_name)
    plan = {"track": resolved, "name": name,
            "steps": ["Open the channel strip Setting menu", "Press 'Save Channel Strip Setting As...'",
                      "Set the name in the save panel and press Save", "Verify the setting appears in the Setting menu"]}
    if not confirm:
        r = pm.read_popup(b, btn, expand=False, probe_submenus=False)
        plan["existing_menu_items"] = [it["path_str"] for it in r["items"]]
        return {"dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    from . import channel_strip_settings as css
    from .project_ui import preserve_ui_windows as _preserve_ui_windows
    with _preserve_ui_windows(b.app):
        return _save_channel_strip_setting_inner(track_name, name, overwrite, b, btn, resolved, plan, css)


def _save_channel_strip_setting_inner(track_name: str, name: str, overwrite: bool, b: Any, btn: Any, resolved: str, plan: dict[str, Any], css: Any) -> dict[str, Any]:
    files_before = _saved_strip_files(name)
    b, btn, menu = css.open_for_save(track_name, b, btn, resolved)
    items = pm.walk_menu(b, menu)
    target = next((it for it in items if pm.norm(it["title"]).startswith("save channel strip setting")), None)
    if target is None:
        pm.close_menus(b)
        raise RuntimeError(f"'Save Channel Strip Setting As...' not found. Items: {[it['title'] for it in items]}")
    b.perform(target["_el"], "AXPress")
    dlg = _wait_dialog(b, timeout=4.0)
    if dlg is None:
        pm.close_menus(b)
        raise RuntimeError("Save Channel Strip Setting panel did not appear")
    nodes = _walk(b, dlg, 10, skip_roles=_SKIP_BROWSER_ROLES)
    field = next((n for n in nodes if b.role(n) == "AXTextField"
                  and str(b.attr(n, "AXIdentifier") or "") == "saveAsNameTextField"), None)
    if field is None:
        field = next((n for n in nodes if b.role(n) == "AXTextField"), None)
    if field is None:
        _cancel_dialog(b, dlg)
        raise RuntimeError("Name field not found in the save panel")
    b.set_attr(field, "AXValue", name)
    b.sleep(0.2)
    if _press_button(b, dlg, [_L("Save")]) is None:
        _cancel_dialog(b, dlg)
        raise RuntimeError("Save button not found")
    repl = _wait_dialog(b, timeout=1.5, exclude=[dlg], stop_when_closed=dlg)
    replaced = False
    if repl is not None:
        if overwrite:
            replaced = _press_button(b, repl, [_L("Replace")]) is not None
        else:
            _cancel_dialog(b, repl)
            _cancel_dialog(b, dlg)
            return {"ok": False, "dry_run": False, "plan": plan, "error": "A setting with this name exists; pass overwrite=True to replace it",
                    "live_verified": LIVE_VERIFIED}
    b.sleep(0.3 if replaced else 0.15)
    # Saving replaces the Setting control's label with the new setting name.
    saved_files = [p for p, state in _saved_strip_files(name).items() if files_before.get(p) != state]
    try:
        b, btn, resolved = _setting_button(resolved)
        after = pm.read_popup(b, btn, expand=False, probe_submenus=False)
        menu_items = [it["path_str"] for it in after["items"]]
        in_menu = any(pm.norm(it["title"]) == pm.norm(name) or pm.norm(it["title"]) == pm.norm(name + ".cst") for it in after["items"])
        read_error = None
    except RuntimeError as exc:
        if not saved_files:
            raise
        menu_items, in_menu, read_error = [], False, str(exc)
    present = bool(in_menu or saved_files)
    result = {"ok": present, "dry_run": False, "plan": plan, "replaced": replaced, "verified": present,
              "menu_items_after": menu_items, "live_verified": LIVE_VERIFIED}
    if saved_files:
        result["saved_file"] = str(saved_files[0])
    if read_error:
        result["warning"] = f"Saved file exists, but the Setting menu could not be read back: {read_error}"
    return result


# ---------------- Undo history ----------------

def list_undo_history(close: bool = True) -> dict[str, Any]:
    """Open Edit > Undo History, read the listed steps, and close the window. Read-only. Not yet live-verified."""
    b, _ = _app()
    before = set(map(id, b.windows()))
    menu = find_menu_bar_path(b, [[_L("Edit"), _L("Undo History")], [_L("Edit"), _L("Undo History...")]])
    if menu is None:
        raise RuntimeError("Edit > Undo History not found")
    press_menu_bar_path(b, menu)
    win = None
    for _ in range(30):
        win = next((w for w in b.windows() if id(w) not in before or _L("undo") in pm.norm(b.attr(w, "AXTitle"))), None)
        if win is not None:
            break
        b.sleep(0.1)
    if win is None:
        raise RuntimeError("Undo History window did not open")
    steps = []
    for n in _walk(b, win, 10):
        if b.role(n) == "AXRow":
            texts = [str(b.attr(c, "AXValue") or b.title(c) or "") for c in _walk(b, n, 3)
                     if b.role(c) in ("AXStaticText", "AXTextField")]
            texts = [t for t in texts if t]
            steps.append({"text": " | ".join(texts), "selected": bool(b.attr(n, "AXSelected"))})
    closed = False
    if close:
        btn = b.attr(win, "AXCloseButton")
        if btn is not None:
            b.perform(btn, "AXPress")
            b.sleep(0.3)
            closed = not any(w == win for w in b.windows())
    return {"steps": steps, "count": len(steps), "closed": closed, "live_verified": LIVE_VERIFIED}

