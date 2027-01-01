"""Project file operations for Logic Pro 11.2.2, zero keystrokes. Not yet live-verified.

All state-changing tools default to a dry run (confirm=False) and never touch the currently
open project unless the caller confirms. Nothing is saved implicitly: when the open project
has unsaved changes, operations that would replace it refuse unless
close_current_without_saving=True (discard) or the caller saved first.

- new_empty_project(confirm=False, close_current_without_saving=False)
- new_from_template(template, destination_path=None, confirm=False, close_current_without_saving=False, overwrite=False)
- save_project_as(path, confirm=False, overwrite=False)
- save_copy_as(path, confirm=False, overwrite=False)
- list_recent_projects()
- open_recent_project(name_or_index, confirm=False, close_current_without_saving=False)
- close_project(confirm=False, discard_unsaved=False)
- get_project_settings()
- set_project_sample_rate(sample_rate, confirm=False)

Existing files are never overwritten unless overwrite=True, and then they are backed up to
~/logic-mcp-backups/project-files/ first. The open project's own file is never a destination.
"""
from __future__ import annotations

import plistlib
import re
import shutil
import time
from pathlib import Path
from typing import Any, Sequence

LIVE_VERIFIED = False
BACKUP_DIR = Path("~/logic-mcp-backups/project-files")
TEMPLATE_DIRS = (
    "~/Music/Audio Music Apps/Project Templates",
    "/Library/Application Support/Logic/Project Templates",
)
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)


def norm(s: Any) -> str:
    t = str(s or "").replace("\u2026", "...").replace("\u2019", "'")
    return re.sub(r"\s+", " ", t.strip()).lower()


# ---------------------------------------------------------------------------
# Pure path guards and planning
# ---------------------------------------------------------------------------

def normalize_project_path(path: str) -> Path:
    """Expand and make absolute; add .logicx when no suffix is given. Reject other suffixes."""
    if path is None or not str(path).strip():
        raise ValueError("A project path is required.")
    p = Path(str(path).strip()).expanduser()
    if p.suffix == "":
        p = p.with_name(p.name + ".logicx")
    if p.suffix.lower() != ".logicx":
        raise ValueError(f"Project path must end in .logicx, got {p.name!r}")
    if not p.is_absolute():
        p = Path.home() / p
    if p.name in (".logicx",):
        raise ValueError("Project path needs a file name.")
    return p


def same_path(a: str | Path | None, b: str | Path | None) -> bool:
    if not a or not b:
        return False
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except Exception:
        return str(a) == str(b)


def guard_destination(path: str, open_project_path: str | None, overwrite: bool = False,
                      *, allow_open_project: bool = False) -> dict[str, Any]:
    """Validate a save destination. Returns {path, exists, blockers}."""
    p = normalize_project_path(path)
    blockers: list[str] = []
    if not allow_open_project and same_path(p, open_project_path):
        blockers.append("destination is the currently open project's own file")
    exists = p.exists()
    if exists and not overwrite:
        blockers.append("destination already exists; pass overwrite=True to back it up and replace it")
    parent = p.parent
    if not parent.is_dir():
        blockers.append(f"destination folder does not exist: {parent}")
    return {"path": str(p), "exists": exists, "blockers": blockers}


def backup_package(path: str | Path, tag: str) -> str | None:
    p = Path(path).expanduser()
    if not p.exists():
        return None
    dest_dir = BACKUP_DIR.expanduser() / f"{tag}-{int(time.time())}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / p.name
    if p.is_dir():
        shutil.copytree(p, dest)
    else:
        shutil.copy2(p, dest)
    return str(dest)


def find_templates(template_dirs: Sequence[str] | None = None) -> list[Path]:
    out: list[Path] = []
    for d in template_dirs or TEMPLATE_DIRS:
        base = Path(d).expanduser()
        if base.is_dir():
            out.extend(sorted(base.rglob("*.logicx")))
    return out


