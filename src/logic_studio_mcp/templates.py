"""Create a reusable Logic Pro project template from a mixed project (zero keystrokes).

NOT YET LIVE-VERIFIED: the UI flow (region deletion, File > Save as Template) is built from the
menu/AX patterns already used elsewhere in this package, but has not been exercised against a
running Logic Pro. Always start with confirm=False (dry run).

Safety model:
- The source project is never modified or saved. Work happens on a copy in
  ~/logic-mcp-backups/template-work/.
- If the open project has unsaved changes, the tool refuses unless allow_unsaved_changes=True,
  because the open project has to be closed (without saving) to open the copy. The template is
  always built from the source as last saved on disk.
- An existing template is never overwritten unless overwrite=True, and then it is backed up first.
"""
from __future__ import annotations

from .locale_strings import ui as _L

import plistlib
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import save as save_mod

TEMPLATE_DIR = Path("~/Music/Audio Music Apps/Project Templates")
WORK_DIR = Path("~/logic-mcp-backups/template-work")
BACKUP_DIR = Path("~/logic-mcp-backups/template-backups")

LIVE_VERIFIED = False


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested)
# ---------------------------------------------------------------------------

def normalize_template_name(name: str) -> str:
    """Validate a template name and strip a trailing .logicx. Rejects path separators."""
    n = str(name or "").strip()
    if n.lower().endswith(".logicx"):
        n = n[: -len(".logicx")].strip()
    if not n:
        raise ValueError("template_name is required")
    if n in (".", "..") or re.search(r"[/:\\]", n) or n.startswith("."):
        raise ValueError(f"Invalid template_name {name!r}: use a plain name without path separators")
    return n


def template_output_path(template_name: str, template_dir: str | Path | None = None) -> Path:
    base = Path(template_dir).expanduser() if template_dir else TEMPLATE_DIR.expanduser()
    return base / f"{normalize_template_name(template_name)}.logicx"


def _same_path(a: str | Path | None, b: str | Path | None) -> bool:
    if not a or not b:
        return False
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except Exception:
        return str(a) == str(b)


def project_summary(project: Path) -> dict[str, Any]:
    """Read track count and audio-file counts from a .logicx bundle's MetaData.plist (no Logic UI)."""
    out: dict[str, Any] = {"project_path": str(project)}
    mp = project / "Alternatives" / "000" / "MetaData.plist"
    if mp.is_file():
        try:
            meta = plistlib.loads(mp.read_bytes())
            out["number_of_tracks"] = meta.get("NumberOfTracks")
            out["audio_files_count"] = len(meta.get("AudioFiles") or [])
        except Exception as exc:
            out["metadata_error"] = str(exc)
    else:
        out["metadata_error"] = "Alternatives/000/MetaData.plist not found"
    audio = project / "Media" / "Audio Files"
    out["media_audio_files_on_disk"] = len(list(audio.glob("*"))) if audio.is_dir() else 0
    return out


