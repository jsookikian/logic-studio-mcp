"""Structured, redacted logging and per-call tracing for the server and the live verifier."""
from __future__ import annotations

import collections
import contextvars
import functools
import inspect
import itertools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from urllib.parse import quote, unquote

from . import _runtime

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

REDACTED = "<redacted>"
LOGGER_NAME = "logic_studio_mcp"
logger = logging.getLogger(LOGGER_NAME + ".calls")

TRACE = 5
logging.addLevelName(TRACE, "TRACE")

LEVELS = {
    "TRACE": TRACE,"DEBUG": 10, "INFO": 20, "WARNING": 30, "WARN": 30, "ERROR": 40, "CRITICAL": 50,
          "OFF": 100, "ALL": 0}


class Call:
    __slots__ = ("id", "tool", "parent", "started", "routes", "route", "fallbacks", "retries",
                 "timeouts", "case", "diagnostics", "active")

    def __init__(self, tool: str, parent: "Call | None", case: str | None) -> None:
        self.id = str(uuid.uuid4())
        self.tool = tool
        self.parent = parent.id if parent is not None else None
        self.started = time.perf_counter()
        self.routes: dict[str, int] = {}
        self.route: str | None = None
        self.fallbacks: list[dict[str, Any]] = []
        self.retries = 0
        self.timeouts: list[str] = []
        self.case = case
        self.diagnostics: dict[str, Any] | None = None
        self.active = True


def _make_state() -> SimpleNamespace:
    return SimpleNamespace(
        lock=threading.RLock(),
        call=contextvars.ContextVar("logic_mcp_call", default=None),
        case=contextvars.ContextVar("logic_mcp_case", default=None),
        active={},
        configured=False,
        config={},
        handlers=[],
        debug=False,
        trace=False,
        enabled=True,
        level=logging.INFO,
        verifier=None,
        temp_dir=None,
        diag_thread=None,
        home="",
        home_variants=(),
        overrides={},
    )


S: Any = getattr(_runtime, "logging_state", None)
if S is None:
    S = _make_state()
    setattr(_runtime, "logging_state", S)


def _reraise_if_critical(exc: BaseException) -> None:
    """Never swallow a verifier timeout or interpreter shutdown inside a logging guard."""
    if isinstance(exc, (KeyboardInterrupt, SystemExit)) or type(exc).__name__ == "_CaseTimeout":
        raise exc


# --------------------------------------------------------------------------
# Redaction
# --------------------------------------------------------------------------

_SECRET_KEY = re.compile(
    r"(?i)(?:api[_\- ]?key|access[_\- ]?key|secret|token|password|passwd|passphrase|authorization|"
    r"private[_\- ]?key|client[_\- ]?key|credential|cookie|bearer)"
)
_USER_HOME = re.compile(r"""(?i)(?:/(?:System/Volumes/Data/)?Users|/home)/[^/\s\\"'<>:,;)\]}]+""")
_WIN_HOME = re.compile(r"""(?i)[A-Z]:\\+Users\\+[^\\\s"']+""")
_ENC_HOME = re.compile(r"(?i)%2F(?:Users|home)%2F[^%\s&\"'/]+")
_TEXT_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), REDACTED),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{4,}"), r"\1 <redacted>"),
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1<redacted>@"),
    (re.compile(
        r"""(?ix)((?:api[_\-]?key|access[_\-]?key|access[_\-]?token|refresh[_\-]?token|auth[_\-]?token|token|"""
        r"""password|passwd|passphrase|secret|client[_\-]?secret|authorization|cookie)["']?\s*[:=]\s*)"""
        r"""("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s,;&}\]]+)"""), r"\1<redacted>"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_\-]{16,}|AKIA[A-Z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b"), REDACTED),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<email>"),
]


def _set_home(home: str) -> None:
    S.home = home
    S.home_variants = (home, quote(home, safe=""), home.replace("/", "\\/")) if home and home != "/" else ()


def is_secret_key(key: Any) -> bool:
    return bool(_SECRET_KEY.search(str(key)))


def redact_text(value: str) -> str:
    s = value
    for v in S.home_variants:
        if v in s:
            s = s.replace(v, "~")
    home = os.environ.get("HOME", "")
    if home and home != "/" and home != S.home and home in s:
        s = s.replace(home, "~")
    if "/" in s:
        s = _USER_HOME.sub("~", s)
    if "\\" in s:
        s = _WIN_HOME.sub("~", s)
    if "%" in s:
        s = _ENC_HOME.sub("~", s)
    for pattern, repl in _TEXT_PATTERNS:
        s = pattern.sub(repl, s)
    return s


def redact(value: Any, *, max_str: int = 500, max_items: int = 30, max_depth: int = 5,
           _depth: int = 0, _budget: list[int] | None = None) -> Any:
    """Return a bounded, JSON-safe, redacted copy."""
    budget = _budget if _budget is not None else [200]

    def rec(v: Any, d: int) -> Any:
        return redact(v, max_str=max_str, max_items=max_items, max_depth=max_depth,
                      _depth=d, _budget=budget)

    budget[0] -= 1
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else str(value)
    if budget[0] < 0:
        return "<truncated>"
    if isinstance(value, (str, Path)):
        original = str(value)
        s = redact_text(original[:8192])
        if len(s) > max_str:
            return s[:max_str] + f"...<{len(original) - max_str} more chars>"
        return s
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(value)} bytes>"
    if _depth >= max_depth:
        return f"<{type(value).__name__}>"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in itertools.islice(value.items(), max_items):
            key = redact_text(str(k))[:120]
            out[key] = REDACTED if is_secret_key(k) and v is not None else rec(v, _depth + 1)
        if len(value) > max_items:
            out["<truncated>"] = f"{len(value) - max_items} more items"
        return out
    if isinstance(value, (list, tuple, set, frozenset, collections.deque)):
        out_l: list[Any] = []
        skip = False
        for item in itertools.islice(value, max_items):
            if skip:
                out_l.append(REDACTED)
                skip = False
                continue
            out_l.append(rec(item, _depth + 1))
            if isinstance(item, str) and item.startswith("-") and "=" not in item and is_secret_key(item):
                skip = True
            if budget[0] < 0:
                break
        if len(value) > len(out_l):
            out_l.append(f"<{len(value) - len(out_l)} more items>")
        return out_l
    cls = type(value)
    if cls.__module__.startswith("mcp."):
        return f"<{cls.__name__}>"
    try:
        return rec(str(value), _depth + 1)
    except BaseException as exc:
        _reraise_if_critical(exc)
        return f"<{cls.__name__}>"


def summary(value: Any, limit: int = 800) -> Any:
    """Compact redacted summary of a verified before/after value."""
    if value is None:
        return None
    data = redact(value, max_str=200, max_items=12, max_depth=3, _budget=[60])
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return data
    return {"truncated": True, "summary": text[:limit] + "..."}


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

def _testing() -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("LOGIC_MCP_TEST_LOG_ISOLATION"):
        return True
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    if spec is not None and getattr(spec, "name", "") in ("unittest.__main__", "pytest", "pytest.__main__"):
        return True
    argv0 = os.path.basename(sys.argv[0]) if sys.argv else ""
    return argv0 in ("pytest", "py.test")


def parse_level(value: Any, default: int = logging.INFO) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        return LEVELS.get(value.strip().upper(), default)
    return default


