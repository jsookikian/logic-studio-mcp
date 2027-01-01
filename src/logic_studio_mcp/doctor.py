"""Setup doctor: read-only readiness checks with remediation per failure.

Safe to run while Logic is in use: it never creates MIDI ports, never sends
AppleEvents that prompt, and never touches Logic's UI.
"""
from __future__ import annotations

import importlib
import os
import platform
import plistlib
import socket
import sys
from pathlib import Path
from typing import Any, Callable

PASS, WARN, FAIL, SKIP = "pass", "warn", "fail", "skip"


def _check(cid: str, status: str, detail: str, remediation: str | None = None, **extra: Any) -> dict[str, Any]:
    out = {"id": cid, "status": status, "detail": detail}
    if remediation and status in (WARN, FAIL):
        out["remediation"] = remediation
    out.update(extra)
    return out


def _macos_version() -> dict[str, Any]:
    if sys.platform != "darwin":
        return _check("system.macos_version", FAIL, f"Not macOS ({sys.platform}).", "Run the server on macOS.")
    ver = platform.mac_ver()[0]
    try:
        major = int(ver.split(".")[0])
    except ValueError:
        major = 0
    if major >= 12:
        return _check("system.macos_version", PASS, f"macOS {ver}")
    return _check("system.macos_version", WARN, f"macOS {ver}", "Logic Pro 11 needs a recent macOS; macOS 12 or newer is recommended.")


def _logic_app() -> Path | None:
    from .logic_app import resolve_logic_app
    return resolve_logic_app().app_path


def _logic_version() -> dict[str, Any]:
    from .logic_app import resolve_logic_app
    info = resolve_logic_app()
    if info.app_path is None and not info.running:
        return _check("logic.installation", FAIL, "Logic Pro not found in /Applications.", "Install Logic Pro 11 or 13.")
    ver = info.version or ""
    if not ver:
        return _check("logic.installation", WARN, f"Could not read version for {info.edition} ({info.bundle_id})",
                      edition=info.edition, bundle_id=info.bundle_id)
    if ver.startswith(("11.", "13.")):
        return _check("logic.version", PASS, f"{info.edition} {ver} ({info.bundle_id})",
                      version=ver, edition=info.edition, bundle_id=info.bundle_id)
    return _check("logic.version", WARN, f"{info.edition} {ver} ({info.bundle_id}); developed and tested with 11.2.2 and 13.x.",
                  "Expect UI differences on other major versions.", version=ver, edition=info.edition, bundle_id=info.bundle_id)


def _logic_running() -> dict[str, Any]:
    try:
        from .logic_app import resolve_logic_app
        info = resolve_logic_app()
        if info.running:
            ver_s = f" {info.version}" if info.version else ""
            return _check("logic.running", PASS, f"{info.edition}{ver_s} is running ({info.bundle_id}).",
                          edition=info.edition, version=info.version, bundle_id=info.bundle_id)
        return _check("logic.running", WARN, f"{info.edition} is not running.", "Open Logic Pro and a project before using live tools.")
    except Exception as exc:
        return _check("logic.running", SKIP, f"Could not query running apps: {exc}")


def _accessibility() -> dict[str, Any]:
    try:
        import ApplicationServices as AS

        trusted = bool(AS.AXIsProcessTrusted())
    except Exception as exc:
        return _check("permissions.accessibility", SKIP, f"Could not check: {exc}")
    if trusted:
        return _check("permissions.accessibility", PASS, "Accessibility permission granted to this process.")
    return _check("permissions.accessibility", FAIL, "Accessibility permission is not granted to this process.",
                  "System Settings > Privacy & Security > Accessibility: enable the app that launches this server "
                  "(terminal, or the MCP client app), then restart that app.")


