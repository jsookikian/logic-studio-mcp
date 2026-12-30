"""Transactional hot reloading of the local MCP server and its file watcher."""
from __future__ import annotations

import ast
import asyncio
import importlib
import importlib.util
import logging
import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from . import _runtime

PACKAGE = "logic_studio_mcp"
PERSISTENT = {PACKAGE + "._runtime", PACKAGE + "._offline_guard", PACKAGE + ".verify._offline_worker"}
log = logging.getLogger(__name__)


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def _package_modules() -> dict[str, Any]:
    return {
        n: m for n, m in list(sys.modules.items())
        if (n == PACKAGE or n.startswith(PACKAGE + ".")) and m is not None
    }


def _discover() -> dict[str, Path]:
    root = package_dir()
    out: dict[str, Path] = {}
    for p in sorted(root.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(root).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts.pop()
        out[".".join([PACKAGE] + parts)] = p
    return out


def _dependencies(name: str, tree: ast.AST, known: set[str], is_package: bool) -> list[str]:
    deps: list[str] = []

    def add(candidate: str) -> None:
        if candidate in known and candidate != name and candidate not in deps:
            deps.append(candidate)

    parent = name if is_package else name.rpartition(".")[0]
    for node in _top_level_imports(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                add(a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = parent.split(".")
                if node.level > 1:
                    base_parts = base_parts[: len(base_parts) - (node.level - 1)]
                base = ".".join(base_parts)
                mod = base + ("." + node.module if node.module else "")
            else:
                mod = node.module or ""
            add(mod)
            for a in node.names:
                add(mod + "." + a.name)
    return deps


def _top_level_imports(tree: ast.AST):
    """Imports executed at module load time, excluding imports inside functions."""
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        elif isinstance(node, (ast.If, ast.Try)):
            yield from _top_level_imports(node)
            for attr in ("orelse", "finalbody"):
                yield from _top_level_imports(ast.Module(body=getattr(node, attr, []), type_ignores=[]))
            for handler in getattr(node, "handlers", []):
                yield from _top_level_imports(handler)


def _error(module: str, exc: BaseException) -> dict[str, str]:
    return {
        "module": module,
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__, limit=8)),
    }


def _live() -> Any:
    if _runtime.mcp is not None:
        return _runtime.mcp
    return sys.modules[PACKAGE + ".server"].mcp


def _failure(before: dict[str, Any], errors: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "ok": False,
        "reloaded_modules": [],
        "tool_count_before": len(before),
        "tool_count_after": len(_live()._tool_manager._tools),
        "added_tools": [],
        "removed_tools": [],
        "errors": errors,
    }


def _attach_mcu(old_classes: list[tuple[Any, type]]) -> None:
    """Make the existing connection use the newly loaded MCU classes without reopening ports."""
    mod = sys.modules.get(PACKAGE + ".mcu")
    obj = _runtime.mcu
    if mod is None or obj is None:
        return
    new_cls = getattr(mod, "LogicMcu", None)
    if isinstance(new_cls, type) and obj.__class__ is not new_cls:
        old_classes.append((obj, obj.__class__))
        obj.__class__ = new_cls
    state = getattr(obj, "state", None)
    state_cls = getattr(mod, "McuState", None)
    if state is not None and isinstance(state_cls, type) and state.__class__ is not state_cls:
        old_classes.append((state, state.__class__))
        state.__class__ = state_cls
    table_loader = getattr(getattr(mod, "FaderTable", None), "load", None)
    if callable(table_loader):
        old_table = obj.fader_table
        _runtime_tables.append((obj, old_table))
        obj.fader_table = table_loader()


_runtime_tables: list[tuple[Any, Any]] = []


def reload_all(timeout: float = 5.0) -> dict[str, Any]:
    """Reload all package modules; on any error restore the previous modules and tools."""
    live = _live()
    try:
        _runtime.begin_reload(timeout)
    except _runtime.BusyError as exc:
        result = _failure(dict(live._tool_manager._tools), [_error(PACKAGE, exc)])
        return result

    modules = _package_modules()
    saved = {n: dict(m.__dict__) for n, m in modules.items()}
    manager = live._tool_manager
    before = dict(manager._tools)
    old_classes: list[tuple[Any, type]] = []
    _runtime_tables.clear()
    bindings = {
        n: getattr(m, "_BOUND_MCU", None)
        for n, m in modules.items() if "_BOUND_MCU" in m.__dict__
    }
    current = PACKAGE
    reloaded: list[str] = []
    try:
        importlib.invalidate_caches()
        files = _discover()
        known = set(files)
        deps: dict[str, list[str]] = {}
        errors: list[dict[str, str]] = []
        for name, path in files.items():
            if name in PERSISTENT:
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                compile(tree, str(path), "exec")
                deps[name] = _dependencies(name, tree, known, path.name == "__init__.py")
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                errors.append(_error(name, exc))
        if errors:
            raise _PreflightError(errors)

        server_name = PACKAGE + ".server"
        order: list[str] = []
        seen: set[str] = set()

        def visit(name: str) -> None:
            if name in seen or name in PERSISTENT or name == server_name:
                return
            seen.add(name)
            for dep in deps.get(name, []):
                visit(dep)
            order.append(name)

        for name in sorted(files):
            visit(name)
        order.append(server_name)

        # Avoid stale bytecode when an edit keeps the same size within one timestamp tick.
        for name in order:
            path = files.get(name)
            if path is not None:
                try:
                    cache = Path(importlib.util.cache_from_source(str(path)))
                    if cache.exists():
                        cache.unlink()
                except (OSError, NotImplementedError, ValueError):
                    pass

        # Drop deleted modules so imports of them fail instead of using old code.
        for name in list(modules):
            if name not in files and name not in PERSISTENT:
                old = modules[name]
                f = getattr(old, "__file__", None)
                if f and not Path(f).exists():
                    sys.modules.pop(name, None)
                    parent_name, _, child = name.rpartition(".")
                    parent = sys.modules.get(parent_name)
                    if parent is not None and parent.__dict__.get(child) is old:
                        delattr(parent, child)

        for name in order:
            current = name
            if name in sys.modules:
                importlib.reload(sys.modules[name])
            else:
                importlib.import_module(name)
            reloaded.append(name)

        current = server_name
        server = sys.modules[server_name]
        staged = server.mcp

        # Optional extension hook for submodules that add their own tools.
        for name in order:
            if name == server_name:
                continue
            current = name
            mod = sys.modules[name]
            hook = mod.__dict__.get("register_mcp_tools")
            if callable(hook) and getattr(hook, "__module__", None) == name:
                hook(staged)

        # Re-apply the outcome contract and resources after every extension hook.
        try:
            from . import contract as _contract

            _contract.register_mcp_tools(staged)
        except ImportError:
            pass

        current = server_name
        new_tools = dict(staged._tool_manager._tools)
        if "reload_server" not in new_tools:
            raise RuntimeError("Reloaded server did not register the reload_server tool.")

        obj = _runtime.mcu
        if obj is not None:
            # Acquire the connection lock while switching classes, if present.
            lock = getattr(obj, "_lock", None)
            acquired = lock.acquire(timeout=timeout) if lock is not None else False
            if lock is not None and not acquired:
                raise _runtime.BusyError("The MIDI connection is busy; try reloading again shortly.")
            try:
                _attach_mcu(old_classes)
            finally:
                if acquired:
                    lock.release()
            for name, mod in _package_modules().items():
                if "_BOUND_MCU" in mod.__dict__:
                    if mod._BOUND_MCU is None:
                        mod._BOUND_MCU = obj
            server._mcu = obj

        server.mcp = live
        # Replace in one assignment so readers never observe an empty registry.
        manager._tools = new_tools
        # Carry over resources and prompts if the server defines any.
        if staged is not live:
            for manager_name, attrs in (
                ("_resource_manager", ("_resources", "_templates")),
                ("_prompt_manager", ("_prompts",)),
            ):
                src = getattr(staged, manager_name, None)
                dst = getattr(live, manager_name, None)
                if src is not None and dst is not None:
                    for attr in attrs:
                        if hasattr(src, attr) and hasattr(dst, attr):
                            setattr(dst, attr, getattr(src, attr))

        _runtime.reload_count += 1
        result = {
            "ok": True,
            "reloaded_modules": reloaded,
            "tool_count_before": len(before),
            "tool_count_after": len(new_tools),
            "added_tools": sorted(set(new_tools) - set(before)),
            "removed_tools": sorted(set(before) - set(new_tools)),
            "errors": [],
        }
    except BaseException as exc:
        for obj, cls in reversed(old_classes):
            obj.__class__ = cls
        for obj, table in reversed(_runtime_tables):
            obj.fader_table = table

        for name in _package_modules():
            if name not in modules:
                sys.modules.pop(name, None)
                parent_name, _, child = name.rpartition(".")
                parent = sys.modules.get(parent_name)
                if parent is not None and child in parent.__dict__:
                    delattr(parent, child)
        for name, mod in modules.items():
            mod.__dict__.clear()
            mod.__dict__.update(saved[name])
            sys.modules[name] = mod
        manager._tools = before
        importlib.invalidate_caches()
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        if isinstance(exc, _PreflightError):
            result = _failure(before, exc.errors)
        else:
            result = _failure(before, [_error(current, exc)])
    finally:
        _runtime_tables.clear()
        _runtime.end_reload()

    _runtime.last_result = result
    return result


class _PreflightError(Exception):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__("Could not parse changed source files.")
        self.errors = errors


async def notify_clients(context: Any = None) -> bool:
    """Tell connected clients that the tool list changed, using whichever API is installed."""
    sent = False
    if context is not None:
        _runtime.remember_context(context)

    live = _live()
    bus = getattr(live, "_subscriptions", None)
    if bus is not None:
        try:
            from mcp.shared.subscriptions import ToolsListChanged

            await bus.publish(ToolsListChanged())
            listeners = getattr(bus, "_listeners", None)
            if listeners is None or listeners:
                sent = True
        except Exception:
            log.debug("Could not publish tool-list change", exc_info=True)

    with _runtime.lock:
        sessions = list(_runtime.sessions)
    for session in sessions:
        send = getattr(session, "send_tool_list_changed", None)
        if not callable(send):
            continue
        try:
            await asyncio.wait_for(send(), timeout=2.0)
            sent = True
        except Exception:
            log.debug("Could not notify client of tool-list change", exc_info=True)
            with _runtime.lock:
                _runtime.sessions[:] = [s for s in _runtime.sessions if s is not session]

    if not sessions and bus is None and context is not None:
        notify = getattr(context, "notify_tools_changed", None)
        if callable(notify):
            try:
                await notify()
                sent = True
            except Exception:
                log.debug("Could not notify client", exc_info=True)
    return sent


def install(server_mcp: Any) -> Any:
    """Attach reload coordination to the server that owns the running transport."""
    if _runtime.mcp is not None:
        return _runtime.mcp
    _runtime.mcp = server_mcp
    manager = server_mcp._tool_manager
    original_call = manager.call_tool

    async def guarded_call(name: str, *args: Any, **kwargs: Any) -> Any:
        context = kwargs.get("context")
        if context is None and len(args) >= 2:
            context = args[1]
        _runtime.remember_context(context)
        if name == "reload_server":
            return await original_call(name, *args, **kwargs)

        while True:
            with _runtime.condition:
                if not _runtime.reloading:
                    _runtime.active_calls += 1
                    break
            await asyncio.sleep(0.02)
        try:
            started = time.monotonic()
            try:
                result = await original_call(name, *args, **kwargs)
            except BaseException as exc:
                getattr(_runtime, "record_trace", lambda *a, **k: None)(name, started, exc)
                raise
            getattr(_runtime, "record_trace", lambda *a, **k: None)(name, started)
            return result
        finally:
            with _runtime.condition:
                _runtime.active_calls -= 1
                _runtime.condition.notify_all()

    manager.call_tool = guarded_call

    # Advertise tool-list change notifications to clients using the older handshake.
    low = getattr(server_mcp, "_lowlevel_server", None)
    if low is not None and hasattr(low, "create_initialization_options"):
        original_init = low.create_initialization_options

        def create_initialization_options(*args: Any, **kwargs: Any) -> Any:
            options = original_init(*args, **kwargs)
            try:
                tools = options.capabilities.tools
                if tools is not None:
                    tools.list_changed = True
            except Exception:
                log.debug("Could not advertise tool-list changes", exc_info=True)
            return options

        low.create_initialization_options = create_initialization_options
    return server_mcp


def snapshot(root: Path | None = None) -> dict[str, tuple[int, int, int]]:
    root = root or package_dir()
    out: dict[str, tuple[int, int, int]] = {}
    for p in root.rglob("*"):
        if "__pycache__" in p.parts or p.suffix not in (".py", ".json"):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        out[str(p.relative_to(root))] = (st.st_mtime_ns, st.st_size, st.st_ino)
    return out


def start_watcher(
    root: Path | None = None,
    interval: float = 1.0,
    debounce: float = 1.0,
    callback: Any = None,
) -> threading.Thread:
    """Start one background watcher. Repeated calls return the existing watcher."""
    with _runtime.lock:
        if _runtime.watcher is not None and _runtime.watcher.is_alive():
            return _runtime.watcher
        root = root or package_dir()
        stop = threading.Event()
        changed = threading.Event()
        initial = snapshot(root)

        def trigger() -> None:
            if callback is not None:
                callback()
                return
            module = sys.modules.get(PACKAGE + ".hot_reload") or sys.modules[__name__]
            result = module.reload_all(timeout=30.0)
            if not result["ok"]:
                log.error("Automatic reload failed: %s", result["errors"])
                return
            loop = _runtime.loop
            if loop is not None and loop.is_running():
                try:
                    asyncio.run_coroutine_threadsafe(module.notify_clients(), loop).result(timeout=5.0)
                except Exception:
                    log.debug("Automatic reload notification failed", exc_info=True)

        try:
            from watchfiles import watch  # type: ignore
        except ImportError:
            watch = None

        def run() -> None:
            last = initial
            pending: Any = None
            pending_since = 0.0
            while not stop.is_set():
                if watch is not None:
                    changed.wait(interval)
                    changed.clear()
                else:
                    stop.wait(interval)
                if stop.is_set():
                    break
                try:
                    now = snapshot(root)
                    if now == last:
                        pending = None
                        continue
                    if now != pending:
                        pending = now
                        pending_since = time.monotonic()
                        if debounce > 0:
                            continue
                    if time.monotonic() - pending_since < debounce:
                        continue
                    last = now
                    pending = None
                    trigger()
                except Exception:
                    log.exception("File watcher failed to reload")

        if watch is not None:
            def file_events() -> None:
                try:
                    for _ in watch(root, stop_event=stop, debounce=200, watch_filter=None):
                        changed.set()
                        if stop.is_set():
                            break
                except Exception:
                    log.debug("watchfiles stopped; falling back to polling", exc_info=True)

            threading.Thread(target=file_events, name="logic-mcp-watchfiles", daemon=True).start()

        thread = threading.Thread(target=run, name="logic-mcp-autoreload", daemon=True)
        _runtime.watcher = thread
        _runtime.watcher_stop = stop
        thread.start()
        return thread


def stop_watcher() -> None:
    with _runtime.lock:
        stop = _runtime.watcher_stop
        thread = _runtime.watcher
        if stop is not None:
            stop.set()
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=3.0)
    with _runtime.lock:
        _runtime.watcher = None
        _runtime.watcher_stop = None


def start_watcher_from_env() -> None:
    if os.environ.get("LOGIC_MCP_AUTORELOAD", "").strip().lower() in ("1", "true", "yes", "on"):
        start_watcher()

