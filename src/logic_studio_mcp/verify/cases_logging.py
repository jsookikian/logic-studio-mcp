"""Verification case for the read-only log tool and logs resource. Not yet live-verified."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from .cases_core import case
from .model import Ctx, check


def disk_records(limit_files: int = 0) -> list[dict]:
    from .. import log

    rows = []
    files = log.log_files()
    if limit_files:
        files = files[:limit_files]
    for p in reversed(files):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


@case("get_recent_logs", order=3)
def c_get_recent_logs(ctx: Ctx) -> None:
    """Not yet live-verified."""
    from .. import log

    # The verifier may run with a level above INFO; check only when tool calls are recorded.
    tool = ctx.tools["get_routing_config"]
    fn = tool.fn if hasattr(tool, "fn") else tool
    fn()

    got = ctx.call("get_recent_logs", level="DEBUG", tool="get_routing_config", limit=20)
    check(isinstance(got, dict) and got.get("ok") is True and got.get("read_only") is True,
          f"get_recent_logs failed: {got}")
    records = got.get("records")
    check(isinstance(records, list) and len(records) <= 20, f"unexpected records: {got}")
    path = Path(log.log_directory()) / "server.jsonl"
    if log.S.config.get("level", 20) <= 20:
        check(path.is_file(), "server.jsonl was not written")
        ends = [r for r in records if r.get("event") == "tool.end"]
        check(bool(ends), "no end record for get_routing_config")
        cid = ends[-1]["call_id"]
        traced = ctx.call("get_recent_logs", level="DEBUG", call_id=cid, limit=50)
        events = [r.get("event") for r in traced.get("records", [])]
        check("tool.start" in events and "tool.end" in events, f"call trace incomplete: {events}")
        disk = [r for r in disk_records() if r.get("call_id") == cid]
        check(traced["records"] == [log.redact(r, max_str=6000, max_items=60, max_depth=8, _budget=[2000]) for r in disk],
              "get_recent_logs differs from the log file on disk")

    warnings = ctx.call("get_recent_logs", limit=20)
    check(all(log.parse_level(r.get("level")) >= 30 for r in warnings.get("records", [])),
          "default level returned records below WARNING")
    missing = str(uuid.uuid4())
    empty = ctx.call("get_recent_logs", level="DEBUG", call_id=missing)
    check(empty.get("ok") is True and empty.get("records") == [], f"unknown call_id returned records: {empty}")
    bad = ctx.call_expect_error("get_recent_logs", level="NOT_A_LEVEL")
    check(bad is not None, "invalid log level was not rejected")
    ctx.note("logging", {"log_file": got.get("log_file"), "records": len(records)})
