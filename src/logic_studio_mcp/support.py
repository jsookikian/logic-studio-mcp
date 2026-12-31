"""Create a redacted local support bundle. Nothing is uploaded.

Not yet live-verified.
"""
from __future__ import annotations

import getpass
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import platform
import plistlib
import re
import shutil
import socket
import sys
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import _runtime
from . import plan_store as store

LIVE_VERIFIED = False
MAX_TAIL = 128 * 1024


class Redactor:
    def __init__(self) -> None:
        self.home = str(Path.home())
        users = set()
        for fn in (getpass.getuser, lambda: Path.home().name):
            try:
                v = fn()
                if v:
                    users.add(str(v))
            except Exception:
                pass
        try:
            import pwd
            pw = pwd.getpwuid(os.getuid())
            users.add(pw.pw_name)
            if pw.pw_gecos:
                users.add(pw.pw_gecos.split(",")[0])
        except Exception:
            pass
        hosts = set()
        try:
            host = socket.gethostname()
            hosts.add(host)
            hosts.add(host.split(".")[0])
        except Exception:
            pass
        users.discard("")
        hosts.discard("")
        self.users = sorted(users, key=len, reverse=True)
        self.hosts = sorted(hosts, key=len, reverse=True)

    def text(self, value: str) -> str:
        s = value
        if self.home and self.home != "/":
            s = s.replace(self.home, "~")
            s = s.replace(quote(self.home, safe=""), "~")
            s = s.replace(self.home.replace("/", "\\/"), "~")
        s = re.sub(r"""(?i)(/(?:Users|home)/)[^/\s\\"'<>:]+""", r"\1<user>", s)
        s = re.sub(r"""(?i)(%2F(?:Users|home)%2F)[^%\s&"']+""", r"\1<user>", s)
        s = re.sub(r"""(?i)([A-Z]:\\Users\\)[^\\\s"']+""", lambda m: m.group(1) + "<user>", s)
        s = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<email>", s)
        s = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1<redacted>", s)
        s = re.sub(
            r"""(?ix)(["']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|passwd|secret|authorization)["']?\s*[:=]\s*)"""
            r"""("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s,;}]+)""",
            lambda m: m.group(1) + '"<redacted>"', s)
        for values, replacement in ((self.hosts, "<host>"), (self.users, "<user>")):
            for v in values:
                pattern = re.escape(v)
                if len(v) <= 2:
                    pattern = r"(?<!\w)" + pattern + r"(?!\w)"
                s = re.sub(pattern, replacement, s, flags=re.I)
        return s

    def data(self, value: Any) -> Any:
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                key = self.text(str(k))
                if re.fullmatch(r"(?i)api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|passwd|secret|authorization", str(k)):
                    out[key] = "<redacted>"
                else:
                    out[key] = self.data(v)
            return out
        if isinstance(value, (list, tuple, set)):
            return [self.data(v) for v in value]
        if isinstance(value, str):
            return self.text(value)
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self.text(str(value))


def logic_app() -> Path | None:
    for base in (Path("/Applications"), Path.home() / "Applications"):
        for name in ("Logic Pro.app", "Logic Pro X.app"):
            p = base / name
            if p.is_dir():
                return p
    return None


def versions() -> dict[str, Any]:
    packages = {}
    for name in ("logic-studio-mcp", "mcp", "python-rtmidi", "numpy", "scipy",
                 "pyobjc-framework-ApplicationServices", "pyobjc-framework-Cocoa", "pyobjc-framework-Quartz"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    logic = None
    app = logic_app()
    if app:
        try:
            info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
            logic = {"version": info.get("CFBundleShortVersionString"), "build": info.get("CFBundleVersion")}
        except Exception:
            logic = {"version": None}
    language = None
    try:
        from .locale_strings import detection_info
        language = detection_info()
    except Exception:
        pass
    return {"packages": packages, "python": platform.python_version(), "platform": platform.system(),
            "platform_release": platform.release(), "macos": platform.mac_ver()[0] or None,
            "machine": platform.machine(), "logic_pro": logic, "logic_language": language}


def tool_registry() -> list[dict[str, Any]]:
    import inspect
    out = []
    server = _runtime.mcp
    if server is not None:
        for name, tool in sorted(server._tool_manager._tools.items()):
            fn = getattr(tool, "fn", None)
            doc = getattr(tool, "description", None) or (inspect.getdoc(fn) if fn else "") or ""
            try:
                sig = str(inspect.signature(fn)) if fn else ""
            except (TypeError, ValueError):
                sig = ""
            out.append({"name": name, "signature": sig, "description": doc,
                        "live_verified": "not yet live-verified" not in doc.lower()})
        return out
    import ast
    root = Path(__file__).parent
    tree = ast.parse((root / "server.py").read_text(encoding="utf-8"))
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "tool"
                for d in n.decorator_list):
            doc = ast.get_docstring(n) or ""
            out.append({"name": n.name, "signature": "(" + ast.unparse(n.args) + ")", "description": doc,
                        "live_verified": "not yet live-verified" not in doc.lower()})
    return out


