"""Isolation installed automatically when logic_studio_mcp is imported by an offline test runner.

Blocks Logic Pro discovery, activation and Accessibility, input events, MIDI, OSC,
and the persistent MCU daemon. Tests can still patch these entry points with mocks.
This module is process-lifetime state and is never hot-reloaded.
"""
from __future__ import annotations

import atexit
import ctypes
import importlib
import os
import pwd
import re
import socket
import subprocess
import sys
import threading
import traceback

ENV = "LOGIC_MCP_OFFLINE_TESTS"


class OfflineAccessError(RuntimeError):
    """Raised when an offline test attempts to reach a live audio application or service."""


_installed = False
_local = threading.local()
violations: list[dict[str, str]] = []
_current_test = "<import>"

_home = os.path.expanduser("~")
_real_home = pwd.getpwuid(os.getuid()).pw_dir
_DAEMON_DIRS = tuple({os.path.realpath(os.path.join(h, ".cache", "logic-studio-mcp")) for h in (_home, _real_home)})
_LIVE_PORTS = {7000, 9000}


def _record(what: str) -> str:
    test = _current_test
    msg = f"Offline test guard blocked {what} during {test}. Mock this call in the unit test."
    origin = ""
    for fr in reversed(traceback.extract_stack(limit=25)[:-1]):
        if "logic_studio_mcp" in fr.filename and not fr.filename.endswith("_offline_guard.py"):
            origin = f"{os.path.basename(fr.filename)}:{fr.lineno} in {fr.name}"
            break
    violations.append({"test": test, "what": what, "origin": origin})
    return msg


def block(what: str):
    raise OfflineAccessError(_record(what))


def _blocker(what: str):
    def denied(*args, **kwargs):
        return block(what)
    denied.__name__ = "blocked_" + re.sub(r"\W", "_", what)
    denied.__offline_guard__ = True
    return denied


class _BlockedClass:
    def __init__(self, what: str):
        self._what = what

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        return _blocker(f"{self._what}.{name}")

    def __call__(self, *args, **kwargs):
        return block(self._what)

    @property
    def __name__(self):
        return self._what.rsplit(".", 1)[-1]


def is_test_process() -> bool:
    if os.environ.get(ENV) == "1":
        return True
    argv = list(getattr(sys, "orig_argv", []) or [])
    for i, arg in enumerate(argv[1:], 1):
        if arg in ("-c",):
            break
        if arg == "-m" and i + 1 < len(argv):
            return argv[i + 1].split(".")[0] in ("unittest", "pytest")
        if arg.startswith("-m") and arg[2:] in ("unittest", "pytest"):
            return True
        if not arg.startswith("-"):
            break
    first = sys.argv[0] if sys.argv else ""
    p = first.replace("\\", "/")
    base = os.path.basename(p)
    if base in ("unittest", "pytest", "py.test", "pytest-current") or "/unittest/" in p or "/pytest/" in p:
        return True
    if ("tests" in p.split("/")[:-1]) and base.startswith("test_") and base.endswith(".py"):
        return True
    if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    return False


def _norm_path(p):
    if p is None or isinstance(p, int):
        return None
    try:
        s = os.fsdecode(os.fspath(p))
    except TypeError:
        return None
    if not s:
        return None
    return s


def _daemon_path(p) -> bool:
    s = _norm_path(p)
    if s is None:
        return False
    if "logic-studio-mcp" not in s and not s.startswith("/"):
        # Relative paths can still resolve into the daemon directory.
        pass
    if "logic-studio-mcp" not in s:
        cwd = os.getcwd()
        if not any(cwd == d or cwd.startswith(d + os.sep) for d in _DAEMON_DIRS):
            return False
    real = os.path.realpath(os.path.abspath(s))
    return any(real == d or real.startswith(d + os.sep) for d in _DAEMON_DIRS)


def _daemon_pid():
    for d in _DAEMON_DIRS:
        try:
            with open(os.path.join(d, "mcu-daemon.pid"), encoding="utf-8") as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            continue
    return None


