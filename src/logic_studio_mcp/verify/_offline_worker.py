"""Stable, never-hot-reloaded worker entrypoint for spawn ProcessPoolExecutor offline verify cases."""
from __future__ import annotations

import json
import time
import traceback
from pathlib import Path
from typing import Any


def run_offline_worker(tool: str, run_dir: str, scratch: str) -> dict[str, Any]:
    """Run one Logic-free offline case inside a parallel spawn worker process."""
    from .. import log as _log
    from .cases_support import audit_outcomes
    from .model import BlockedCase, Ctx, SkipCase
    from .registry import load_cases, registered_tools

    @_log.verify_case("offline")
    def _inner(tool_name: str) -> dict[str, Any]:
        result: dict[str, Any] = {"tool": tool_name, "status": "fail"}
        t0 = time.monotonic()
        ctx = Ctx(tools=registered_tools(), run_dir=Path(run_dir), scratch=Path(scratch), fixtures={})
        try:
            cases = load_cases()
            case = cases.get(tool_name)
            if case is None:
                result.update(status="skip", reason="no verification case")
            else:
                case.run(ctx)
                result["status"] = "pass"
        except BlockedCase as exc:
            result.update(
                status="blocked",
                blocked_by=exc.blocked_by,
                reason=str(exc),
                error=f"blocked by {exc.blocked_by}: {exc}",
            )
        except SkipCase as exc:
            result.update(status="skip", reason=str(exc))
        except BaseException as exc:
            result.update(status="fail", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(limit=12))
        problems = audit_outcomes(ctx.calls)
        if problems:
            result["outcome_problems"] = problems
            if result["status"] == "pass":
                result.update(status="fail", error="outcome block inconsistent: " + "; ".join(problems))
        result["duration_s"] = round(time.monotonic() - t0, 2)
        result["evidence"] = ctx.evidence
        result["calls"] = ctx.calls
        out = Path(run_dir) / "cases" / f"{tool_name}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, default=str))
        return result

    return _inner(tool)