def diagnostics() -> dict[str, Any]:
    """Use the setup doctor when installed; otherwise run basic read-only checks."""
    try:
        spec = importlib.util.find_spec(__package__ + ".doctor")
    except (ImportError, ValueError):
        spec = None
    if spec is not None:
        try:
            mod = importlib.import_module(__package__ + ".doctor")
            for name in ("doctor", "run_doctor", "run_checks"):
                fn = getattr(mod, name, None)
                if callable(fn):
                    return {"source": "doctor", "report": fn()}
        except Exception as exc:
            doctor_error = str(exc)
        else:
            doctor_error = "Doctor module has no supported entry point"
    else:
        doctor_error = None

    checks = []

    def add(cid: str, status: str, detail: str) -> None:
        checks.append({"id": cid, "status": status, "detail": detail})

    add("platform", "pass" if sys.platform == "darwin" else "fail", platform.system())
    add("python", "pass" if sys.version_info >= (3, 11) else "fail", platform.python_version())
    add("logic.installed", "pass" if logic_app() else "fail", "Logic Pro application")
    for module in ("mcp", "rtmidi", "numpy", "scipy") + (("AppKit", "ApplicationServices", "Quartz") if sys.platform == "darwin" else ()):
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        add("dependency." + module, "pass" if found else "fail", module)
    if sys.platform == "darwin":
        try:
            import ApplicationServices as AS
            ok = bool(AS.AXIsProcessTrusted())
            add("permissions.accessibility", "pass" if ok else "fail", "Accessibility permission")
        except Exception as exc:
            add("permissions.accessibility", "skipped", str(exc))
        try:
            import Quartz
            preflight = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
            if preflight is None:
                add("permissions.screen_recording", "skipped", "Check unavailable")
            else:
                add("permissions.screen_recording", "pass" if preflight() else "warn", "Screen Recording permission")
        except Exception as exc:
            add("permissions.screen_recording", "skipped", str(exc))
        try:
            import AppKit
            from .logic_app import find_running_logic_app
            _a = find_running_logic_app()
            apps = [_a] if _a is not None else []
            add("logic.running", "pass" if apps else "warn", "Logic Pro process")
        except Exception as exc:
            add("logic.running", "skipped", str(exc))
    config = Path.home() / ".config" / "logic-studio-mcp"
    configured = [p.name for p in (config / "config.toml", config / "config.json") if p.is_file()]
    add("config", "pass", "Found " + ", ".join(configured) if configured else "No local configuration; defaults are used")
    add("audio.decoder", "pass" if shutil.which("ffmpeg") or Path("/usr/bin/afconvert").exists() else "warn",
        "Decoder for compressed audio")
    data = Path(__file__).with_name("fader_db.json")
    add("package.fader_table", "pass" if data.is_file() else "fail", "Packaged fader calibration table")
    out: dict[str, Any] = {"source": "basic", "checks": checks}
    if doctor_error:
        out["doctor_error"] = doctor_error
    return out


def _tail(path: Path, limit: int = MAX_TAIL) -> str:
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - limit))
        data = f.read(limit)
    text = data.decode("utf-8", errors="replace")
    if size > limit and "\n" in text:
        text = text.split("\n", 1)[1]
    return text


def _log_files() -> list[Path]:
    home = Path.home()
    dirs = [store.state_dir() / "logs", home / "Library" / "Logs" / "logic-studio-mcp"]
    files: list[Path] = []
    for d in dirs:
        if d.is_dir():
            for p in d.iterdir():
                if p.is_file() and not p.is_symlink() and (
                        p.suffix in (".log", ".jsonl", ".txt") or re.search(r"\.(?:log|jsonl)\.\d+$", p.name)):
                    files.append(p)
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[:10]


def _log_redact_jsonl(red: "Redactor", text: str) -> str:
    """Redact each JSON Lines record again while keeping the lines valid JSON."""
    from . import log as _log

    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except ValueError:
            out.append(json.dumps({"message": red.text(_log.redact_text(line))}, ensure_ascii=False))
            continue
        out.append(json.dumps(red.data(_log.redact(data, max_str=8000, max_items=100, max_depth=10,
                                                   _budget=[5000])), ensure_ascii=False))
    return "\n".join(out) + ("\n" if out else "")


