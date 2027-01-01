"""Zero-keystroke safe Logic Pro project query, save, open, and close-without-saving."""
from __future__ import annotations

from . import log as _log

from .locale_strings import ui as _L, read_ax as _locale_ax

import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import AppKit
import ApplicationServices as AS

# Default template used by save_project(sync_template=True) when no template_path is given.
# Resolution order (see resolve_default_template):
#   1. LOGIC_MCP_DEFAULT_TEMPLATE environment variable
#   2. default_template in ~/.config/logic-studio-mcp/config.toml (or config.json)
#   3. GENERIC_TEMPLATE_PATH
TEMPLATE_ENV_VAR = "LOGIC_MCP_DEFAULT_TEMPLATE"
CONFIG_DIR = Path("~/.config/logic-studio-mcp")
TEMPLATE_DIR = "~/Music/Audio Music Apps/Project Templates"
GENERIC_TEMPLATE_PATH = f"{TEMPLATE_DIR}/Rehearsal Mix.logicx"
# Backwards-compatible name: the generic fallback. Call resolve_default_template() for the configured value.
DEFAULT_TEMPLATE_PATH = GENERIC_TEMPLATE_PATH


def _read_user_config() -> dict[str, Any]:
    """Read the local user config (~/.config/logic-studio-mcp/config.toml, else config.json). Missing/invalid -> {}."""
    base = CONFIG_DIR.expanduser()
    toml_path = base / "config.toml"
    json_path = base / "config.json"
    try:
        if toml_path.is_file():
            import tomllib

            data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        if json_path.is_file():
            import json

            data = json.loads(json_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}
    return {}


def resolve_default_template() -> str:
    """Return the configured default template path (env var, then local config file, then generic fallback)."""
    env = os.environ.get(TEMPLATE_ENV_VAR, "").strip()
    if env:
        return env
    val = _read_user_config().get("default_template")
    if isinstance(val, str) and val.strip():
        return val.strip()
    return GENERIC_TEMPLATE_PATH


def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    return int(AS.AXUIElementPerformAction(el, "AXPress"))


def _decode_document_url(doc_url: str | None) -> str | None:
    if not doc_url:
        return None
    s = str(doc_url).strip()
    if not s:
        return None
    if s.startswith("file://"):
        parsed = urlparse(s)
        path = unquote(parsed.path).rstrip("/")
        return path or None
    return s.rstrip("/") or None


def _resolve_path_from_title(title: str | None, logic_dir: Path | None = None) -> str | None:
    if not title:
        return None
    base_dir = logic_dir or (Path.home() / "Music" / "Logic")
    if not base_dir.is_dir():
        return None
    candidates = sorted(base_dir.glob("*.logicx"), key=lambda p: p.stat().st_mtime, reverse=True)
    norm_title = str(title).replace("/", ":").lower()
    for c in candidates:
        if c.stem.lower() in norm_title:
            return str(c)
    return None