def _parts(cmd):
    if cmd is None:
        return []
    if isinstance(cmd, (list, tuple)):
        out = []
        for c in cmd:
            try:
                out.append(os.fsdecode(os.fspath(c)))
            except TypeError:
                out.append(str(c))
        return out
    try:
        return [os.fsdecode(os.fspath(cmd))]
    except TypeError:
        return [str(cmd)]


_BAD_PROGRAMS = {"dns-sd", "osascript", "open", "screencapture", "kill", "killall", "pkill", "launchctl", "swift"}


def _check_process(executable, args):
    parts = _parts(args)
    if executable is not None:
        parts = _parts([executable]) + parts
    for part in parts:
        base = os.path.basename(part)
        if base in _BAD_PROGRAMS:
            block(f"subprocess {base}")
    text = " ".join(parts)
    if re.search(r"logic_studio_mcp\.mcu_daemon|logic_studio_mcp\.verify(?:\s|$)|verify_live\.py", text):
        # Unit tests may import modules in -c scripts; block only actual launches.
        if "-m" in parts or re.search(r"(?:^|\s)-m\s+logic_studio_mcp\.", text) or "verify_live.py" in text:
            block("starting the live daemon or live verification")
    if any(os.path.basename(p) in ("sh", "bash", "zsh") for p in parts[:2]):
        if re.search(r"\b(dns-sd|osascript|screencapture|killall|pkill|launchctl)\b|(?:^|\s)(?:/usr/bin/)?open\s", text):
            block("shell command controlling Logic, OSC or the daemon")


def _socket_check(event, sock, address):
    if address is None:
        return
    family = getattr(sock, "family", None)
    if family == socket.AF_UNIX or isinstance(address, (str, bytes, os.PathLike)):
        s = _norm_path(address)
        if s and (_daemon_path(s) or os.path.basename(s) == "mcu-daemon.sock" and _daemon_path(s)):
            msg = _record(f"live daemon socket ({event})")
            raise ConnectionRefusedError(msg)
        return
    if isinstance(address, tuple) and len(address) >= 2:
        try:
            port = int(address[1])
        except (TypeError, ValueError):
            return
        if port in _LIVE_PORTS:
            block(f"live audio network port {port} ({event})")


def _audit(event, args):
    if getattr(_local, "busy", False):
        return
    try:
        if event in ("socket.connect", "socket.sendto", "socket.sendmsg", "socket.bind"):
            _socket_check(event, args[0], args[1])
        elif event == "subprocess.Popen":
            _check_process(args[0], args[1])
        elif event == "os.system":
            _check_process(None, ["/bin/sh", "-c", str(args[0])])
            cmd = str(args[0]).split()
            if cmd:
                _check_process(None, cmd)
        elif event in ("os.exec", "os.posix_spawn"):
            _check_process(args[0], args[1])
        elif event == "os.spawn":
            _check_process(args[1], args[2])
        elif event in ("os.kill", "os.killpg"):
            pid, sig = args[0], args[1]
            if sig:
                _local.busy = True
                try:
                    daemon = _daemon_pid()
                finally:
                    _local.busy = False
                if daemon is not None and pid in (daemon, -daemon, -1):
                    block("signaling the live daemon")
        elif event == "ctypes.dlopen":
            name = args[0]
            if name and "coremidi" in str(os.fsdecode(name) if isinstance(name, bytes) else name).lower():
                block("CoreMIDI library")
        elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.utime"):
            if _daemon_path(args[0]):
                block(f"changing live daemon files ({event})")
        elif event in ("os.rename", "os.link", "os.symlink"):
            if _daemon_path(args[0]) or _daemon_path(args[1]):
                block(f"changing live daemon files ({event})")
        elif event == "open":
            path, mode, flags = args
            write = False
            if isinstance(mode, str) and any(c in mode for c in "wax+"):
                write = True
            if isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                write = True
            if write and _daemon_path(path):
                block("writing live daemon files")
        elif event == "shutil.rmtree":
            if _daemon_path(args[0]):
                block("removing live daemon files")
    except (OfflineAccessError, ConnectionRefusedError):
        raise


