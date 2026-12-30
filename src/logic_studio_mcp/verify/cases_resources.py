"""Verification cases for the read-only MCP resources (logic://...).

Resource cases are keyed by URI, kept apart from tool cases, and run by the live verifier after the
tool cases. Each reads the resource through the registered FastMCP resource handler and compares the
payload with an independent read of Logic (AX, MCU) or of files on disk.
"""
from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from . import cases_support as cs
from . import observe as obs
from .model import Ctx, check

RESOURCE_CASES: dict[str, dict[str, Any]] = {}


def resource_case(uri: str, requires: tuple[str, ...] = ()) -> Callable:
    def deco(fn):
        RESOURCE_CASES[uri] = {"uri": uri, "run": fn, "requires": tuple(requires)}
        return fn
    return deco


def registered_resources(server_module: Any | None = None) -> list[str]:
    import importlib
    if server_module is None:
        server_module = importlib.import_module("logic_studio_mcp.server")
    rm = server_module.mcp._resource_manager
    uris = [str(u) for u in getattr(rm, "_resources", {}).keys()]
    uris += [str(u) for u in getattr(rm, "_templates", {}).keys()]
    return sorted(set(uris))


def read_resource(uri: str) -> Any:
    """Read a resource through the server's registered handler (same path an MCP client uses)."""
    import importlib
    server = importlib.import_module("logic_studio_mcp.server")
    rm = server.mcp._resource_manager

    async def go():
        resources = getattr(rm, "_resources", {})
        if uri in resources:
            res = resources[uri]
            out = res.fn()
            if inspect.iscoroutine(out):
                out = await out
            return out
        import re as _re
        from urllib.parse import unquote
        for tmpl_uri, tmpl in getattr(rm, "_templates", {}).items():
            pat = "^" + _re.sub(r"\{([^}]+)\}", r"(?P<\1>[^/]+)", _re.escape(str(tmpl_uri)).replace(r"\{", "{").replace(r"\}", "}")) + "$"
            m = _re.fullmatch(pat, uri)
            if m:
                kwargs = {k: unquote(v) for k, v in m.groupdict().items()}
                res = tmpl.fn(**kwargs)
                if inspect.iscoroutine(res):
                    res = await res
                return res
        raise KeyError(uri)

    out = asyncio.run(go())
    if isinstance(out, str):
        try:
            return json.loads(out)
        except Exception:
            return out
    if isinstance(out, list) and out and hasattr(out[0], "content"):
        return json.loads(out[0].content)
    return out


def _ok(data: Any, uri: str) -> dict[str, Any]:
    check(isinstance(data, dict), f"{uri} did not return a JSON object: {type(data).__name__}")
    check(not data.get("error"), f"{uri} returned an error: {data.get('error')}")
    return data


@resource_case("logic://health")
def r_health(ctx: Ctx) -> None:
    d = _ok(read_resource("logic://health"), "logic://health")
    check(d.get("status") is not None and isinstance(d.get("checks"), list), f"health payload incomplete: {d}")
    doc = ctx.call("doctor")
    ctx.note("health", {"resource": d.get("status"), "doctor": doc.get("status")})
    check(d.get("status") == doc.get("status"), "health status differs from doctor status")


@resource_case("logic://transport")
def r_transport(ctx: Ctx) -> None:
    d = _ok(read_resource("logic://transport"), "logic://transport")
    ph = obs.playhead()
    rph = d.get("playhead") or {}
    ctx.note("transport", {"resource": rph, "ax": ph})
    check(rph.get("bar") == ph.get("bar"), f"resource playhead {rph} != AX playhead {ph}")
    mcu = obs.mcu_state().get("transport") or {}
    if isinstance(d.get("transport"), dict) and "playing" in mcu:
        check(bool(d["transport"].get("playing")) == bool(mcu.get("playing")), "transport playing flag differs from MCU LED")


@resource_case("logic://tracks", requires=("tracks",))
def r_tracks(ctx: Ctx) -> None:
    d = _ok(read_resource("logic://tracks"), "logic://tracks")
    got = [str(t.get("name")) for t in d.get("tracks") or []]
    ax = cs.names()
    ctx.note("tracks", {"resource": got, "ax": ax})
    check(set(n.lower() for n in ax) <= set(n.lower() for n in got), f"resource tracks {got} miss AX headers {ax}")
    check(all(t.get("target_ref") for t in d.get("tracks") or []), "resource tracks lack target_ref")


@resource_case("logic://mixer")
def r_mixer(ctx: Ctx) -> None:
    d = _ok(read_resource("logic://mixer"), "logic://mixer")
    chans = d.get("channels")
    check(isinstance(chans, list) and len(chans) == 8, "mixer resource has no 8 channels")
    ind = obs.mcu_state().get("channels") or []
    ctx.note("mixer", {"resource": [c.get("name") for c in chans], "mcu": [c.get("name") for c in ind]})
    check([c.get("name") for c in chans] == [c.get("name") for c in ind], "mixer resource names differ from MCU read")


