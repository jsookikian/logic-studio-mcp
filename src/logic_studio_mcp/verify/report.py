"""JSON / Markdown reports and the tool-status registry."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "pyproject.toml").is_file():
            return p
    return Path.cwd()


STATUS_JSON = Path("verify") / "status.json"
STATUS_MD = Path("docs") / "TOOL_STATUS.md"


def write_reports(run_dir: Path, report: dict[str, Any]) -> dict[str, str]:
    run_dir.mkdir(parents=True, exist_ok=True)
    js = run_dir / "report.json"
    md = run_dir / "report.md"
    js.write_text(json.dumps(report, indent=2, default=str) + "\n")
    md.write_text(render_markdown(report))
    return {"json": str(js), "markdown": str(md)}


def render_markdown(report: dict[str, Any]) -> str:
    s = report.get("summary", {})
    lines = [
        "# Live verification report",
        "",
        f"- Date: {report.get('date')}",
        f"- Logic Pro: {report.get('logic_version')}",
        f"- Scratch project: {report.get('scratch')}",
        f"- Registered tools: {s.get('registered')} | cases: {s.get('cases')} | "
        f"pass: {s.get('pass')} | fail: {s.get('fail')} | skip: {s.get('skip')} | missing case: {s.get('missing')}",
        f"- Mode: {report.get('mode', 'batch')} | Wall time: {report.get('wall_time_s', s.get('wall_time_s', '?'))}s",
        "",
    ]
    durs_ms = []
    for r in report.get("results", []):
        if r.get("status") != "not_run" and isinstance(r.get("duration_s"), (int, float)):
            durs_ms.append((r["tool"], round(float(r["duration_s"]) * 1000.0, 1), r.get("status")))
    if durs_ms:
        vals = sorted(x[1] for x in durs_ms)
        med = vals[len(vals) // 2]
        lines.insert(-1, f"- Per-tool case latency: median {med:.1f} ms across {len(vals)} tools")
        slowest = sorted(durs_ms, key=lambda x: x[1], reverse=True)[:15]
        lines += ["## Slowest 15 tools", "", "| Rank | Tool | Duration (ms) | Status |", "| --- | --- | --- | --- |"]
        for i, (tname, ms, st) in enumerate(slowest, 1):
            lines.append(f"| {i} | {tname} | {ms:.1f} | {st} |")
        lines.append("")
    if report.get("aborted"):
        lines += [f"**Run aborted:** {report['aborted']}", ""]
    if report.get("timeout_hits"):
        lines += ["## Timeout hits", ""]
        lines += [f"- {t}" for t in report["timeout_hits"]] + [""]
    if report.get("missing_cases"):
        lines += ["## Tools without a verification case", ""]
        lines += [f"- {t}" for t in report["missing_cases"]] + [""]
    lines += ["## Results", "", "| Tool | Status | Duration (s) | Error / reason | Evidence |", "| --- | --- | --- | --- | --- |"]
    for r in report.get("results", []):
        err = str(r.get("error") or r.get("reason") or "").replace("|", "\\|").replace("\n", " ")
        ev = ", ".join(sorted((r.get("evidence") or {}).keys()))
        lines.append(f"| {r['tool']} | {r['status']} | {r.get('duration_s', '')} | {err[:300]} | {ev[:200]} |")
    lines.append("")
    if report.get("teardown"):
        lines += ["## Teardown", "", "    " + json.dumps(report["teardown"], default=str), ""]
    return "\n".join(lines)


def update_status_registry(report: dict[str, Any], root: Path | None = None) -> dict[str, str]:
    """Merge this run's results into verify/status.json and regenerate docs/TOOL_STATUS.md.

    Format (kept deliberately simple so other branches can merge it):
    {"schema": 1, "logic_version": ..., "updated": ..., "tools": {name: {"status", "live_verified", "date", "logic_version", "reason"}}}
    Tools not run this time keep their previous entry. Tools no longer registered are dropped.
    """
    root = root or repo_root()
    path = root / STATUS_JSON
    data: dict[str, Any] = {"schema": 1, "tools": {}}
    if path.is_file():
        try:
            old = json.loads(path.read_text())
            if isinstance(old, dict) and isinstance(old.get("tools"), dict):
                data = old
        except Exception:
            pass
    now = report.get("date") or datetime.now().astimezone().isoformat(timespec="seconds")
    lv = report.get("logic_version")
    tools = data.setdefault("tools", {})
    registered = set(report.get("registered_tools") or [])
    for r in report.get("results", []):
        if r["status"] == "not_run":
            continue
        tools[r["tool"]] = {
            "status": r["status"],
            "live_verified": r["status"] == "pass",
            "date": now,
            "logic_version": lv,
            "reason": r.get("error") or r.get("reason") or "",
        }
    for t in report.get("missing_cases") or []:
        tools.setdefault(t, {"status": "no_case", "live_verified": False, "date": now, "logic_version": lv,
                             "reason": "no verification case"})
    if registered:
        for t in list(tools):
            if t not in registered:
                del tools[t]
        for t in registered:
            tools.setdefault(t, {"status": "not_run", "live_verified": False, "date": None, "logic_version": None,
                                 "reason": "not run yet"})
    data["schema"] = 1
    data["logic_version"] = lv
    data["updated"] = now
    data["tools"] = dict(sorted(tools.items()))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    md = root / STATUS_MD
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(render_status_markdown(data))
    # tool_status.py (the registry behind logic://tools/catalog) reads verify/status.json,
    # so there is one source of truth for live-verification status.
    return {"status_json": str(path), "status_md": str(md)}


def render_status_markdown(data: dict[str, Any]) -> str:
    tools = data.get("tools", {})
    verified = sum(1 for v in tools.values() if v.get("live_verified"))
    lines = [
        "# Tool status (live verification)",
        "",
        "Source of truth: verify/status.json, written by the live verifier and read by tool_status.py (logic://tools/catalog).",
        "",
        "Generated by the live verifier (python -m logic_studio_mcp.verify) from real runs against Logic Pro. Do not edit by hand.",
        "",
        f"- Updated: {data.get('updated')}",
        f"- Logic Pro: {data.get('logic_version')}",
        f"- Live-verified: {verified} / {len(tools)}",
        "",
        "| Tool | Status | Live-verified | Date | Logic | Note |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, v in tools.items():
        note = str(v.get("reason") or "").replace("|", "\\|").replace("\n", " ")[:200]
        lines.append(f"| {name} | {v.get('status')} | {'yes' if v.get('live_verified') else 'no'} | "
                     f"{v.get('date') or ''} | {v.get('logic_version') or ''} | {note} |")
    lines.append("")
    return "\n".join(lines)