def _automation() -> dict[str, Any]:
    """Check Automation permission for Logic Pro without prompting (askUserIfNeeded = false)."""
    import ctypes
    import ctypes.util

    class AEDesc(ctypes.Structure):
        _fields_ = [("descriptorType", ctypes.c_uint32), ("dataHandle", ctypes.c_void_p)]

    try:
        path = ctypes.util.find_library("CoreServices") or "/System/Library/Frameworks/CoreServices.framework/CoreServices"
        cs = ctypes.cdll.LoadLibrary(path)
        create = cs.AECreateDesc
        create.restype = ctypes.c_int16
        create.argtypes = [ctypes.c_uint32, ctypes.c_char_p, ctypes.c_long, ctypes.POINTER(AEDesc)]
        determine = cs.AEDeterminePermissionToAutomateTarget
        determine.restype = ctypes.c_int32
        determine.argtypes = [ctypes.POINTER(AEDesc), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_bool]
        dispose = cs.AEDisposeDesc
        dispose.argtypes = [ctypes.POINTER(AEDesc)]
        target = AEDesc()
        from .logic_app import resolve_logic_app
        bundle_id = resolve_logic_app().bundle_id.encode("utf-8")
        err = create(0x62756E64, bundle_id, len(bundle_id), ctypes.byref(target))  # typeApplicationBundleID 'bund'
        if err != 0:
            return _check("permissions.automation_logic_pro", SKIP, f"Could not build target descriptor ({err}).")
        try:
            status = int(determine(ctypes.byref(target), 0x2A2A2A2A, 0x2A2A2A2A, False))
        finally:
            dispose(ctypes.byref(target))
    except Exception as exc:
        return _check("permissions.automation_logic_pro", SKIP,
                      f"Could not determine Automation permission: {exc}. The server mostly uses Accessibility, not AppleEvents.")
    # 0 granted, -1743 denied, -1744 would require user consent, -600 target not running
    if status == 0:
        return _check("permissions.automation_logic_pro", PASS, "Automation permission for Logic Pro granted.")
    if status == -1743:
        return _check("permissions.automation_logic_pro", WARN, "Automation permission for Logic Pro denied.",
                      "System Settings > Privacy & Security > Automation: allow the launching app to control Logic Pro. "
                      "Most tools use Accessibility instead, so this is rarely required.")
    if status == -600:
        return _check("permissions.automation_logic_pro", SKIP, "Logic Pro is not running; Automation permission cannot be checked.")
    if status == -1744:
        return _check("permissions.automation_logic_pro", WARN, "Automation permission for Logic Pro has not been decided yet.",
                      "If a tool reports an Automation error, allow it under System Settings > Privacy & Security > Automation.")
    return _check("permissions.automation_logic_pro", SKIP, f"Automation permission undetermined (status {status}).")


def _screen_recording() -> dict[str, Any]:
    try:
        import Quartz

        fn = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
        if fn is None:
            return _check("permissions.screen_recording", SKIP, "CGPreflightScreenCaptureAccess unavailable.")
        ok = bool(fn())
    except Exception as exc:
        return _check("permissions.screen_recording", SKIP, f"Could not check: {exc}")
    if ok:
        return _check("permissions.screen_recording", PASS, "Screen Recording permission granted.")
    return _check("permissions.screen_recording", WARN, "Screen Recording permission not granted.",
                  "Needed only for track color/icon verification. Enable it under System Settings > Privacy & Security > Screen Recording.")


def _midi_port() -> dict[str, Any]:
    try:
        import rtmidi
    except Exception as exc:
        return _check("midi.logicmcp_port", SKIP, f"python-rtmidi unavailable: {exc}")
    try:
        from . import _runtime

        owned = _runtime.mcu is not None
        midi_in = rtmidi.MidiIn()
        midi_out = rtmidi.MidiOut()
        names = list(midi_in.get_ports()) + list(midi_out.get_ports())
        found = sorted({n for n in names if "LogicMCP" in n})
    except Exception as exc:
        return _check("midi.logicmcp_port", SKIP, f"Could not list MIDI ports: {exc}")
    if owned:
        return _check("midi.logicmcp_port", PASS, "This server owns the virtual LogicMCP MIDI port.", ports=found)
    if found:
        return _check("midi.logicmcp_port", PASS, "A LogicMCP MIDI port exists (created by a running server).", ports=found)
    return _check("midi.logicmcp_port", WARN, "No LogicMCP virtual MIDI port is currently present.",
                  "The server creates the port when mixer control is first needed. If mixer tools fail, check that only one server instance runs.",
                  ports=[])


def _mcu_surface() -> dict[str, Any]:
    cs = Path.home() / "Library" / "Preferences" / "com.apple.logic.pro.cs"
    if not cs.is_file():
        return _check("logic.mcu_control_surface", WARN, "Logic control surface preferences file not found.",
                      "In Logic Pro: Logic Pro > Control Surfaces > Setup, install 'Mackie Control', and set its input and output port to LogicMCP.")
    try:
        data = cs.read_bytes()
    except OSError as exc:
        return _check("logic.mcu_control_surface", SKIP, f"Could not read control surface preferences: {exc}")
    has_mcu = b"Mackie Control" in data
    has_port = b"LogicMCP" in data
    dup_count = data.count(b"Mackie Control #2")
    if dup_count > 0:
        return _check(
            "logic.mcu_control_surface",
            WARN,
            f"Detected {dup_count} duplicate 'Mackie Control #2' entries in com.apple.logic.pro.cs (causes blank MCU LCD and broken banking).",
            "Run repair_control_surfaces() to remove duplicate Mackie Control surfaces and turn off Automatic Installation.",
            duplicates=dup_count,
        )
    if has_mcu and has_port:
        return _check("logic.mcu_control_surface", PASS,
                      "Control surface preferences mention Mackie Control and LogicMCP with no duplicate Mackie Control #2 surfaces.",
                      duplicates=0)
    if has_mcu:
        return _check("logic.mcu_control_surface", WARN, "Mackie Control is mentioned but LogicMCP is not.",
                      "In Logic Pro > Control Surfaces > Setup, set the Mackie Control input and output ports to LogicMCP.")
    return _check("logic.mcu_control_surface", WARN, "No Mackie Control surface found in Logic's control surface preferences.",
                  "In Logic Pro > Control Surfaces > Setup, use New > Install, add Mackie Control, and set its ports to LogicMCP.")


