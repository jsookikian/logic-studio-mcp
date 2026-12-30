"""Outcome contract for state-changing MCP tools.

Every wrapped mutating tool keeps its existing result keys and gains an
`outcome` block::

    {
      "status": "confirmed" | "unverified" | "failed" | "planned" | "refused",
      "retry_safe": bool,
      "write_attempted": bool,
      "target": {...} | None,
      "before": ..., "after": ...,
      "restored": {...} | None,
      "warnings": [...],
      "refusal": {"code": ..., "message": ...} | None,
      "tool": name,
    }

"confirmed" means the tool wrote and an independent readback agreed (the tool
reported `verified: True`). "unverified" means the write was attempted but no
readback confirmed it. "failed" means it did not land. "planned" is a dry run
(nothing written). "refused" is a typed precondition failure returned before the
tool touched Logic.

A write that times out leaves Logic's state unknown: the session guard then
refuses later writes until a fresh successful read (a read-only tool, a
resource read, or `inspect_session`) succeeds.
"""
from __future__ import annotations

import functools
import inspect
import threading
import time
from typing import Any, Callable

from . import _runtime

CONFIRMED = "confirmed"
UNVERIFIED = "unverified"
FAILED = "failed"
PLANNED = "planned"
REFUSED = "refused"

REFUSAL_CODES = (
    "no_project_open",
    "logic_not_running",
    "blocking_dialog",
    "permission_missing",
    "ambiguous_target",
    "target_not_found",
    "target_identity_mismatch",
    "invalid_target_ref",
    "invalid_params",
    "target_not_visible",
    "writes_blocked_unknown_state",
)


