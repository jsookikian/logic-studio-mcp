"""CLI: python -m logic_studio_mcp.verify [options]

Live-verifies every registered MCP tool against a dedicated scratch project in Logic Pro.
"""
from __future__ import annotations

import argparse
import sys


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m logic_studio_mcp.verify",
                                description="Live-verify logic-studio-mcp tools against a scratch Logic project.")
    p.add_argument("--only", action="append", help="run only these tools (repeatable or comma-separated)")
    p.add_argument("--module", action="append", help="run only cases from these case modules, e.g. cases_tracks")
    p.add_argument("--since-failed", action="store_true", help="rerun only tools that failed or were skipped in the last run")
    p.add_argument("--start-at", metavar="CASE", help="resume run starting from this case name in ordered list")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--stop-on-fail", action="store_true", help="stop at the first failing case")
    g.add_argument("--continue-on-fail", action="store_true", help="keep going after failures (default)")
    p.add_argument("--timeout", type=float, default=120.0, help="per-case timeout in seconds (default 120)")
    p.add_argument("--scratch", help="scratch project path (default ~/Music/Logic/_lsm_verify_scratch.logicx)")
    p.add_argument("--template", help="template to copy when the scratch project does not exist yet")
    p.add_argument("--runs-dir", help="where run reports go (default ~/lsm-verify-runs)")
    p.add_argument("--keep-open", action="store_true", help="leave the scratch project open at the end")
    p.add_argument("--allow-missing", action="store_true",
                   help="run covered tools even if some registered tools have no case (still exits 2)")
    p.add_argument("--list", action="store_true", help="list cases in run order and check coverage; does not touch Logic")
    p.add_argument("--check-coverage", action="store_true", help="same as --list")
    p.add_argument("--no-status", action="store_true", help="do not update verify/status.json and docs/TOOL_STATUS.md")
    p.add_argument("--max-run-seconds", type=float, default=3600.0, help="whole-run watchdog limit in seconds (default 3600)")
    p.add_argument("--isolate", action="store_true", help="run each case in a separate subprocess instead of fast in-process batch mode")
    p.add_argument("--diagnose", metavar="CASE", help="rerun a single case at TRACE level and print its 5-line failure summary.md")
    p.add_argument("--entry-states", metavar="STATES", help="run matrix across starting states: all or comma-separated (multi_select,mixer_open,editor_open,automation_on,plugin_open,transport_playing)")
    return p


def main(argv: list[str] | None = None) -> int:
    opts = build_parser().parse_args(argv)
    if opts.check_coverage:
        opts.list = True
    from .runner import run
    if opts.diagnose:
        import os as _os
        from .. import log as _log_mod
        _os.environ["LOGIC_MCP_LOG_LEVEL"] = "TRACE"
        _log_mod.configure(force=True, level="TRACE")
        opts.only = [opts.diagnose]
        opts.no_status = True
        opts.keep_open = True
    if opts.entry_states:
        from .matrix import ENTRY_STATES, run_matrix
        st_list = list(ENTRY_STATES) if opts.entry_states.strip().lower() == "all" else [x.strip() for x in opts.entry_states.split(",") if x.strip()]
        code, report = run_matrix(opts, st_list)
    else:
        code, report = run(opts)
    if opts.diagnose:
        for r in report.get("results", []):
            if r.get("tool") == opts.diagnose:
                if r.get("failure_summary"):
                    print("\n--- FAILURE SUMMARY ---")
                    print(r["failure_summary"].rstrip())
                else:
                    print(f"\n--- DIAGNOSE: {opts.diagnose} status={r.get('status')} ---")
    s = report.get("summary", {})
    print(f"summary: {s}")
    if report.get("reports"):
        print(f"report: {report['reports'].get('markdown')}")
    return code


if __name__ == "__main__":
    sys.exit(main())