def _ua_engine(host: str = "127.0.0.1", port: int = 4710) -> dict[str, Any]:
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return _check("uad.mixer_engine", PASS, f"UA Mixer Engine reachable at {host}:{port}.")
    except OSError as exc:
        return _check("uad.mixer_engine", WARN, f"UA Mixer Engine not reachable at {host}:{port} ({exc}).",
                      "Optional: needed only for Apollo status tools. Start UA Connect / UAD Meter & Control Panel if you use an Apollo.")


def _python_deps() -> dict[str, Any]:
    missing = []
    for mod in ("mcp", "rtmidi", "numpy", "scipy", "ApplicationServices", "AppKit", "Quartz"):
        try:
            importlib.import_module(mod)
        except Exception:
            missing.append(mod)
    py = ".".join(str(x) for x in sys.version_info[:3])
    if sys.version_info < (3, 11):
        missing.append(f"python>=3.11 (have {py})")
    if missing:
        return _check("python.dependencies", FAIL, f"Missing: {', '.join(missing)}", "Run 'uv sync' in the repository.", python=py)
    return _check("python.dependencies", PASS, f"All dependencies import (Python {py}).", python=py)


def _config() -> dict[str, Any]:
    base = Path("~/.config/logic-studio-mcp").expanduser()
    for name in ("config.toml", "config.json"):
        p = base / name
        if p.is_file():
            try:
                if name.endswith(".toml"):
                    import tomllib

                    data = tomllib.loads(p.read_text(encoding="utf-8"))
                else:
                    import json

                    data = json.loads(p.read_text(encoding="utf-8"))
            except Exception as exc:
                return _check("config.file", FAIL, f"{name} is invalid: {exc}", f"Fix the syntax of {p}.")
            return _check("config.file", PASS, f"{name} parsed ({len(data)} top-level keys).")
    return _check("config.file", PASS, "No local config file; defaults are used (optional).")


def _mcu_daemon() -> dict[str, Any]:
    from .mcu_daemon import daemon_status, inspect_cs_prefs
    st = daemon_status()
    osc_st = {}
    if st.get("running"):
        try:
            from .mcu_daemon import daemon_rpc
            osc_st = daemon_rpc({"cmd": "osc_status"}, retry_on_dead=False).get("status") or {}
        except Exception:
            osc_st = {}
    cs = inspect_cs_prefs()
    dups = int(cs.get("mackie_duplicates", 0))
    if st.get("running") and dups == 0:
        return _check(
            "mcu_daemon", PASS,
            f"MCU daemon running pid={st.get('pid')} uids=({hex(st.get('dest_uid', 0))},{hex(st.get('src_uid', 0))}) rx={st.get('rx_count', 0)} touchosc={cs.get('has_touchosc')}",
            details={"daemon": st, "osc_daemon": osc_st, "control_surfaces": cs},
        )
    if dups > 0:
        return _check(
            "mcu_daemon", WARN,
            f"Duplicate Mackie Control #2 surfaces detected ({dups}); daemon running={st.get('running')}",
            remediation="Run recover_connections(auto_fix=True) or repair_control_surfaces()",
            details={"daemon": st, "osc_daemon": osc_st, "control_surfaces": cs},
        )
    return _check(
        "mcu_daemon", WARN,
        f"MCU port daemon not running yet (starts automatically on first MCU call; stale_pid={st.get('stale_pid')})",
        remediation="Run recover_connections(auto_fix=True) to start the persistent MCU daemon",
        details={"daemon": st, "osc_daemon": osc_st, "control_surfaces": cs},
    )


CHECKS: list[Callable[[], dict[str, Any]]] = [
    _macos_version, _logic_version, _logic_running, _accessibility, _automation, _screen_recording,
    _midi_port, _mcu_daemon, _mcu_surface, _ua_engine, _python_deps, _config,
]