def resolve_template(template: str, template_dirs: Sequence[str] | None = None,
                     candidates: Sequence[Path] | None = None) -> Path:
    """Resolve a template by path or by name (with or without .logicx), searching user and factory template folders."""
    if template is None or not str(template).strip():
        raise ValueError("template is required (a name or a path).")
    t = str(template).strip()
    looks_like_path = "/" in t or t.startswith("~")
    if looks_like_path:
        p = Path(t).expanduser()
        if p.suffix == "":
            p = p.with_name(p.name + ".logicx")
        if not p.exists():
            raise FileNotFoundError(f"Template not found: {p}")
        return p
    pool = list(candidates) if candidates is not None else find_templates(template_dirs)
    want = norm(t[:-7] if t.lower().endswith(".logicx") else t)
    exact = [p for p in pool if norm(p.stem) == want]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValueError(f"Template name {template!r} is ambiguous: {[str(p) for p in exact]}. Pass a path.")
    partial = [p for p in pool if want in norm(p.stem)]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        raise ValueError(f"Template name {template!r} is ambiguous: {[p.stem for p in partial]}. Pass a path.")
    raise FileNotFoundError(f"No template named {template!r}. Available: {[p.stem for p in pool]}")


def replacement_blockers(open_info: dict[str, Any], close_current_without_saving: bool) -> list[str]:
    """Blockers for an operation that replaces the open project (New, New from Template, Open Recent)."""
    blockers = []
    if open_info.get("open") and not close_current_without_saving:
        if open_info.get("dirty"):
            blockers.append("the open project has unsaved changes; save it first or pass close_current_without_saving=True to discard them")
        else:
            blockers.append("a project is open; pass close_current_without_saving=True to close it first")
    return blockers