def support_bundle(output_path: str | None = None, confirm: bool = True,
                   include_crash_reports: bool = False) -> dict[str, Any]:
    out = (Path(output_path).expanduser() if output_path else
           store.state_dir() / "support" / f"logic-studio-mcp-support-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}.zip")
    if not out.is_absolute():
        raise ValueError("output_path must be absolute")
    if out.suffix.lower() != ".zip":
        raise ValueError("output_path must end in .zip")
    if out.exists() or out.is_symlink():
        raise FileExistsError(f"Refusing to overwrite {out}")
    if not confirm:
        return {"ok": True, "dry_run": True, "path": str(out),
                "contents": ["versions", "tool registry", "diagnostics", "recent logs", "recent tool traces"],
                "redacted": True, "uploaded": False, "live_verified": LIVE_VERIFIED}

    red = Redactor()
    contents: dict[str, str] = {}

    def put_json(name: str, value: Any) -> None:
        contents[name] = json.dumps(red.data(value), indent=2, ensure_ascii=False, default=str) + "\n"

    put_json("versions.json", versions())
    put_json("tools.json", tool_registry())
    try:
        put_json("diagnostics.json", diagnostics())
    except Exception as exc:
        put_json("diagnostics.json", {"error": str(exc)})
    put_json("traces.json", list(getattr(_runtime, "traces", [])))
    handler = getattr(_runtime, "recent_logs", None)
    contents["logs/recent.log"] = red.text("\n".join(list(handler.records)) + "\n") if handler else ""
    put_json("reload.json", {"reload_count": _runtime.reload_count, "last_result": _runtime.last_result})
    from . import log as _log

    structured: list[Path] = []
    try:
        structured = _log.log_files()
    except Exception:
        pass
    for p in structured:
        try:
            contents[f"logs/structured/{p.name}"] = _log_redact_jsonl(red, _tail(p))
        except OSError:
            continue
    try:
        latest = Path("~/lsm-verify-runs/latest").expanduser() / "run.log"
        if os.environ.get("LOGIC_MCP_VERIFY_RUNS_DIR"):
            latest = Path(os.environ["LOGIC_MCP_VERIFY_RUNS_DIR"]).expanduser() / "latest" / "run.log"
        elif _log._testing():
            latest = _log.log_directory() / ".no-test-verifier" / "run.log"
        if latest.is_file():
            contents["logs/verify-latest-run.log"] = red.text(_log.redact_text(_tail(latest)))
            progress = latest.with_name("progress.json")
            if progress.is_file():
                put_json("logs/verify-latest-progress.json", _log.redact(json.loads(progress.read_text(encoding="utf-8"))))
    except Exception:
        pass
    for i, p in enumerate(_log_files(), 1):
        if p in structured:
            continue
        try:
            contents[f"logs/{i:02d}-{red.text(p.name).replace('/', '_')}"] = red.text(_tail(p))
        except OSError:
            continue

    if include_crash_reports:
        crash_dir = Path.home() / "Library" / "Logs" / "DiagnosticReports"
        if crash_dir.is_dir():
            reports = [p for p in crash_dir.iterdir() if p.is_file() and not p.is_symlink()
                       and p.name.lower().startswith(("logic pro", "logic-studio-mcp"))]
            reports.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for i, p in enumerate(reports[:3], 1):
                try:
                    contents[f"crash-reports/{i:02d}{p.suffix}"] = red.text(_tail(p))
                except OSError:
                    continue

    # Include only aggregate export/cleanup status, not session names or audio.
    plans = []
    pdir = store.state_dir() / "plans"
    if pdir.is_dir():
        recent = sorted(pdir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]
        for p in recent:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                plans.append({"kind": p.name.split("-", 1)[0], "status": d.get("status"),
                              "items": [x.get("status") for x in (d.get("files") or d.get("fixes") or [])]})
            except Exception:
                continue
    put_json("plans-summary.json", plans)
    manifest = {"schema": 1, "created": time.time(), "redacted": True, "uploaded": False,
                "files": {name: hashlib.sha256(text.encode("utf-8")).hexdigest() for name, text in contents.items()}}
    contents["manifest.json"] = json.dumps(manifest, indent=2) + "\n"

    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as raw:
            with zipfile.ZipFile(raw, "w", compression=zipfile.ZIP_DEFLATED) as z:
                for name, text in contents.items():
                    z.writestr(name, text)
        with zipfile.ZipFile(out) as z:
            if z.testzip() is not None:
                raise RuntimeError("Support bundle verification failed")
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    return {"ok": True, "dry_run": False, "path": str(out), "files": sorted(contents),
            "size": out.stat().st_size, "redacted": True, "uploaded": False, "verified": True,
            "note": "Review the bundle before sharing it. Track or project names mentioned in logs may remain.",
            "live_verified": LIVE_VERIFIED}