def _query_open_project_ax(timeout_s: float) -> dict[str, Any]:
    from .logic_app import find_running_logic_app
    _running = find_running_logic_app()
    apps = [_running] if _running is not None else []
    if not apps:
        return {
            "running": False,
            "open": False,
            "title": None,
            "document_url": None,
            "project_path": None,
            "dirty": None,
        }
    app = apps[0]
    app_el = AS.AXUIElementCreateApplication(app.processIdentifier())
    try:
        AS.AXUIElementSetMessagingTimeout(app_el, float(max(0.5, timeout_s)))
    except Exception:
        pass

    _UTILITY_TITLES = {
        "control surface setup",
        "key commands",
        "settings",
        "preferences",
        "project information",
        "plug-in manager",
        "sound library manager",
        "smart controls",
        "environment",
    }
    wins = list(_attr(app_el, "AXWindows") or [])
    std_win = None
    # Prefer a window with AXDocument (an actual saved Logic project window).
    for w in wins:
        if _attr(w, "AXDocument"):
            std_win = w
            break
    # Fall back to an AXStandardWindow that is not a utility/setup window (e.g. unsaved Untitled project).
    if std_win is None:
        for w in wins:
            if _attr(w, "AXSubrole") == "AXStandardWindow":
                t_low = str(_attr(w, "AXTitle") or "").strip().lower()
                if t_low in _UTILITY_TITLES or t_low.startswith("control surface") or t_low.startswith("key commands"):
                    continue
                std_win = w
                break

    if std_win is None:
        return {
            "running": True,
            "open": False,
            "title": None,
            "document_url": None,
            "project_path": None,
            "dirty": None,
        }

    title = _attr(std_win, "AXTitle")
    doc_url = _attr(std_win, "AXDocument")
    project_path = _decode_document_url(doc_url) or _resolve_path_from_title(title)

    dirty: bool | None = None
    try:
        menu_bar = _attr(app_el, "AXMenuBar")
        if menu_bar is not None:
            file_mbi = next((m for m in _children(menu_bar) if _attr(m, "AXTitle") == _L("File")), None)
            if file_mbi is not None:
                fmenus = _children(file_mbi)
                if fmenus:
                    save_mi = next((m for m in _children(fmenus[0]) if _attr(m, "AXTitle") == _L("Save")), None)
                    if save_mi is not None:
                        dirty = bool(_attr(save_mi, "AXEnabled"))
    except Exception:
        dirty = None

    return {
        "running": True,
        "open": bool(title or project_path),
        "title": str(title) if title is not None else None,
        "document_url": str(doc_url) if doc_url is not None else None,
        "project_path": project_path,
        "dirty": dirty,
    }


def get_open_project(timeout_s: float = 3.0) -> dict[str, Any]:
    """Safely query the currently open Logic Pro project via AX with a hard timeout (never uses osascript)."""
    t0 = time.monotonic()
    box: dict[str, Any] = {}
    err_box: list[BaseException] = []

    def _worker() -> None:
        try:
            box["result"] = _query_open_project_ax(timeout_s)
        except BaseException as exc:  # pragma: no cover - defensive
            err_box.append(exc)

    th = threading.Thread(target=_worker, daemon=True)
    th.start()
    th.join(timeout=max(0.2, float(timeout_s)))
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)

    if th.is_alive():
        return {
            "running": True,
            "open": None,
            "title": None,
            "document_url": None,
            "project_path": None,
            "dirty": None,
            "timed_out": True,
            "elapsed_ms": elapsed_ms,
        }
    if err_box:
        return {
            "running": None,
            "open": None,
            "title": None,
            "document_url": None,
            "project_path": None,
            "dirty": None,
            "timed_out": False,
            "elapsed_ms": elapsed_ms,
            "error": str(err_box[0]),
        }
    res = dict(box["result"])
    res["timed_out"] = False
    res["elapsed_ms"] = elapsed_ms
    return res


def _walk_bounded(el: Any, max_depth: int = 5, _d: int = 0) -> list[Any]:
    out = [el]
    if _d >= max_depth:
        return out
    for ch in _children(el):
        out.extend(_walk_bounded(ch, max_depth, _d + 1))
    return out


def _find_dont_save_button(app_el: Any) -> Any | None:
    """Locate a 'Don't Save' / 'Delete' button inside any open Logic Pro sheet or dialog."""
    targets = {_L("don't save"), _L("dont save"), _L("do not save"), _L("discard"), _L("delete")}
    wins = list(_attr(app_el, "AXWindows") or [])
    containers: list[Any] = []
    for w in wins:
        sr = str(_attr(w, "AXSubrole") or "")
        if sr in ("AXDialog", "AXSystemDialog", "AXSheet"):
            containers.append(w)
        for ch in _children(w):
            if _attr(ch, "AXRole") == "AXSheet" or _attr(ch, "AXSubrole") == "AXSheet":
                containers.append(ch)
    for c in containers:
        for el in _walk_bounded(c, max_depth=6):
            if _attr(el, "AXRole") == "AXButton":
                title = str(_attr(el, "AXTitle") or "").strip().lower().replace("\u2019", "'")
                if title in targets:
                    return el
    return None


