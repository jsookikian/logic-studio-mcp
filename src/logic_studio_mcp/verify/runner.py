"""Live verification runner.

Default mode (batch): runs Logic-driving cases sequentially inside one long-lived process (shared
MCU connection, shared fixtures, cached AX lookups, SIGALRM per-case timeout) while offline cases
that do not touch Logic run in parallel worker processes alongside the Logic queue.

Pass --isolate to run each case in its own spawned subprocess (slower, useful for debugging hangs).
The parent owns the scratch-project guard, Master-fader monitoring, screenshots and reports.
"""
from __future__ import annotations

from .. import log as _log

import concurrent.futures
import json
import os
import re
import shutil
import multiprocessing as mp
import signal
import subprocess
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from . import observe as obs
from ._offline_worker import run_offline_worker as _offline_worker_fn
from .fixtures import ensure_fixture
from .model import BlockedCase, Ctx, SkipCase
from .registry import coverage, expand_with_dependencies, load_cases, order_cases, registered_tools
from .report import repo_root, update_status_registry, write_reports
from .safety import SafetyError, ScratchGuard, is_scratch, scratch_path

RUNS_DIR = Path("~/lsm-verify-runs").expanduser()

# Tools that never touch Logic Pro or Accessibility and can safely run in parallel workers.
OFFLINE_TOOLS = frozenset({
    "ab_reference",
    "analyze_mix",
    "check_phase_alignment",
    "mono_check",
    "list_uad_dsp_usage",
    "suggest_native_swap",
    "get_apollo_status",
    "get_apollo_monitor_state",
    "offline_read_project",
    "get_recent_logs", "explain_last_failure",
    "write_midi_file",
    "read_midi_file",
    "get_routing_config",
})


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def screenshot(path: Path) -> str | None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _wid = None
        try:
            import Quartz as _Q
            _cands = [
                (w.get("kCGWindowBounds", {}).get("Width", 0) * w.get("kCGWindowBounds", {}).get("Height", 0), int(w["kCGWindowNumber"]))
                for w in (_Q.CGWindowListCopyWindowInfo(_Q.kCGWindowListOptionOnScreenOnly, _Q.kCGNullWindowID) or [])
                if __import__("logic_studio_mcp.logic_app", fromlist=["is_logic_process_name"]).is_logic_process_name(w.get("kCGWindowOwnerName")) and w.get("kCGWindowLayer", 0) == 0 and w.get("kCGWindowNumber")
            ]
            if _cands:
                _wid = max(_cands)[1]
        except Exception:
            _wid = None
        _cmd = ["screencapture", "-x", "-l", str(_wid), str(path)] if _wid else ["screencapture", "-x", str(path)]
        _log.subprocess_run(_cmd, capture_output=True, timeout=15)
        return str(path) if path.is_file() else None
    except Exception:
        return None


def _master_raw() -> int | None:
    try:
        v = obs.master_fader().get("fader_raw")
        return int(v) if v is not None else None
    except Exception:
        return None


def _snapshot_io(ctx: Ctx) -> dict[str, dict[str, str]]:
    from .cases_routing_files import _io, _io_text
    out: dict[str, dict[str, str]] = {}
    for t in (ctx.track_a, ctx.track_b):
        try:
            io = _io(t)
            out[t] = {"input": _io_text(io, "input"), "output": _io_text(io, "output")}
        except Exception:
            pass
    return out


def _restore_io(ctx: Ctx, snap: dict[str, dict[str, str]]) -> list[str]:
    from .cases_routing_files import _io, _io_text
    notes = []
    for t, want in snap.items():
        try:
            cur = _io(t)
            for which, tool in (("input", "set_track_input"), ("output", "set_track_output")):
                if want.get(which) and _io_text(cur, which) != want[which]:
                    ctx.call(tool, track_name=t, path=want[which], confirm=True)
                    notes.append(f"restored {which} of {t!r} to {want[which]!r}")
        except Exception as exc:
            notes.append(f"could not restore I/O of {t!r}: {exc}")
    return notes



_HEAVY_PREFIXES = (
    "bounce_", "batch_bounce", "export_", "stem_splitter", "split_stems",
    "analyze_mastering", "extract_take", "mix_to_template", "create_template",
    "import_audio", "import_midi",
)
_PROJECT_PREFIXES = (
    "open_project", "open_recent", "close_project", "new_empty_project",
    "new_from_template", "save_project",
)
_DIALOG_PREFIXES = (
    "save_", "open_", "new_", "close_", "insert_", "load_",
    "set_project", "get_project", "set_smart_tempo", "get_smart_tempo",
    "get_monitoring", "set_monitoring", "get_metronome", "set_metronome",
    "get_recording", "set_recording", "get_cycle_recording", "set_cycle_recording",
    "bind_", "setup_osc", "teardown_osc", "organize_session",
    "set_track_color", "set_track_icon", "list_track_icons", "set_channel_format",
    "assign_tracks_to_group", "set_track_group", "create_stack", "create_track_stack",
    "create_session_player", "create_midi_region", "strip_silence", "normalize_region_gain",
    "list_track_io_options", "set_track_input", "set_track_output",
    "create_marker", "rename_marker", "edit_marker", "delete_marker",
)
_READ_PREFIXES = (
    "get_", "list_", "read_", "audit_", "inspect_", "doctor",
    "osc_surface_status", "support_bundle", "offline_read_project",
    "detect_tunes", "track_mapping", "analyze_mix", "mono_check",
    "ab_reference", "check_phase_alignment", "suggest_native_swap",
)


def case_timeout_s(tool: str, case: Any, default_timeout: float) -> float:
    """Per-case ceilings sized for multi-step setup/write/readback/cleanup while still catching hangs."""
    if getattr(case, "timeout_s", None):
        return float(case.timeout_s)
    if any(tool.startswith(p) for p in _HEAVY_PREFIXES):
        return min(120.0, max(60.0, float(default_timeout)))
    if any(tool.startswith(p) for p in _PROJECT_PREFIXES):
        return min(float(default_timeout), 75.0)
    if any(tool.startswith(p) for p in _DIALOG_PREFIXES):
        return min(float(default_timeout), 40.0)
    if any(tool.startswith(p) for p in _READ_PREFIXES):
        return min(float(default_timeout), 20.0)
    return min(float(default_timeout), 25.0)



def _reconcile_unknown_state(reason: str) -> str | None:
    """If outcome guard latched unknown_state after a timeout, perform a fresh AX read to reconcile."""
    try:
        from .. import outcome
        if not outcome.guard_status().get("unknown"):
            return None
        from .. import mixer_read
        snap = mixer_read.list_tracks_and_regions()
        if isinstance(snap, dict) and isinstance(snap.get("tracks"), list) and len(snap["tracks"]) > 0:
            outcome.clear_state_unknown(reason)
            return f"reconciled_unknown_state({len(snap['tracks'])}_tracks)"
    except Exception as exc:
        return f"reconcile_failed:{type(exc).__name__}"
    return None