@resource_case("logic://markers")
def r_markers(ctx: Ctx) -> None:
    d = _ok(read_resource("logic://markers"), "logic://markers")
    got = sorted(str(m.get("name")) for m in d.get("markers") or [])
    ind = sorted(str(m.get("name")) for m in obs.markers())
    ctx.note("markers", {"resource": got, "ax": ind})
    check(got == ind, "marker resource differs from Marker List read")


@resource_case("logic://tempo")
def r_tempo(ctx: Ctx) -> None:
    d = _ok(read_resource("logic://tempo"), "logic://tempo")
    meta = obs.project_metadata(ctx.scratch)
    saved = d.get("saved_project") or {}
    ctx.note("tempo", {"resource": saved.get("tempo_bpm"), "plist": meta.get("BeatsPerMinute")})
    if meta.get("BeatsPerMinute") and saved.get("tempo_bpm"):
        check(abs(float(saved["tempo_bpm"]) - float(meta["BeatsPerMinute"])) < 0.01,
              "tempo resource differs from saved MetaData.plist")


@resource_case("logic://project")
def r_project(ctx: Ctx) -> None:
    d = _ok(read_resource("logic://project"), "logic://project")
    st = obs.open_project_state()
    op = d.get("open_project") or {}
    ctx.note("project", {"resource": op.get("title"), "ax": st.get("title")})
    check(bool(op.get("open")) == bool(st.get("open")), "project resource open flag differs from AX")
    check("_lsm_verify_scratch" in str(op.get("title") or "").replace("/", ":") or
          "_lsm_verify_scratch" in str(op.get("project_path") or ""), "project resource does not show the scratch project")


@resource_case("logic://plugins/installed")
def r_plugins(ctx: Ctx) -> None:
    d = _ok(read_resource("logic://plugins/installed"), "logic://plugins/installed")
    disk = 0
    for base in ("/Library/Audio/Plug-Ins/Components", str(Path.home() / "Library/Audio/Plug-Ins/Components"),
                 "/Library/Audio/Plug-Ins/VST3", str(Path.home() / "Library/Audio/Plug-Ins/VST3")):
        p = Path(base)
        if p.is_dir():
            disk += sum(1 for x in p.iterdir() if x.suffix.lower() in (".component", ".vst3"))
    text = json.dumps(d)
    ctx.note("plugins", {"disk": disk, "keys": list(d)[:8]})
    check(d, "empty plugin inventory")
    if disk:
        check(any(ch.isdigit() for ch in text), "plugin inventory reports no counts")


@resource_case("logic://uad/dsp")
def r_uad(ctx: Ctx) -> None:
    d = read_resource("logic://uad/dsp")
    check(isinstance(d, dict), "uad resource is not an object")
    ctx.note("uad", list(d)[:8])


@resource_case("logic://tools/catalog")
def r_catalog(ctx: Ctx) -> None:
    from .registry import registered_tools
    d = _ok(read_resource("logic://tools/catalog"), "logic://tools/catalog")
    names = {t["tool"] for t in d.get("tools") or []}
    reg = set(registered_tools())
    ctx.note("catalog", {"resource": len(names), "registered": len(reg)})
    check(names == reg, f"catalog resource lists {len(names)} tools, server registers {len(reg)}")


@resource_case("logic://track/{name}", requires=("tracks",))
def r_track(ctx: Ctx) -> None:
    uri = "logic://track/" + quote(ctx.track_a)
    d = _ok(read_resource(uri), uri)
    ctx.note("track", d)
    check(str(d.get("name")).lower() == ctx.track_a.lower(), f"track resource returned {d.get('name')!r}")
    check(ctx.track_a in cs.names(), "fixture track missing from AX headers")
    check(d.get("target_ref"), "track resource lacks target_ref")


@resource_case("logic://strip/{name}/plugins", requires=("tracks",))
def r_strip(ctx: Ctx) -> None:
    uri = "logic://strip/" + quote(ctx.track_a) + "/plugins"
    d = _ok(read_resource(uri), uri)
    got = sorted(str(p.get("name") if isinstance(p, dict) else p) for p in d.get("plugins") or [])
    ind = sorted(obs.track_plugins(ctx.track_a))
    ctx.note("strip", {"resource": got, "ax": ind})
    check(got == ind, f"strip plugins resource {got} != AX mixer inserts {ind}")


@resource_case("logic://logs/recent")
def r_logs_recent(ctx: Ctx) -> None:
    """Not yet live-verified."""
    from .cases_logging import disk_records

    d = _ok(read_resource("logic://logs/recent"), "logic://logs/recent")
    records = d.get("records")
    check(d.get("read_only") is True and isinstance(records, list), f"logs resource incomplete: {d}")
    check(all(r.get("level") in ("WARNING", "ERROR", "CRITICAL") for r in records),
          "logs resource returned records below WARNING")
    disk = disk_records()
    check(all(r in disk or any(
        x.get("ts") == r.get("ts") and x.get("call_id") == r.get("call_id") and x.get("event") == r.get("event")
        for x in disk) for r in records), "logs resource contains records that are not in the log file")
    warnings = ctx.call("get_recent_logs", level="WARNING", limit=100)
    check(warnings.get("ok") is True, f"get_recent_logs failed: {warnings}")
    ctx.note("logs_recent", {"resource": len(records), "tool": len(warnings.get("records", []))})
