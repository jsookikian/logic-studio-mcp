"""Auto failure bundle capture and explain_last_failure self-diagnosis helper."""
from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any


def _default_runs_dir() -> Path:
    return Path(os.environ.get("LOGIC_MCP_VERIFY_RUNS_DIR", "~/lsm-verify-runs")).expanduser()


def _default_server_log() -> Path:
    return Path(os.environ.get("LOGIC_MCP_LOG_DIR", "~/Library/Logs/logic-studio-mcp")).expanduser() / "server.jsonl"


def _ax_node_info(el: Any) -> dict[str, Any]:
    import ApplicationServices as AS

    def attr(k: str) -> Any:
        err, val = AS.AXUIElementCopyAttributeValue(el, k, None)
        return val if err == 0 else None

    role = str(attr("AXRole") or "")
    title = str(attr("AXTitle") or "")
    desc = str(attr("AXDescription") or "")
    ident = str(attr("AXIdentifier") or "")
    val = attr("AXValue")
    if val is not None and not isinstance(val, (str, int, float, bool)):
        val = str(val)[:120]
    elif isinstance(val, str) and len(val) > 120:
        val = val[:120] + "..."
    enabled = attr("AXEnabled")
    err_a, acts = AS.AXUIElementCopyActionNames(el, None)
    actions = [str(a).splitlines()[0] for a in (acts or [])] if err_a == 0 else []
    rect = None
    try:
        from ..plugins import _rect
        r = _rect(el)
        if r is not None:
            rect = [round(float(x), 1) for x in r]
    except Exception:
        pass
    out: dict[str, Any] = {"role": role}
    if title:
        out["title"] = title[:120]
    if desc:
        out["description"] = desc[:120]
    if ident:
        out["identifier"] = ident[:80]
    if val is not None:
        out["value"] = val
    if enabled is not None:
        out["enabled"] = bool(enabled)
    if actions:
        out["actions"] = actions[:12]
    if rect is not None:
        out["rect"] = rect
    return out


def _ax_tree(el: Any, max_depth: int = 3, max_children: int = 25) -> dict[str, Any]:
    import ApplicationServices as AS

    node = _ax_node_info(el)
    if max_depth <= 0:
        return node
    err, ch = AS.AXUIElementCopyAttributeValue(el, "AXChildren", None)
    if err == 0 and ch:
        kids = list(ch)
        node["children_total"] = len(kids)
        node["children"] = [_ax_tree(c, max_depth - 1, max_children) for c in kids[:max_children]]
    return node