def _bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _read_config() -> dict[str, Any]:
    base = Path(os.environ.get("LOGIC_MCP_CONFIG_DIR", "~/.config/logic-studio-mcp")).expanduser()
    try:
        p = base / "config.toml"
        if p.is_file():
            data = tomllib.loads(p.read_text(encoding="utf-8"))
        else:
            p = base / "config.json"
            data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _positive(value: Any, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return default


def load_config() -> dict[str, Any]:
    root = _read_config()
    raw = root.get("logging")
    cfg = dict(raw) if isinstance(raw, dict) else {}
    env = os.environ
    raw_level = env.get("LOGIC_MCP_LOG_LEVEL") or cfg.get("level") or root.get("log_level") or "INFO"
    level = parse_level(raw_level)
    if env.get("LOGIC_MCP_STDERR_LOG_LEVEL"):
        stderr = parse_level(env["LOGIC_MCP_STDERR_LOG_LEVEL"], level)
    elif env.get("LOGIC_MCP_LOG_LEVEL"):
        stderr = level
    elif "stderr_level" in cfg:
        stderr = parse_level(cfg["stderr_level"], level)
    else:
        # A DEBUG file log does not flood stderr unless stderr is explicitly set to DEBUG.
        stderr = max(level, logging.INFO) if level <= logging.INFO else level

    testing = _testing()
    # Keep unit-test output readable; explicit settings still apply.
    if testing and not env.get("LOGIC_MCP_LOG_LEVEL") and not env.get("LOGIC_MCP_STDERR_LOG_LEVEL") and "stderr_level" not in cfg and "level" not in cfg:
        stderr = 100
    directory = env.get("LOGIC_MCP_LOG_DIR") or cfg.get("directory")
    if not directory and testing:
        if S.temp_dir is None:
            S.temp_dir = tempfile.mkdtemp(prefix="logic-mcp-test-logs-")
            import atexit
            atexit.register(shutil.rmtree, S.temp_dir, True)
        directory = S.temp_dir
    path = Path(directory).expanduser() if directory else Path.home() / "Library" / "Logs" / "logic-studio-mcp"
    out: dict[str, Any] = {
        "level": level,
        "stderr_level": stderr,
        "directory": path,
        "max_bytes": _positive(cfg.get("max_bytes", 10 * 1024 * 1024), 10 * 1024 * 1024),
        "backup_count": _positive(cfg.get("backup_count", 5), 5, 0),
        "screenshot_on_failure": _bool(env.get("LOGIC_MCP_SCREENSHOT_ON_FAILURE"),
                                       _bool(cfg.get("screenshot_on_failure"), False)),
        "capture_logic_state": _bool(cfg.get("capture_logic_state"), not testing),
        "max_screenshots": _positive(cfg.get("max_screenshots", 20), 20),
        "invalid_level": raw_level if isinstance(raw_level, str) and raw_level.strip().upper() not in LEVELS else None,
    }
    out.update(S.overrides)
    return out


# --------------------------------------------------------------------------
# Context
# --------------------------------------------------------------------------

def current_call() -> Call | None:
    c = S.call.get()
    if c is not None and c.active:
        return c
    return None


def _effective_call() -> tuple[Call | None, bool]:
    c = S.call.get()
    if c is not None:
        return c, False
    # Helper threads and MIDI/OSC callbacks start without the caller's context.
    # Correlate them only when exactly one top-level call is active.
    active = S.active
    if len(active) == 1:
        try:
            return next(iter(active.values())), True
        except (StopIteration, RuntimeError):
            return None, False
    return None, False


def run_in_context(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a callback so a new thread runs it in a copy of the current logging context."""
    ctx = contextvars.copy_context()

    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        return ctx.copy().run(fn, *args, **kwargs)

    return run


# --------------------------------------------------------------------------
# Handlers
# --------------------------------------------------------------------------

def _now_iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if ts is None else ts).astimezone().isoformat(timespec="milliseconds")


def _record_data(record: logging.LogRecord) -> dict[str, Any]:
    cached = getattr(record, "_logic_data", None)
    if cached is not None:
        return cached
    c, inferred = _effective_call()
    case = S.case.get()
    if case is None and c is not None:
        case = c.case
    data: dict[str, Any] = {
        "ts": _now_iso(record.created),
        "level": record.levelname,
        "logger": record.name,
        "event": getattr(record, "logic_event", "log"),
        "message": redact_text(record.getMessage()),
        "pid": record.process,
        "thread": record.threadName,
        "call_id": c.id if c is not None else None,
    }
    if c is not None:
        data["tool"] = c.tool
        if c.parent:
            data["parent_call_id"] = c.parent
        if inferred:
            data["context_inferred"] = True
    if case is not None:
        data["case_id"] = case
    fields = getattr(record, "logic_fields", None)
    if fields:
        data.update(fields)
    if record.exc_info:
        typ, exc, tb = record.exc_info
        data.setdefault("error_type", typ.__name__ if typ else None)
        if S.debug:
            data["traceback"] = redact_text("".join(traceback.format_exception(typ, exc, tb)))[-6000:]
    record._logic_data = data  # type: ignore[attr-defined]
    return data


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(_record_data(record), ensure_ascii=False, separators=(",", ":"), default=str)


class TextFormatter(logging.Formatter):
    def __init__(self, full_ids: bool = False) -> None:
        super().__init__()
        self.full_ids = full_ids

    def format(self, record: logging.LogRecord) -> str:
        d = _record_data(record)
        tags = ""
        if d.get("case_id"):
            tags += f" [case={d['case_id']}]"
        if d.get("call_id"):
            tags += f" [call={d['call_id'] if self.full_ids else d['call_id'][:8]}]"
        line = f"{d['ts']} {d['level']}{tags} {d['message']}"
        extra = getattr(record, "logic_fields", None)
        if extra and d["event"] not in ("verify.progress", "verify.summary"):
            hidden = ("tool", "status", "duration_ms")
            if d["event"] == "tool.end" and not self.full_ids:
                hidden += ("args", "routes")
            shown = {k: v for k, v in extra.items()
                     if v not in (None, [], {}, "") and k not in hidden}
            if shown:
                line += " " + json.dumps(shown, ensure_ascii=False, separators=(",", ":"), default=str)
        return line


class _FileLock:
    def __init__(self, handler: Any) -> None:
        self.h = handler

    def __enter__(self) -> None:
        if fcntl is not None:
            if self.h.lock_fd is None or self.h.lock_pid != os.getpid():
                self.h._open_lock()
            fcntl.flock(self.h.lock_fd, fcntl.LOCK_EX)

    def __exit__(self, *args: Any) -> None:
        if fcntl is not None and self.h.lock_fd is not None:
            fcntl.flock(self.h.lock_fd, fcntl.LOCK_UN)


class RotatingJSONHandler(logging.Handler):
    """Size-rotated log writer, safe across threads and processes (server and verifier workers)."""

    _logic_handler = True

    def __init__(self, path: Path, max_bytes: int = 10 * 1024 * 1024, backup_count: int = 5,
                 level: int = logging.INFO, formatter: logging.Formatter | None = None) -> None:
        super().__init__(level=level)
        self.path = Path(path)
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self.lock_fd: int | None = None
        self.lock_pid: int | None = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.setFormatter(formatter or JsonFormatter())

    def _open_lock(self) -> None:
        if self.lock_fd is not None:
            try:
                os.close(self.lock_fd)
            except OSError:
                pass
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_fd = os.open(str(self.path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.lock_pid = os.getpid()

    def _rotate(self) -> None:
        base = str(self.path)
        if self.backup_count <= 0:
            try:
                os.unlink(base)
            except FileNotFoundError:
                pass
            return
        for i in range(self.backup_count, 0, -1):
            src = base if i == 1 else f"{base}.{i - 1}"
            dst = f"{base}.{i}"
            if os.path.exists(src):
                os.replace(src, dst)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            payload = (self.format(record) + "\n").encode("utf-8", errors="replace")
            with _FileLock(self):
                try:
                    size = os.stat(self.path).st_size
                except FileNotFoundError:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    size = 0
                if size and size + len(payload) > self.max_bytes:
                    self._rotate()
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                try:
                    view = memoryview(payload)
                    while view:
                        n = os.write(fd, view)
                        view = view[n:]
                finally:
                    os.close(fd)
        except BaseException as exc:
            _reraise_if_critical(exc)
            # logging.Handler.handleError can print the unredacted original record.
            try:
                sys.stderr.write(f"logic-studio-mcp: could not write log: {type(exc).__name__}\n")
            except Exception:
                pass

    def close(self) -> None:
        self.acquire()
        try:
            if self.lock_fd is not None:
                try:
                    os.close(self.lock_fd)
                except OSError:
                    pass
                self.lock_fd = None
        finally:
            self.release()
        super().close()


class StderrHandler(logging.Handler):
    _logic_handler = True

    def __init__(self, level: int) -> None:
        super().__init__(level=level)
        self.setFormatter(TextFormatter())

    def emit(self, record: logging.LogRecord) -> None:
        try:
            stream = sys.stderr
            if stream is not None:
                stream.write(self.format(record) + "\n")
                stream.flush()
        except BaseException as exc:
            _reraise_if_critical(exc)


class RedactFilter(logging.Filter):
    _logic_filter = True

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            clean = redact_text(msg)
            if clean != msg:
                record.msg = clean
                record.args = ()
        except BaseException as exc:
            _reraise_if_critical(exc)
        return True


def configure(*, force: bool = False, **overrides: Any) -> dict[str, Any]:
    """Install logging handlers. Idempotent; force=True re-reads the configuration."""
    if S.configured and not force and not overrides:
        return S.config
    with S.lock:
        if overrides:
            S.overrides.update(overrides)
        _set_home(str(Path.home()))
        cfg = load_config()
        root = logging.getLogger(LOGGER_NAME)
        vhandler = S.verifier.handler if S.verifier is not None else None
        for h in list(root.handlers):
            if getattr(h, "_logic_handler", False):
                root.removeHandler(h)
                if h is not vhandler:
                    h.close()
        handlers: list[logging.Handler] = []
        error = None
        cfg["level"] = parse_level(cfg["level"])
        cfg["stderr_level"] = parse_level(cfg["stderr_level"])
        if cfg["level"] < 100:
            try:
                handlers.append(RotatingJSONHandler(Path(cfg["directory"]) / "server.jsonl",
                                                    cfg["max_bytes"], cfg["backup_count"], cfg["level"]))
            except OSError as exc:
                error = exc
        if cfg["stderr_level"] < 100:
            handlers.append(StderrHandler(cfg["stderr_level"]))
        if vhandler is not None:
            vhandler.setLevel(cfg["level"])
            handlers.append(vhandler)
        for h in handlers:
            root.addHandler(h)
        S.handlers = handlers
        effective = min((h.level for h in handlers), default=100)
        root.setLevel(effective)
        # Avoid duplicate output through the MCP library's root handler.
        root.propagate = False
        S.debug = effective <= logging.DEBUG
        S.trace = effective <= TRACE
        S.level = effective
        S.enabled = effective < 100
        S.config = cfg
        S.configured = True

        recent = getattr(_runtime, "recent_logs", None)
        if recent is not None:
            for f in list(recent.filters):
                if getattr(f, "_logic_filter", False):
                    recent.removeFilter(f)
            recent.addFilter(RedactFilter())
        if error is not None:
            logger.warning("File logging unavailable: %s", redact_text(str(error)))
        if cfg.get("invalid_level"):
            logger.warning("Unknown log level %r; using INFO", cfg["invalid_level"])
        return cfg


def shutdown() -> None:
    with S.lock:
        root = logging.getLogger(LOGGER_NAME)
        for h in list(root.handlers):
            if getattr(h, "_logic_handler", False):
                root.removeHandler(h)
                h.close()
        S.handlers = []
        S.configured = False
        S.debug = False


def emit(level: int, event: str, message: str, **fields: Any) -> None:
    try:
        if not S.configured:
            configure()
        if not logger.isEnabledFor(level):
            return
        logger.log(level, message, extra={"logic_event": event, "logic_fields": fields})
    except BaseException as exc:
        _reraise_if_critical(exc)


# --------------------------------------------------------------------------
# Low-level tracing
# --------------------------------------------------------------------------

def _normalize_route(route: str) -> str:
    if route.startswith("ax") or route in ("quartz_click", "click"):
        return "ax"
    return route


def note_timeout(name: str) -> None:
    c, _ = _effective_call()
    if c is not None and len(c.timeouts) < 50:
        c.timeouts.append(name)


def note_fallback(operation: str, source: str, target: str | None, status: str = "", detail: str = "") -> None:
    c, _ = _effective_call()
    if c is not None and len(c.fallbacks) < 30:
        item = {"operation": operation, "from": source, "to": target}
        if status:
            item["status"] = status
        if detail:
            item["detail"] = redact_text(str(detail))[:200]
        c.fallbacks.append(item)
    if S.configured and S.enabled and S.level <= logging.INFO:
        emit(logging.INFO, "route.fallback", f"{operation}: fallback {source} -> {target or 'none'}",
             operation=operation, from_route=source, to_route=target)


def note_retry() -> None:
    c, _ = _effective_call()
    if c is not None:
        c.retries += 1


def route_attempt(operation: str, attempted: list[dict[str, Any]], route: str, result: Any) -> None:
    """Record one router attempt after the route handler returns."""
    try:
        c, _ = _effective_call()
        r = _normalize_route(route)
        if c is not None:
            c.routes.setdefault(r, 0)
            c.route = r
        if attempted:
            prev = attempted[-1]
            note_fallback(operation, prev.get("route", ""), route, prev.get("status", ""), prev.get("detail", ""))
        if S.debug:
            emit(logging.DEBUG, "route", f"route {operation}: {route} -> {getattr(result, 'status', '')}",
                 route=r, operation=operation, route_status=getattr(result, "status", None),
                 sent=getattr(result, "sent", None))
    except BaseException as exc:
        _reraise_if_critical(exc)



def decision(
    step: str,
    message: str,
    *,
    route: str | None = None,
    chosen: str | None = None,
    reason: str | None = None,
    fallback_from: str | None = None,
    candidates: list[dict[str, Any]] | None = None,
    action: str | None = None,
    ax_error: int | str | None = None,
    expected: Any = None,
    observed: Any = None,
    **extra: Any,
) -> None:
    """Emit a semantic decision-point log at DEBUG (route, fallback, top-5 candidates, action+AX err, expected vs observed)."""
    fields: dict[str, Any] = {"step": step}
    if route is not None:
        fields["route"] = _normalize_route(route)
    if chosen is not None:
        fields["chosen"] = chosen
    if reason is not None:
        fields["reason"] = reason
    if fallback_from is not None:
        fields["fallback_from"] = fallback_from
    if candidates is not None:
        fields["candidates_count"] = len(candidates)
        fields["candidates"] = candidates[:5]
    if action is not None:
        fields["action"] = action
    if ax_error is not None:
        fields["ax_error"] = ax_error
    if expected is not None:
        fields["expected"] = expected
    if observed is not None:
        fields["observed"] = observed
    fields.update(extra)
    emit(logging.INFO, "decision", message, **fields)

def _is_timeout(exc: BaseException) -> bool:
    return isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or "timeout" in type(exc).__name__.lower()


def _detail_value(v: Any) -> Any:
    if isinstance(v, (bytes, bytearray)):
        return bytes(v[:32]).hex()
    return summary(v, 300)


def traced(route: str, label: str | None = None, *, args: tuple[int, ...] = (),
           method: bool = False, feedback: bool = False, none_timeout: bool = False,
           preferred: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Trace a low-level helper.

    At INFO this only counts the route for the current call. Arguments and results are
    formatted solely when DEBUG is enabled. 'args' are positional indexes after 'self'
    when 'method' is true.
    """
    normalized = _normalize_route(route)
    offset = 1 if method else 0

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        name = label or fn.__name__

        @functools.wraps(fn)
        def wrapper(*a: Any, **kw: Any) -> Any:
            c = S.call.get()
            if c is None and S.active:
                c, _ = _effective_call()
            if c is not None and not feedback:
                c.routes[normalized] = c.routes.get(normalized, 0) + 1
                if preferred:
                    c.route = normalized
            if not S.debug:
                if none_timeout and c is not None:
                    result = fn(*a, **kw)
                    if result is None:
                        note_timeout(name)
                    return result
                return fn(*a, **kw)

            t0 = time.perf_counter()
            error: BaseException | None = None
            result = None
            try:
                result = fn(*a, **kw)
                return result
            except BaseException as exc:
                error = exc
                if _is_timeout(exc):
                    note_timeout(name)
                raise
            finally:
                try:
                    if none_timeout and error is None and result is None:
                        note_timeout(name)
                    duration = round((time.perf_counter() - t0) * 1000, 3)
                    fields: dict[str, Any] = {"route": normalized, "step": name, "duration_ms": duration}
                    if args:
                        details = []
                        for i in args:
                            j = i + offset
                            if j < len(a):
                                v = a[j]
                                if name == "mcu.feedback" and isinstance(v, tuple) and v:
                                    v = bytes(v[0])
                                details.append(_detail_value(v))
                        fields["details"] = details
                    if error is not None:
                        fields["error_type"] = type(error).__name__
                        fields["error"] = redact_text(str(error))[:300]
                    elif isinstance(result, (bool, int, float)) or result is None:
                        fields["result"] = result
                    elif name == "osc.wait_for_echo":
                        fields["result"] = _detail_value(getattr(result, "arguments", None))
                    emit(logging.DEBUG, "step", f"{name} {duration:.2f}ms", **fields)
                except BaseException as inner:
                    _reraise_if_critical(inner)

        return wrapper

    return deco


def _ax_debug(name: str, t0: float, result: Any) -> None:
    try:
        duration = round((time.perf_counter() - t0) * 1000, 3)
        emit(TRACE, "step", f"ax.read {name} {duration:.2f}ms", route="ax", step="ax.read",
             attribute=str(name), duration_ms=duration, found=result is not None)
    except BaseException as exc:
        _reraise_if_critical(exc)


def ax_read(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Fast trace for the frequent AX attribute readers."""
    params = list(inspect.signature(fn).parameters)

    if params and params[0] == "self":
        @functools.wraps(fn)
        def method_wrapper(self: Any, el: Any, name: str) -> Any:
            c = S.call.get()
            if c is not None:
                c.routes["ax"] = c.routes.get("ax", 0) + 1
            if not S.trace:
                return fn(self, el, name)
            t0 = time.perf_counter()
            result = fn(self, el, name)
            _ax_debug(name, t0, result)
            return result
        return method_wrapper

    @functools.wraps(fn)
    def wrapper(el: Any, name: str) -> Any:
        c = S.call.get()
        if c is not None:
            c.routes["ax"] = c.routes.get("ax", 0) + 1
        if not S.trace:
            return fn(el, name)
        t0 = time.perf_counter()
        result = fn(el, name)
        _ax_debug(name, t0, result)
        return result

    return wrapper


def debug_feedback(step: str, route: str, detail: Any) -> None:
    """Log incoming feedback; callers check S.debug first."""
    try:
        emit(logging.DEBUG, "step", step, route=route, step=step, details=_detail_value(detail))
    except BaseException as exc:
        _reraise_if_critical(exc)


_original_subprocess_run = subprocess.run


def subprocess_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
    """Drop-in wrapper around subprocess.run that records timing, exit status and timeouts."""
    if not S.configured or not S.enabled:
        return subprocess.run(cmd, *args, **kwargs)
    t0 = time.perf_counter()
    try:
        cp = subprocess.run(cmd, *args, **kwargs)
    except BaseException as exc:
        try:
            timed_out = _is_timeout(exc)
            if timed_out:
                note_timeout("subprocess")
            c, _ = _effective_call()
            level = logging.WARNING if c is not None else logging.DEBUG
            if logger.isEnabledFor(level):
                emit(level, "subprocess", f"subprocess {'timed out' if timed_out else 'failed'}: {type(exc).__name__}",
                     command=redact(cmd, max_str=300, max_items=20),
                     duration_ms=round((time.perf_counter() - t0) * 1000, 2),
                     error_type=type(exc).__name__, timeout_s=kwargs.get("timeout"))
        except BaseException as inner:
            _reraise_if_critical(inner)
        raise
    if S.debug:
        try:
            code = getattr(cp, "returncode", 0)
            fields: dict[str, Any] = {
                "command": redact(cmd, max_str=300, max_items=20),
                "returncode": code,
                "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
            stderr = getattr(cp, "stderr", None)
            if code and stderr:
                if isinstance(stderr, bytes):
                    stderr = stderr.decode("utf-8", "replace")
                fields["stderr"] = redact(stderr, max_str=500)
            emit(logging.DEBUG, "subprocess", f"subprocess exited {code}", **fields)
        except BaseException as exc:
            _reraise_if_critical(exc)
    return cp


def log_process_start(proc: Any, name: str) -> None:
    if S.debug:
        emit(logging.DEBUG, "subprocess", f"started background process {name}",
             process=name, child_pid=getattr(proc, "pid", None))

# --------------------------------------------------------------------------
# Diagnostics on failure
# --------------------------------------------------------------------------

def _collect_logic_state() -> dict[str, Any]:
    import AppKit
    import ApplicationServices as AS

    deadline = time.monotonic() + 1.5
    state: dict[str, Any] = {"frontmost_window": None, "dialogs": [], "focused_element": None, "project": None}
    try:
        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is not None:
            state["frontmost_app"] = str(front.localizedName())
    except Exception:
        pass
    from .logic_app import find_running_logic_app
    _a = find_running_logic_app()
    apps = [_a] if _a is not None else []
    if not apps:
        state["logic_running"] = False
        return state
    state["logic_running"] = True
    app = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
    try:
        AS.AXUIElementSetMessagingTimeout(app, 0.5)
    except Exception:
        pass

    def get(el: Any, name: str) -> Any:
        if el is None or time.monotonic() > deadline:
            return None
        try:
            err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
            return val if err == 0 else None
        except Exception:
            return None

    def desc(el: Any) -> dict[str, Any] | None:
        if el is None:
            return None
        title = get(el, "AXTitle") or get(el, "AXDescription")
        return {"role": str(get(el, "AXRole") or ""), "subrole": str(get(el, "AXSubrole") or ""),
                "title": str(title or "")[:200]}

    windows = list(get(app, "AXWindows") or [])[:20]
    front_window = get(app, "AXFocusedWindow") or get(app, "AXMainWindow") or (windows[0] if windows else None)
    state["frontmost_window"] = desc(front_window)
    state["focused_element"] = desc(get(app, "AXFocusedUIElement"))

    fallback_project = None
    for w in windows:
        if time.monotonic() > deadline:
            state["truncated"] = True
            break
        sub = get(w, "AXSubrole")
        role = get(w, "AXRole")
        title = str(get(w, "AXTitle") or "")
        if sub in ("AXDialog", "AXSystemDialog", "AXSheet") or role == "AXSheet" or get(w, "AXModal"):
            state["dialogs"].append({"kind": "sheet" if role == "AXSheet" else "dialog", "title": title[:200]})
        doc = get(w, "AXDocument")
        if doc and state["project"] is None:
            name = unquote(str(doc)).rstrip("/").rsplit("/", 1)[-1]
            state["project"] = name[:-7] if name.endswith(".logicx") else name
        elif fallback_project is None and sub == "AXStandardWindow" and title:
            fallback_project = re.split(r"\s+[-–]\s+", title, maxsplit=1)[0]
        for child in list(get(w, "AXChildren") or [])[:100]:
            if time.monotonic() > deadline:
                break
            if get(child, "AXRole") == "AXSheet":
                state["dialogs"].append({"kind": "sheet", "title": str(get(child, "AXTitle") or "")[:200],
                                         "window": title[:200]})
    if state["project"] is None:
        state["project"] = fallback_project
    return state


def capture_logic_state(timeout: float = 2.0) -> dict[str, Any]:
    """Bounded read-only snapshot. A hung Logic cannot hang the caller."""
    previous = S.diag_thread
    if previous is not None and previous.is_alive():
        return {"unavailable": "previous Logic state capture is still waiting"}
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["state"] = _collect_logic_state()
        except BaseException as exc:
            box["state"] = {"unavailable": f"{type(exc).__name__}: {exc}"}

    th = threading.Thread(target=work, name="logic-mcp-log-snapshot", daemon=True)
    S.diag_thread = th
    th.start()
    th.join(timeout)
    if th.is_alive():
        return {"unavailable": f"Logic state capture timed out after {timeout:g}s"}
    return redact(box.get("state", {}), max_items=25)


def capture_screenshot(call_id: str, directory: Path | None = None, timeout: float = 5.0) -> str | None:
    d = Path(directory or S.config.get("directory") or load_config()["directory"])
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", call_id)
    path = d / f"failure-{safe}.png"
    try:
        d.mkdir(parents=True, exist_ok=True)
        _original_subprocess_run(["screencapture", "-x", str(path)], capture_output=True, timeout=timeout)
        if not path.is_file() or path.stat().st_size == 0:
            path.unlink(missing_ok=True)
            return None
        os.chmod(path, 0o600)
        shots = sorted(d.glob("failure-*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in shots[int(S.config.get("max_screenshots", 20)):]:
            old.unlink(missing_ok=True)
        return redact_text(str(path))
    except BaseException as exc:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        _reraise_if_critical(exc)
        return None


def _diagnostics(c: Call) -> dict[str, Any]:
    if c.diagnostics is not None:
        return c.diagnostics
    cfg = S.config
    out: dict[str, Any] = {}
    offline_case = S.verifier is not None and getattr(S.verifier, "offline_worker", False)
    if cfg.get("capture_logic_state") and not offline_case:
        out["logic_state"] = capture_logic_state()
    if cfg.get("screenshot_on_failure") and not offline_case:
        shot = capture_screenshot(c.id)
        out["screenshot"] = shot
        if shot is None:
            out["screenshot_error"] = "screenshot unavailable or timed out"
    c.diagnostics = out
    return out


# --------------------------------------------------------------------------
# Tool calls
# --------------------------------------------------------------------------

def _status(c: Call, result: Any, exc: BaseException | None) -> str:
    if exc is not None:
        return "refused" if type(exc).__name__ == "Refusal" else "failed"
    if isinstance(result, dict):
        out = result.get("outcome")
        if isinstance(out, dict) and out.get("status"):
            return str(out["status"])
        if result.get("refused"):
            return "refused"
        if result.get("error") or result.get("ok") is False:
            return "failed"
        if result.get("timed_out"):
            return "unverified"
        if result.get("dry_run") is True:
            return "planned"
        if result.get("verified") is True:
            return "confirmed"
        if result.get("verified") is False:
            return "unverified"
    from . import outcome
    return "ok" if outcome.is_read_tool(c.tool) else "unverified"


def _bind(sig: inspect.Signature | None, args: tuple, kwargs: dict) -> dict[str, Any]:
    out: dict[str, Any]
    if sig is not None:
        try:
            bound = sig.bind_partial(*args, **kwargs)
            out = {}
            for k, v in bound.arguments.items():
                kind = sig.parameters[k].kind
                if kind == inspect.Parameter.VAR_KEYWORD and isinstance(v, dict):
                    out.update(v)
                elif kind == inspect.Parameter.VAR_POSITIONAL:
                    out[k] = list(v)
                else:
                    out[k] = v
            return _drop_context(out)
        except Exception:
            pass
    out = dict(kwargs)
    if args:
        out["_args"] = list(args)
    return _drop_context(out)


def _drop_context(out: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in out.items()
            if not (k in ("ctx", "context") and (v is None or not isinstance(v, (str, dict, list))))}


def _begin(tool: str, sig: inspect.Signature | None, args: tuple, kwargs: dict) -> tuple[Call, Any] | None:
    c: Call | None = None
    token = None
    try:
        if not S.configured:
            configure()
        if not S.enabled:
            return None
        parent = current_call()
        case = S.case.get()
        if case is None and parent is not None:
            case = parent.case
        c = Call(tool, parent, case)
        token = S.call.set(c)
        if parent is None:
            S.active[c.id] = c
        level = logging.DEBUG if tool == "get_recent_logs" else logging.INFO
        if logger.isEnabledFor(level):
            emit(level, "tool.start", f"-> {tool}", args=redact(_bind(sig, args, kwargs)))
        return c, token
    except BaseException as exc:
        if c is not None and token is not None:
            try:
                S.call.reset(token)
            except Exception:
                pass
            S.active.pop(c.id, None)
        _reraise_if_critical(exc)
        return None


def _end(c: Call, sig: inspect.Signature | None, args: tuple, kwargs: dict,
         result: Any, exc: BaseException | None) -> None:
    duration = round((time.perf_counter() - c.started) * 1000, 2)
    level = logging.DEBUG if c.tool == "get_recent_logs" else logging.INFO
    status = _status(c, result, exc)
    r = result if isinstance(result, dict) else {}
    out = r.get("outcome") if isinstance(r.get("outcome"), dict) else {}
    if status == "failed":
        level = logging.ERROR
    elif status == "refused" or (status == "unverified" and out):
        level = logging.WARNING

    if status in ("failed", "unverified"):
        if r.get("timed_out") or out.get("state_unknown") or (exc is not None and _is_timeout(exc)):
            if "tool" not in c.timeouts:
                c.timeouts.append("tool")

    reported = r.get("route")
    if isinstance(reported, str) and reported and reported != "none":
        c.route = _normalize_route(reported)
    for key in ("retries", "retry_count"):
        v = r.get(key)
        if isinstance(v, int) and not isinstance(v, bool):
            c.retries += v
        elif isinstance(v, list):
            c.retries += len(v)

    route = c.route
    if route is None and c.routes:
        # Prefer a control transport over the AX reads that often accompany it.
        writes = [k for k in c.routes if k in ("osc", "mcu", "keycmd", "menu")]
        group = writes or list(c.routes)
        route = max(group, key=lambda k: c.routes[k])
        c.route = route

    diagnostics: dict[str, Any] = {}
    want_diag = status in ("failed", "refused") or (status == "unverified" and bool(out.get("write_attempted")))
    if want_diag and logger.isEnabledFor(logging.WARNING):
        if diagnostics_allowed(c):
            diagnostics = _diagnostics(c)

    if logger.isEnabledFor(level):
        before, after = out.get("before"), out.get("after")
        if c.tool != "get_recent_logs":
            if before is None:
                before = r.get("before", r.get("before_checked"))
            if after is None:
                after = r.get("after", r.get("after_checked"))
        fields: dict[str, Any] = {
            "tool": c.tool,
            "args": redact(_bind(sig, args, kwargs)),
            "duration_ms": duration,
            "status": status,
            "route": route,
            "routes": list(c.routes),
            "fallbacks": list(c.fallbacks),
            "retries": c.retries,
            "timeout_hits": len(c.timeouts),
            "timeouts": list(c.timeouts),
            "error_type": None,
            "error": None,
            "before": summary(before),
            "after": summary(after),
        }
        warnings = out.get("warnings") or []
        if isinstance(warnings, list):
            shown = [w for w in warnings[:10] if w != "Read-only call."]
            if shown:
                fields["warnings"] = summary(shown)
        if exc is not None:
            fields["error_type"] = type(exc).__name__
            fields["error"] = redact_text(str(exc))[:1000]
            if S.debug:
                fields["traceback"] = redact_text("".join(
                    traceback.format_exception(type(exc), exc, exc.__traceback__)))[-6000:]
        elif status in ("failed", "refused"):
            refusal = out.get("refusal")
            if isinstance(refusal, dict):
                fields["error_type"] = "Refusal"
                fields["error"] = redact_text(f"{refusal.get('code')}: {refusal.get('message')}")[:1000]
            else:
                err = r.get("error")
                fields["error_type"] = str(r.get("error_type") or "ToolError")
                fields["error"] = redact_text(str(err if err else r.get("message") or "tool reported failure"))[:1000]
        fields.update(diagnostics)
        emit(level, "tool.end", f"<- {c.tool} {status} {duration:.0f}ms" + (f" via {route}" if route else ""),
             **fields)

    v = S.verifier
    if v is not None and c.parent is None and c.case is not None:
        if diagnostics:
            v.case_diagnostics[c.case] = diagnostics
        with S.lock:
            stats = v.case_stats.setdefault(c.case, {"timeouts": 0, "calls": 0})
            stats["timeouts"] += len(c.timeouts)
            stats["calls"] += 1


def diagnostics_allowed(c: Call) -> bool:
    return c.tool != "get_recent_logs"


def wrap_tool(name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    if getattr(fn, "__logging_wrapped__", False):
        return fn
    try:
        sig: inspect.Signature | None = inspect.signature(fn)
    except (TypeError, ValueError):
        sig = None

    def finish(handle: tuple[Call, Any] | None, args: tuple, kwargs: dict, result: Any,
               exc: BaseException | None, parent: Call | None) -> None:
        if handle is None:
            return
        c, token = handle
        try:
            _end(c, sig, args, kwargs, result, exc)
            if parent is not None:
                for k, n in c.routes.items():
                    parent.routes[k] = parent.routes.get(k, 0) + n
                if c.route:
                    parent.route = c.route
                parent.fallbacks.extend(c.fallbacks[: max(0, 30 - len(parent.fallbacks))])
                parent.retries += c.retries
                parent.timeouts.extend(c.timeouts[: max(0, 50 - len(parent.timeouts))])
                if c.diagnostics is not None and parent.diagnostics is None:
                    parent.diagnostics = c.diagnostics
        except BaseException as inner:
            _reraise_if_critical(inner)
        finally:
            c.active = False
            S.active.pop(c.id, None)
            try:
                S.call.reset(token)
            except (ValueError, RuntimeError):
                S.call.set(parent)

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            parent = current_call()
            h = _begin(name, sig, args, kwargs)
            try:
                result = await fn(*args, **kwargs)
            except BaseException as exc:
                finish(h, args, kwargs, None, exc, parent)
                raise
            finish(h, args, kwargs, result, None, parent)
            return result

        wrapper: Any = async_wrapper
    else:
        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            parent = current_call()
            h = _begin(name, sig, args, kwargs)
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:
                finish(h, args, kwargs, None, exc, parent)
                raise
            finish(h, args, kwargs, result, None, parent)
            return result

        wrapper = sync_wrapper

    if sig is not None:
        wrapper.__signature__ = sig
    wrapper.__logging_wrapped__ = True
    return wrapper


_reload_pending = bool(S.configured)


def apply_logging(mcp: Any) -> None:
    """Wrap every registered tool, including reload_server. Idempotent across reloads."""
    global _reload_pending
    try:
        configure(force=_reload_pending)
        _reload_pending = False
    except BaseException as exc:
        _reraise_if_critical(exc)
        return
    for name, tool in list(mcp._tool_manager._tools.items()):
        fn = getattr(tool, "fn", None)
        if fn is None or getattr(fn, "__logging_wrapped__", False):
            continue
        new = wrap_tool(name, fn)
        try:
            tool.fn = new
        except Exception:
            object.__setattr__(tool, "fn", new)


def register_mcp_tools(mcp: Any) -> None:
    if "get_recent_logs" not in mcp._tool_manager._tools:
        @mcp.tool()
        def get_recent_logs(level: str = "WARNING", tool: str | None = None, call_id: str | None = None,
                            limit: int = 100) -> dict[str, Any]:
            """Read recent server log records, oldest to newest, at or above level (DEBUG, INFO, WARNING, ERROR). Optionally filter by tool name or call_id. Returns at most limit records (1-1000). Read-only; does not touch Logic Pro. Not yet live-verified."""
            return read_recent_logs(level=level, tool=tool, call_id=call_id, limit=limit)


# --------------------------------------------------------------------------
# Reading logs
# --------------------------------------------------------------------------

def log_directory() -> Path:
    if S.configured:
        return Path(S.config["directory"])
    return Path(load_config()["directory"])


def log_files(directory: Path | None = None) -> list[Path]:
    """Server log files, newest first."""
    d = Path(directory) if directory is not None else log_directory()
    files: list[Path] = []
    base = d / "server.jsonl"
    try:
        if base.is_file() and not base.is_symlink():
            files.append(base)
        rotated = []
        if d.is_dir():
            for p in d.iterdir():
                m = re.fullmatch(r"server\.jsonl\.(\d+)", p.name)
                if m and p.is_file() and not p.is_symlink():
                    rotated.append((int(m.group(1)), p))
        files.extend(p for _, p in sorted(rotated))
    except OSError:
        pass
    return files


def _reverse_lines(path: Path, max_bytes: int = 64 * 1024 * 1024, chunk: int = 64 * 1024):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        pos = f.tell()
        remaining = max_bytes
        tail = b""
        while pos > 0 and remaining > 0:
            n = min(chunk, pos, remaining)
            pos -= n
            remaining -= n
            f.seek(pos)
            lines = (f.read(n) + tail).split(b"\n")
            tail = lines[0]
            for line in reversed(lines[1:]):
                if line:
                    yield line
        if pos == 0 and tail:
            yield tail


def read_recent_logs(level: str = "WARNING", tool: str | None = None, call_id: str | None = None,
                     limit: int = 100) -> dict[str, Any]:
    lv = str(level or "WARNING").strip().upper()
    if lv not in LEVELS:
        return {"ok": False, "error": f"Unknown level {level!r}; use DEBUG, INFO, WARNING, ERROR or CRITICAL."}
    threshold = LEVELS[lv]
    try:
        n = max(1, min(1000, int(limit)))
    except (TypeError, ValueError):
        return {"ok": False, "error": "limit must be an integer"}
    found: list[dict[str, Any]] = []
    truncated = False
    try:
        for p in log_files():
            try:
                for line in _reverse_lines(p):
                    try:
                        d = json.loads(line)
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if not isinstance(d, dict):
                        continue
                    if parse_level(d.get("level"), logging.INFO) < threshold:
                        continue
                    if tool and d.get("tool") != tool:
                        continue
                    if call_id:
                        cid = str(d.get("call_id") or "")
                        # Accept the 8-character prefix shown on stderr as well as the full UUID.
                        if cid != call_id and not (len(call_id) >= 8 and cid.startswith(call_id)) \
                                and d.get("parent_call_id") != call_id:
                            continue
                    if len(found) >= n:
                        truncated = True
                        break
                    found.append(redact(d, max_str=6000, max_items=60, max_depth=8, _budget=[2000]))
            except FileNotFoundError:
                continue
            if truncated:
                break
    except OSError as exc:
        return {"ok": False, "error": redact_text(f"{type(exc).__name__}: {exc}")}
    found.reverse()
    return {"ok": True, "read_only": True, "log_file": redact_text(str(log_directory() / "server.jsonl")),
            "level": lv, "count": len(found), "truncated": truncated, "records": found}


def recent_resource() -> dict[str, Any]:
    return read_recent_logs(level="WARNING", limit=100)

# --------------------------------------------------------------------------
# Live verifier
# --------------------------------------------------------------------------

class RedactingStream:
    """Redact text written by the verifier's own run.log stream."""

    def __init__(self, fp: Any) -> None:
        self.fp = fp

    def write(self, text: str) -> int:
        self.fp.write(redact_text(text))
        return len(text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.fp, name)


def _attach_verify(run_dir: Path, *, worker: bool = False, offline: bool = False) -> Any:
    configure()
    # The verifier also keeps this file open, so do not rotate a run log underneath it.
    h = RotatingJSONHandler(run_dir / "run.log", max_bytes=1024 * 1024 * 1024, backup_count=1,
                            level=S.config["level"], formatter=TextFormatter(full_ids=True))
    root = logging.getLogger(LOGGER_NAME)
    root.addHandler(h)
    S.handlers.append(h)
    v = SimpleNamespace(run_dir=run_dir, handler=h, worker=worker, offline_worker=offline,
                        started=time.monotonic(), started_at=_now_iso(), total=0, results={},
                        current=None, case_stats={}, offline={}, state="running", live=None,
                        close_live=None, case_diagnostics={})
    S.verifier = v
    return v


def _detach_verify() -> None:
    v = S.verifier
    if v is None:
        return
    S.verifier = None
    h = v.handler
    if h is not None:
        logging.getLogger(LOGGER_NAME).removeHandler(h)
        try:
            S.handlers.remove(h)
        except ValueError:
            pass
        h.close()


def _console(text: str) -> None:
    try:
        print(redact_text(text), flush=True)
    except BaseException as exc:
        _reraise_if_critical(exc)


def _live_write(live: Any, text: str) -> None:
    try:
        with live._lock:
            if not live._fp.closed:
                live._fp.write(text if text.endswith("\n") else text + "\n")
                live._fp.flush()
    except BaseException as exc:
        _reraise_if_critical(exc)


def _poll_offline(live: Any) -> None:
    v = S.verifier
    if v is None or v.live is not live:
        return
    for name, fut in list(v.offline.items()):
        if name in v.results:
            continue
        try:
            if not fut.done() or fut.cancelled():
                continue
            exc = fut.exception()
            r = ({"tool": name, "status": "fail", "error": f"{type(exc).__name__}: {exc}",
                  "duration_s": 0.0} if exc is not None else fut.result())
            live.record(name, r, tag="offline")
        except BaseException as exc:
            _reraise_if_critical(exc)


def verify_summary(v: Any) -> str:
    vals = list(v.results.values())
    lines = [
        "Verification summary",
        f"{'status':<10}{'cases':>7}{'total_s':>10}{'timeouts':>10}",
    ]
    for status in ("pass", "fail", "skip"):
        rows = [r for r in vals if r["status"] == status]
        lines.append(f"{status:<10}{len(rows):>7}{sum(r['duration_ms'] for r in rows) / 1000:>10.2f}"
                     f"{sum(r['timeouts'] for r in rows):>10}")
    lines.append(f"{'total':<10}{len(vals):>7}{sum(r['duration_ms'] for r in vals) / 1000:>10.2f}"
                 f"{sum(r['timeouts'] for r in vals):>10}")
    elapsed = time.monotonic() - v.started
    lines.append(f"wall time {elapsed:.2f}s; not run {max(0, v.total - len(vals))}; state {v.state}")
    timeout_cases = [n for n, r in v.results.items() if r["timeouts"]]
    lines.append("timeout hits: " + (", ".join(timeout_cases) if timeout_cases else "none"))
    inner = {n: r["tool_timeouts"] for n, r in v.results.items() if r.get("tool_timeouts")}
    if inner:
        lines.append("tool-level timeout hits: " + ", ".join(f"{n} ({c})" for n, c in inner.items()))
    slowest = sorted(v.results.items(), key=lambda kv: kv[1]["duration_ms"], reverse=True)[:10]
    if slowest:
        lines.append("slowest cases:")
        for name, r in slowest:
            lines.append(f"  {r['duration_ms']:>8}ms  {r['status'].upper():<5} {name}")
    return "\n".join(lines)


def progress_extra(live: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Add structured-logging fields to the verifier progress payload in place."""
    try:
        v = getattr(live, "_structured", None)
        if v is not None:
            payload.update({
                "state": v.state,
                "run_dir": redact_text(str(v.run_dir)),
                "log_file": redact_text(str(v.run_dir / "run.log")),
                "updated_at": _now_iso(),
                "pid": os.getpid(),
                "tool_timeouts": sum(r.get("tool_timeouts", 0) for r in list(v.results.values())),
            })
        for failure in payload.get("last_failures", []):
            if isinstance(failure, dict) and "error" in failure:
                failure["error"] = redact_text(str(failure["error"]))
    except BaseException as exc:
        _reraise_if_critical(exc)
    return payload


def live_logger(cls: type) -> type:
    """Extend the verifier's _LiveLogger, preserving its run.log and progress.json fields."""
    orig_init = cls.__init__
    orig_record = cls.record
    orig_start = cls.start_case
    orig_close = cls.close

    @functools.wraps(orig_init)
    def __init__(self: Any, run_dir: Path, runs_dir: Path, total: int, started_at: str) -> None:
        # Attach structured logging after the existing logger has created run.log and latest.
        orig_init(self, run_dir, runs_dir, total, started_at)
        try:
            _detach_verify()
            with self._lock:
                self._fp = RedactingStream(self._fp)
            v = _attach_verify(Path(run_dir), worker=False)
            v.live = self
            v.total = total
            v.started_at = started_at
            v.close_live = lambda: orig_close(self)
            v.record_lock = threading.RLock()
            self._structured = v
            emit(logging.INFO, "verify.start", f"verification run started: {total} cases",
                 run_dir=redact_text(str(run_dir)))
        except BaseException as exc:
            _reraise_if_critical(exc)

    def start_case(self: Any, name: str, timeout_s: float = 0.0) -> None:
        _poll_offline(self)
        orig_start(self, name, timeout_s)

    # functools.wraps assigns __wrapped__, harmless here.
    start_case = functools.wraps(orig_start)(start_case)

    @functools.wraps(orig_record)
    def record(self: Any, name: str, result: dict[str, Any], tag: str = "") -> None:
        v = getattr(self, "_structured", None)
        if v is None:
            return orig_record(self, name, result, tag=tag)
        with v.record_lock:
            _record(self, name, result, tag)

    def _record(self: Any, name: str, result: dict[str, Any], tag: str = "") -> None:
        v = getattr(self, "_structured", None)
        if v is None:
            orig_record(self, name, result, tag=tag)
            return
        with self._lock:
            duplicate = name in v.results
        if duplicate:
            return
        # Keep the Logic case that is currently running when a parallel offline case finishes.
        with self._lock:
            saved = (self._current_case, self._current_step, self._case_t0, self._step_t0, self._case_timeout)
        status = str(result.get("status") or "fail")
        duration = result.get("duration_s") or 0.0
        ms = int(round(float(duration) * 1000))
        inner = int(result.get("tool_timeout_hits") or v.case_stats.get(name, {}).get("timeouts", 0) or 0)
        with self._lock:
            v.results[name] = {
                "status": "fail" if result.get("timed_out") else status,
                "duration_ms": ms,
                "timeouts": int(bool(result.get("timed_out"))),
                "tool_timeouts": inner,
                "error": redact_text(str(result.get("error") or result.get("reason") or "")),
            }
        orig_record(self, name, result, tag=tag)
        if tag == "offline" and saved[0] is not None and saved[0] != name:
            with self._lock:
                (self._current_case, self._current_step, self._case_t0,
                 self._step_t0, self._case_timeout) = saved
                self._write_progress_locked()
        word = "TIMEOUT" if result.get("timed_out") else {"pass": "PASS", "fail": "FAIL", "skip": "SKIP"}.get(status, status.upper())
        line = f"[{self.done}/{self.total}] {name} {word} {ms}ms"
        if tag:
            line += f" [{tag}]"
        detail = result.get("error") or result.get("reason")
        if detail:
            line += " - " + redact_text(str(detail)).replace("\n", " ")[:500]
        _console(line)
        if tag != "offline":
            _poll_offline(self)

    @functools.wraps(orig_close)
    def close(self: Any) -> None:
        v = getattr(self, "_structured", None)
        if v is not None and S.verifier is v and v.state == "running":
            # Keep the stream open through teardown; the run wrapper writes the summary and closes it.
            self._stop_hb.set()
            return
        orig_close(self)

    cls.__init__ = __init__
    cls.start_case = start_case
    cls.record = record
    cls.close = close
    return cls


def watch_offline(futures: dict[str, Any]) -> None:
    v = S.verifier
    if v is None or v.live is None:
        return
    v.offline = dict(futures)
    live = v.live

    def completed(_fut: Any) -> None:
        if S.verifier is v and v.state == "running":
            try:
                _poll_offline(live)
            except BaseException as exc:
                _reraise_if_critical(exc)

    for fut in futures.values():
        try:
            fut.add_done_callback(completed)
        except Exception:
            pass


def verify_finish(code: int | None = None, report: dict[str, Any] | None = None) -> None:
    v = S.verifier
    if v is None or v.worker:
        return
    try:
        report = report or {}
        if code is None:
            v.state = "interrupted"
        elif code == 3 or report.get("aborted"):
            v.state = "aborted"
        else:
            v.state = "finished"
        live = v.live
        if live is not None:
            _poll_offline_final(v)
        text = verify_summary(v)
        _console(text)
        if live is not None:
            _live_write(live, text)
            with live._lock:
                live._current_case = None
                live._current_step = None
                live._write_progress_locked()
            v.close_live()
        emit(logging.INFO, "verify.end", f"verification run {v.state}", exit_code=code)
    except BaseException as exc:
        _reraise_if_critical(exc)
    finally:
        _detach_verify()


def _poll_offline_final(v: Any) -> None:
    live = v.live
    for name, fut in list(v.offline.items()):
        if name in v.results:
            continue
        try:
            if fut.done() and not fut.cancelled():
                exc = fut.exception()
                r = ({"tool": name, "status": "fail", "error": f"{type(exc).__name__}: {exc}",
                      "duration_s": 0.0} if exc is not None else fut.result())
                live.record(name, r, tag="offline")
        except BaseException as exc:
            _reraise_if_critical(exc)


def verify_run(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Guarantee that a verifier run writes its summary, closes its log and marks interrupted runs."""
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            result = fn(*args, **kwargs)
        except BaseException:
            verify_finish(None)
            raise
        if S.verifier is not None:
            verify_finish(result[0], result[1])
        return result
    return wrapper


def verify_case(kind: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Tag all log records produced by a verifier case with its case id."""
    worker = kind in ("offline", "isolated", "isolated_resource")

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                bound = sig.bind_partial(*args, **kwargs).arguments
                first = next(iter(sig.parameters))
                name = str(bound[first])
                run_dir = Path(bound["run_dir"])
            except Exception:
                return fn(*args, **kwargs)

            attached = False
            try:
                if worker and S.verifier is None and (run_dir / "run.log").exists():
                    _attach_verify(run_dir, worker=True, offline=kind == "offline")
                    attached = True
            except BaseException as exc:
                _reraise_if_critical(exc)
            v = S.verifier
            if v is None:
                return fn(*args, **kwargs)

            token = S.case.set(name)
            t0 = time.perf_counter()
            result = None
            try:
                emit(logging.INFO, "verify.case.start", f"case {name} started")
                result = fn(*args, **kwargs)
                return result
            finally:
                try:
                    v = S.verifier or v
                    stats = v.case_stats.get(name, {})
                    if isinstance(result, dict) and stats.get("timeouts"):
                        result["tool_timeout_hits"] = stats["timeouts"]
                    fields: dict[str, Any] = {"duration_ms": round((time.perf_counter() - t0) * 1000, 2)}
                    level = logging.INFO
                    if isinstance(result, dict):
                        fields["status"] = result.get("status")
                        if result.get("status") == "fail":
                            level = logging.WARNING
                            fields["error"] = redact_text(str(result.get("error") or ""))[:1000]
                            if S.debug and result.get("traceback"):
                                fields["traceback"] = redact_text(str(result["traceback"]))[-6000:]
                            # A case can fail an independent read-back even when its tool calls returned normally.
                            if not v.offline_worker and (S.config.get("capture_logic_state")
                                                         or S.config.get("screenshot_on_failure")):
                                previous = v.case_diagnostics.pop(name, None)
                                fields.update(previous if previous is not None
                                              else _diagnostics(Call(name, None, name)))
                    v.case_diagnostics.pop(name, None)
                    emit(level, "verify.case.end", f"case {name} ended", **fields)
                except BaseException as exc:
                    _reraise_if_critical(exc)
                finally:
                    S.case.reset(token)
                    if attached:
                        _detach_verify()

        return wrapper

    return deco
