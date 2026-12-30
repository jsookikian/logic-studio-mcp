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
    for p in (Path("/Applications/Logic Pro.app"), Path.home() / "Applications" / "Logic Pro.app"):
        if p.is_dir():
            return p
    return None


def _logic_version() -> dict[str, Any]:
    app = _logic_app()
    if app is None:
        return _check("logic.installation", FAIL, "Logic Pro.app not found in /Applications.", "Install Logic Pro 11.")
    try:
        info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
        ver = str(info.get("CFBundleShortVersionString") or "")
    except Exception as exc:
        return _check("logic.installation", WARN, f"Could not read Logic version: {exc}")
    if ver.startswith("11."):
        return _check("logic.version", PASS, f"Logic Pro {ver}", version=ver)
    return _check("logic.version", WARN, f"Logic Pro {ver}; developed and tested with 11.2.2.",
                  "Expect UI differences on other major versions.", version=ver)


def _logic_running() -> dict[str, Any]:
    try:
        import AppKit

        apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.logic10")
        if apps:
            return _check("logic.running", PASS, "Logic Pro is running.")
        return _check("logic.running", WARN, "Logic Pro is not running.", "Open Logic Pro and a project before using live tools.")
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
        bundle_id = b"com.apple.logic10"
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
    if has_mcu and has_port:
        return _check("logic.mcu_control_surface", PASS,
                      "Control surface preferences mention Mackie Control and LogicMCP (heuristic string check).")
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


CHECKS: list[Callable[[], dict[str, Any]]] = [
    _macos_version, _logic_version, _logic_running, _accessibility, _automation, _screen_recording,
    _midi_port, _mcu_surface, _ua_engine, _python_deps, _config,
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