def capture_windows_and_ax() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Capture open Logic windows/sheets/dialogs and a depth-limited AX snapshot of focused window/element."""
    windows: list[dict[str, Any]] = []
    snapshot: dict[str, Any] = {}
    try:
        import ApplicationServices as AS
        from ..plugins import _get_logic_app

        _, app = _get_logic_app(activate=False)
        err_w, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
        if err_w == 0 and wins:
            for w in list(wins)[:20]:
                info = _ax_node_info(w)
                err_sr, sr = AS.AXUIElementCopyAttributeValue(w, "AXSubrole", None)
                if err_sr == 0 and sr:
                    info["subrole"] = str(sr)
                windows.append(info)
        err_fw, fw = AS.AXUIElementCopyAttributeValue(app, "AXFocusedWindow", None)
        if err_fw == 0 and fw is not None:
            snapshot["focused_window"] = _ax_tree(fw, max_depth=2, max_children=20)
            # Targeted subtrees: track headers + inspector strips (so ax_snapshot.json includes them)
            def _gattr(e, k):
                er, v = AS.AXUIElementCopyAttributeValue(e, k, None)
                return v if er == 0 else None
            _th, _in = [], []
            _st, _vis = [(fw, 0)], 0
            while _st and _vis < 2500:
                _el, _d = _st.pop()
                _vis += 1
                _r = str(_gattr(_el, "AXRole") or "")
                _desc = str(_gattr(_el, "AXDescription") or "")
                if _r == "AXLayoutArea" and "track" in _desc.lower() and "header" in _desc.lower():
                    for _it in (_gattr(_el, "AXChildren") or [])[:30]:
                        _th.append({"name": str(_gattr(_it, "AXDescription") or _gattr(_it, "AXTitle") or ""), "selected": bool(_gattr(_it, "AXSelected")), "role": str(_gattr(_it, "AXRole") or "")})
                    continue
                if _r == "AXGroup" and _desc == "Inspector":
                    _ist = [(_el, 0)]
                    while _ist:
                        _ie, _id = _ist.pop()
                        if str(_gattr(_ie, "AXRole") or "") == "AXLayoutItem":
                            _in.append({"name": str(_gattr(_ie, "AXDescription") or ""), "role": "AXLayoutItem"})
                            continue
                        if _id < 6:
                            _ist.extend((_k, _id + 1) for _k in (_gattr(_ie, "AXChildren") or []))
                    continue
                if _d < 7:
                    _st.extend((_k, _d + 1) for _k in (_gattr(_el, "AXChildren") or []))
            snapshot["track_headers"] = _th
            snapshot["inspector_strips"] = _in
        err_fe, fe = AS.AXUIElementCopyAttributeValue(app, "AXFocusedUIElement", None)
        if err_fe == 0 and fe is not None:
            snapshot["focused_element"] = _ax_tree(fe, max_depth=2, max_children=15)
            ancestors: list[dict[str, Any]] = []
            cur = fe
            for _ in range(5):
                err_p, par = AS.AXUIElementCopyAttributeValue(cur, "AXParent", None)
                if err_p != 0 or par is None:
                    break
                ancestors.append(_ax_node_info(par))
                cur = par
            snapshot["focused_ancestors"] = ancestors
    except Exception as exc:
        snapshot["capture_error"] = f"{type(exc).__name__}: {exc}"
    return windows, snapshot


def capture_mcu_snapshot() -> dict[str, Any]:
    try:
        from . import observe as obs
        st = obs.mcu_state(0.05)
        return {
            "channels": [(c.get("channel"), c.get("name"), c.get("fader_db"), c.get("pan"), c.get("mute"), c.get("solo")) for c in st.get("channels", [])],
            "lcd_row1": st.get("lcd_row1"),
            "lcd_row2": st.get("lcd_row2"),
            "transport": st.get("transport"),
        }
    except Exception as exc:
        return {"capture_error": f"{type(exc).__name__}: {exc}"}


def extract_case_trace(tool: str, calls: list[dict[str, Any]], *, log_path: Path | None = None, max_lines: int = 400) -> list[dict[str, Any]]:
    """Extract only log lines belonging to this case (matched by call_id or case name) from server.jsonl."""
    lp = log_path or _default_server_log()
    if not lp.exists():
        return []
    call_ids = {str(c.get("call_id")) for c in calls if isinstance(c, dict) and c.get("call_id")}
    matched: list[dict[str, Any]] = []
    try:
        lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()[-3000:]
    except Exception:
        return []
    for raw in lines:
        try:
            d = json.loads(raw)
        except Exception:
            continue
        if d.get("step") == "mcu.feedback":
            continue
        cid = d.get("call_id")
        if (cid and str(cid) in call_ids) or (d.get("pid") in (None, os.getpid()) and (d.get("case_id") == tool or d.get("case") == tool)):
            matched.append(d)
    return matched[-max_lines:]


def infer_failure_details(result: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    """Infer failing_step, route, expected, and observed from the case result and semantic trace."""
    failing_step = result.get("failing_step") or ""
    route = result.get("route") or ""
    expected = result.get("expected")
    observed = result.get("observed")

    for entry in reversed(trace):
        if not failing_step and entry.get("step"):
            failing_step = str(entry["step"])
        if not route and entry.get("route"):
            route = str(entry["route"])
        if expected is None and entry.get("expected") is not None:
            expected = entry.get("expected")
        if observed is None and entry.get("observed") is not None:
            observed = entry.get("observed")
        if failing_step and route and expected is not None and observed is not None:
            break

    if not failing_step:
        calls = result.get("calls") or []
        if calls:
            last = calls[-1]
            failing_step = f"call {last.get('tool', result.get('tool', ''))}"
            if not route and isinstance(last.get("result"), dict):
                route = str(last["result"].get("route") or last["result"].get("method") or "")
    if not failing_step:
        failing_step = "timeout" if result.get("timed_out") else "verify_check"

    err = str(result.get("error") or result.get("reason") or "")
    if expected is None and observed is None and "!=" in err:
        parts = err.split("!=", 1)
        observed = parts[0].strip()
        expected = parts[1].strip()
    return {
        "failing_step": failing_step,
        "route": route or "unknown",
        "expected": expected,
        "observed": observed,
    }


def write_failure_bundle(
    run_dir: Path,
    tool: str,
    result: dict[str, Any],
    *,
    capture_live: bool = True,
    log_path: Path | None = None,
) -> dict[str, Any]:
    """Write ~/lsm-verify-runs/<ts>/failures/<case>/ with trace, AX snapshot, windows, MCU, screenshot, and 5-line summary.md."""
    bdir = run_dir / "failures" / tool
    bdir.mkdir(parents=True, exist_ok=True)

    trace = extract_case_trace(tool, result.get("calls") or [], log_path=log_path)
    (bdir / "trace.jsonl").write_text(
        "\n".join(json.dumps(x, default=str) for x in trace) + ("\n" if trace else ""),
        encoding="utf-8",
    )

    if capture_live:
        windows, ax_snap = capture_windows_and_ax()
        mcu_snap = capture_mcu_snapshot()
    else:
        windows, ax_snap, mcu_snap = [], {}, {}

    (bdir / "windows.json").write_text(json.dumps(windows, indent=2, default=str), encoding="utf-8")
    (bdir / "ax_snapshot.json").write_text(json.dumps(ax_snap, indent=2, default=str), encoding="utf-8")
    (bdir / "mcu_state.json").write_text(json.dumps(mcu_snap, indent=2, default=str), encoding="utf-8")

    shot_dest = None
    shot_src = result.get("screenshot")
    if shot_src and Path(shot_src).exists():
        shot_dest = str(bdir / "screenshot.png")
        try:
            shutil.copy2(shot_src, shot_dest)
        except Exception:
            shot_dest = str(shot_src)

    details = infer_failure_details(result, trace)
    failure_doc = {
        "case": tool,
        "status": result.get("status"),
        "timed_out": bool(result.get("timed_out")),
        "blocked_by": result.get("blocked_by"),
        "failing_step": details["failing_step"],
        "route": details["route"],
        "expected": details["expected"],
        "observed": details["observed"],
        "error": result.get("error") or result.get("reason") or "",
        "traceback": result.get("traceback") or "",
        "screenshot": shot_dest,
        "evidence": result.get("evidence") or {},
        "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    (bdir / "failure.json").write_text(json.dumps(failure_doc, indent=2, default=str), encoding="utf-8")

    err_line = str(failure_doc["error"]).splitlines()[0][:180]
    exp_obs = (
        f"expected={details['expected']!r} vs observed={details['observed']!r}"
        if (details["expected"] is not None or details["observed"] is not None)
        else "expected/observed=see error"
    )
    win_titles = [w.get("title") or w.get("subrole") or w.get("role") for w in windows[:4]]
    bt = chr(96)
    summary_lines = [
        f"1. Case {bt}{tool}{bt} ({failure_doc['status']}) failed at step {bt}{details['failing_step']}{bt} via route {bt}{details['route']}{bt}.",
        f"2. Error: {err_line}",
        f"3. State: {exp_obs}",
        f"4. Logic windows: {win_titles} | trace_lines={len(trace)}",
        f"5. Bundle: {bdir}",
    ]
    summary_md = "\n".join(summary_lines) + "\n"
    (bdir / "summary.md").write_text(summary_md, encoding="utf-8")

    try:
        ptr = run_dir.parent / "latest_failure.json"
        ptr.write_text(
            json.dumps({"case": tool, "run_dir": str(run_dir), "bundle_dir": str(bdir), "updated_at": failure_doc["captured_at"]}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass

    return {
        "bundle_dir": str(bdir),
        "summary_md": summary_md,
        "failing_step": details["failing_step"],
        "route": details["route"],
        "expected": details["expected"],
        "observed": details["observed"],
    }


def explain_last_failure(case_name: str | None = None, runs_dir: str | None = None) -> dict[str, Any]:
    """Read the latest auto failure bundle (or the latest bundle for case_name) for self-diagnosis."""
    base = Path(runs_dir).expanduser() if runs_dir else _default_runs_dir()
    bdir: Path | None = None

    if case_name:
        if base.exists():
            run_dirs = sorted([p for p in base.iterdir() if p.is_dir() and p.name != "latest"], reverse=True)
            for rd in run_dirs:
                cand = rd / "failures" / case_name
                if cand.is_dir() and (cand / "failure.json").exists():
                    bdir = cand
                    break
    else:
        ptr = base / "latest_failure.json"
        if ptr.exists():
            try:
                p = Path(json.loads(ptr.read_text(encoding="utf-8")).get("bundle_dir", ""))
                if p.is_dir() and (p / "failure.json").exists():
                    bdir = p
            except Exception:
                pass
        if bdir is None and base.exists():
            cands = sorted(base.glob("*/failures/*/failure.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            if cands:
                bdir = cands[0].parent

    if bdir is None or not (bdir / "failure.json").exists():
        return {"found": False, "case": case_name, "runs_dir": str(base), "message": "No failure bundle found."}

    failure = json.loads((bdir / "failure.json").read_text(encoding="utf-8"))
    summary_md = (bdir / "summary.md").read_text(encoding="utf-8") if (bdir / "summary.md").exists() else ""
    windows = json.loads((bdir / "windows.json").read_text(encoding="utf-8")) if (bdir / "windows.json").exists() else []
    mcu_state = json.loads((bdir / "mcu_state.json").read_text(encoding="utf-8")) if (bdir / "mcu_state.json").exists() else {}
    trace_lines = []
    if (bdir / "trace.jsonl").exists():
        for raw in (bdir / "trace.jsonl").read_text(encoding="utf-8").splitlines()[-25:]:
            try:
                trace_lines.append(json.loads(raw))
            except Exception:
                pass
    return {
        "found": True,
        "case": failure.get("case"),
        "bundle_dir": str(bdir),
        "summary_md": summary_md,
        "failure": failure,
        "windows": windows,
        "mcu_state": mcu_state,
        "trace_tail": trace_lines,
    }