def build_template_plan(
    *,
    template_name: str,
    source_project_path: str | None,
    open_state: dict[str, Any],
    overwrite: bool = False,
    allow_unsaved_changes: bool = False,
    reopen_source: bool = True,
    template_dir: str | Path | None = None,
    work_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Build the dry-run plan and guard decisions. Pure apart from filesystem existence checks."""
    name = normalize_template_name(template_name)
    out_path = template_output_path(name, template_dir)
    blockers: list[str] = []
    warnings: list[str] = []

    open_path = open_state.get("project_path") if open_state.get("open") else None
    if source_project_path:
        source = Path(source_project_path).expanduser()
    elif open_path:
        source = Path(open_path).expanduser()
    else:
        source = None
        blockers.append("No source_project_path given and no Logic project is open.")

    if source is not None:
        if not source.exists():
            blockers.append(f"Source project not found: {source}")
        elif source.suffix.lower() != ".logicx":
            blockers.append(f"Source is not a .logicx bundle: {source}")
        if _same_path(source, out_path):
            blockers.append("Source project is the template output path; refusing to use a template as its own source.")

    source_is_open = source is not None and _same_path(source, open_path)
    dirty = open_state.get("dirty") if open_state.get("open") else False
    needs_close_open = bool(open_state.get("open"))
    if needs_close_open and dirty is not False and not allow_unsaved_changes:
        state = "unsaved changes" if dirty else "an unknown saved state (could not read File > Save)"
        blockers.append(
            f"The open project '{open_state.get('title')}' has {state} and must be closed (without saving) "
            "to open the working copy. Save it yourself first, or pass allow_unsaved_changes=True to close it without saving."
        )
    if source_is_open and dirty:
        warnings.append(
            "The source is open with unsaved changes; the template is built from its last saved on-disk state."
        )

    exists = out_path.exists()
    if exists and not overwrite:
        blockers.append(f"Template already exists: {out_path}. Pass overwrite=True to replace it (the old one is backed up first).")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    wdir = (Path(work_dir).expanduser() if work_dir else WORK_DIR.expanduser()) / f"{stamp}-{name}"
    copy_path = wdir / (source.name if source is not None else "source.logicx")
    backup_path = BACKUP_DIR.expanduser() / f"{stamp}-{name}.logicx" if exists else None

    steps = []
    if source is not None:
        steps.append(f"Copy {source} -> {copy_path}")
    if needs_close_open:
        steps.append(f"Close the open project '{open_state.get('title')}' without saving")
    steps.append(f"Open the working copy {copy_path}")
    steps.append("Record track names, then delete all regions on the copy (Edit > Select > All, Edit > Delete via menu AX)")
    if exists:
        steps.append(f"Back up existing template {out_path} -> {backup_path}")
    steps.append(f"File > Save as Template… with name '{name}' -> {out_path}")
    steps.append("Close the working copy without saving")
    if reopen_source and open_path:
        steps.append(f"Reopen the previously open project {open_path}")

    plan: dict[str, Any] = {
        "template_name": name,
        "source_project_path": str(source) if source is not None else None,
        "source_is_open_project": source_is_open,
        "open_project": {
            "open": open_state.get("open"),
            "title": open_state.get("title"),
            "project_path": open_path,
            "dirty": open_state.get("dirty"),
        },
        "working_copy_path": str(copy_path),
        "output_path": str(out_path),
        "output_exists": exists,
        "would_overwrite": exists and overwrite,
        "backup_path": str(backup_path) if backup_path else None,
        "reopen_after": str(open_path) if (reopen_source and open_path) else None,
        "steps": steps,
        "warnings": warnings,
        "blockers": blockers,
        "can_proceed": not blockers,
    }
    if source is not None and source.exists():
        plan["source_summary"] = project_summary(source)
    return plan


# ---------------------------------------------------------------------------
# Logic UI steps (AX menu presses only; never keystrokes)
# ---------------------------------------------------------------------------

def _app_el() -> Any:
    import AppKit
    import ApplicationServices as AS

    from .logic_app import find_running_logic_app
    _a = find_running_logic_app()
    apps = [_a] if _a is not None else []
    if not apps:
        raise RuntimeError("Logic Pro is not running")
    app = apps[0]
    app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    time.sleep(0.2)
    el = AS.AXUIElementCreateApplication(app.processIdentifier())
    try:
        AS.AXUIElementSetMessagingTimeout(el, 5.0)
    except Exception:
        pass
    return el


def _menu_path(app_el: Any, path: list[str]) -> tuple[Any | None, list[str]]:
    """Find a menu item by title path, e.g. ['Edit', 'Select', 'All']. Returns (item, titles seen at failure level)."""
    from .save import _attr, _children

    def norm(s: Any) -> str:
        return str(s or "").replace("\u2026", "...").strip().lower()

    mb = _attr(app_el, "AXMenuBar")
    level = _children(mb)
    item = None
    for i, title in enumerate(path):
        want = norm(title)
        match = next((m for m in level if norm(_attr(m, "AXTitle")) == want), None)
        if match is None:
            match = next((m for m in level if norm(_attr(m, "AXTitle")).startswith(want)), None)
        if match is None:
            return None, [str(_attr(m, "AXTitle") or "") for m in level if _attr(m, "AXTitle")]
        item = match
        if i < len(path) - 1:
            subs = _children(match)
            level = _children(subs[0]) if subs else []
    return item, []


def _press_menu_path(app_el: Any, path: list[str]) -> dict[str, Any]:
    from .save import _attr, _press

    item, avail = _menu_path(app_el, path)
    if item is None:
        raise RuntimeError(f"Menu item {' > '.join(path)} not found. Available: {avail}")
    enabled = bool(_attr(item, "AXEnabled"))
    if not enabled:
        return {"path": path, "enabled": False, "pressed": False}
    _press(item)
    time.sleep(0.4)
    return {"path": path, "enabled": True, "pressed": True}


def _region_inventory(app_el: Any) -> dict[str, Any]:
    from . import regions as regions_mod

    lanes = regions_mod._track_lanes(app_el)
    per_track = {name: len(regions_mod._lane_regions(la)) for name, la in lanes}
    return {
        "track_names": [name for name, _ in lanes],
        "track_count": len(lanes),
        "regions_per_track": per_track,
        "region_count": sum(per_track.values()),
        "selected_regions": len(regions_mod._selected_regions(app_el)),
    }


def _delete_all_regions(app_el: Any) -> dict[str, Any]:
    before = _region_inventory(app_el)
    result: dict[str, Any] = {"regions_before": before["region_count"]}
    if before["region_count"] == 0:
        result.update(regions_after=0, deleted=True, note="No regions to delete")
        return result
    sel = _press_menu_path(app_el, [_L("Edit"), _L("Select"), _L("All")])
    result["select_all"] = sel
    after_sel = _region_inventory(app_el)
    result["selected_after_select_all"] = after_sel["selected_regions"]
    if not sel.get("pressed") or after_sel["selected_regions"] == 0:
        raise RuntimeError("Edit > Select > All did not select any regions; not deleting anything.")
    dele = _press_menu_path(app_el, [_L("Edit"), _L("Delete")])
    result["delete"] = dele
    if not dele.get("pressed"):
        raise RuntimeError("Edit > Delete is disabled after selecting all regions.")
    time.sleep(0.6)
    after = _region_inventory(app_el)
    result["regions_after"] = after["region_count"]
    result["deleted"] = after["region_count"] == 0
    return result


def _find_dialog(app_el: Any, timeout: float = 6.0) -> Any | None:
    from .save import _attr, _children

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for w in _attr(app_el, "AXWindows") or []:
            sub = str(_attr(w, "AXSubrole") or "")
            if sub in ("AXDialog", "AXSystemDialog"):
                return w
            for ch in _children(w):
                if _attr(ch, "AXRole") == "AXSheet":
                    return ch
        time.sleep(0.15)
    return None


def _walk(el: Any, depth: int = 8) -> list[Any]:
    from .save import _children

    out = [el]
    if depth <= 0:
        return out
    for c in _children(el):
        out.extend(_walk(c, depth - 1))
    return out


def _save_as_template(app_el: Any, name: str, out_path: Path, timeout: float = 20.0) -> dict[str, Any]:
    import ApplicationServices as AS
    from .save import _attr, _press

    _press_menu_path(app_el, [_L("File"), _L("Save as Template")])
    dlg = _find_dialog(app_el)
    if dlg is None:
        raise RuntimeError("Save as Template dialog did not appear")
    nodes = _walk(dlg)
    fields = [n for n in nodes if _attr(n, "AXRole") == "AXTextField"]
    field = next((f for f in fields if (_attr(f, "AXIdentifier") or "") == "saveAsNameTextField"), None)
    if field is None and fields:
        field = fields[0]
    if field is None:
        raise RuntimeError("No name text field found in the Save as Template dialog")
    AS.AXUIElementSetAttributeValue(field, "AXValue", name)
    time.sleep(0.2)
    btn = next(
        (n for n in nodes if _attr(n, "AXRole") == "AXButton" and str(_attr(n, "AXTitle") or "") in (_L("Save"), _L("OK"))),
        None,
    )
    if btn is None:
        raise RuntimeError("Save button not found in the Save as Template dialog")
    _press(btn)
    deadline = time.monotonic() + timeout
    replaced = False
    while time.monotonic() < deadline:
        if out_path.exists():
            pdata = out_path / "Alternatives" / "000" / "ProjectData"
            if pdata.is_file():
                time.sleep(0.5)
                return {"saved": True, "replace_confirmed": replaced}
        # Handle a 'replace existing?' confirmation if one appears.
        d2 = _find_dialog(app_el, timeout=0.3)
        if d2 is not None and d2 != dlg:
            for n in _walk(d2):
                if _attr(n, "AXRole") == "AXButton" and str(_attr(n, "AXTitle") or "") in (_L("Replace"), _L("Yes")):
                    _press(n)
                    replaced = True
                    break
        time.sleep(0.3)
    return {"saved": out_path.exists(), "replace_confirmed": replaced}


# ---------------------------------------------------------------------------
# Public tool
# ---------------------------------------------------------------------------

def create_template_from_project(
    template_name: str,
    source_project_path: str | None = None,
    confirm: bool = False,
    overwrite: bool = False,
    reopen_source: bool = True,
    allow_unsaved_changes: bool = False,
) -> dict[str, Any]:
    """Turn a mixed Logic project into a reusable Project Template with all regions removed.

    Keeps tracks, stacks, aux/bus channels, sends, levels, plugin chains, colors, icons, names and
    I/O; strips audio/MIDI regions by deleting them on a COPY of the project, then uses
    File > Save as Template…. The source project is never modified or saved.

    confirm=False (default) returns the dry-run plan only. NOT YET LIVE-VERIFIED.
    """
    open_state = save_mod.get_open_project(timeout_s=3.0)
    plan = build_template_plan(
        template_name=template_name,
        source_project_path=source_project_path,
        open_state=open_state,
        overwrite=overwrite,
        allow_unsaved_changes=allow_unsaved_changes,
        reopen_source=reopen_source,
    )
    if not confirm:
        return {"dry_run": True, "live_verified": LIVE_VERIFIED, "plan": plan}
    if not plan["can_proceed"]:
        return {"ok": False, "dry_run": False, "live_verified": LIVE_VERIFIED, "plan": plan, "error": "; ".join(plan["blockers"])}

    source = Path(plan["source_project_path"])
    copy_path = Path(plan["working_copy_path"])
    out_path = Path(plan["output_path"])
    previously_open = plan["open_project"]["project_path"]
    log: list[dict[str, Any]] = []
    result: dict[str, Any] = {"ok": False, "dry_run": False, "live_verified": LIVE_VERIFIED, "plan": plan, "log": log}

    copy_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, copy_path, symlinks=True)
    log.append({"step": "copy", "to": str(copy_path)})

    if plan["output_exists"] and overwrite:
        backup = Path(plan["backup_path"])
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(out_path, backup, symlinks=True)
        log.append({"step": "backup_existing_template", "to": str(backup)})

    copy_opened = False
    try:
        if open_state.get("open"):
            c = save_mod.close_project_without_saving(timeout_s=10.0)
            log.append({"step": "close_open_project_without_saving", "ok": c.get("ok")})
            if not c.get("ok"):
                raise RuntimeError(f"Could not close the open project: {c.get('error')}")
        o = save_mod.open_project(str(copy_path), timeout_s=40.0)
        log.append({"step": "open_working_copy", "ok": o.get("ok")})
        if not o.get("ok"):
            raise RuntimeError(f"Could not open working copy: {o.get('error')}")
        copy_opened = True

        app_el = _app_el()
        inv = _region_inventory(app_el)
        result["tracks_in_copy"] = {"track_names": inv["track_names"], "track_count": inv["track_count"]}
        d = _delete_all_regions(app_el)
        log.append({"step": "delete_all_regions", **d})
        if not d.get("deleted"):
            raise RuntimeError(f"{d.get('regions_after')} regions remain after deletion; template not saved.")

        if plan["output_exists"] and overwrite:
            # Move the old template aside so Logic does not need to replace it in place.
            aside = Path(plan["backup_path"]).with_suffix(".replaced.logicx")
            shutil.move(str(out_path), str(aside))
            log.append({"step": "move_existing_template_aside", "to": str(aside)})
        out_path.parent.mkdir(parents=True, exist_ok=True)
        s = _save_as_template(app_el, plan["template_name"], out_path)
        log.append({"step": "save_as_template", **s})
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        try:
            cur = save_mod.get_open_project(timeout_s=3.0)
            if cur.get("open"):
                c = save_mod.close_project_without_saving(timeout_s=10.0)
                log.append({"step": "close_working_copy_without_saving", "ok": c.get("ok"), "was": cur.get("project_path")})
        except Exception as exc:
            log.append({"step": "close_working_copy_without_saving", "error": str(exc)})
        if reopen_source and previously_open:
            try:
                r = save_mod.open_project(str(previously_open), timeout_s=40.0)
                log.append({"step": "reopen_previous_project", "ok": r.get("ok"), "path": str(previously_open)})
            except Exception as exc:
                log.append({"step": "reopen_previous_project", "error": str(exc)})

    result["template_exists"] = out_path.exists()
    if result["template_exists"]:
        result["template_summary"] = project_summary(out_path)
    result["ok"] = bool(result["template_exists"]) and "error" not in result and copy_opened
    result["working_copy_path"] = str(copy_path)
    return result
