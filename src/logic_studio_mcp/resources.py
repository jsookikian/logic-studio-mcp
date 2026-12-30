"""Read-only MCP resources (logic://...). Reading a resource never writes to Logic."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import unquote

RESOURCE_URIS = [
    "logic://health",
    "logic://transport",
    "logic://tracks",
    "logic://mixer",
    "logic://markers",
    "logic://tempo",
    "logic://project",
    "logic://plugins/installed",
    "logic://uad/dsp",
    "logic://tools/catalog",
    "logic://logs/recent",
]
TEMPLATE_URIS = ["logic://track/{name}", "logic://strip/{name}/plugins"]


def _json(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


def _safe(fn, *a, **kw) -> Any:
    try:
        return fn(*a, **kw)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def _note_fresh_read(data: Any, by: str) -> None:
    from . import outcome

    bad = isinstance(data, dict) and (data.get("error") or data.get("timed_out"))
    if not bad and outcome.guard_status().get("unknown"):
        outcome.clear_state_unknown(by)


def health() -> dict[str, Any]:
    from . import _runtime, outcome
    from .doctor import doctor

    rep = doctor()
    return {
        "status": rep["status"],
        "summary": rep["summary"],
        "checks": [{"id": c["id"], "status": c["status"]} for c in rep["checks"]],
        "session_guard": outcome.guard_status(),
        "reload_count": getattr(_runtime, "reload_count", 0),
    }


def _mixer_state() -> dict[str, Any]:
    from . import server

    return server._mcu.get_mixer_state(wait_s=1.0)


def transport() -> dict[str, Any]:
    st = _safe(_mixer_state)
    if isinstance(st, dict) and "transport" in st:
        out = {"transport": st["transport"], "time_display": st.get("time_display"), "connected": st.get("connected")}
    else:
        out = st
    try:
        from .regions import get_playhead

        out["playhead"] = _safe(get_playhead)
    except Exception:
        pass
    _note_fresh_read(out, "logic://transport")
    return out


def tracks() -> dict[str, Any]:
    from .targets import annotate_tracks

    try:
        from .regions import list_tracks_and_regions

        data = list_tracks_and_regions()
        out = {"tracks": annotate_tracks(list(data.get("tracks") or [])), "track_count": data.get("track_count"),
               "project": data.get("project")}
    except Exception as exc:
        out = {"error": f"{type(exc).__name__}: {exc}"}
    _note_fresh_read(out, "logic://tracks")
    return out


def mixer() -> dict[str, Any]:
    st = _safe(_mixer_state)
    _note_fresh_read(st, "logic://mixer")
    return st


def markers() -> dict[str, Any]:
    from .markers import list_markers

    out = _safe(list_markers)
    _note_fresh_read(out, "logic://markers")
    return out


def _saved_metadata() -> dict[str, Any]:
    from .sessions import resolve_active_project_path
    from .offline_project import offline_read_project

    p = resolve_active_project_path(None)
    info = offline_read_project(str(p))
    return {k: info.get(k) for k in ("path", "tempo_bpm", "sample_rate", "time_signature", "key", "key_mode",
                                     "track_count", "alternative_count", "last_saved_from")}


def tempo() -> dict[str, Any]:
    meta = _safe(_saved_metadata)
    return {"saved_project": meta, "note": "Tempo is read from the saved project metadata; unsaved tempo changes are not visible."}


def project() -> dict[str, Any]:
    from .save import get_open_project

    out = {"open_project": _safe(get_open_project), "saved_metadata": _safe(_saved_metadata)}
    _note_fresh_read(out["open_project"], "logic://project")
    return out


PLUGIN_DIRS = [
    Path("/Library/Audio/Plug-Ins/Components"),
    Path("~/Library/Audio/Plug-Ins/Components").expanduser(),
    Path("/Library/Audio/Plug-Ins/VST3"),
    Path("~/Library/Audio/Plug-Ins/VST3").expanduser(),
]


def plugins_installed() -> dict[str, Any]:
    found: dict[str, list[str]] = {}
    for d in PLUGIN_DIRS:
        if not d.is_dir():
            continue
        names = sorted(p.stem for p in d.iterdir() if p.suffix.lower() in (".component", ".vst3"))
        found[str(d).replace(str(Path.home()), "~")] = names
    allnames = sorted({n for v in found.values() for n in v})
    return {"count": len(allnames), "plugins": allnames, "by_folder": found}


def uad_dsp() -> dict[str, Any]:
    try:
        from .uad_dsp import analyze_uad_dsp_inventory

        return _safe(analyze_uad_dsp_inventory)
    except Exception as exc:
        return {"error": str(exc)}


def tools_catalog() -> dict[str, Any]:
    import inspect

    from . import outcome, server, tool_status

    mcp = server.mcp
    live = getattr(__import__("logic_studio_mcp._runtime", fromlist=["mcp"]), "mcp", None) or mcp
    tools = live._tool_manager._tools
    rows = []
    for name in sorted(tools):
        t = tools[name]
        fn = t.fn
        try:
            params = [p for p in inspect.signature(fn).parameters if p != "ctx"]
        except (TypeError, ValueError):
            params = []
        row = {
            "tool": name,
            "mutating": outcome.is_mutating_tool(name) or name in outcome.CONDITIONAL_WRITES,
            "accepts_target_ref": "target_ref" in params,
            "parameters": params,
            "description": (t.description or "").strip().split("\n")[0][:200],
        }
        row.update(tool_status.status_for(name))
        rows.append(row)
    verified = sum(1 for r in rows if r.get("live_verified") is True)
    unverified = sum(1 for r in rows if r.get("live_verified") is False)
    return {"tool_count": len(rows), "live_verified": verified, "not_live_verified": unverified, "tools": rows}


def _match_track(name: str) -> dict[str, Any]:
    from .targets import annotate_tracks
    from .regions import list_tracks_and_regions

    want = unquote(name)
    data = list_tracks_and_regions()
    rows = annotate_tracks(list(data.get("tracks") or []))
    hits = [r for r in rows if r["name"] == want] or [r for r in rows if r["name"].lower() == want.lower()]
    if not hits:
        return {"error": f"No track named {want!r}", "available": [r["name"] for r in rows]}
    if len(hits) > 1:
        return {"error": f"{len(hits)} tracks named {want!r}; ambiguous.", "matches": hits}
    return hits[0]


def track(name: str) -> dict[str, Any]:
    return _safe(_match_track, name)


def strip_plugins(name: str) -> dict[str, Any]:
    row = _safe(_match_track, name)
    if "error" in row:
        return row
    return {"track": row["name"], "index": row["index"], "target_ref": row["target_ref"], "plugins": row.get("plugins")}


def _recent_logs() -> dict[str, Any]:
    from . import log

    return log.recent_resource()


def register_resources(mcp: Any) -> list[str]:
    """Register read-only resources on the given server. Idempotent."""
    existing = set(getattr(mcp._resource_manager, "_resources", {}).keys())
    specs = [
        ("logic://health", health, "Server and setup health, plus the session guard."),
        ("logic://transport", transport, "Transport state and playhead."),
        ("logic://tracks", tracks, "Tracks with stable target_refs."),
        ("logic://mixer", mixer, "MCU mixer state."),
        ("logic://markers", markers, "Marker list."),
        ("logic://tempo", tempo, "Tempo, time signature and key from saved project metadata."),
        ("logic://project", project, "Open project and saved metadata."),
        ("logic://plugins/installed", plugins_installed, "Installed Audio Unit and VST3 plugins."),
        ("logic://uad/dsp", uad_dsp, "UAD DSP inventory."),
        ("logic://tools/catalog", tools_catalog, "All tools with live-verified status."),
        ("logic://logs/recent", _recent_logs, "Recent warning and error log records, redacted.")
    ]
    done = []
    for uri, fn, desc in specs:
        if uri in existing:
            continue

        def make(f):
            def handler() -> str:
                return _json(f())
            return handler

        mcp.resource(uri, description=desc, mime_type="application/json")(make(fn))
        done.append(uri)
    templates = set(getattr(mcp._resource_manager, "_templates", {}).keys())
    if "logic://track/{name}" not in templates:
        def track_handler(name: str) -> str:
            return _json(track(name))
        mcp.resource("logic://track/{name}", description="One track by name.", mime_type="application/json")(track_handler)
        done.append("logic://track/{name}")
    if "logic://strip/{name}/plugins" not in templates:
        def strip_handler(name: str) -> str:
            return _json(strip_plugins(name))
        mcp.resource("logic://strip/{name}/plugins", description="Plugins on one track's channel strip.",
                     mime_type="application/json")(strip_handler)
        done.append("logic://strip/{name}/plugins")
    return done
