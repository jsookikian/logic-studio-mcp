"""Multi-starting-state verification matrix runner (--entry-states).

Runs a selected set of verification cases from deliberately varied Logic Pro UI
starting states to verify that tools establish their own preconditions and
restore what they changed without closing pre-existing user windows.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import preconditions as pre
from . import runner as R
from .fixtures import ensure_fixture
from .registry import load_cases, registered_tools
from .safety import ScratchGuard, scratch_path

ENTRY_STATES = (
    "multi_select",
    "mixer_open",
    "editor_open",
    "automation_on",
    "plugin_open",
    "transport_playing",
)


def _setup_entry_state(state: str, fixtures: dict[str, Any]) -> dict[str, Any]:
    """Configure Logic Pro into one deliberate starting state. Returns cleanup token."""
    from ..regions import _get_logic_app
    from ..plugins import _get_main_window

    _, app = _get_logic_app(activate=True)
    main_win = _get_main_window(app)
    token: dict[str, Any] = {"state": state, "opened_plugin_track": None}

    # Always start from stopped transport and no stray menus/dialogs
    pre._dismiss_blocking_ui(app, main_win)
    pre.set_transport_playing(app, False)

    t_b = fixtures.get("track_b") or "LSMV B"
    t_c = fixtures.get("track_c") or "Natural Strum"

    if state == "multi_select":
        pre.set_automation_view(app, main_win, False)
        pre.set_pane_state(app, "Mixer", False)
        pre.set_pane_state(app, "Editors", False)
        from ..architecture import _select_headers
        _select_headers(app, [t_b, t_c])
    elif state == "mixer_open":
        pre.set_automation_view(app, main_win, False)
        pre.set_pane_state(app, "Editors", False)
        pre.set_pane_state(app, "Mixer", True)
    elif state == "editor_open":
        pre.set_automation_view(app, main_win, False)
        pre.set_pane_state(app, "Mixer", False)
        pre.set_pane_state(app, "Editors", True)
    elif state == "automation_on":
        pre.set_pane_state(app, "Mixer", False)
        pre.set_pane_state(app, "Editors", False)
        pre.set_automation_view(app, main_win, True)
    elif state == "plugin_open":
        pre.set_automation_view(app, main_win, False)
        pre.set_pane_state(app, "Mixer", False)
        pre.set_pane_state(app, "Editors", False)
        from .. import plugins as P
        # Ensure stock Gain is on track_b and open its plugin window (simulating a user open plugin)
        try:
            existing = P.list_track_plugins(t_b)
            gain_slot = next((p.get("slot") for p in existing if "gain" in str(p.get("name", "")).lower()), None)
            if gain_slot is None:
                P.insert_plugin(t_b, "Utility > Gain")
                existing = P.list_track_plugins(t_b)
                gain_slot = next((p.get("slot") for p in existing if "gain" in str(p.get("name", "")).lower()), 1)
            P.open_plugin(t_b, int(gain_slot or 1))
            token["opened_plugin_track"] = t_b
            time.sleep(0.2)
        except Exception as exc:
            token["setup_warning"] = str(exc)
    elif state == "transport_playing":
        pre.set_automation_view(app, main_win, False)
        pre.set_pane_state(app, "Mixer", False)
        pre.set_pane_state(app, "Editors", False)
        pre.set_transport_playing(app, True)
        time.sleep(0.15)
    else:
        raise ValueError(f"Unknown entry state: {state!r}. Valid: {ENTRY_STATES}")
    return token


def _teardown_entry_state(token: dict[str, Any]) -> None:
    from ..regions import _get_logic_app
    from .. import plugins as P
    try:
        _, app = _get_logic_app(activate=False)
        pre.set_transport_playing(app, False)
        if token.get("opened_plugin_track"):
            P.close_plugin_windows()
    except Exception:
        pass


def _diff_closed_windows(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    bw = set(before.get("windows") or [])
    aw = set(after.get("windows") or [])
    closed = sorted(bw - aw)
    return [f"{t} ({s})" if s else t for t, s in closed if " - Tracks" not in t]


def run_matrix(options: Any, states: list[str]) -> tuple[int, dict[str, Any]]:
    """Run selected verification cases across each entry state and write matrix.json + matrix.md."""
    tools = registered_tools()
    cases = load_cases()
    runs_dir = Path(options.runs_dir).expanduser() if options.runs_dir else R.RUNS_DIR
    selected = R.select_tools(list(tools), cases, options.only, options.module, False, runs_dir)
    if not selected:
        raise RuntimeError("No tools matched --only / --module for --entry-states matrix run")

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-matrix"
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    scratch = scratch_path(options.scratch)

    guard = ScratchGuard(scratch, template=Path(options.template).expanduser() if options.template else None)
    guard.prepare()
    fx_info: dict[str, Any] = {}
    fx_status: dict[str, Any] = {}
    # Seed base tracks fixture once so multi_select / plugin_open have LSMV A/B/C
    from .model import Ctx
    _seed_ctx = Ctx(tools=tools, run_dir=run_dir, scratch=scratch, fixtures=fx_info)
    ensure_fixture(_seed_ctx, "tracks", fx_status)
    ensure_fixture(_seed_ctx, "region", fx_status)

    matrix: dict[str, dict[str, Any]] = {t: {} for t in selected}
    total_pass = 0
    total_fail = 0
    total_leaks = 0
    t_all = time.monotonic()

    try:
        for state in states:
            print(f"\n=== ENTRY STATE: {state} ===", flush=True)
            for idx, tool in enumerate(selected, 1):
                case = cases[tool]
                timeout_s = R.case_timeout_s(tool, case, options.timeout)
                token = _setup_entry_state(state, fx_info)
                before_ui = R._snapshot_ui_state()
                from .. import outcome as _outcome
                _outcome.clear_state_unknown("matrix_isolation")
                for _ephem in ("stack", "automation"):
                    fx_status.pop(_ephem, None)
                t_cell = time.monotonic()
                res = R.run_case_inproc(tool, case, tools, run_dir, scratch, fx_info, fx_status, timeout_s)
                cell_ms = int(round((time.monotonic() - t_cell) * 1000))
                after_ui = R._snapshot_ui_state()
                leak = R._diff_ui_state(before_ui, after_ui)
                closed_pre = _diff_closed_windows(before_ui, after_ui)
                if closed_pre:
                    leak["closed_preexisting_windows"] = closed_pre
                _teardown_entry_state(token)
                if res.get("status") != "pass":
                    try:
                        R._reconcile_unknown_state("matrix_cell_cleanup")
                    except Exception:
                        pass
                R._per_case_hygiene()

                st = str(res.get("status") or "fail")
                ms = int(res.get("duration_ms") or cell_ms)
                err = str(res.get("error") or res.get("skip_reason") or res.get("reason") or "")[:200]
                if st == "pass":
                    total_pass += 1
                else:
                    total_fail += 1
                if leak:
                    total_leaks += 1
                matrix[tool][state] = {
                    "status": st,
                    "elapsed_ms": ms,
                    "error": err,
                    "leak": leak,
                }
                leak_tag = f" LEAK={list(leak.keys())}" if leak else ""
                err_tag = f" - {err}" if st != "pass" and err else ""
                print(f"  [{idx}/{len(selected)}] {tool:32s} {st.upper():7s} {ms:5d}ms{leak_tag}{err_tag}", flush=True)
    finally:
        if not options.keep_open:
            guard.teardown()

    wall_s = round(time.monotonic() - t_all, 2)
    # Render markdown table
    hdr = "| Tool | " + " | ".join(states) + " |"
    sep = "|---|" + "|".join(["---"] * len(states)) + "|"
    rows = [hdr, sep]
    for tool in selected:
        cells = []
        for st in states:
            c = matrix[tool].get(st, {})
            s = c.get("status", "?")
            lk = c.get("leak") or {}
            tag = "PASS" if s == "pass" else "FAIL"
            if lk:
                tag += " (leak)"
            cells.append(tag)
        rows.append(f"| `{tool}` | " + " | ".join(cells) + " |")
    md = "\n".join([
        f"# Entry-State Matrix ({run_id})",
        f"- States: {states}",
        f"- Total: {total_pass + total_fail} | Pass: {total_pass} | Fail: {total_fail} | Cells with leaks: {total_leaks} | Wall: {wall_s}s",
        "",
        *rows,
        "",
    ])
    (run_dir / "matrix.json").write_text(json.dumps({"run_id": run_id, "states": states, "wall_s": wall_s, "pass": total_pass, "fail": total_fail, "leaks": total_leaks, "matrix": matrix}, indent=2))
    (run_dir / "matrix.md").write_text(md)
    print("\n" + md, flush=True)
    return (0 if total_fail == 0 else 1), {
        "summary": {"pass": total_pass, "fail": total_fail, "leaks": total_leaks, "wall_time_s": wall_s},
        "reports": {"markdown": str(run_dir / "matrix.md"), "json": str(run_dir / "matrix.json")},
    }