def parse_sample_rate(value: int | float | str) -> int:
    s = norm(value).replace(",", "").replace(" ", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(k|khz|hz)?", s)
    if not m:
        raise ValueError(f"Cannot parse sample rate {value!r}")
    num = float(m.group(1))
    unit = m.group(2) or ""
    if unit in ("k", "khz") or num < 1000:
        num *= 1000
    rate = int(round(num))
    if rate not in SAMPLE_RATES:
        raise ValueError(f"Unsupported sample rate {rate}; supported: {list(SAMPLE_RATES)}")
    return rate


def sample_rate_label_matches(label: str, rate: int) -> bool:
    try:
        return parse_sample_rate(re.sub(r"[^\d.,khz ]", "", norm(label))) == rate
    except Exception:
        return False


def read_metadata_settings(project_path: str | Path | None) -> dict[str, Any]:
    """Read tempo and sample rate from the saved Alternatives/000/MetaData.plist (last saved state)."""
    out: dict[str, Any] = {"metadata_found": False}
    if not project_path:
        return out
    meta = Path(project_path).expanduser() / "Alternatives" / "000" / "MetaData.plist"
    if not meta.is_file():
        return out
    try:
        d = plistlib.loads(meta.read_bytes())
    except Exception as exc:
        out["metadata_error"] = str(exc)
        return out
    out["metadata_found"] = True
    if d.get("BeatsPerMinute") is not None:
        out["tempo_bpm"] = float(d["BeatsPerMinute"])
    if d.get("SampleRate") is not None:
        out["sample_rate"] = int(d["SampleRate"])
    if d.get("SongSignatureNumerator") is not None:
        out["time_signature"] = f"{d.get('SongSignatureNumerator')}/{d.get('SongSignatureDenominator', 4)}"
    return out


def match_recent(items: Sequence[str], name_or_index: str | int) -> str:
    """Pick a recent-project menu title by 1-based index or by name (exact, then unique substring)."""
    items = [i for i in items if norm(i) not in ("clear menu", "")]
    if isinstance(name_or_index, int) or (isinstance(name_or_index, str) and name_or_index.strip().isdigit()):
        i = int(name_or_index)
        if i < 1 or i > len(items):
            raise ValueError(f"index must be between 1 and {len(items)}")
        return items[i - 1]
    want = norm(name_or_index)
    if want.endswith(".logicx"):
        want = want[:-7]
    exact = [i for i in items if norm(i).removesuffix(".logicx") == want]
    if len(exact) == 1:
        return exact[0]
    part = exact or [i for i in items if want in norm(i)]
    if len(part) == 1:
        return part[0]
    if len(part) > 1:
        raise ValueError(f"{name_or_index!r} matches several recent projects: {part}")
    raise ValueError(f"{name_or_index!r} is not in the recent projects list: {list(items)}")


# ---------------------------------------------------------------------------
# Live helpers
# ---------------------------------------------------------------------------

def _open_info() -> dict[str, Any]:
    from .save import get_open_project
    return get_open_project(timeout_s=3.0)


def _backend() -> Any:
    from . import popup_menu as pm
    from .plugins import _get_logic_app
    _, app = _get_logic_app(activate=True)
    return pm.AXBackend(app)


def _submenu_titles(b: Any, path: Sequence[str]) -> list[str]:
    from . import file_ops as fo
    mb = b.attr(b.app, "AXMenuBar")
    level = b.children(mb)
    try:
        for idx, seg in enumerate(path):
            m = next((x for x in level if norm(b.title(x)) == norm(seg)), None)
            if m is None:
                return []
            subs = b.children(m)
            level = b.children(subs[0]) if subs else []
            if not level and idx > 0:
                b.perform(m, "AXPress")
                b.sleep(0.3)
                subs = b.children(m)
                level = b.children(subs[0]) if subs else []
        return [b.title(x) for x in level if b.title(x)]
    finally:
        fo._close_menu_bar(b)


def _press(b: Any, candidates: Sequence[Sequence[str]]) -> dict[str, Any]:
    from . import file_ops as fo
    path = fo.find_menu_bar_path(b, candidates)
    if path is None:
        raise RuntimeError(f"None of the menu paths {[list(c) for c in candidates]} was found.")
    res = fo.press_menu_bar_path(b, path)
    if not res.get("pressed"):
        raise RuntimeError(f"Menu item {' > '.join(path)} is disabled.")
    return res


def _press_in_thread(b: Any, candidates: Sequence[Sequence[str]]) -> list[str]:
    """Press a menu item that may open a modal dialog, without blocking on it."""
    import threading
    from . import file_ops as fo
    path = fo.find_menu_bar_path(b, candidates)
    if path is None:
        raise RuntimeError(f"None of the menu paths {[list(c) for c in candidates]} was found.")
    item, _ = fo._menu_bar_item(b, path)
    if b.attr(item, "AXEnabled") is False:
        fo._close_menu_bar(b)
        raise RuntimeError(f"Menu item {' > '.join(path)} is disabled.")
    threading.Thread(target=lambda: b.perform(item, "AXPress", timeout=60.0), daemon=True).start()
    b.sleep(0.6)
    return list(path)


def _handle_close_prompt(b: Any, discard: bool, timeout: float = 3.0) -> str | None:
    """If a 'close the current project?' / 'save changes?' prompt appears, answer it."""
    from . import file_ops as fo
    dlg = fo._wait_dialog(b, timeout=timeout)
    if dlg is None:
        return None
    titles = ["Don't Save", "Close", "Don't Close"] if discard else ["Cancel"]
    pressed = fo._press_button(b, dlg, titles)
    return pressed


def _dry(plan: dict[str, Any]) -> dict[str, Any]:
    return {"ok": not plan.get("blockers"), "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}


def _blocked(plan: dict[str, Any]) -> dict[str, Any]:
    return {"ok": False, "dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def new_empty_project(confirm: bool = False, close_current_without_saving: bool = False) -> dict[str, Any]:
    """Create a new empty project (File > New, then Create in the New Tracks dialog).
    Dry run unless confirm=True. If a project is open it is only closed when
    close_current_without_saving=True, and unsaved changes are then discarded. Not yet live-verified."""
    from . import file_ops as fo
    info = _open_info()
    plan = {"action": "new_empty_project", "open_project": info,
            "steps": ["File > New", "If asked about the open project, close it without saving (only when allowed)",
                      "Press Create in the New Tracks dialog", "Verify a new untitled project is open"],
            "blockers": replacement_blockers(info, close_current_without_saving)}
    if not plan["blockers"]:
        plan.pop("blockers")
    if not confirm:
        return _dry(plan)
    if plan.get("blockers"):
        return _blocked(plan)
    b = _backend()
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if info.get("open") and close_current_without_saving:
        from .save import close_project_without_saving
        result["close_result"] = close_project_without_saving()
    result["menu"] = _press_in_thread(b, [["File", "New"]])
    dlg = fo._wait_dialog(b, timeout=6.0)
    if dlg is not None:
        result["dialog_button"] = fo._press_button(b, dlg, ["Create", "Choose", "OK"])
    time.sleep(1.0)
    after = _open_info()
    ok = bool(after.get("open"))
    result.update({"after": after, "verified": ok, "ok": ok})
    return result


def new_from_template(template: str, destination_path: str | None = None, confirm: bool = False,
                      close_current_without_saving: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Create a new project from a template given by name or path.

    With destination_path, the template package is copied there (never modifying the template)
    and the copy is opened, so the new project has a known location. Without it, the Project
    Chooser (File > New from Template) is used and the new project is untitled.
    Dry run unless confirm=True. Not yet live-verified."""
    from . import file_ops as fo
    tpl = resolve_template(template)
    info = _open_info()
    plan: dict[str, Any] = {"action": "new_from_template", "template": str(tpl), "open_project": info}
    blockers = replacement_blockers(info, close_current_without_saving)
    if destination_path is not None:
        g = guard_destination(destination_path, info.get("project_path"), overwrite)
        if same_path(g["path"], tpl):
            g["blockers"].append("destination is the template itself")
        plan["destination"] = g
        blockers += g["blockers"]
        plan["steps"] = [f"Copy template {tpl.name!r} to {g['path']}", "Close the open project without saving (only when allowed)",
                         "Open the copy", "Verify the copy is the open project"]
    else:
        plan["steps"] = ["File > New from Template (Project Chooser)", "Select the template under My Templates / Project Templates",
                         "Press Choose", "Verify a new project is open"]
    if blockers:
        plan["blockers"] = blockers
    if not confirm:
        return _dry(plan)
    if blockers:
        return _blocked(plan)
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if info.get("open") and close_current_without_saving:
        from .save import close_project_without_saving
        result["close_result"] = close_project_without_saving()
    if destination_path is not None:
        dest = Path(plan["destination"]["path"])
        if dest.exists():
            result["backup"] = backup_package(dest, "new-from-template")
            shutil.rmtree(dest) if dest.is_dir() else dest.unlink()
        if tpl.is_dir():
            shutil.copytree(tpl, dest)
        else:
            shutil.copy2(tpl, dest)
        from .save import open_project
        result["open"] = open_project(str(dest))
        after = _open_info()
        ok = bool(result["open"].get("ok")) and dest.exists()
        result.update({"after": after, "verified": ok, "ok": ok})
        return result
    b = _backend()
    result["menu"] = _press_in_thread(b, [["File", "New from Template"], ["File", "New from Template..."]])
    dlg = fo._wait_dialog(b, timeout=8.0)
    if dlg is None:
        raise RuntimeError("Project Chooser did not appear.")
    try:
        row = fo._find_named_row(b, dlg, tpl.stem)
        if row is None:
            for label in ("My Templates", "Project Templates"):
                side = fo._find_named_row(b, dlg, label)
                if side is not None:
                    b.set_attr(side, "AXSelected", True)
                    b.sleep(0.4)
                    row = fo._find_named_row(b, dlg, tpl.stem)
                    if row is not None:
                        break
        if row is None:
            raise RuntimeError(f"Template {tpl.stem!r} not visible in the Project Chooser.")
        target = row
        if b.role(row) in ("AXCell", "AXStaticText", "AXImage"):
            par = b.attr(row, "AXParent")
            while par is not None and b.role(par) not in ("AXRow", "AXCell") and par != dlg:
                par = b.attr(par, "AXParent")
            target = par if par is not None else row
        b.set_attr(target, "AXSelected", True)
        b.sleep(0.3)
        if fo._press_button(b, dlg, ["Choose", "Create", "Open"]) is None:
            raise RuntimeError("Choose button not found in the Project Chooser.")
    except Exception:
        fo._cancel_dialog(b, dlg)
        raise
    time.sleep(1.5)
    after = _open_info()
    ok = bool(after.get("open"))
    result.update({"after": after, "verified": ok, "ok": ok})
    return result


def _save_panel_to(b: Any, dlg: Any, dest: Path, overwrite: bool) -> dict[str, Any]:
    """Fill a macOS save panel: name field, destination folder through the path field, Save."""
    from . import file_ops as fo
    out: dict[str, Any] = {}
    # Skip the file browser: walking its thousands of rows can take 25+ s and the name field is panel chrome.
    nodes = fo._walk(b, dlg, 12, skip_roles=fo._SKIP_ACCEPT_ROLES)
    dest.parent.mkdir(parents=True, exist_ok=True)
    nav = fo.navigate_save_panel_dir(b, dlg, dest.parent)
    out.update(nav)
    nodes = fo._walk(b, dlg, 12, skip_roles=fo._SKIP_ACCEPT_ROLES)
    name_field = next((n for n in nodes if b.role(n) == "AXTextField"
                       and str(b.attr(n, "AXIdentifier") or "") == "saveAsNameTextField"), None)
    if name_field is None:
        name_field = next((n for n in nodes if b.role(n) == "AXTextField"), None)
    if name_field is None:
        raise RuntimeError("No name field in the save panel.")
    b.set_attr(name_field, "AXValue", dest.stem)
    b.sleep(0.2)
    out["name_set"] = b.attr(name_field, "AXValue")
    if fo._press_button(b, dlg, ["Save"]) is None:
        raise RuntimeError("Save button not found in the save panel.")
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        d2 = fo._wait_dialog(b, timeout=0.4)
        if d2 is not None and d2 != dlg:
            btns = [t for t, _ in fo._buttons(b, d2)]
            if any(norm(t) in ("replace",) for t in btns):
                if overwrite:
                    fo._press_button(b, d2, ["Replace"])
                    out["replace_confirmed"] = True
                else:
                    fo._press_button(b, d2, ["Cancel"])
                    out["replace_declined"] = True
        if dest.exists():
            break
        b.sleep(0.3)
    out["exists_at_destination"] = dest.exists()
    return out


def _source_project_data_stamp(project_path: str | None) -> list[tuple[str, int, int]] | None:
    if not project_path:
        return None
    root = Path(project_path)
    if not root.is_dir():
        return None
    out: list[tuple[str, int, int]] = []
    for f in sorted(root.rglob("ProjectData")):
        if f.is_file() and "Autosave" not in f.parts:
            st = f.stat()
            out.append((str(f.relative_to(root)), st.st_size, st.st_mtime_ns))
    return out


def _save_as(path: str, confirm: bool, overwrite: bool, copy: bool) -> dict[str, Any]:
    from . import file_ops as fo
    info = _open_info()
    if not info.get("open"):
        raise RuntimeError("No project is open.")
    g = guard_destination(path, info.get("project_path"), overwrite)
    menu = ["File", "Save a Copy As..."] if copy else ["File", "Save As..."]
    plan = {"action": "save_copy_as" if copy else "save_project_as", "destination": g, "open_project": info,
            "steps": [" > ".join(menu), f"Set the name to {Path(g['path']).stem!r} and the folder to {Path(g['path']).parent}",
                      "Press Save (Replace only if overwrite=True)", "Verify the .logicx exists at the destination",
                      "Save a Copy As leaves the open project unchanged" if copy else
                      "Save As makes the destination the open project; verify its path"]}
    if g["blockers"]:
        plan["blockers"] = g["blockers"]
    if not confirm:
        return _dry(plan)
    if g["blockers"]:
        return _blocked(plan)
    dest = Path(g["path"])
    src_stamp_before = _source_project_data_stamp(info.get("project_path"))
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if dest.exists():
        result["backup"] = backup_package(dest, plan["action"])
    b = _backend()
    cands = [menu, menu[:1] + [menu[1].rstrip(".")]]
    result["menu"] = _press_in_thread(b, cands)
    dlg = fo._wait_dialog(b, timeout=8.0)
    if dlg is None:
        raise RuntimeError("Save panel did not appear.")
    try:
        result["panel"] = _save_panel_to(b, dlg, dest, overwrite)
    except Exception:
        fo._cancel_dialog(b, dlg)
        raise
    after = _open_info()
    exists = dest.exists()
    src_stamp_after = _source_project_data_stamp(info.get("project_path"))
    source_unchanged = (src_stamp_before == src_stamp_after) if src_stamp_before is not None else True
    if copy:
        ok = exists and source_unchanged and (same_path(after.get("project_path"), info.get("project_path")) or not after.get("project_path"))
    else:
        ok = exists and source_unchanged and (same_path(after.get("project_path"), dest) or norm(dest.stem) in norm(after.get("title")))
    result.update({"after": after, "destination_exists": exists, "source_unchanged": source_unchanged, "verified": bool(ok), "ok": bool(ok)})
    return result


def save_project_as(path: str, confirm: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Save the open project under a new name/location (File > Save As...). The open project then
    becomes the new file; the original file stays on disk unchanged. Dry run unless confirm=True.
    Not yet live-verified."""
    return _save_as(path, confirm, overwrite, copy=False)


def save_copy_as(path: str, confirm: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Save a copy of the open project, with its assets, to path (File > Save a Copy As...). The open
    project stays the original. Dry run unless confirm=True. Not yet live-verified."""
    return _save_as(path, confirm, overwrite, copy=True)


def list_recent_projects() -> dict[str, Any]:
    """List File > Open Recent entries. Read-only. Not yet live-verified."""
    b = _backend()
    items = _submenu_titles(b, ["File", "Open Recent"])
    items = [i for i in items if norm(i) != "clear menu"]
    return {"recent_projects": items, "count": len(items), "live_verified": LIVE_VERIFIED}


def open_recent_project(name_or_index: str | int, confirm: bool = False,
                        close_current_without_saving: bool = False) -> dict[str, Any]:
    """Open a project from File > Open Recent by name or 1-based index. Dry run unless confirm=True.
    Not yet live-verified."""
    recent = list_recent_projects()["recent_projects"]
    chosen = match_recent(recent, name_or_index)
    info = _open_info()
    plan = {"action": "open_recent_project", "chosen": chosen, "recent_projects": recent, "open_project": info,
            "steps": [f"File > Open Recent > {chosen}", "Answer any close-current-project prompt",
                      "Verify the opened project's title matches"]}
    blockers = replacement_blockers(info, close_current_without_saving)
    if blockers:
        plan["blockers"] = blockers
    if not confirm:
        return _dry(plan)
    if blockers:
        return _blocked(plan)
    result: dict[str, Any] = {"dry_run": False, "plan": plan, "live_verified": LIVE_VERIFIED}
    if info.get("open") and close_current_without_saving:
        from .save import close_project_without_saving
        result["close_result"] = close_project_without_saving()
    b = _backend()
    result["menu"] = _press_in_thread(b, [["File", "Open Recent", chosen]])
    stem = norm(chosen).removesuffix(".logicx")
    deadline = time.monotonic() + 25.0
    after = _open_info()
    while time.monotonic() < deadline:
        after = _open_info()
        if after.get("open") and stem and stem in norm(str(after.get("title") or "").replace("/", ":")):
            break
        time.sleep(0.5)
    ok = bool(after.get("open")) and stem in norm(str(after.get("title") or "").replace("/", ":"))
    result.update({"after": after, "verified": ok, "ok": ok})
    return result


def close_project(confirm: bool = False, discard_unsaved: bool = False) -> dict[str, Any]:
    """Close the open project without saving (confirm-gated wrapper around close_project_without_saving).
    Dry run unless confirm=True. If the project has unsaved changes, also requires discard_unsaved=True.
    Not yet live-verified."""
    info = _open_info()
    plan = {"action": "close_project", "open_project": info,
            "steps": ["File > Close Project", "Press Don't Save if asked", "Verify no project is open"]}
    blockers = []
    if info.get("open") and info.get("dirty") and not discard_unsaved:
        blockers.append("the open project has unsaved changes; pass discard_unsaved=True to close without saving")
    if blockers:
        plan["blockers"] = blockers
    if not confirm:
        return _dry(plan)
    if blockers:
        return _blocked(plan)
    if not info.get("open"):
        return {"ok": True, "dry_run": False, "already_closed": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    from .save import close_project_without_saving
    r = close_project_without_saving()
    after = _open_info()
    ok = bool(r.get("ok")) and after.get("open") is False
    return {"ok": ok, "dry_run": False, "plan": plan, "result": r, "after": after, "verified": ok,
            "live_verified": LIVE_VERIFIED}


def _settings_window(b: Any, before: Sequence[Any]) -> Any | None:
    for _ in range(30):
        for w in b.windows():
            t = norm(b.attr(w, "AXTitle"))
            if "settings" in t and not any(w == x for x in before):
                return w
        for w in b.windows():
            if "settings" in norm(b.attr(w, "AXTitle")):
                return w
        b.sleep(0.1)
    return None


def _read_settings_pane(b: Any, win: Any) -> dict[str, Any]:
    from . import file_ops as fo
    out: dict[str, Any] = {}
    for n in fo._walk(b, win, 10):
        if b.role(n) in ("AXPopUpButton", "AXMenuButton"):
            label = norm(b.title(n) or b.attr(n, "AXDescription") or "")
            val = b.attr(n, "AXValue") or b.title(n)
            out.setdefault("popups", []).append({"label": label, "value": val, "el": n})
    return out


def _close_window(b: Any, win: Any) -> bool:
    btn = b.attr(win, "AXCloseButton")
    if btn is None:
        return False
    b.perform(btn, "AXPress")
    b.sleep(0.3)
    return not any(w == win for w in b.windows())


def _open_settings(b: Any, pane: str) -> Any | None:
    before = list(b.windows())
    _press(b, [["File", "Project Settings", pane], ["File", "Project Settings...", pane]])
    return _settings_window(b, before)


def get_project_settings() -> dict[str, Any]:
    """Read project sample rate, tempo and recording bit depth. Tempo and sample rate come from the
    saved project metadata; sample rate and bit depth are also read from File > Project Settings >
    Audio and Recording, which are opened and closed again. Read-only. Not yet live-verified."""
    info = _open_info()
    res: dict[str, Any] = {"open_project": info, "live_verified": LIVE_VERIFIED}
    res["saved_metadata"] = read_metadata_settings(info.get("project_path"))
    b = _backend()
    for pane, key in (("Audio", "sample_rate"), ("Recording", "bit_depth")):
        try:
            win = _open_settings(b, pane)
            if win is None:
                res[f"{pane.lower()}_settings_error"] = "settings window not found"
                continue
            pops = _read_settings_pane(b, win)["popups"]
            res[f"{pane.lower()}_popups"] = [{"label": p["label"], "value": p["value"]} for p in pops]
            for p in pops:
                v = norm(p["value"])
                if key == "sample_rate" and ("hz" in v or "sample" in p["label"]):
                    try:
                        res["sample_rate_ui"] = parse_sample_rate(v)
                    except Exception:
                        pass
                if key == "bit_depth" and "bit" in v:
                    res["bit_depth"] = p["value"]
            res[f"{pane.lower()}_settings_closed"] = _close_window(b, win)
        except Exception as exc:
            res[f"{pane.lower()}_settings_error"] = str(exc)
    res["tempo_bpm"] = res["saved_metadata"].get("tempo_bpm")
    res["sample_rate"] = res.get("sample_rate_ui", res["saved_metadata"].get("sample_rate"))
    return res


def set_project_sample_rate(sample_rate: int | float | str, confirm: bool = False) -> dict[str, Any]:
    """Set the project sample rate (File > Project Settings > Audio, Sample Rate pop-up menu).
    Accepts 48000, '48 kHz', 48, etc. Dry run unless confirm=True. Not yet live-verified."""
    from . import popup_menu as pm
    rate = parse_sample_rate(sample_rate)
    plan = {"action": "set_project_sample_rate", "sample_rate": rate,
            "steps": ["File > Project Settings > Audio", "Open the Sample Rate pop-up menu and choose the rate",
                      "Read the pop-up value back", "Close the settings window"]}
    if not confirm:
        return _dry(plan)
    b = _backend()
    win = _open_settings(b, "Audio")
    if win is None:
        raise RuntimeError("Project Settings window did not open.")
    try:
        pops = _read_settings_pane(b, win)["popups"]
        target = None
        for p in pops:
            if "hz" in norm(p["value"]) or "sample rate" in p["label"]:
                target = p
                break
        if target is None:
            raise RuntimeError(f"Sample Rate pop-up not found. Pop-ups: {[(p['label'], p['value']) for p in pops]}")
        before = target["value"]
        if sample_rate_label_matches(str(before), rate):
            after = before
        else:
            b.perform(target["el"], "AXPress")
            b.sleep(0.25)
            direct_menu = next((k for k in b.children(target["el"]) if b.role(k) == "AXMenu"), None)
            if direct_menu is not None:
                items = [it for it in b.children(direct_menu) if b.role(it) == "AXMenuItem"]
                hit = next((it for it in items if sample_rate_label_matches(str(b.title(it) or ""), rate)), None)
                if hit is None:
                    try:
                        b.perform(direct_menu, "AXCancel")
                    except Exception:
                        pass
                    raise RuntimeError(f"Sample rate {rate} not offered. Choices: {[b.title(it) for it in items if b.title(it)]}")
                b.perform(hit, "AXPress")
            else:
                menu = pm.read_popup(b, target["el"])
                choice = next((it for it in menu["items"] if sample_rate_label_matches(it["title"], rate)), None)
                if choice is None:
                    pm.close_menus(b)
                    raise RuntimeError(f"Sample rate {rate} not offered. Choices: {[it['title'] for it in menu['items']]}")
                pm.select_popup_path(b, target["el"], choice["title"])
            b.sleep(0.8)
            after = b.attr(target["el"], "AXValue") or b.title(target["el"])
            if not after or not sample_rate_label_matches(str(after), rate):
                pops2 = _read_settings_pane(b, win).get("popups", [])
                t2 = next((p for p in pops2 if "hz" in norm(p["value"]) or "sample rate" in p["label"]), None)
                if t2 is not None:
                    after = t2["value"]
    finally:
        closed = _close_window(b, win)
    ok = sample_rate_label_matches(str(after), rate)
    return {"ok": ok, "dry_run": False, "plan": plan, "before": before, "after": after, "settings_closed": closed,
            "verified": ok, "live_verified": LIVE_VERIFIED}