def _recover_after_timeout() -> list[str]:
    """Zero-keystroke AX cleanup after a case timeout: cancel menus/dialogs, close plugin & stray windows."""
    notes: list[str] = []
    try:
        import AppKit
        import ApplicationServices as AS
        from ..logic_app import find_running_logic_app
        _a = find_running_logic_app()
        apps = [_a] if _a is not None else []
        if not apps:
            return ["Logic not running"]
        app_el = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
        try:
            AS.AXUIElementSetMessagingTimeout(app_el, 2.0)
        except Exception:
            pass
        try:
            from .. import popup_menu as pm
            pm.close_menus(pm.AXBackend(app_el))
            notes.append("closed_menus")
        except Exception:
            pass
        err, wins = AS.AXUIElementCopyAttributeValue(app_el, "AXWindows", None)
        for w in list(wins or []):
            _, sub = AS.AXUIElementCopyAttributeValue(w, "AXSubrole", None)
            _, title = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
            _, doc = AS.AXUIElementCopyAttributeValue(w, "AXDocument", None)
            _, kids = AS.AXUIElementCopyAttributeValue(w, "AXChildren", None)
            for c in list(kids or []):
                _, cr = AS.AXUIElementCopyAttributeValue(c, "AXRole", None)
                if cr in ("AXSheet", "AXDialog"):
                    s_stack = [c]
                    s_seen = 0
                    while s_stack and s_seen < 120:
                        b = s_stack.pop()
                        s_seen += 1
                        _, br = AS.AXUIElementCopyAttributeValue(b, "AXRole", None)
                        if br == "AXButton":
                            _, bt = AS.AXUIElementCopyAttributeValue(b, "AXTitle", None)
                            _, bd = AS.AXUIElementCopyAttributeValue(b, "AXDescription", None)
                            lbl = str(bt or "").strip() or str(bd or "").strip()
                            if lbl.lower() in ("cancel", "don't save", "dont save", "close", "ok"):
                                AS.AXUIElementPerformAction(b, "AXPress")
                                notes.append(f"pressed_sheet:{lbl}")
                                break
                        _, skids = AS.AXUIElementCopyAttributeValue(b, "AXChildren", None)
                        if skids:
                            s_stack.extend(skids)
            if not doc and sub in ("AXFloatingWindow", "AXDialog", "AXSystemDialog", "AXStandardWindow"):
                t_low = str(title or "").strip().lower()
                if "_lsm_verify_scratch" not in t_low:
                    _, cbtn = AS.AXUIElementCopyAttributeValue(w, "AXCloseButton", None)
                    if cbtn is not None:
                        AS.AXUIElementPerformAction(cbtn, "AXPress")
                        notes.append(f"closed_win:{title}")
        try:
            from ..plugins import close_plugin_windows
            close_plugin_windows()
            notes.append("closed_plugin_windows")
        except Exception:
            pass
    except Exception as exc:
        notes.append(f"recovery_err:{exc}")
    try:
        from ..outcome import clear_state_unknown
        if clear_state_unknown("verify_timeout_recovery"):
            notes.append("cleared_unknown_state_guard")
    except Exception:
        pass
    rec = _reconcile_unknown_state("timeout_recovery")
    if rec:
        notes.append(rec)
    return notes



@_log.live_logger
class _LiveLogger:
    """Streaming live visibility: run.log (flushed START/step/heartbeat/result lines), progress.json, latest symlink."""

    def __init__(self, run_dir: Path, runs_dir: Path, total: int, started_at: str) -> None:
        import threading as _th
        self.run_dir = run_dir
        self.log_path = run_dir / "run.log"
        self.progress_path = run_dir / "progress.json"
        self.total = total
        self.done = 0
        self.counts = {"pass": 0, "fail": 0, "skip": 0, "blocked": 0, "timeouts": 0}
        self.started_at = started_at
        self.t0 = time.monotonic()
        self.last_failures: list[dict[str, Any]] = []
        self._lock = _th.Lock()
        self._current_case: str | None = None
        self._current_step: str | None = None
        self._case_t0: float = 0.0
        self._step_t0: float = 0.0
        self._case_timeout: float = 0.0
        self._stop_hb = _th.Event()
        self._fp = self.log_path.open("a", encoding="utf-8", buffering=1)
        try:
            latest = runs_dir / "latest"
            if latest.is_symlink() or latest.exists():
                latest.unlink()
            latest.symlink_to(run_dir)
        except Exception:
            pass
        self._hb_thread = _th.Thread(target=self._heartbeat_loop, daemon=True)
        self._hb_thread.start()
        self.write_progress()

    def _heartbeat_loop(self) -> None:
        while not self._stop_hb.wait(5.0):
            with self._lock:
                if self._current_case is None:
                    continue
                now = time.monotonic()
                step_el = now - self._step_t0
                if step_el >= 4.5:
                    step_desc = self._current_step or self._current_case
                    self._fp.write(f"  ... still waiting ({step_desc}), {step_el:.1f}s/{self._case_timeout:.0f}s\n")
                    self._fp.flush()
                    self._write_progress_locked()

    def phase(self, msg: str) -> None:
        with self._lock:
            self._fp.write(f"[PHASE] {msg}\n")
            self._fp.flush()

    def start_case(self, name: str, timeout_s: float = 0.0) -> None:
        with self._lock:
            now = time.monotonic()
            self._current_case = name
            self._current_step = "start"
            self._case_t0 = now
            self._step_t0 = now
            self._case_timeout = timeout_s
            t_str = f" (timeout {timeout_s:.0f}s)" if timeout_s > 0 else ""
            self._fp.write(f"[{self.done + 1}/{self.total}] {name} START{t_str}\n")
            self._fp.flush()
            self._write_progress_locked()

    def step(self, msg: str) -> None:
        with self._lock:
            now = time.monotonic()
            case_ms = int(round((now - self._case_t0) * 1000.0)) if self._case_t0 else 0
            self._current_step = msg[:160]
            self._step_t0 = now
            self._fp.write(f"  · {msg[:200]} (+{case_ms}ms)\n")
            self._fp.flush()
            self._write_progress_locked()

    def record(self, name: str, result: dict[str, Any], tag: str = "") -> None:
        with self._lock:
            self.done += 1
            st = str(result.get("status") or "fail")
            ms = int(round(float(result.get("duration_s") or 0.0) * 1000.0))
            if result.get("timed_out"):
                self.counts["timeouts"] += 1
                self.counts["fail"] += 1
                status_word = "TIMEOUT"
                detail = str(result.get("error") or "")[:160]
            elif st == "pass":
                self.counts["pass"] += 1
                status_word = "PASS"
                detail = ""
            elif st == "blocked":
                self.counts["blocked"] += 1
                status_word = "BLOCKED"
                detail = str(result.get("reason") or "")[:160]
            elif st == "skip":
                self.counts["skip"] += 1
                status_word = "SKIP"
                detail = str(result.get("reason") or "")[:160]
            else:
                self.counts["fail"] += 1
                status_word = "FAIL"
                detail = str(result.get("error") or result.get("reason") or "")[:160]
            if st == "fail":
                self.last_failures.append({"case": name, "error": detail, "timed_out": bool(result.get("timed_out"))})
                self.last_failures = self.last_failures[-10:]
            suffix = f" {detail}" if detail else ""
            slow = " SLOW" if ms > 3000 else ""
            extra = f" [{tag}]" if tag else ""
            self._fp.write(f"[{self.done}/{self.total}] {name} {status_word} {ms}ms{slow}{extra}{suffix}\n")
            self._fp.flush()
            self._current_case = None
            self._current_step = None
            self._write_progress_locked()

    def _write_progress_locked(self) -> None:
        now = time.monotonic()
        elapsed = round(now - self.t0, 2)
        eta = round((elapsed / self.done) * (self.total - self.done), 1) if self.done > 0 and self.total > self.done else 0.0
        step_el = round(now - self._step_t0, 2) if self._current_case else 0.0
        payload = {
            "total": self.total,
            "done": self.done,
            "pass": self.counts["pass"],
            "fail": self.counts["fail"],
            "skip": self.counts["skip"], "blocked": self.counts["blocked"],
            "timeouts": self.counts["timeouts"],
            "current_case": self._current_case,
            "current_step": self._current_step,
            "step_elapsed_s": step_el,
            "started_at": self.started_at,
            "elapsed_s": elapsed,
            "eta_s": eta,
            "last_failures": self.last_failures[-10:],
        }
        _log.progress_extra(self, payload)
        tmp = self.progress_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.progress_path)

    def write_progress(self) -> None:
        with self._lock:
            self._write_progress_locked()

    def close(self) -> None:
        self._stop_hb.set()
        try:
            self._fp.close()
        except Exception:
            pass

