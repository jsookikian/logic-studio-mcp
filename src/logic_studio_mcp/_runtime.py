"""Process-lifetime state. This module is never hot-reloaded."""
from __future__ import annotations

import atexit
import threading
import time
from typing import Any

lock = threading.RLock()
condition = threading.Condition(lock)
mcp: Any = None
mcu: Any = None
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


atexit.register(close_mcu)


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