class Refusal(Exception):
    """Typed precondition failure raised before Logic is touched."""

    def __init__(self, code: str, message: str, *, retry_safe: bool = True, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_safe = retry_safe
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        out = {"code": self.code, "message": self.message}
        out.update(self.details)
        return out


# --------------------------------------------------------------------------
# Session guard (survives hot reload: state lives on _runtime)
# --------------------------------------------------------------------------

def _guard() -> dict[str, Any]:
    g = getattr(_runtime, "session_guard", None)
    if g is None:
        g = {"unknown": False, "tool": None, "reason": None, "since": None, "cleared_by": None}
        setattr(_runtime, "session_guard", g)
    if not hasattr(_runtime, "session_guard_lock"):
        setattr(_runtime, "session_guard_lock", threading.RLock())
    return g


def mark_state_unknown(tool: str, reason: str) -> None:
    g = _guard()
    with _runtime.session_guard_lock:
        g.update({"unknown": True, "tool": tool, "reason": reason, "since": time.time()})


def clear_state_unknown(by: str) -> bool:
    g = _guard()
    with _runtime.session_guard_lock:
        was = bool(g["unknown"])
        if was:
            g.update({"unknown": False, "cleared_by": by})
        return was


def guard_status() -> dict[str, Any]:
    g = _guard()
    with _runtime.session_guard_lock:
        return dict(g)


def reset_guard() -> None:
    g = _guard()
    with _runtime.session_guard_lock:
        g.update({"unknown": False, "tool": None, "reason": None, "since": None, "cleared_by": None})


# --------------------------------------------------------------------------
# Tool classification
# --------------------------------------------------------------------------

READ_PREFIXES = ("get_", "list_", "read_", "analyze_", "check_", "detect_", "suggest_", "ab_", "mono_")
READ_TOOLS = {"inspect_session", "doctor", "offline_read_project", "reload_server",
              "audit_session", "list_regions"}
# Read-only tools that may write when asked (create_markers=True etc.).
CONDITIONAL_WRITES: dict[str, Callable[[dict[str, Any]], bool]] = {
    "track_mapping": lambda kw: bool(kw.get("create_markers")),
}
# Tools that create new objects/files or are not idempotent: repeating them is not harmless.
NON_IDEMPOTENT = {
    "create_audio_track", "create_aux_track", "create_track_stack", "create_marker",
    "create_marker_at_playhead", "create_markers_from_map", "bounce_section", "batch_bounce",
    "export_all_tracks", "import_audio_file", "split_at_playhead", "undo", "redo",
    "delete_track", "delete_marker", "delete_markers", "save_channel_strip_setting",
    "create_template_from_project", "add_track_send", "insert_plugin",
}
MCU_CHANNEL_TOOLS = {"set_fader_db", "set_pan", "set_mute", "set_solo"}
TRACK_PARAMS = ("track_name", "track", "stack_track", "to_track")


def is_read_tool(name: str) -> bool:
    if name in READ_TOOLS:
        return True
    if name in CONDITIONAL_WRITES:
        return False
    return name.startswith(READ_PREFIXES)


WRITE_PREFIXES = (
    "set_", "toggle_", "create_", "delete_", "rename_", "insert_", "remove_", "add_", "write_",
    "save_", "open_", "close_", "import_", "export_", "load_", "organize_", "mix_", "bounce_",
    "batch_", "bank_", "jump_", "split_", "flatten_", "copy_", "reorder_", "edit_", "move_",
    "duplicate_", "apply_", "record_", "undo", "redo", "transport", "quantize_", "normalize_",
)
# Mutating tools whose names do not start with a write verb. Includes every
# state-changing tool added by the parity branches whose name starts with another verb.
EXTRA_MUTATING: set[str] = {
    "assign_tracks_to_group",
    "extract_take_audio", "extract_take_to_new_project",
    "join_regions", "paste_regions", "trim_region", "strip_silence", "select_regions",
    "new_empty_project", "new_from_template",
    "select_tracks",
    "show_automation_lane",
    "play_midi_sequence", "send_midi", "transpose_region",
    "apply_session_cleanup", "undo_session_cleanup", "plan_session_cleanup",
    "support_bundle",
    # Silent-control writes (TouchOSC surface, MIDI key commands, single-track selection).
    "setup_osc_surface", "teardown_osc_surface",
    "bind_key_command", "bind_default_key_commands", "run_key_command", "unbind_key_command",
    "select_track",
}


def is_mutating_tool(name: str) -> bool:
    """A tool is treated as state-changing when its name starts with a write verb.

    New mutating tools should use one of WRITE_PREFIXES or be listed in EXTRA_MUTATING.
    """
    if name in READ_TOOLS or name in CONDITIONAL_WRITES or name.startswith(READ_PREFIXES):
        return False
    return name in EXTRA_MUTATING or name.startswith(WRITE_PREFIXES)


def _call_writes(name: str, kwargs: dict[str, Any]) -> bool:
    if name in CONDITIONAL_WRITES:
        return bool(CONDITIONAL_WRITES[name](kwargs))
    return is_mutating_tool(name)


def track_param_for(name: str, sig: inspect.Signature) -> str | None:
    if name in MCU_CHANNEL_TOOLS and "channel" in sig.parameters:
        return "channel"
    for p in TRACK_PARAMS:
        if p in sig.parameters:
            return p
    return None


# --------------------------------------------------------------------------
# Result classification
# --------------------------------------------------------------------------

def _is_timeout_text(text: str) -> bool:
    t = text.lower()
    return "timed out" in t or "timeout" in t or "time out" in t


def _looks_dry_run(result: dict[str, Any], kwargs: dict[str, Any], name: str = "") -> bool:
    if result.get("dry_run") is True:
        return True
    if result.get("dry_run") is False:
        return False
    # Dry run by default: confirm=False means nothing was written, whether or not the
    # tool labels its plan. Tools whose confirm defaults to True are excluded.
    if kwargs.get("confirm") is False and name not in CONFIRM_DEFAULT_TRUE:
        return True
    return False


# Tools that act immediately unless confirm=False is passed explicitly.
CONFIRM_DEFAULT_TRUE = {"set_track_input", "set_track_output", "create_markers_from_map", "support_bundle"}


def _before_after(result: dict[str, Any]) -> tuple[Any, Any]:
    before = result.get("before")
    after = result.get("after")
    if before is None:
        for k, v in result.items():
            if k.endswith("_before") or k.startswith("before_"):
                before = v
                break
    if after is None:
        for k, v in result.items():
            if k.endswith("_after") or k.startswith("after_"):
                after = v
                break
    return before, after


def _restored(result: dict[str, Any]) -> dict[str, Any] | None:
    keys = [k for k in result if "restor" in k.lower()]
    if not keys:
        return None
    info = {k: result[k] for k in keys}
    verified = result.get("restore_verified")
    info["proven"] = bool(verified) if verified is not None else None
    return info


def classify_result(name: str, result: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Derive the outcome block from a tool's own result dict."""
    warnings: list[str] = []
    if not isinstance(result, dict):
        return {"status": UNVERIFIED, "retry_safe": False, "write_attempted": True,
                "warnings": ["Tool returned a non-dict result; no readback available."],
                "before": None, "after": None, "restored": None, "timed_out": False}

    if result.get("warning"):
        warnings.append(str(result["warning"]))
    timed_out = bool(result.get("timed_out")) or any(
        _is_timeout_text(str(result.get(k))) for k in ("error", "message") if result.get(k)
    )
    error = result.get("error")
    ok = result.get("ok")
    verified = result.get("verified")
    restored = _restored(result)

    if _looks_dry_run(result, kwargs, name):
        status = PLANNED
        retry_safe = True
        attempted = False
        if ok is False or error:
            status = FAILED
    elif timed_out:
        status = UNVERIFIED
        retry_safe = False
        attempted = True
        warnings.append("The operation timed out; Logic's state is unknown. Writes are blocked until a fresh read succeeds.")
    elif error or ok is False:
        status = FAILED
        attempted = True
        retry_safe = name not in NON_IDEMPOTENT
    elif verified is True:
        status = CONFIRMED
        attempted = True
        retry_safe = name not in NON_IDEMPOTENT
    elif verified is False:
        status = UNVERIFIED
        attempted = True
        retry_safe = False
        warnings.append("Readback did not confirm the requested change.")
    else:
        status = UNVERIFIED
        attempted = True
        retry_safe = False
        warnings.append("The tool did not report an independent readback.")

    postcond = result.get("postcondition")
    if isinstance(postcond, dict):
        if postcond.get("verified") is False:
            status = FAILED
            attempted = True
            retry_safe = name not in NON_IDEMPOTENT
            exp = postcond.get("expected")
            act = postcond.get("actual")
            src = postcond.get("source") or postcond.get("name") or "readback"
            warnings.append(f"Postcondition mismatch ({src}): expected {exp!r}, got {act!r}.")
        elif postcond.get("verified") is True and status not in (PLANNED, FAILED):
            status = CONFIRMED
        elif postcond.get("status") == "unverified" and status == CONFIRMED:
            status = UNVERIFIED
            warnings.append(f"Postcondition could not be read fresh from Logic ({postcond.get('source')}); not confirmed.")

    if status == CONFIRMED and restored is not None and restored.get("proven") is False:
        status = UNVERIFIED
        warnings.append("View/selection state restoration was not proven.")

    before, after = _before_after(result)
    return {
        "status": status,
        "retry_safe": retry_safe,
        "write_attempted": attempted,
        "before": before,
        "after": after,
        "restored": restored,
        "warnings": warnings,
        "timed_out": timed_out,
    }


def refusal_result(name: str, refusal: Refusal, target: Any = None) -> dict[str, Any]:
    return {
        "ok": False,
        "refused": True,
        "error": f"{refusal.code}: {refusal.message}",
        "outcome": {
            "tool": name,
            "status": REFUSED,
            "retry_safe": refusal.retry_safe,
            "write_attempted": False,
            "target": target,
            "before": None,
            "after": None,
            "restored": None,
            "warnings": [],
            "refusal": refusal.to_dict(),
        },
    }


# --------------------------------------------------------------------------
# Preconditions (read-only probes; injectable for tests)
# --------------------------------------------------------------------------

_PROBES: dict[str, Callable[..., Any]] = {}


def set_probe(name: str, fn: Callable[..., Any] | None) -> None:
    """Override a precondition probe (tests). None restores the default."""
    if fn is None:
        _PROBES.pop(name, None)
    else:
        _PROBES[name] = fn


def preflight_enabled() -> bool:
    import os

    if "preflight_enabled" in _PROBES:
        return bool(_PROBES["preflight_enabled"]())
    return os.environ.get("LOGIC_MCP_PREFLIGHT", "1").strip().lower() not in ("0", "false", "off", "no")


def _probe_accessibility() -> bool | None:
    try:
        import ApplicationServices as AS

        return bool(AS.AXIsProcessTrusted())
    except Exception:
        return None


def _probe_logic_running() -> bool | None:
    try:
        import AppKit

        apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.logic10")
        return bool(apps)
    except Exception:
        return None


def _probe_open_project() -> dict[str, Any] | None:
    try:
        from .save import get_open_project

        return get_open_project(timeout_s=3.0)
    except Exception:
        return None


def _probe_blocking_dialog() -> str | None:
    """Return a description of a modal dialog/sheet blocking Logic, if any."""
    try:
        import AppKit
        import ApplicationServices as AS

        apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.logic10")
        if not apps:
            return None
        app = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
        AS.AXUIElementSetMessagingTimeout(app, 2.0)
        err, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
        if err != 0 or not wins:
            return None
        for w in wins:
            _, sub = AS.AXUIElementCopyAttributeValue(w, "AXSubrole", None)
            _, modal = AS.AXUIElementCopyAttributeValue(w, "AXModal", None)
            _, title = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
            if sub in ("AXDialog", "AXSystemDialog") and modal:
                return f"dialog '{title or ''}'"
            _, kids = AS.AXUIElementCopyAttributeValue(w, "AXChildren", None)
            for k in kids or []:
                _, krole = AS.AXUIElementCopyAttributeValue(k, "AXRole", None)
                if krole == "AXSheet":
                    _, ktitle = AS.AXUIElementCopyAttributeValue(k, "AXTitle", None)
                    return f"sheet '{ktitle or ''}' on '{title or ''}'"
        return None
    except Exception:
        return None


def _run_probe(name: str, default: Callable[..., Any]) -> Any:
    return _PROBES.get(name, default)()


NO_PROJECT_EXEMPT = {"open_project"}


def check_preconditions(name: str) -> list[str]:
    """Raise Refusal when a write cannot run safely. Returns warnings."""
    warnings: list[str] = []
    if not preflight_enabled():
        return warnings
    trusted = _run_probe("accessibility", _probe_accessibility)
    if trusted is False:
        raise Refusal(
            "permission_missing",
            "Accessibility permission is not granted to the process running this server. "
            "Enable it in System Settings > Privacy & Security > Accessibility, then retry.",
        )
    running = _run_probe("logic_running", _probe_logic_running)
    if running is False:
        raise Refusal("logic_not_running", "Logic Pro is not running.")
    if name not in NO_PROJECT_EXEMPT:
        info = _run_probe("open_project", _probe_open_project)
        if isinstance(info, dict):
            if info.get("timed_out"):
                warnings.append("Could not read the open project (timed out); continuing without that check.")
            elif info.get("running") is False:
                raise Refusal("logic_not_running", "Logic Pro is not running.")
            elif info.get("open") is False:
                raise Refusal("no_project_open", "No Logic Pro project is open.")
    dialog = _run_probe("blocking_dialog", _probe_blocking_dialog)
    if dialog:
        raise Refusal("blocking_dialog", f"A modal {dialog} is open in Logic Pro; close it first.")
    return warnings


# --------------------------------------------------------------------------
# Target guards
# --------------------------------------------------------------------------

def resolve_target_arguments(name: str, sig: inspect.Signature, args: tuple, kwargs: dict) -> tuple[dict, dict[str, Any] | None, list[str]]:
    """Apply target_ref / expected_name. Returns (new kwargs, target info, warnings)."""
    from . import targets

    bound = sig.bind_partial(*args, **kwargs)
    bound.apply_defaults()
    call = dict(bound.arguments)
    target_ref = call.pop("target_ref", None)
    expected_name = call.pop("expected_name", None)
    param = track_param_for(name, sig)
    if param is None:
        raise Refusal("invalid_params", f"{name} does not address a track; target_ref/expected_name are not accepted.")
    if target_ref is not None and expected_name is not None:
        raise Refusal("invalid_params", "Pass either target_ref or expected_name, not both.")
    warnings: list[str] = []
    if param == "channel":
        bank = targets.read_mcu_bank()
        if target_ref is not None:
            tracks = targets.read_tracks()
            resolved = targets.resolve_ref(target_ref, tracks)
            chan = targets.mcu_channel_for_track(resolved, tracks, bank)
            call["channel"] = chan
            return call, dict(resolved, mcu_channel=chan), warnings
        chan = call.get("channel")
        info = targets.check_mcu_expected_name(chan, expected_name, bank)
        return call, info, warnings

    tracks = targets.read_tracks()
    if target_ref is not None:
        resolved = targets.resolve_ref(target_ref, tracks)
        current = call.get(param)
        if current not in (None, "") and str(current) != resolved["name"]:
            warnings.append(f"{param}={current!r} was replaced by target_ref track {resolved['name']!r}.")
        call[param] = resolved["name"]
        if not resolved.get("name_unique", True):
            raise Refusal(
                "ambiguous_target",
                f"Several tracks are named {resolved['name']!r}; this tool addresses tracks by name, "
                "so the target cannot be disambiguated. Rename one of them first.",
                retry_safe=False,
                target=resolved,
            )
        return call, resolved, warnings
    current = call.get(param)
    info = targets.check_expected_name(current, expected_name, tracks)
    return call, info, warnings


# --------------------------------------------------------------------------
# Wrapper
# --------------------------------------------------------------------------

_WRAPPED_FLAG = "__outcome_wrapped__"


def _add_target_params(sig: inspect.Signature) -> inspect.Signature:
    params = list(sig.parameters.values())
    extra = [
        inspect.Parameter(p, inspect.Parameter.KEYWORD_ONLY, default=None, annotation="str | None")
        for p in ("target_ref", "expected_name") if p not in sig.parameters
    ]
    if not extra:
        return sig
    idx = len(params)
    for i, p in enumerate(params):
        if p.kind == inspect.Parameter.VAR_KEYWORD:
            idx = i
            break
    params[idx:idx] = extra
    return sig.replace(parameters=params)


def _finish(name: str, result: Any, kwargs: dict[str, Any], target: Any, warnings: list[str]) -> Any:
    block = classify_result(name, result, kwargs)
    block["tool"] = name
    block["target"] = target
    block.setdefault("refusal", None)
    block["warnings"] = warnings + list(block.get("warnings") or [])
    if block.pop("timed_out", False) and block["status"] != PLANNED:
        mark_state_unknown(name, "write timed out")
        block["state_unknown"] = True
    if isinstance(result, dict):
        out = dict(result)
        out["outcome"] = block
        return out
    return {"result": result, "outcome": block}


def wrap_mutating_tool(name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    if getattr(fn, _WRAPPED_FLAG, False):
        return fn
    sig = inspect.signature(fn, follow_wrapped=False)
    accepts_targets = track_param_for(name, sig) is not None
    new_sig = _add_target_params(sig) if accepts_targets else sig

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        target = None
        warnings: list[str] = []
        try:
            probe_kw = dict(new_sig.bind_partial(*args, **kwargs).arguments)
        except TypeError:
            probe_kw = dict(kwargs)
        writes = _call_writes(name, probe_kw)
        wants_target = accepts_targets and (
            kwargs.get("target_ref") is not None or kwargs.get("expected_name") is not None
        )
        call_args, call_kw = args, dict(kwargs)
        if writes:
            g = guard_status()
            if g.get("unknown"):
                return refusal_result(name, Refusal(
                    "writes_blocked_unknown_state",
                    f"A previous write ({g.get('tool')}) timed out and Logic's state is unknown. "
                    "Do a fresh read (inspect_session, list_tracks_and_regions, get_mixer_state...) before writing again.",
                    retry_safe=False,
                ))
            try:
                warnings += check_preconditions(name)
            except Refusal as r:
                return refusal_result(name, r)
        if wants_target:
            try:
                call_kw, target, w = resolve_target_arguments(name, new_sig, args, kwargs)
                warnings += w
                call_args = ()
            except Refusal as r:
                return refusal_result(name, r, r.details.get("target"))
        else:
            call_kw.pop("target_ref", None)
            call_kw.pop("expected_name", None)
        pc_before = None
        master_before = None
        if writes:
            try:
                from .master_guard import read_master_raw_cheap
                master_before = read_master_raw_cheap()
            except Exception:
                master_before = None
            try:
                from . import postconditions_core as _pcc
                pc_before = _pcc.snapshot_before(name, probe_kw)
            except Exception:
                pc_before = None
        try:
            result = fn(*call_args, **call_kw)
        except Refusal as r:
            return refusal_result(name, r, target)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            if writes and (isinstance(exc, TimeoutError) or _is_timeout_text(f"{type(exc).__name__}: {exc}")):
                mark_state_unknown(name, f"{type(exc).__name__}: {exc}")
            raise
        if not writes:
            if isinstance(result, dict):
                out = dict(result)
                out["outcome"] = {"tool": name, "status": PLANNED, "retry_safe": True, "write_attempted": False,
                                  "target": None, "before": None, "after": None, "restored": None,
                                  "warnings": ["Read-only call."], "refusal": None}
                return out
            return result
        if writes:
            from .master_guard import assert_master_unchanged_cheap
            assert_master_unchanged_cheap(master_before, name)
            try:
                from . import postconditions_core as _pcc
                result = _pcc.apply(name, probe_kw, result, pc_before)
            except Exception:
                pass
        return _finish(name, result, probe_kw, target, warnings)

    wrapper.__signature__ = new_sig  # type: ignore[attr-defined]
    wrapper.__annotations__ = dict(getattr(fn, "__annotations__", {}))
    if accepts_targets:
        wrapper.__annotations__.setdefault("target_ref", "str | None")
        wrapper.__annotations__.setdefault("expected_name", "str | None")
    setattr(wrapper, _WRAPPED_FLAG, True)
    if wrapper.__doc__:
        extra = ("\n\nOutcome contract: adds an 'outcome' block (status confirmed/unverified/failed/planned/refused, "
                 "retry_safe, target, before/after, restored, warnings).")
        if accepts_targets:
            extra += (" Optional target_ref (from inspect_session) or expected_name guards the target track "
                      "against shifted indices or duplicate names.")
        wrapper.__doc__ = wrapper.__doc__ + extra
    return wrapper


def wrap_read_tool(name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    """Read tools clear the session guard after a successful fresh read."""
    if getattr(fn, _WRAPPED_FLAG, False) or inspect.iscoroutinefunction(fn):
        return fn

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = fn(*args, **kwargs)
        try:
            bad = isinstance(result, dict) and (result.get("error") or result.get("timed_out") or result.get("ok") is False)
            if not bad and guard_status().get("unknown"):
                clear_state_unknown(name)
        except Exception:
            pass
        return result

    setattr(wrapper, _WRAPPED_FLAG, True)
    return wrapper


def _replace_fn(tool: Any, fn: Callable[..., Any]) -> None:
    try:
        tool.fn = fn
    except Exception:
        object.__setattr__(tool, "fn", fn)
    # Rebuild argument metadata so the schema advertises target_ref/expected_name.
    try:
        from mcp.server.mcpserver.utilities.func_metadata import func_metadata

        meta = func_metadata(fn)
        try:
            tool.fn_metadata = meta
        except Exception:
            object.__setattr__(tool, "fn_metadata", meta)
    except Exception:
        pass
    try:
        schema = tool.fn_metadata.arg_model.model_json_schema(by_alias=True)
        try:
            tool.parameters = schema
        except Exception:
            object.__setattr__(tool, "parameters", schema)
    except Exception:
        pass


def apply_outcome_contract(mcp: Any) -> dict[str, list[str]]:
    """Wrap registered tools in place. Safe to call repeatedly."""
    tools = mcp._tool_manager._tools
    wrapped: list[str] = []
    reads: list[str] = []
    for name, tool in list(tools.items()):
        fn = tool.fn
        if name == "get_recent_logs":
            continue  # Reading local logs is not a fresh read of Logic and must not clear the session guard.
        if name == "reload_server" or getattr(tool, "is_async", False):
            continue
        if is_mutating_tool(name) or name in CONDITIONAL_WRITES:
            new_fn = wrap_mutating_tool(name, fn)
            if new_fn is not fn:
                _replace_fn(tool, new_fn)
                wrapped.append(name)
        elif is_read_tool(name):
            new_fn = wrap_read_tool(name, fn)
            if new_fn is not fn:
                _replace_fn(tool, new_fn)
                reads.append(name)
    return {"wrapped_writes": sorted(wrapped), "wrapped_reads": sorted(reads)}