class _CaseTimeout(BaseException):
    def __init__(self, msg: str = "case timed out", stack: str = "") -> None:
        super().__init__(msg)
        self.stack = stack


def _alarm_handler(_signum: int, frame: Any) -> None:
    st = "".join(traceback.format_stack(frame)) if frame is not None else ""
    raise _CaseTimeout("case timed out", stack=st)


@_log.verify_case("offline")
def _run_offline_worker(tool: str, run_dir: str, scratch: str) -> dict[str, Any]:
    """Run one Logic-free offline case inside a parallel worker process."""
    result: dict[str, Any] = {"tool": tool, "status": "fail"}
    t0 = time.monotonic()
    ctx = Ctx(tools=registered_tools(), run_dir=Path(run_dir), scratch=Path(scratch), fixtures={})
    try:
        cases = load_cases()
        case = cases.get(tool)
        if case is None:
            result.update(status="skip", reason="no verification case")
        else:
            case.run(ctx)
            result["status"] = "pass"
    except BlockedCase as exc:
        result.update(status="blocked", blocked_by=exc.blocked_by, reason=str(exc), error=f"blocked by {exc.blocked_by}: {exc}")
    except SkipCase as exc:
        result.update(status="skip", reason=str(exc))
    except BaseException as exc:
        result.update(status="fail", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(limit=12))
    from .cases_support import audit_outcomes
    problems = audit_outcomes(ctx.calls)
    if problems:
        result["outcome_problems"] = problems
        if result["status"] == "pass":
            result.update(status="fail", error="outcome block inconsistent: " + "; ".join(problems))
    result["duration_s"] = round(time.monotonic() - t0, 2)
    result["evidence"] = ctx.evidence
    result["calls"] = ctx.calls
    out = Path(run_dir) / "cases" / f"{tool}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, default=str))
    return result



_TRACKED_PANES = (
    "Inspector", "Mixer", "Editors", "List Editors", "Library",
    "Smart Controls", "Browsers", "Loop Browser", "Note Pads", "Quick Help", "Toolbar",
)


def _snapshot_ui_state() -> dict[str, Any]:
    """Cheap (~55ms) single-pass read-only UI state snapshot."""
    snap: dict[str, Any] = {
        "windows": [],
        "plugin_windows": [],
        "dialogs": [],
        "open_menus": 0,
        "panes": {},
        "transport_playing": None,
        "selected_tracks": [],
    }
    try:
        from ..regions import _get_logic_app, _get_control_bar_and_lcd, _children, _attr
        _, app = _get_logic_app(activate=False)
        main_win = None
        open_m = 0
        for w in _children(app):
            role = str(_attr(w, "AXRole") or "")
            if role == "AXMenu":
                open_m += 1
                continue
            if role not in ("AXWindow", "AXSheet", "AXDialog"):
                continue
            title = str(_attr(w, "AXTitle") or "")
            sub = str(_attr(w, "AXSubrole") or "")
            snap["windows"].append((title, sub))
            if role in ("AXSheet", "AXDialog") or sub in ("AXDialog", "AXSheet", "AXSystemDialog"):
                snap["dialogs"].append(title or sub)
            elif sub == "AXFloatingWindow" or (sub == "AXStandardWindow" and " - Tracks" not in title and title):
                snap["plugin_windows"].append(title)
            if main_win is None and sub == "AXStandardWindow" and " - Tracks" in title:
                main_win = w
            # Shallow check for attached sheets/menus on windows
            for ch in _children(w):
                cr = str(_attr(ch, "AXRole") or "")
                if cr in ("AXSheet", "AXDialog"):
                    snap["dialogs"].append(str(_attr(ch, "AXTitle") or cr))
                elif cr == "AXMenu":
                    open_m += 1
        snap["open_menus"] = open_m
        try:
            cb, _ = _get_control_bar_and_lcd(app)
            for c in _children(cb):
                if _attr(c, "AXRole") == "AXCheckBox":
                    t = str(_attr(c, "AXTitle") or "")
                    v = bool(_attr(c, "AXValue"))
                    if t in _TRACKED_PANES:
                        snap["panes"][t] = v
                    elif t == "Play":
                        snap["transport_playing"] = v
        except Exception:
            pass
        if main_win is not None:
            auto_vis = None
            sel_done = False
            stack = [(main_win, 0)]
            while stack:
                el, d = stack.pop()
                r = _attr(el, "AXRole")
                if auto_vis is None and r == "AXCheckBox" and str(_attr(el, "AXDescription") or "") == "Show/Hide Automation":
                    auto_vis = bool(_attr(el, "AXValue"))
                    snap["panes"]["Automation"] = auto_vis
                elif not sel_done and r == "AXGroup" and str(_attr(el, "AXDescription") or "") == "Tracks header":
                    sel_done = True
                    sels = _attr(el, "AXSelectedChildren") or []
                    names = []
                    for h in sels:
                        desc = str(_attr(h, "AXDescription") or "")
                        nm = desc.split("“", 1)[1].split("”", 1)[0] if "“" in desc else desc
                        if nm:
                            names.append(nm)
                    snap["selected_tracks"] = names
                if d < 5 and (auto_vis is None or not sel_done):
                    for ch in (_children(el) or []):
                        stack.append((ch, d + 1))
    except Exception as exc:
        snap["snapshot_error"] = str(exc)
    return snap


