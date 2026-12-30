"""Case model and execution context for the live verifier."""
from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


class SkipCase(Exception):
    """Raise inside a case to mark it skipped with a reason (e.g. optional hardware absent)."""


class BlockedCase(Exception):
    """Raise when a case cannot run because a prerequisite tool failed."""

    def __init__(self, reason: str, blocked_by: str) -> None:
        super().__init__(reason)
        self.blocked_by = blocked_by


class VerifyFailure(AssertionError):
    pass


def check(cond: Any, msg: str) -> None:
    if not cond:
        raise VerifyFailure(msg)


def is_dict(x: Any) -> bool:
    return isinstance(x, dict)


@dataclass
class Case:
    tool: str
    run: Callable[["Ctx"], Any]
    module: str = ""
    requires: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    destructive: bool = False
    needs_apollo: bool = False
    changes_io: bool = False
    timeout_s: float | None = None
    order: int = 50
    description: str = ""


@dataclass
class Ctx:
    tools: dict[str, Any]
    run_dir: Path
    scratch: Path
    fixtures: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)
    on_step: Callable[[str], None] | None = None

    def step(self, msg: str) -> None:
        if self.on_step is not None:
            try:
                self.on_step(msg)
            except Exception:
                pass

    # -- calling tools -------------------------------------------------------------
    def call(self, _tool_name: str, /, **kwargs: Any) -> Any:
        name = _tool_name
        tool = self.tools.get(name)
        if tool is None:
            raise VerifyFailure(f"tool {name!r} is not registered")
        fn = tool.fn if hasattr(tool, "fn") else tool
        self.step(f'call {name}({", ".join(f"{k}={v!r}" for k, v in list(kwargs.items())[:4])})')
        _ui_before = None
        if kwargs.get("confirm") is not False:
            try:
                from .runner import _snapshot_ui_state, _diff_ui_state
                _ui_before = _snapshot_ui_state()
            except Exception:
                _ui_before = None
        t0 = time.monotonic()
        _call_rec: dict[str, Any]
        try:
            res = fn(**kwargs)
            if inspect.iscoroutine(res):
                res = asyncio.run(res)
        except Exception as exc:
            _call_rec = {"tool": name, "args": _safe(kwargs), "error": f"{type(exc).__name__}: {exc}",
                         "duration_s": round(time.monotonic() - t0, 3)}
            if _ui_before is not None:
                try:
                    _leak = _diff_ui_state(_ui_before, _snapshot_ui_state())
                    if _leak:
                        _call_rec["ui_leak"] = _leak
                except Exception:
                    pass
            self.calls.append(_call_rec)
            raise
        dt_ms = round((time.monotonic() - t0) * 1000.0, 1)
        _call_rec = {"tool": name, "args": _safe(kwargs), "result": _safe(res),
                     "duration_s": round(dt_ms / 1000.0, 3), "elapsed_ms": dt_ms}
        if _ui_before is not None:
            try:
                _leak = _diff_ui_state(_ui_before, _snapshot_ui_state())
                if _leak:
                    _call_rec["ui_leak"] = _leak
            except Exception:
                pass
        self.calls.append(_call_rec)
        _summary = ""
        if isinstance(res, dict):
            _route = res.get("route") or res.get("method")
            _ok = res.get("ok") if "ok" in res else res.get("verified")
            _oc = (res.get("outcome") or {}).get("status") if isinstance(res.get("outcome"), dict) else None
            _parts = [p for p in (f"route={_route}" if _route else "", f"ok={_ok}" if _ok is not None else "", f"outcome={_oc}" if _oc else "") if p]
            _summary = " " + " ".join(_parts) if _parts else ""
        self.step(f"done {name} ({dt_ms}ms){_summary}")
        return res

    def call_expect_error(self, _tool_name: str, /, **kwargs: Any) -> str | None:
        name = _tool_name
        """Call a tool expecting it to refuse (raise or return ok=False). Returns the error text or None."""
        try:
            res = self.call(name, **kwargs)
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"
        if isinstance(res, dict) and (res.get("ok") is False or res.get("error")):
            return str(res.get("error") or "ok=False")
        return None

    def note(self, key: str, value: Any) -> None:
        self.evidence[key] = _safe(value)

    # -- paths -----------------------------------------------------------------------
    def path(self, *parts: str) -> Path:
        p = self.run_dir.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    # -- fixture names ---------------------------------------------------------------
    @property
    def track_a(self) -> str:
        return str(self.fixtures.get("track_a") or "LSMV A")

    @property
    def track_b(self) -> str:
        return str(self.fixtures.get("track_b") or "LSMV B")


def _safe(x: Any, depth: int = 0) -> Any:
    """Make values JSON-serialisable and bounded."""
    if depth > 6:
        return repr(x)[:200]
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x[:2000] if isinstance(x, str) else x
    if isinstance(x, Path):
        return str(x)
    if isinstance(x, dict):
        return {str(k): _safe(v, depth + 1) for k, v in list(x.items())[:80]}
    if isinstance(x, (list, tuple, set)):
        return [_safe(v, depth + 1) for v in list(x)[:80]]
    return repr(x)[:500]
