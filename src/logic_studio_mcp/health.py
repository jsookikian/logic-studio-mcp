"""Logic Pro health probe and safe hang recovery (never touches mcu_daemon)."""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from typing import Any

import AppKit
import ApplicationServices as AS
from .dialogs import find_blocking_dialogs, public_dialog_info


def _logic_running_apps() -> list[Any]:
    from .logic_app import find_running_logic_app
    app = find_running_logic_app()
    return [app] if app is not None else []


def _probe_ax_sync(pid: int, timeout_s: float) -> dict[str, Any]:
    t0 = time.monotonic()
    app_el = AS.AXUIElementCreateApplication(pid)
    try:
        AS.AXUIElementSetMessagingTimeout(app_el, float(max(0.5, timeout_s)))
    except Exception:
        pass
    err, wins = AS.AXUIElementCopyAttributeValue(app_el, "AXWindows", None)
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    if err != 0:
        return {
            "ax_ok": False,
            "ax_error": int(err),
            "ax_elapsed_ms": elapsed_ms,
            "window_count": 0,
            "blocking_dialogs": [],
            "open_project": None,
        }
    win_list = list(wins or [])
    dialogs: list[str] = []
    project_title: str | None = None
    for w in win_list:
        e_sr, sr = AS.AXUIElementCopyAttributeValue(w, "AXSubrole", None)
        e_t, title = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
        sr_s = str(sr or "") if e_sr == 0 else ""
        t_s = str(title or "") if e_t == 0 else ""
        if sr_s in ("AXSheet", "AXSystemDialog", "AXDialog"):
            dialogs.append(t_s or sr_s)
        elif sr_s == "AXStandardWindow" and project_title is None and t_s:
            project_title = t_s
    return {
        "ax_ok": True,
        "ax_error": 0,
        "ax_elapsed_ms": elapsed_ms,
        "window_count": len(win_list),
        "blocking_dialogs": [public_dialog_info(d) for d in find_blocking_dialogs()],
        "open_project": project_title,
    }


def check_logic_health(timeout_s: float = 3.0) -> dict[str, Any]:
    """Probe Logic Pro PID and AX responsiveness within a hard timeout.

    Returns status in {"healthy", "hung", "not_running"} plus pid, ax_elapsed_ms,
    blocking_dialogs, and open_project.
    """
    apps = _logic_running_apps()
    if not apps:
        return {
            "ok": False,
            "status": "not_running",
            "pid": None,
            "ax_elapsed_ms": 0.0,
            "blocking_dialogs": [],
            "open_project": None,
        }
    pid = int(apps[0].processIdentifier())
    box: dict[str, Any] = {}

    def _run() -> None:
        try:
            box["probe"] = _probe_ax_sync(pid, timeout_s)
        except Exception as exc:
            box["error"] = f"{type(exc).__name__}: {exc}"

    t0 = time.monotonic()
    th = threading.Thread(target=_run, daemon=True)
    th.start()
    th.join(timeout=max(0.5, float(timeout_s) + 0.5))
    if th.is_alive():
        return {
            "ok": False,
            "status": "hung",
            "pid": pid,
            "ax_elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "blocking_dialogs": [],
            "open_project": None,
            "error": f"AX probe timed out after {timeout_s}s",
        }
    if "error" in box:
        return {
            "ok": False,
            "status": "hung",
            "pid": pid,
            "ax_elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "blocking_dialogs": [],
            "open_project": None,
            "error": box["error"],
        }
    probe = box["probe"]
    is_healthy = bool(probe.get("ax_ok"))
    return {
        "ok": is_healthy,
        "status": "healthy" if is_healthy else "hung",
        "pid": pid,
        **probe,
    }


def recover_logic_hang(confirm: bool = False, timeout_s: float = 3.0, relaunch: bool = True) -> dict[str, Any]:
    """Safely recover a hung Logic Pro process (dry run unless confirm=True).

    Refuses to kill a healthy Logic process and never touches mcu_daemon.
    """
    health = check_logic_health(timeout_s=timeout_s)
    if health["status"] == "healthy":
        return {
            "ok": True,
            "action": "none",
            "reason": "Logic Pro is healthy; refusing to terminate.",
            "health": health,
        }
    if not confirm:
        return {
            "ok": True,
            "dry_run": True,
            "planned_action": "relaunch_logic" if health["status"] == "not_running" else "terminate_and_relaunch_logic",
            "pid": health.get("pid"),
            "health": health,
        }

    pid = health.get("pid")
    terminated = False
    if pid is not None and health["status"] == "hung":
        try:
            os.kill(int(pid), signal.SIGTERM)
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if not _logic_running_apps():
                    terminated = True
                    break
                time.sleep(0.25)
        except ProcessLookupError:
            terminated = True
        if not terminated and _logic_running_apps():
            try:
                os.kill(int(pid), signal.SIGKILL)
                time.sleep(1.0)
                terminated = not bool(_logic_running_apps())
            except ProcessLookupError:
                terminated = True

    relaunched = False
    after = check_logic_health(timeout_s=timeout_s)
    if relaunch and after["status"] == "not_running":
        from .logic_app import open_logic_command
        subprocess.run(open_logic_command(), check=False, timeout=10)
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            after = check_logic_health(timeout_s=timeout_s)
            if after["status"] == "healthy":
                relaunched = True
                break
            time.sleep(0.5)

    return {
        "ok": after["status"] == "healthy" if relaunch else terminated,
        "action": "recovered",
        "terminated_pid": pid if terminated else None,
        "relaunched": relaunched,
        "before": health,
        "after": after,
    }