def close_project_without_saving(timeout_s: float = 10.0) -> dict[str, Any]:
    """Close the currently open Logic Pro project via File > Close Project and click 'Don't Save' via AX (zero keystrokes)."""
    before = get_open_project(timeout_s=min(3.0, timeout_s))
    if not before.get("running"):
        return {"ok": False, "error": "Logic Pro is not running", "before": before, "after": before}
    if not before.get("open"):
        return {"ok": True, "already_closed": True, "before": before, "after": before}

    from .logic_app import find_running_logic_app
    _running = find_running_logic_app()
    apps = [_running] if _running is not None else []
    if not apps:
        raise RuntimeError("Logic Pro is not running")
    app = apps[0]
    app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    time.sleep(0.2)
    app_el = AS.AXUIElementCreateApplication(app.processIdentifier())
    try:
        AS.AXUIElementSetMessagingTimeout(app_el, 3.0)
    except Exception:
        pass

    menu_bar = _attr(app_el, "AXMenuBar")
    file_mbi = next((m for m in _children(menu_bar) if _attr(m, "AXTitle") == _L("File")), None)
    if file_mbi is None:
        raise RuntimeError("File menu not found in Logic Pro")
    file_menu = _children(file_mbi)[0]
    items = _children(file_menu)
    close_mi = None
    for want_title in (_L("Close Project"), _L("Close")):
        close_mi = next(
            (m for m in items if str(_attr(m, "AXTitle") or "") == want_title and _attr(m, "AXEnabled") is not False),
            None,
        )
        if close_mi is not None:
            break
    if close_mi is None:
        close_mi = next(
            (m for m in items if str(_attr(m, "AXTitle") or "") in (_L("Close Project"), _L("Close"))),
            None,
        )
    if close_mi is None:
        raise RuntimeError("File > Close Project menu item not found")

    # Press in a daemon thread so a modal 'Save changes?' sheet does not block this thread.
    threading.Thread(target=lambda: _press(close_mi), daemon=True).start()

    dismissed_sheet = False
    deadline = time.monotonic() + float(timeout_s)
    after = before
    while time.monotonic() < deadline:
        btn = _find_dont_save_button(app_el)
        if btn is not None:
            _press(btn)
            dismissed_sheet = True
            time.sleep(0.25)
        after = get_open_project(timeout_s=2.0)
        if after.get("open") is False:
            return {
                "ok": True,
                "dismissed_save_sheet": dismissed_sheet,
                "before": before,
                "after": after,
            }
        time.sleep(0.2)

    return {
        "ok": False,
        "dismissed_save_sheet": dismissed_sheet,
        "before": before,
        "after": after,
        "error": "Timed out waiting for Logic Pro project to close",
    }



def _ax_windows(app_el: Any) -> list[Any]:
    wins = _attr(app_el, "AXWindows")
    return list(wins) if wins else []


def _collect_dialog_bits(el: Any, texts: list[str], buttons: list[tuple[str, Any]], depth: int = 0) -> None:
    if depth > 8:
        return
    role = str(_attr(el, "AXRole") or "")
    if role == "AXButton":
        title = str(_attr(el, "AXTitle") or _attr(el, "AXDescription") or "").strip()
        if title:
            buttons.append((title, el))
        return
    if role in ("AXStaticText", "AXTextField"):
        v = _attr(el, "AXValue")
        if isinstance(v, str) and v.strip():
            texts.append(v.strip())
    for ch in _children(el):
        _collect_dialog_bits(ch, texts, buttons, depth + 1)


