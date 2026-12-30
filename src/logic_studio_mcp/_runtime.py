"""Process-lifetime state. This module is never hot-reloaded."""
from __future__ import annotations

import atexit
import collections
import logging
import threading
import time
from typing import Any

lock = threading.RLock()
condition = threading.Condition(lock)
mcp: Any = None
mcu: Any = None
osc_surface: Any = None
midi_keycmds: Any = None
active_calls = 0
reloading = False
sessions: list[Any] = []
loop: Any = None
watcher: Any = None
watcher_stop: Any = None
last_result: dict[str, Any] | None = None
reload_count = 0


def get_mcu(factory: Any) -> Any:
    global mcu
    if mcu is None:
        mcu = factory(port_name="LogicMCP")
    return mcu


def close_mcu() -> None:
    if mcu is not None:
        mcu.close()


def get_osc_surface(factory: Any) -> Any:
    global osc_surface
    with lock:
        if osc_surface is None:
            osc_surface = factory()
        return osc_surface


def close_osc_surface() -> None:
    global osc_surface
    with lock:
        if osc_surface is not None:
            try:
                osc_surface.stop()
            except Exception:
                pass
            osc_surface = None


def get_midi_keycmds(factory: Any) -> Any:
    global midi_keycmds
    with lock:
        if midi_keycmds is None:
            midi_keycmds = factory()
        return midi_keycmds


def close_midi_keycmds() -> None:
    global midi_keycmds
    with lock:
        if midi_keycmds is not None:
            try:
                midi_keycmds.close()
            except Exception:
                pass
            midi_keycmds = None


atexit.register(close_mcu)
atexit.register(close_osc_surface)
atexit.register(close_midi_keycmds)


def remember_context(context: Any) -> None:
    global loop
    import asyncio

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        pass
    if context is None:
        return
    try:
        session = context.session
    except Exception:
        return
    if session is not None:
        with lock:
            if not any(s is session for s in sessions):
                sessions.append(session)
                # Keep only a small number of recent connections.
                del sessions[:-8]


class BusyError(RuntimeError):
    pass


def begin_reload(timeout: float) -> None:
    global reloading
    deadline = time.monotonic() + timeout
    with condition:
        while reloading or active_calls:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BusyError("Another tool call or reload is still running; try again shortly.")
            condition.wait(remaining)
        reloading = True


def end_reload() -> None:
    global reloading
    with condition:
        reloading = False
        condition.notify_all()


# Bounded, process-lifetime diagnostics for support bundles.
traces: Any = collections.deque(maxlen=500)


class _RecentLogHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.records: Any = collections.deque(maxlen=1000)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.records.append(self.format(record))
        except Exception:
            self.handleError(record)


recent_logs = _RecentLogHandler()
logging.getLogger("logic_studio_mcp").addHandler(recent_logs)


def record_trace(name: str, started: float, error: BaseException | None = None) -> None:
    item: dict[str, Any] = {
        "time": time.time(),
        "tool": name,
        "duration_ms": round((time.monotonic() - started) * 1000, 1),
        "ok": error is None,
    }
    if error is not None:
        import traceback
        item["error"] = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    traces.append(item)