def doctor() -> dict[str, Any]:
    checks = []
    for fn in CHECKS:
        try:
            checks.append(fn())
        except Exception as exc:  # pragma: no cover
            checks.append(_check(fn.__name__.strip("_"), SKIP, f"Check crashed: {exc}"))
    summary = {s: sum(1 for c in checks if c["status"] == s) for s in (PASS, WARN, FAIL, SKIP)}
    status = FAIL if summary[FAIL] else (WARN if summary[WARN] else PASS)
    return {
        "schema": "logic_studio_mcp_doctor.v1",
        "status": status,
        "summary": summary,
        "checks": checks,
        "fix_plan": [c["id"] for c in checks if c["status"] in (FAIL, WARN) and c.get("remediation")],
        "read_only": True,
        "process": {"pid": os.getpid(), "executable": sys.executable},
    }


def format_report(report: dict[str, Any]) -> str:
    lines = [f"logic-studio-mcp doctor: {report['status'].upper()}  {report['summary']}"]
    for c in report["checks"]:
        lines.append(f"  [{c['status'].upper():4}] {c['id']}: {c['detail']}")
        if c.get("remediation"):
            lines.append(f"         fix: {c['remediation']}")
    return "\n".join(lines)


def repair_control_surfaces(dry_run: bool = False) -> dict[str, Any]:
    """Detect and remove duplicate Mackie Control #2 surfaces via Control Surface Setup (AX, zero keystrokes).

    Preserves Mackie Control #1 (wired to LogicMCP) and TouchOSC/LogicStudioMCP surfaces,
    and disables New > Automatic Installation so Logic does not re-spawn duplicates.
    """
    import time as _time
    import ApplicationServices as AS
    from . import plugins, markers

    _, app = plugins._get_logic_app(activate=True)

    # Open Control Surface Setup if not already open
    was_open = False
    win = None
    for w in (markers._attr(app, "AXWindows") or []):
        if "control surface setup" in str(markers._attr(w, "AXTitle") or "").lower():
            win = w
            was_open = True
            break
    if win is None:
        mb = markers._attr(app, "AXMenuBar")
        for item in (markers._attr(mb, "AXChildren") or []):
            if markers._attr(item, "AXTitle") == "Logic Pro":
                sub = (markers._attr(item, "AXChildren") or [None])[0]
                for mi in (markers._attr(sub, "AXChildren") or []) if sub else []:
                    if markers._attr(mi, "AXTitle") == "Control Surfaces":
                        cs_sub = (markers._attr(mi, "AXChildren") or [None])[0]
                        for cmi in (markers._attr(cs_sub, "AXChildren") or []) if cs_sub else []:
                            if "Setup" in str(markers._attr(cmi, "AXTitle") or ""):
                                AS.AXUIElementPerformAction(cmi, "AXPress")
                                _time.sleep(0.45)
                                break
        for w in (markers._attr(app, "AXWindows") or []):
            if "control surface setup" in str(markers._attr(w, "AXTitle") or "").lower():
                win = w
                break
    if win is None:
        raise RuntimeError("Could not open Logic Pro Control Surface Setup window.")

    AS.AXUIElementPerformAction(win, "AXRaise")
    AS.AXUIElementSetAttributeValue(win, "AXMain", True)
    _time.sleep(0.15)

    def _canvas_group(w):
        best = None
        def walk(el, d=0):
            nonlocal best
            if d > 6 or best is not None:
                return
            if markers._attr(el, "AXRole") == "AXGroup":
                kids = markers._attr(el, "AXChildren") or []
                if len(kids) >= 2 and all(markers._attr(k, "AXRole") == "AXButton" for k in kids[:2]):
                    best = el
                    return
            for c in (markers._attr(el, "AXChildren") or []):
                walk(c, d + 1)
        walk(w)
        return best

    def _text_fields(w):
        out = []
        def walk(el, d=0):
            if d > 12:
                return
            if markers._attr(el, "AXRole") == "AXTextField":
                v = markers._attr(el, "AXValue")
                if v:
                    out.append(str(v))
            for c in (markers._attr(el, "AXChildren") or []):
                walk(c, d + 1)
        walk(w)
        return out

    def _click_el(el):
        _, p = AS.AXValueGetValue(markers._attr(el, "AXPosition"), AS.kAXValueCGPointType, None)
        _, s = AS.AXValueGetValue(markers._attr(el, "AXSize"), AS.kAXValueCGSizeType, None)
        plugins._quartz_click(float(p.x + s.width / 2.0), float(p.y + s.height / 2.0))
        _time.sleep(0.1)

    def _press_edit_delete():
        mb = markers._attr(app, "AXMenuBar")
        for item in (markers._attr(mb, "AXChildren") or []):
            if markers._attr(item, "AXTitle") == "Edit":
                sub = (markers._attr(item, "AXChildren") or [None])[0]
                for mi in (markers._attr(sub, "AXChildren") or []) if sub else []:
                    if markers._attr(mi, "AXTitle") == "Delete" and markers._attr(mi, "AXEnabled"):
                        AS.AXUIElementPerformAction(mi, "AXPress")
                        return True
        return False

    def _confirm_delete(timeout=1.5):
        deadline = _time.monotonic() + timeout
        while _time.monotonic() < deadline:
            for w in (markers._attr(app, "AXWindows") or []):
                if str(markers._attr(w, "AXTitle") or "") == "" and str(markers._attr(w, "AXDescription") or "") == "alert":
                    for c in (markers._attr(w, "AXChildren") or []):
                        if markers._attr(c, "AXRole") == "AXButton" and markers._attr(c, "AXTitle") == "Delete":
                            AS.AXUIElementPerformAction(c, "AXPress")
                            _time.sleep(0.1)
                            return True
            _time.sleep(0.03)
        return False

    auto_install_before = None
    auto_install_turned_off = False
    deleted = 0
    duplicates_found = 0
    kept_devices: list[str] = []

    try:
        # Check New > Automatic Installation
        new_mb = None
        def find_new(el, d=0):
            nonlocal new_mb
            if d > 5 or new_mb is not None:
                return
            if markers._attr(el, "AXRole") == "AXMenuButton" and markers._attr(el, "AXDescription") == "New":
                new_mb = el
                return
            for c in (markers._attr(el, "AXChildren") or []):
                find_new(c, d + 1)
        find_new(win)
        if new_mb is not None:
            AS.AXUIElementPerformAction(new_mb, "AXPress")
            _time.sleep(0.15)
            nkids = markers._attr(new_mb, "AXChildren") or []
            if nkids:
                menu = nkids[0]
                for mi in (markers._attr(menu, "AXChildren") or []):
                    t = str(markers._attr(mi, "AXTitle") or "")
                    if "automatic installation" in t.lower():
                        mk = bool(markers._attr(mi, "AXMenuItemMarkChar"))
                        auto_install_before = mk
                        if mk and not dry_run:
                            AS.AXUIElementPerformAction(mi, "AXPress")
                            auto_install_turned_off = True
                            _time.sleep(0.15)
                            break
                else:
                    AS.AXUIElementPerformAction(menu, "AXCancel")
                    _time.sleep(0.1)

        cg = _canvas_group(win)
        kids = list(markers._attr(cg, "AXChildren") or []) if cg is not None else []
        dups = [k for k in kids if "Mackie Control #2" in str(markers._attr(k, "AXDescription") or "")]
        duplicates_found = len(dups)

        if not dry_run and duplicates_found > 0:
            for _ in range(duplicates_found + 5):
                cg = _canvas_group(win)
                kids = list(markers._attr(cg, "AXChildren") or []) if cg is not None else []
                dups = [k for k in kids if "Mackie Control #2" in str(markers._attr(k, "AXDescription") or "")]
                if not dups:
                    break
                _click_el(dups[0])
                tfs = _text_fields(win)
                if not any("#2" in t for t in tfs):
                    break
                if not _press_edit_delete():
                    break
                if not _confirm_delete():
                    break
                deleted += 1

        # Enumerate remaining devices via AXDescription (zero clicks needed in dry_run)
        cg = _canvas_group(win)
        rem = list(markers._attr(cg, "AXChildren") or []) if cg is not None else []
        for k in rem:
            desc = str(markers._attr(k, "AXDescription") or "").strip()
            if desc and desc.lower() not in ("", "canvas", "background"):
                kept_devices.append(desc)
        if not kept_devices:
            for k in rem[1:]:
                _click_el(k)
                tfs = _text_fields(win)
                if tfs:
                    kept_devices.append(tfs[0])
    finally:
        if not was_open:
            cb = markers._attr(win, "AXCloseButton")
            if cb is not None:
                AS.AXUIElementPerformAction(cb, "AXPress")
                _time.sleep(0.2)

    return {
        "ok": True,
        "dry_run": dry_run,
        "duplicates_found": duplicates_found,
        "duplicates_deleted": deleted,
        "kept_devices": kept_devices,
        "automatic_installation_before": auto_install_before,
        "automatic_installation_turned_off": auto_install_turned_off,
    }