def _diff_ui_state(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Return only fields that changed / leaked between before and after a case."""
    diff: dict[str, Any] = {}
    bw = set(before.get("windows") or [])
    aw = set(after.get("windows") or [])
    added_w = sorted(aw - bw)
    if added_w:
        diff["windows_opened"] = [f"{t} ({s})" if s else t for t, s in added_w]
    bp = set(before.get("plugin_windows") or [])
    ap = set(after.get("plugin_windows") or [])
    if ap - bp:
        diff["plugin_windows_opened"] = sorted(ap - bp)
    bd = set(before.get("dialogs") or [])
    ad = set(after.get("dialogs") or [])
    if ad - bd:
        diff["dialogs_opened"] = sorted(ad - bd)
    if (after.get("open_menus") or 0) > (before.get("open_menus") or 0):
        diff["open_menus"] = after["open_menus"]
    pane_changes = {}
    for k, av in (after.get("panes") or {}).items():
        bv = (before.get("panes") or {}).get(k)
        if bv is not None and av != bv:
            pane_changes[k] = {"before": bv, "after": av}
    if pane_changes:
        diff["panes_changed"] = pane_changes
    if before.get("transport_playing") is not None and after.get("transport_playing") != before.get("transport_playing"):
        diff["transport_playing"] = {"before": before["transport_playing"], "after": after["transport_playing"]}
    if before.get("selected_tracks") != after.get("selected_tracks"):
        diff["selected_tracks"] = {"before": before.get("selected_tracks"), "after": after.get("selected_tracks")}
    return diff


@_log.verify_case("tool")
def run_case_inproc(
    tool: str,
    case: Any,
    tools: dict[str, Any],
    run_dir: Path,
    scratch: Path,
    fixtures: dict[str, Any],
    fixture_status: dict[str, Any],
    timeout_s: float,
    on_step: Any = None,
) -> dict[str, Any]:
    """Run one case in the shared long-lived process with a SIGALRM timeout."""
    result: dict[str, Any] = {"tool": tool, "status": "fail"}
    t0 = time.monotonic()
    ctx = Ctx(tools=tools, run_dir=run_dir, scratch=scratch, fixtures=fixtures, on_step=on_step)
    prev_handler = signal.getsignal(signal.SIGALRM)
    try:
        signal.signal(signal.SIGALRM, _alarm_handler)
        if case is None:
            result.update(status="skip", reason="no verification case")
        else:
            blocked = None
            if case.requires:
                signal.setitimer(signal.ITIMER_REAL, max(float(timeout_s), 35.0))
            for fx in case.requires:
                ctx.step(f'fixture {fx}')
                ok, why = ensure_fixture(ctx, fx, fixture_status)
                if not ok:
                    blocked = f"fixture {fx!r} unavailable: {why}"
                    break
            if blocked:
                result.update(status="skip", reason=blocked)
            else:
                signal.setitimer(signal.ITIMER_REAL, float(timeout_s))
                io_snap = _snapshot_io(ctx) if case.changes_io else {}
                try:
                    ui_before = _snapshot_ui_state()
                except Exception:
                    ui_before = None
                try:
                    case.run(ctx)
                    result["status"] = "pass"
                finally:
                    if case.changes_io and io_snap:
                        ctx.note("io_restore", _restore_io(ctx, io_snap))
                    if ui_before is not None:
                        try:
                            ui_after = _snapshot_ui_state()
                            ui_leak = _diff_ui_state(ui_before, ui_after)
                            if ui_leak:
                                result["ui_leak"] = ui_leak
                                import logging as _pylog
                                _pylog.getLogger("logic_studio_mcp.verify").warning(
                                    "ui_leak left behind by %s: %s", tool, json.dumps(ui_leak, default=str),
                                )
                        except Exception:
                            pass
    except _CaseTimeout as exc:
        result.update(status="fail", timed_out=True, error=f"timed out after {timeout_s}s", traceback=exc.stack or "")
    except SkipCase as exc:
        result.update(status="skip", reason=str(exc))
    except BaseException as exc:
        result.update(status="fail", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(limit=12))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, prev_handler)
    from .cases_support import audit_outcomes
    problems = audit_outcomes(ctx.calls)
    if problems:
        result["outcome_problems"] = problems
        if result["status"] == "pass":
            result.update(status="fail", error="outcome block inconsistent: " + "; ".join(problems))
    result["duration_s"] = round(time.monotonic() - t0, 2)
    result["evidence"] = ctx.evidence
    result["calls"] = ctx.calls
    out = run_dir / "cases" / f"{tool}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, default=str))
    return result


@_log.verify_case("resource")
def run_resource_inproc(
    uri: str,
    rc: dict[str, Any],
    tools: dict[str, Any],
    run_dir: Path,
    scratch: Path,
    fixtures: dict[str, Any],
    fixture_status: dict[str, Any],
    timeout_s: float,
    on_step: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {"resource": uri, "status": "fail"}
    t0 = time.monotonic()
    ctx = Ctx(tools=tools, run_dir=run_dir, scratch=scratch, fixtures=fixtures, on_step=on_step)
    prev_handler = signal.getsignal(signal.SIGALRM)
    try:
        signal.signal(signal.SIGALRM, _alarm_handler)
        signal.setitimer(signal.ITIMER_REAL, float(timeout_s))
        blocked = None
        for fx in rc["requires"]:
            ok, why = ensure_fixture(ctx, fx, fixture_status)
            if not ok:
                blocked = f"fixture {fx!r} unavailable: {why}"
                break
        if blocked:
            result.update(status="skip", reason=blocked)
        else:
            rc["run"](ctx)
            result["status"] = "pass"
    except _CaseTimeout as exc:
        result.update(status="fail", timed_out=True, error=f"timed out after {timeout_s}s", traceback=exc.stack or "")
    except SkipCase as exc:
        result.update(status="skip", reason=str(exc))
    except BaseException as exc:
        result.update(status="fail", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(limit=12))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, prev_handler)
    result["duration_s"] = round(time.monotonic() - t0, 2)
    result["evidence"] = ctx.evidence
    result["calls"] = ctx.calls
    safe = uri.replace("://", "_").replace("/", "_").replace("{", "").replace("}", "")
    out = run_dir / "resources" / f"{safe}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, default=str))
    return result


@_log.verify_case("isolated")
def run_case_worker(tool: str, run_dir: str, scratch: str, fixtures: dict[str, Any], fixture_status: dict[str, Any],
                    out_path: str) -> None:
    """Subprocess entry (--isolate mode): run one case (fixtures first) and write a JSON result."""
    result: dict[str, Any] = {"tool": tool, "status": "fail"}
    t0 = time.monotonic()
    ctx = Ctx(tools=registered_tools(), run_dir=Path(run_dir), scratch=Path(scratch), fixtures=dict(fixtures))
    try:
        guard = ScratchGuard(scratch)
        guard.assert_scratch_front()
        cases = load_cases()
        case = cases.get(tool)
        if case is None:
            result.update(status="skip", reason="no verification case")
        else:
            blocked = None
            for fx in case.requires:
                ok, why = ensure_fixture(ctx, fx, fixture_status)
                if not ok:
                    blocked = f"fixture {fx!r} unavailable: {why}"
                    break
            if blocked:
                result.update(status="skip", reason=blocked)
            else:
                io_snap = _snapshot_io(ctx) if case.changes_io else {}
                try:
                    case.run(ctx)
                    result["status"] = "pass"
                finally:
                    if case.changes_io and io_snap:
                        ctx.note("io_restore", _restore_io(ctx, io_snap))
    except SkipCase as exc:
        result.update(status="skip", reason=str(exc))
    except BaseException as exc:  # assertion failures and tool errors
        result.update(status="fail", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(limit=12))
    from .cases_support import audit_outcomes
    problems = audit_outcomes(ctx.calls)
    if problems:
        result["outcome_problems"] = problems
        if result["status"] == "pass":
            result.update(status="fail", error="outcome block inconsistent: " + "; ".join(problems))
    result["duration_s"] = round(time.monotonic() - t0, 2)
    result["evidence"] = ctx.evidence
    result["calls"] = ctx.calls
    result["fixtures"] = ctx.fixtures
    result["fixture_status"] = fixture_status
    Path(out_path).write_text(json.dumps(result, indent=2, default=str))


def _run_with_timeout(args: tuple, timeout_s: float, worker: Any = None) -> dict[str, Any]:
    out_path = Path(args[-1])
    if out_path.exists():
        out_path.unlink()
    proc = mp.get_context("spawn").Process(target=worker or run_case_worker, args=args)
    proc.start()
    proc.join(timeout_s)
    if proc.is_alive():
        proc.terminate()
        proc.join(5)
        if proc.is_alive():
            proc.kill()
        return {"tool": args[0], "status": "fail", "timed_out": True, "error": f"timed out after {timeout_s}s", "duration_s": timeout_s}
    if out_path.is_file():
        return json.loads(out_path.read_text())
    return {"tool": args[0], "status": "fail", "error": f"case process exited with code {proc.exitcode} without a result"}


def select_tools(all_tools: list[str], cases: dict, only: list[str] | None, modules: list[str] | None,
                 since_failed: bool, runs_dir: Path) -> list[str]:
    sel = list(all_tools)
    if only:
        wanted = set()
        for o in only:
            wanted.update(x.strip() for x in o.split(",") if x.strip())
        sel = [t for t in sel if t in wanted]
    if modules:
        mods = set()
        for m in modules:
            mods.update(x.strip() for x in m.split(",") if x.strip())
        sel = [t for t in sel if t in cases and (cases[t].module in mods or cases[t].module.replace("cases_", "") in mods)]
    if since_failed:
        failed = previous_failures(runs_dir)
        sel = [t for t in sel if t in failed]
    return sel


def previous_failures(runs_dir: Path) -> set[str]:
    if not runs_dir.is_dir():
        return set()
    reports = sorted(runs_dir.glob("*/report.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for rp in reports:
        try:
            data = json.loads(rp.read_text())
        except Exception:
            continue
        if data.get("dry_listing"):
            continue
        return {r["tool"] for r in data.get("results", []) if r.get("status") in ("fail", "skip")} | set(data.get("missing_cases") or [])
    return set()


def resource_coverage(resources: list[str], cases: dict) -> dict[str, list[str]]:
    have = set(cases)
    names = set(resources)
    return {"covered": sorted(names & have), "missing": sorted(names - have), "orphan_cases": sorted(have - names)}


@_log.verify_case("isolated_resource")
def run_resource_worker(uri: str, run_dir: str, scratch: str, fixtures: dict[str, Any],
                        fixture_status: dict[str, Any], out_path: str) -> None:
    result: dict[str, Any] = {"resource": uri, "status": "fail"}
    t0 = time.monotonic()
    ctx = Ctx(tools=registered_tools(), run_dir=Path(run_dir), scratch=Path(scratch), fixtures=dict(fixtures))
    try:
        from .cases_resources import RESOURCE_CASES
        ScratchGuard(scratch).assert_scratch_front()
        rc = RESOURCE_CASES[uri]
        blocked = None
        for fx in rc["requires"]:
            ok, why = ensure_fixture(ctx, fx, fixture_status)
            if not ok:
                blocked = f"fixture {fx!r} unavailable: {why}"
                break
        if blocked:
            result.update(status="skip", reason=blocked)
        else:
            rc["run"](ctx)
            result["status"] = "pass"
    except SkipCase as exc:
        result.update(status="skip", reason=str(exc))
    except BaseException as exc:
        result.update(status="fail", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(limit=12))
    result["duration_s"] = round(time.monotonic() - t0, 2)
    result["evidence"] = ctx.evidence
    result["calls"] = ctx.calls
    result["fixtures"] = ctx.fixtures
    result["fixture_status"] = fixture_status
    Path(out_path).write_text(json.dumps(result, indent=2, default=str))


def _run_resources(run_dir: Path, scratch: Path, fixtures: dict, fixture_status: dict, options: Any,
                   guard: Any, master0: int | None, tools: dict[str, Any] | None = None,
                   isolate: bool = False, live_log: _LiveLogger | None = None) -> list[dict[str, Any]]:
    from .cases_resources import RESOURCE_CASES, registered_resources
    out: list[dict[str, Any]] = []
    registered = registered_resources()
    for uri in registered:
        if uri not in RESOURCE_CASES:
            out.append({"resource": uri, "status": "skip", "reason": "no verification case"})
            continue
        try:
            guard.reopen_scratch_if_closed()
            guard.assert_scratch_front()
        except SafetyError as exc:
            out.append({"resource": uri, "status": "skip", "reason": str(exc)})
            break
        if isolate or tools is None:
            safe = uri.replace("://", "_").replace("/", "_").replace("{", "").replace("}", "")
            path = run_dir / "resources" / f"{safe}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            r = _run_with_timeout((uri, str(run_dir), str(scratch), fixtures, fixture_status, str(path)),
                                  options.timeout, worker=run_resource_worker)
            fixtures.update(r.pop("fixtures", {}) or {})
            fixture_status.update(r.pop("fixture_status", {}) or {})
        else:
            r = run_resource_inproc(uri, RESOURCE_CASES[uri], tools, run_dir, scratch,
                                    fixtures, fixture_status, options.timeout)
        r.setdefault("resource", uri)
        m = _master_raw()
        if master0 is not None and m is not None and m != master0:
            r["status"] = "fail"
            r["error"] = (r.get("error") or "") + f" | Master fader changed: raw {master0} -> {m}"
        out.append(r)
        if live_log is not None:
            live_log.record(uri, r, tag='resource')
        if live_log is None:
            print(f"[{r['status'].upper():4s}] {uri} ({r.get('duration_s', '?')}s) {r.get('error') or r.get('reason') or ''}", flush=True)
    return out


def _per_case_hygiene() -> None:
    """Scratch-only per-case hygiene: fresh state read (never silent latch clear) + dismiss scratch-only dialogs."""
    try:
        _reconcile_unknown_state("per_case_hygiene")
        import AppKit, ApplicationServices as AS
        from .safety import only_scratch_open, handle_scratch_dialogs
        ws = AppKit.NSWorkspace.sharedWorkspace()
        from ..logic_app import is_logic_bundle_id, is_logic_process_name
        ls = [a for a in ws.runningApplications() if is_logic_bundle_id(a.bundleIdentifier()) or is_logic_process_name(a.localizedName())]
        if not ls:
            return
        logic = ls[0]
        app = AS.AXUIElementCreateApplication(logic.processIdentifier())
        # Hard safety gate: NEVER touch windows or dialogs unless ONLY _lsm_verify_scratch is open
        if not only_scratch_open(app):
            return
        if ws.frontmostApplication() is None or not (is_logic_bundle_id(ws.frontmostApplication().bundleIdentifier()) or is_logic_process_name(ws.frontmostApplication().localizedName())):
            logic.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        # Close any lingering popup menus first (zero keystrokes)
        try:
            from .. import popup_menu as _pm
            _pm.close_menus(_pm.AXBackend(app))
        except Exception:
            pass
        # Dismiss scratch-only dialogs/sheets (never Don't Save during a case)
        handle_scratch_dialogs(app, allow_dont_save=False)
        # Close leftover non-Tracks auxiliary/list/settings/plugin windows (scratch-only; gated by only_scratch_open above)
        _, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
        tracks_win = None
        for w in (wins or []):
            _, wt = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
            ts = str(wt or "")
            if " - Tracks" in ts or ts == "Tracks":
                tracks_win = w
                continue
            if ts and "Control Surface" not in ts:
                _, cb = AS.AXUIElementCopyAttributeValue(w, "AXCloseButton", None)
                if cb is not None:
                    AS.AXUIElementPerformAction(cb, "AXPress")
                    time.sleep(0.15)
                else:
                    _, sr = AS.AXUIElementCopyAttributeValue(w, "AXSubrole", None)
                    if str(sr or "") == "AXDialog":
                        d_stack = [w]
                        d_seen = 0
                        while d_stack and d_seen < 120:
                            k = d_stack.pop()
                            d_seen += 1
                            _, kr = AS.AXUIElementCopyAttributeValue(k, "AXRole", None)
                            if str(kr or "") == "AXButton":
                                _, kt = AS.AXUIElementCopyAttributeValue(k, "AXTitle", None)
                                _, kd = AS.AXUIElementCopyAttributeValue(k, "AXDescription", None)
                                lbl = str(kt or "").strip() or str(kd or "").strip()
                                if lbl.lower() in ("cancel", "close"):
                                    AS.AXUIElementPerformAction(k, "AXPress")
                                    time.sleep(0.2)
                                    break
                            _, dkids = AS.AXUIElementCopyAttributeValue(k, "AXChildren", None)
                            if dkids:
                                d_stack.extend(dkids)
        if tracks_win is not None:
            AS.AXUIElementPerformAction(tracks_win, "AXRaise")
            AS.AXUIElementSetAttributeValue(tracks_win, "AXMain", True)
        # Cheap health probe: log warning immediately if Logic menus are disabled or modal sheet persists
        try:
            _, mb = AS.AXUIElementCopyAttributeValue(app, "AXMenuBar", None)
            _, top = AS.AXUIElementCopyAttributeValue(mb, "AXChildren", None) if mb else (0, None)
            tm = next((m for m in (top or []) if AS.AXUIElementCopyAttributeValue(m, "AXTitle", None)[1] == "Track"), None)
            if tm is not None:
                _, sub = AS.AXUIElementCopyAttributeValue(tm, "AXChildren", None)
                _, items = AS.AXUIElementCopyAttributeValue(sub[0], "AXChildren", None) if sub else (0, None)
                nat = next((it for it in (items or []) if AS.AXUIElementCopyAttributeValue(it, "AXTitle", None)[1] == "New Audio Track"), None)
                if nat is not None and not bool(AS.AXUIElementCopyAttributeValue(nat, "AXEnabled", None)[1]):
                    _log.event("verify.health_probe", "Track > New Audio Track disabled after case (possible modal/focus wedge)", level="WARNING")
        except Exception:
            pass
    except Exception:
        pass
    # Legitimately clear any unknown-state write latch via a REAL read-only state read
    try:
        from .. import outcome as _out
        if _out.guard_status().get("unknown"):
            from .. import server as _srv
            _srv.get_mixer_state()
    except Exception:
        pass


def _ui_preflight_check() -> dict[str, Any]:
    """Start-cautiously UI preflight: activate Logic, raise main Tracks window, verify menus enabled (no stuck modal)."""
    import AppKit, ApplicationServices as AS
    ws = AppKit.NSWorkspace.sharedWorkspace()
    from ..logic_app import is_logic_bundle_id, is_logic_process_name
    logics = [a for a in ws.runningApplications() if is_logic_bundle_id(a.bundleIdentifier()) or is_logic_process_name(a.localizedName())]
    if not logics:
        return {"ok": False, "error": "Logic Pro is not running"}
    logic = logics[0]
    logic.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    time.sleep(0.2)
    app = AS.AXUIElementCreateApplication(logic.processIdentifier())
    _, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
    wins = list(wins or [])
    main_win = None
    for w in wins:
        _, t = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
        if t and "Tracks" in str(t):
            main_win = w
            break
    if main_win is not None:
        _, mini = AS.AXUIElementCopyAttributeValue(main_win, "AXMinimized", None)
        if mini:
            AS.AXUIElementSetAttributeValue(main_win, "AXMinimized", False)
        AS.AXUIElementPerformAction(main_win, "AXRaise")
        time.sleep(0.15)
    # Check that Track > New Audio Track is enabled (proves no stuck Open File / modal dialog)
    menu_enabled = None
    _, mb = AS.AXUIElementCopyAttributeValue(app, "AXMenuBar", None)
    _, menus = AS.AXUIElementCopyAttributeValue(mb, "AXChildren", None)
    for m in (menus or []):
        _, mt = AS.AXUIElementCopyAttributeValue(m, "AXTitle", None)
        if mt == "Track":
            _, mc = AS.AXUIElementCopyAttributeValue(m, "AXChildren", None)
            if mc:
                _, items = AS.AXUIElementCopyAttributeValue(mc[0], "AXChildren", None)
                for it in (items or []):
                    _, itt = AS.AXUIElementCopyAttributeValue(it, "AXTitle", None)
                    if itt == "New Audio Track":
                        _, ite = AS.AXUIElementCopyAttributeValue(it, "AXEnabled", None)
                        menu_enabled = bool(ite)
                        break
    ok = bool(main_win is not None and menu_enabled is not False)
    out = {
        "ok": ok,
        "frontmost": ws.frontmostApplication().localizedName() if ws.frontmostApplication() else None,
        "main_window_found": main_win is not None,
        "track_menu_enabled": menu_enabled,
    }
    if not ok:
        out["error"] = (
            "Logic Pro main Tracks window missing or Track > New Audio Track is disabled "
            "(possible stuck modal/Open File dialog)"
        )
    return out


def _failure_cause_bucket(result: dict[str, Any]) -> str | None:
    if result.get("status") != "fail":
        return None
    err = str(result.get("error") or result.get("reason") or "").lower()
    if "is disabled" in err and "menu item" in err:
        return "logic_menus_disabled"
    if "did not open" in err or "did not appear" in err:
        return "logic_dialog_or_popover_blocked"
    if result.get("timed_out"):
        return "consecutive_timeouts"
    return None


KEEP_RUNS = int(os.environ.get("LSM_VERIFY_KEEP_RUNS", "25"))
_RUN_DIR_RE = re.compile(r"^\d{8}-\d{6}(-matrix)?$")


def prune_old_runs(runs_dir: Path, keep: int = KEEP_RUNS, current: Path | None = None) -> list[str]:
    """Delete timestamped run folders beyond the newest `keep`. Leaves the ledger, _pristine and other files alone."""
    if keep <= 0:
        return []
    runs = sorted((d for d in runs_dir.iterdir() if d.is_dir() and not d.is_symlink() and _RUN_DIR_RE.match(d.name)),
                  key=lambda d: d.name, reverse=True)
    removed: list[str] = []
    for d in runs[keep:]:
        if current is not None and d.resolve() == current.resolve():
            continue
        shutil.rmtree(d, ignore_errors=True)
        removed.append(d.name)
    return removed


@_log.verify_run
def run(options: Any) -> tuple[int, dict[str, Any]]:
    t_run0 = time.monotonic()
    isolate = bool(getattr(options, "isolate", False))
    tools = registered_tools()
    cases = load_cases()
    cov = coverage(tools, cases)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    runs_dir = Path(options.runs_dir).expanduser() if options.runs_dir else RUNS_DIR
    run_dir = runs_dir / ts
    run_dir.mkdir(parents=True, exist_ok=True)
    prune_old_runs(runs_dir, keep=KEEP_RUNS, current=run_dir)
    scratch = scratch_path(options.scratch)
    report: dict[str, Any] = {
        "date": _now(),
        "logic_version": obs.logic_version(),
        "scratch": str(scratch),
        "mode": "isolate" if isolate else "batch",
        "registered_tools": sorted(tools),
        "missing_cases": cov["missing"],
        "orphan_cases": cov["orphan_cases"],
        "results": [],
    }

    def finish(code: int) -> tuple[int, dict[str, Any]]:
        res = report["results"]
        report["wall_time_s"] = round(time.monotonic() - t_run0, 2)
        report["timeout_hits"] = [r["tool"] for r in res if r.get("timed_out")]
        report["summary"] = {
            "registered": len(tools), "cases": len(cov["covered"]),
            "pass": sum(r["status"] == "pass" for r in res),
            "fail": sum(r["status"] == "fail" for r in res),
            "skip": sum(r["status"] == "skip" for r in res),
            "blocked": sum(r["status"] == "blocked" for r in res),
            "missing": len(cov["missing"]),
            "wall_time_s": report["wall_time_s"],
            "timeout_hits": len(report["timeout_hits"]),
        }
        report["reports"] = write_reports(run_dir, report)
        if not options.no_status and not options.list:
            report["status_files"] = update_status_registry(report, repo_root())
            write_reports(run_dir, report)
        return code, report

    # Start cautiously: run read-only preflight + safe auto-recovery before touching Logic
    if not getattr(options, "list", False):
        try:
            from ..mcu_daemon import recover_connections as _recover_connections
            report["preflight_recovery"] = _recover_connections(auto_fix=True)
        except Exception as _exc:
            report["preflight_recovery"] = {"ok": False, "error": str(_exc)}

    if cov["missing"]:
        print("COVERAGE FAILURE: registered tools without a verification case:")
        for t in cov["missing"]:
            print(f"  - {t}")
        if not options.allow_missing:
            report["aborted"] = "registered tools without a verification case (100% coverage is required)"
            report["results"] = [{"tool": t, "status": "skip", "reason": "no verification case"} for t in cov["missing"]]
            return finish(2)
    if cov["orphan_cases"]:
        print(f"note: cases for tools that are not registered (ignored): {cov['orphan_cases']}")

    selected = select_tools(sorted(tools), cases, options.only, options.module, options.since_failed, runs_dir)
    expanded = expand_with_dependencies(selected, cases)
    ordered = [c.tool for c in order_cases([cases[t] for t in expanded if t in cases])]
    start_at = getattr(options, "start_at", None)
    if start_at:
        if start_at in ordered:
            ordered = ordered[ordered.index(start_at):]
        else:
            print(f"WARNING: --start-at {start_at!r} not in ordered cases; running full list")
    if options.list:
        for t in ordered:
            c = cases[t]
            print(f"{c.order:3d}  {t:32s}  {c.module}  requires={','.join(c.requires) or '-'}")
        from .cases_resources import RESOURCE_CASES, registered_resources
        rcov = resource_coverage(registered_resources(), RESOURCE_CASES)
        report["resources_registered"] = registered_resources()
        report["resources_missing_cases"] = rcov["missing"]
        for u in sorted(RESOURCE_CASES):
            print(f"res  {u}")
        if rcov["missing"]:
            print("COVERAGE FAILURE: registered resources without a verification case:")
            for u in rcov["missing"]:
                print(f"  - {u}")
        report["dry_listing"] = True
        report["results"] = [{"tool": t, "status": "not_run"} for t in ordered]
        code = 0 if not rcov["missing"] else 2
        if cov["missing"]:
            code = 2
        return finish(code)

    from .cases_resources import registered_resources as _reg_res
    _res_count = len(_reg_res()) if (not options.only and not options.module) else 0
    from .diagnose import write_failure_bundle
    from .ledger import FailureLedger
    ledger = FailureLedger(runs_dir)
    live_log = _LiveLogger(run_dir, runs_dir, total=len(ordered) + _res_count, started_at=report['date'])
    live_log.phase(f'start mode={report["mode"]} tools={len(ordered)} resources={_res_count}')

    # In batch mode, kick off Logic-free offline cases in parallel worker processes right away.
    offline_futures: dict[str, concurrent.futures.Future] = {}
    pool: concurrent.futures.ProcessPoolExecutor | None = None
    if not isolate:
        offline_sel = [t for t in ordered if t in OFFLINE_TOOLS and not cases[t].requires]
        logic_sel = [t for t in ordered if t not in offline_sel]
        if offline_sel:
            pool = concurrent.futures.ProcessPoolExecutor(
                max_workers=min(4, len(offline_sel)),
                mp_context=mp.get_context("spawn"),
            )
            for t in offline_sel:
                offline_futures[t] = pool.submit(_offline_worker_fn, t, str(run_dir), str(scratch))
            _log.watch_offline(offline_futures)
    else:
        offline_sel = []
        logic_sel = list(ordered)

    guard = ScratchGuard(scratch, template=options.template)
    try:
        prep = guard.prepare()
        report["scratch_setup"] = prep
        live_log.phase(f'scratch ready: {scratch.name}')
        ui_pre = _ui_preflight_check()
        report["ui_preflight"] = ui_pre
        if not ui_pre.get("ok"):
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
            report["aborted"] = ui_pre.get("error")
            live_log.phase(f"ABORTED (ui_preflight): {ui_pre.get('error')}")
            print(f"UI PREFLIGHT STOP: {ui_pre.get('error')}")
            return finish(3)
    except SafetyError as exc:
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        report["aborted"] = str(exc)
        live_log.phase(f"ABORTED (safety): {exc}")
        print(f"SAFETY STOP: {exc}")
        return finish(3)

    master0 = _master_raw()
    report["master_before"] = master0
    fixtures: dict[str, Any] = {}
    # Ensure transport is stopped before running cases (playing transport breaks set_playhead & File > Import)
    try:
        from ..server import transport as _srv_transport
        _srv_transport("stop")
        time.sleep(0.15)
    except Exception:
        pass
    try:
        report["ui_baseline"] = _snapshot_ui_state()
    except Exception:
        report["ui_baseline"] = None
    fixture_status: dict[str, Any] = {}
    results_by_tool: dict[str, dict[str, Any]] = {}
    exit_code = 0
    try:
        _cb_bucket: str | None = None
        _cb_streak = 0
        _failed_root: dict[str, str] = {}
        for tool in logic_sel:
            _cobj = cases.get(tool)
            _blk_dep = next((d for d in (_cobj.depends_on if _cobj else ()) if d in _failed_root), None)
            if _blk_dep is not None:
                _root = _failed_root[_blk_dep]
                _failed_root[tool] = _root
                _br = {"tool": tool, "status": "blocked", "blocked_by": _root, "reason": f"blocked by {_root}", "duration_s": 0.0, "evidence": {}, "calls": []}
                report["results"].append(_br)
                live_log.record(tool, _br)
                continue
            _per_case_hygiene()
            case = cases[tool]
            try:
                guard.reopen_scratch_if_closed()
                guard.assert_scratch_front()
            except SafetyError as exc:
                report["aborted"] = str(exc)
                exit_code = 3
                break
            max_run = float(getattr(options, "max_run_seconds", 3600.0) or 3600.0)
            if (time.monotonic() - t_run0) >= max_run:
                report["aborted"] = f"whole-run watchdog reached ({max_run:.0f}s)"
                exit_code = 1
                break
            timeout = case_timeout_s(tool, case, options.timeout)
            live_log.start_case(tool, timeout)
            if isolate:
                out = run_dir / "cases" / f"{tool}.json"
                out.parent.mkdir(parents=True, exist_ok=True)
                r = _run_with_timeout((tool, str(run_dir), str(scratch), fixtures, fixture_status, str(out)), timeout)
                fixtures.update(r.pop("fixtures", {}) or {})
                fixture_status.update(r.pop("fixture_status", {}) or {})
                if len(logic_sel) > 5 and fixture_status.get("region", {}).get("ok") is False:
                    results_by_tool[tool] = r
                    live_log.case_end(r)
                    report["aborted"] = f"region fixture failed (aborting early to avoid cascade): {fixture_status['region'].get('reason')}"
                    break
            else:
                r = run_case_inproc(tool, case, tools, run_dir, scratch, fixtures, fixture_status, timeout, on_step=live_log.step)
                if len(logic_sel) > 5 and fixture_status.get("region", {}).get("ok") is False:
                    results_by_tool[tool] = r
                    live_log.case_end(r)
                    report["aborted"] = f"region fixture failed (aborting early to avoid cascade): {fixture_status['region'].get('reason')}"
                    break
                if tool == "reload_server":
                    tools.clear()
                    tools.update(registered_tools())
            # Master fader must be unchanged after every case.
            m = _master_raw()
            if master0 is not None and m is not None and m != master0:
                r["status"] = "fail"
                r["error"] = (r.get("error") or "") + f" | Master fader changed: raw {master0} -> {m}"
                r["master_changed"] = True
            # The front project must still be the scratch (or closed by a project case).
            st = guard.state()
            if st.get("open") and not is_scratch(st, scratch):
                r["status"] = "fail"
                r["error"] = (r.get("error") or "") + f" | a non-scratch project became frontmost: {st.get('title')!r}"
                results_by_tool[tool] = r
                report["aborted"] = "non-scratch project frontmost; stopping without touching it"
                exit_code = 3
                break
            bundle_info = None
            if r["status"] in ("fail", "blocked"):
                if r["status"] == "fail":
                    shot = screenshot(run_dir / "screenshots" / f"{tool}.png")
                    if shot:
                        r["screenshot"] = shot
                try:
                    bundle_info = write_failure_bundle(run_dir, tool, r, capture_live=True)
                    r["failure_bundle"] = bundle_info["bundle_dir"]
                    r["failure_summary"] = bundle_info["summary_md"]
                except Exception:
                    bundle_info = None
            if r.get("timed_out") or r.get("status") == "fail":
                r["timeout_recovery"] = _recover_after_timeout()
            try:
                ledger.record(tool, r, bundle_info=bundle_info)
            except Exception:
                pass
            results_by_tool[tool] = r
            if r.get("status") in ("fail", "skip", "blocked"):
                _failed_root[tool] = str(r.get("blocked_by") or tool)
            live_log.record(tool, r)
            _b = _failure_cause_bucket(r)
            if _b is not None:
                _cb_streak = (_cb_streak + 1) if _b == _cb_bucket else 1
                _cb_bucket = _b
                if _cb_streak >= 5:
                    msg = f"Circuit breaker tripped: {_cb_streak} consecutive failures with shared cause {_cb_bucket!r}"
                    report["circuit_breaker"] = {"tripped": True, "cause": _cb_bucket, "streak": _cb_streak, "at_case": tool}
                    live_log.phase(msg)
                    print(f"CIRCUIT BREAKER: {msg}")
                    exit_code = 1
                    break
            else:
                _cb_bucket = None
                _cb_streak = 0
            if r["status"] == "fail":
                exit_code = 1
                if options.stop_on_fail:
                    report["aborted"] = f"stopped on failure of {tool}"
                    break

        # Collect parallel offline results
        for t, fut in offline_futures.items():
            try:
                r = fut.result(timeout=options.timeout)
            except BaseException as exc:
                r = {"tool": t, "status": "fail", "error": f"{type(exc).__name__}: {exc}", "duration_s": 0.0}
            off_bundle = None
            if r.get("status") in ("fail", "blocked"):
                try:
                    off_bundle = write_failure_bundle(run_dir, t, r, capture_live=False)
                    r["failure_bundle"] = off_bundle["bundle_dir"]
                    r["failure_summary"] = off_bundle["summary_md"]
                except Exception:
                    off_bundle = None
            try:
                ledger.record(t, r, bundle_info=off_bundle)
            except Exception:
                pass
            results_by_tool[t] = r
            live_log.record(t, r, tag='offline')
            if r["status"] == "fail" and exit_code == 0:
                exit_code = 1

        for t in ordered:
            if t in results_by_tool:
                report["results"].append(results_by_tool[t])
            else:
                report["results"].append({"tool": t, "status": "not_run", "reason": "run stopped earlier"})

        if exit_code != 3 and not options.only and not options.module:
            live_log.phase('resources')
            report["resources"] = _run_resources(
                run_dir, scratch, fixtures, fixture_status, options, guard, master0,
                tools=None if isolate else tools, isolate=isolate, live_log=live_log,
            )
            if any(r["status"] == "fail" for r in report["resources"]) and exit_code == 0:
                exit_code = 1
    finally:
        live_log.phase('teardown')
        # Fail neatly: dismiss any stray Logic sheets/dialogs via safe AX cancel (zero keystrokes)
        try:
            from .. import ax as _ax
            _app = _ax.logic_app()
            for _w in _ax.children(_app):
                for _c in _ax.children(_w):
                    if _ax.role(_c) in ("AXSheet", "AXDialog"):
                        for _b in _ax.walk(_c, max_depth=4):
                            if _ax.role(_b) == "AXButton" and (_ax.title(_b) or "").strip() in ("Don’t Save", "Don't Save", "Cancel", "No", "Close"):
                                _ax.press(_b)
                                break
        except Exception:
            pass
        live_log.close()
        if pool is not None:
            pool.shutdown(wait=False)
        m = _master_raw()
        report["master_after"] = m
        if not options.keep_open:
            try:
                guard.reopen_scratch_if_closed()
            except SafetyError as exc:
                report["teardown_warning"] = str(exc)
            report["teardown"] = guard.teardown()
            # Always restore _lsm_verify_scratch.logicx on disk from pristine copy after closing
            # so cases that call save_project (e.g. mix_to_template / create_template_from_project)
            # never leave dirty state on disk for the next run.
            try:
                from .safety import ensure_scratch_file as _refresh_scratch
                _refresh_scratch(scratch, refresh=True)
            except Exception:
                pass
        else:
            report["teardown"] = {"closed": False, "reason": "--keep-open"}
    try:
        by_case = {
            r["tool"]: r["ui_leak"]
            for r in report.get("results", [])
            if isinstance(r, dict) and r.get("ui_leak")
        }
        by_tool: dict[str, list[dict[str, Any]]] = {}
        for r in report.get("results", []):
            if not isinstance(r, dict):
                continue
            for c in (r.get("calls") or []):
                if isinstance(c, dict) and c.get("ui_leak"):
                    entry = {"case": r.get("tool"), "leak": c["ui_leak"]}
                    if c.get("error"):
                        entry["error"] = c["error"]
                    by_tool.setdefault(c["tool"], []).append(entry)
        payload = {
            "baseline": report.get("ui_baseline"),
            "by_case": by_case,
            "by_tool": by_tool,
        }
        report["ui_leaks"] = payload
        (run_dir / "ui_leaks.json").write_text(json.dumps(payload, indent=2, default=str))
    except Exception:
        pass
    if cov["missing"] and exit_code == 0:
        exit_code = 2
    return finish(exit_code)