def _patch_functions(module_name, predicate):
    try:
        mod = importlib.import_module(module_name)
    except ImportError:
        return None
    for name in dir(mod):
        if not predicate(name):
            continue
        value = getattr(mod, name)
        if callable(value) and not getattr(value, "__offline_guard__", False):
            setattr(mod, name, _blocker(f"{module_name}.{name}"))
    return mod


def installed() -> bool:
    return _installed


def _report():
    if not violations or sys.stderr is None:
        return
    grouped = {}
    for v in violations:
        if v.get("expected"):
            continue
        key = (v["test"], v["what"], v["origin"])
        grouped[key] = grouped.get(key, 0) + 1
    if grouped:
        try:
            sys.stderr.write("\nOffline test guard: blocked live access attempts:\n")
            for (test, what, origin), count in grouped.items():
                suffix = f" x{count}" if count > 1 else ""
                where = f" ({origin})" if origin else ""
                sys.stderr.write(f"  {test}: {what}{where}{suffix}\n")
        except Exception:
            pass


def install():
    global _installed
    if _installed:
        return
    _installed = True
    os.environ[ENV] = "1"

    if sys.platform == "darwin":
        ax = lambda n: n.startswith(("AXUIElementCreate", "AXUIElementCopy", "AXUIElementGet", "AXUIElementIs", "AXUIElementPerform", "AXUIElementPost", "AXUIElementSet", "AXObserverCreate", "AXObserverAdd"))
        events = {"CGEventPost", "CGEventPostToPid", "CGEventPostToPSN", "CGWarpMouseCursorPosition",
                  "CGAssociateMouseAndMouseCursorPosition", "CGWindowListCreateImage", "CGWindowListCreateImageFromArray",
                  "CGDisplayCreateImage", "CGEventTapCreate", "CGDisplayMoveCursorToPoint"}
        for name in ("ApplicationServices", "HIServices", "AppKit", "Quartz", "Cocoa"):
            mod = _patch_functions(name, lambda n: ax(n) or n in events or n.startswith("MIDI"))
            if mod is not None:
                for cls in ("NSRunningApplication", "NSWorkspace"):
                    if hasattr(mod, cls):
                        setattr(mod, cls, _BlockedClass(f"{name}.{cls}"))

    _patch_functions("CoreMIDI", lambda n: n.startswith("MIDI"))
    try:
        rtmidi = importlib.import_module("rtmidi")
    except ImportError:
        rtmidi = None
    if rtmidi is not None:
        rtmidi.MidiOut = _BlockedClass("rtmidi.MidiOut")
        rtmidi.MidiIn = _BlockedClass("rtmidi.MidiIn")

    sys.addaudithook(_audit)

    # Propagate isolation to child processes even when the caller supplies its own environment.
    original_init = subprocess.Popen.__init__

    def popen_init(self, args, *a, **kw):
        # env is positional index 10 after args in Popen(args, bufsize, executable,
        # stdin, stdout, stderr, preexec_fn, close_fds, shell, cwd, env, ...)
        env = kw.get("env")
        if env is not None:
            env = dict(env)
            env[ENV] = "1"
            kw["env"] = env
        if len(a) >= 10 and a[9] is not None:
            a = list(a)
            env2 = dict(a[9])
            env2[ENV] = "1"
            a[9] = env2
            a = tuple(a)
        return original_init(self, args, *a, **kw)

    subprocess.Popen.__init__ = popen_init

    import unittest
    original_run = unittest.TestCase.run

    def run(self, result=None):
        global _current_test
        previous = _current_test
        _current_test = self.id()
        try:
            return original_run(self, result)
        finally:
            _current_test = previous

    unittest.TestCase.run = run
    atexit.register(_report)