def _logic_dialogs(app_el: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for w in _ax_windows(app_el):
        sub = str(_attr(w, "AXSubrole") or "")
        desc = str(_attr(w, "AXDescription") or "")
        candidates = []
        if sub in ("AXDialog", "AXSystemDialog") or desc == "alert":
            candidates.append(w)
        for ch in _children(w):
            if str(_attr(ch, "AXRole") or "") == "AXSheet":
                candidates.append(ch)
        for d in candidates:
            texts: list[str] = []
            buttons: list[tuple[str, Any]] = []
            _collect_dialog_bits(d, texts, buttons)
            title = str(_attr(d, "AXTitle") or "").strip()
            found.append({
                "element": d,
                "title": title,
                "text": " ".join(texts),
                "buttons": [b[0] for b in buttons],
                "_buttons": buttons,
            })
    return found


def _button_named(buttons: list[tuple[str, Any]], name: str) -> Any | None:
    want = name.strip().lower()
    for title, el in buttons:
        if title.strip().lower() == want:
            return el
    return None


def _handle_open_dialog(
    dlg: dict[str, Any],
    *,
    autosave_choice: str,
    missing_audio: str,
) -> dict[str, Any]:
    """Decide a safe action for a dialog seen while opening. Does not press anything."""
    blob = f"{dlg.get('title') or ''} {dlg.get('text') or ''}".lower()
    buttons = [b.lower() for b in dlg.get("buttons") or []]
    info = {
        "title": dlg.get("title") or "",
        "text": dlg.get("text") or "",
        "buttons": list(dlg.get("buttons") or []),
    }
    if "auto-saved" in blob and "saved" in buttons and "auto-saved" in buttons:
        choice = "Auto-saved" if autosave_choice == "auto-saved" else "Saved"
        info.update({"kind": "saved_vs_autosaved", "choice": choice, "action": "press"})
        return info
    if "audio file not found" in blob or ("not found" in blob and any(b in buttons for b in ("skip", "skip all"))):
        choice = "Skip" if missing_audio == "skip" else "Skip All"
        if choice.lower() not in buttons and "skip all" in buttons:
            choice = "Skip All"
        info.update({"kind": "audio_file_not_found", "choice": choice, "action": "press"})
        return info
    if any(k in blob for k in ("save changes", "do you want to save", "unsaved")):
        if "cancel" in buttons:
            info.update({"kind": "save_changes", "choice": "Cancel", "action": "press"})
            return info
        info.update({"kind": "save_changes", "choice": None, "action": "fail"})
        return info
    info.update({"kind": "unknown", "choice": None, "action": "fail"})
    return info


def open_project(
    project_path: str,
    close_current_without_saving: bool = False,
    timeout_s: float = 25.0,
    autosave_choice: str = "auto-saved",
    missing_audio: str = "skip_all",
) -> dict[str, Any]:
    """Open a .logicx project bundle in Logic Pro (optionally closing the current project without saving first).

    Dialogs that appear while opening are detected and handled:
    - Saved vs Auto-saved: default opens the Auto-saved version so unsaved work is not discarded.
      Pass autosave_choice="saved" to open the last saved version instead.
    - Audio file not found: default presses Skip All, which leaves the files missing and overwrites nothing.
      Pass missing_audio="skip" to skip only the current file.
    - A save-changes prompt is cancelled, never answered with Don't Save.
    - Unknown or destructive dialogs fail promptly and report the dialog text and buttons.
    """
    autosave_choice = str(autosave_choice or "auto-saved").strip().lower().replace("_", "-")
    if autosave_choice not in ("auto-saved", "saved"):
        raise ValueError("autosave_choice must be 'auto-saved' or 'saved'")
    missing_audio = str(missing_audio or "skip_all").strip().lower().replace("-", "_")
    if missing_audio not in ("skip_all", "skip"):
        raise ValueError("missing_audio must be 'skip_all' or 'skip'")
    target = Path(project_path).expanduser().resolve()
    if not target.exists():
        raise FileNotFoundError(f"Project bundle not found: {target}")
    if target.suffix.lower() != ".logicx":
        raise ValueError(f"Expected a .logicx project bundle, got: {target}")

    close_result = None
    if close_current_without_saving:
        cur = get_open_project(timeout_s=3.0)
        if cur.get("open"):
            close_result = close_project_without_saving(timeout_s=10.0)
            if not close_result.get("ok"):
                return {
                    "ok": False,
                    "requested_path": str(target),
                    "close_result": close_result,
                    "error": "Failed to close current project before opening target",
                }

    from .logic_app import open_logic_command
    _log.subprocess_run(open_logic_command(target), check=True, timeout=10)

    deadline = time.monotonic() + float(timeout_s)
    last = None
    dialogs_seen: list[dict[str, Any]] = []
    last_dialog_sig: tuple[Any, ...] | None = None
    repeat_count = 0
    from .logic_app import find_running_logic_app
    _running = find_running_logic_app()
    apps = [_running] if _running is not None else []
    app_el = AS.AXUIElementCreateApplication(apps[0].processIdentifier()) if apps else None
    target_norm = target.stem.replace("/", ":").lower()
    while time.monotonic() < deadline:
        if app_el is not None:
            for dlg in _logic_dialogs(app_el):
                if not dlg.get("buttons") and not (dlg.get("text") or "").strip() and not (dlg.get("title") or "").strip():
                    continue
                decision = _handle_open_dialog(dlg, autosave_choice=autosave_choice, missing_audio=missing_audio)
                record = {k: decision.get(k) for k in ("kind", "title", "text", "buttons", "choice", "action")}
                if decision.get("action") == "press" and decision.get("choice"):
                    btn = _button_named(dlg["_buttons"], str(decision["choice"]))
                    if btn is None:
                        record["action"] = "fail"
                        record["error"] = f"Chosen button {decision['choice']!r} was not found"
                        dialogs_seen.append(record)
                        return {
                            "ok": False,
                            "requested_path": str(target),
                            "close_result": close_result,
                            "dialogs": dialogs_seen,
                            "error": record["error"],
                            "dialog_text": decision.get("text"),
                            "dialog_buttons": decision.get("buttons"),
                        }
                    sig = (decision.get("kind"), decision.get("title"), decision.get("text"), tuple(decision.get("buttons") or []), decision.get("choice"))
                    if sig == last_dialog_sig:
                        repeat_count += 1
                    else:
                        repeat_count = 0
                        last_dialog_sig = sig
                    if repeat_count >= 2:
                        record["action"] = "fail"
                        record["error"] = "The same opening dialog stayed up after the chosen button was pressed"
                        dialogs_seen.append(record)
                        return {
                            "ok": False,
                            "requested_path": str(target),
                            "close_result": close_result,
                            "dialogs": dialogs_seen,
                            "error": record["error"],
                            "dialog_text": decision.get("text") or decision.get("title"),
                            "dialog_buttons": decision.get("buttons"),
                        }
                    _press(btn)
                    record["pressed"] = decision["choice"]
                    dialogs_seen.append(record)
                    # Skipping one missing file can reveal the next one. Keep waiting while dialogs change.
                    if decision.get("kind") == "audio_file_not_found":
                        deadline = max(deadline, time.monotonic() + 8.0)
                    time.sleep(0.4)
                    continue
                dialogs_seen.append(record)
                return {
                    "ok": False,
                    "requested_path": str(target),
                    "close_result": close_result,
                    "dialogs": dialogs_seen,
                    "error": "Logic showed a dialog while opening that was left unanswered",
                    "dialog_text": decision.get("text") or decision.get("title"),
                    "dialog_buttons": decision.get("buttons"),
                }
        last = get_open_project(timeout_s=2.5)
        cur_path = last.get("project_path")
        cur_title = str(last.get("title") or "").replace("/", ":").lower()
        if cur_path and Path(cur_path).resolve() == target:
            return {
                "ok": True,
                "requested_path": str(target),
                "close_result": close_result,
                "open_project": last,
                "dialogs": dialogs_seen,
            }
        if last.get("open") and target_norm and target_norm in cur_title:
            return {
                "ok": True,
                "requested_path": str(target),
                "close_result": close_result,
                "open_project": last,
                "dialogs": dialogs_seen,
            }
        time.sleep(0.5)

    return {
        "ok": False,
        "requested_path": str(target),
        "close_result": close_result,
        "open_project": last,
        "dialogs": dialogs_seen,
        "error": f"Timed out after {timeout_s}s waiting for {target.name} to open",
    }


def save_project(
    sync_template: bool = False,
    template_path: str | None = None,
) -> dict[str, Any]:
    """Save the open Logic Pro project via File > Save (zero keystrokes) and optionally sync a template copy.

    template_path defaults to the configured default template (resolve_default_template).
    """
    from .sessions import resolve_active_project_path

    proj = resolve_active_project_path(None)
    pdata = proj / "Alternatives" / "000" / "ProjectData"
    before_mtime = pdata.stat().st_mtime if pdata.is_file() else 0.0

    from .logic_app import find_running_logic_app
    _running = find_running_logic_app()
    apps = [_running] if _running is not None else []
    if not apps:
        raise RuntimeError("Logic Pro is not running")
    app = apps[0]
    app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    time.sleep(0.2)
    app_el = AS.AXUIElementCreateApplication(app.processIdentifier())

    menu_bar = _attr(app_el, "AXMenuBar")
    file_mbi = [m for m in _children(menu_bar) if _attr(m, "AXTitle") == _L("File")][0]
    _press(file_mbi)
    time.sleep(0.15)
    file_menu = _children(file_mbi)[0]
    save_mi = [m for m in _children(file_menu) if _attr(m, "AXTitle") == _L("Save")][0]
    enabled = bool(_attr(save_mi, "AXEnabled"))

    saved_updated = False
    after_mtime = before_mtime
    if enabled:
        _press(save_mi)
        deadline = time.time() + 6.0
        while time.time() < deadline:
            if pdata.is_file():
                after_mtime = pdata.stat().st_mtime
                if after_mtime > before_mtime:
                    saved_updated = True
                    break
            time.sleep(0.15)
    else:
        try:
            AS.AXUIElementPerformAction(file_menu, "AXCancel")
        except Exception:
            pass

    res: dict[str, Any] = {
        "ok": bool(saved_updated or not enabled),
        "verified": bool(saved_updated or not enabled),
        "project_path": str(proj),
        "save_menu_was_enabled": enabled,
        "project_data_updated": saved_updated,
        "before_mtime": before_mtime,
        "after_mtime": after_mtime,
        "template_synced": False,
    }

    if sync_template:
        tpl = Path(template_path or resolve_default_template()).expanduser()
        tpl.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "rsync",
            "-a",
            "--delete",
            "--exclude=Media/Audio Files",
            f"{str(proj).rstrip('/')}/",
            f"{str(tpl).rstrip('/')}/",
        ]
        cp = _log.subprocess_run(cmd, capture_output=True, text=True, check=True, timeout=60)
        tpl_pdata = tpl / "Alternatives" / "000" / "ProjectData"
        res["template_synced"] = True
        res["template_path"] = str(tpl)
        res["template_project_data_bytes"] = tpl_pdata.stat().st_size if tpl_pdata.is_file() else 0
        res["template_mtime"] = tpl_pdata.stat().st_mtime if tpl_pdata.is_file() else 0.0
        if cp.stderr.strip():
            res["rsync_stderr"] = cp.stderr.strip()

    return res
