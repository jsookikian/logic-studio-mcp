"""Verification cases: regions, plugins, sends, routing, polarity."""
from __future__ import annotations

import time
from typing import Any

from . import observe as obs
from .cases_core import case
from .model import Ctx, SkipCase, check


def _select(track: str, idx: int = 0) -> None:
    from ..regions import select_region
    res = select_region(track, idx)
    if not res.get("verified"):
        raise SkipCase(f"could not select region {idx} on {track!r}: {res.get('after_selection')}")


def _ri() -> dict[str, Any]:
    """Region Inspector values keyed by label, read straight from AX (temporarily expands More if collapsed)."""
    r = obs._regions_mod()
    app = obs.logic_app()
    _, was_expanded = r._more_state(app)
    if was_expanded is False:
        r._ensure_more(app, True)
    try:
        label, rows = r._ri_rows(app)
        out: dict[str, Any] = {"_selection": label}
        for row in rows:
            v = r._attr(row["control"], "AXValue")
            out[row["key"]] = v
        return out
    finally:
        if was_expanded is False:
            r._ensure_more(app, False)


def _num(v: Any) -> float | None:
    if v is None:
        return None
    s = str(v).lower().replace("db", "").replace("ms", "").replace("+", "").replace("−", "-").strip()
    try:
        return float(s.split()[0])
    except Exception:
        return None


def _find_key(d: dict[str, Any], *prefixes: str) -> Any:
    for k, v in d.items():
        kl = k.lower()
        if any(kl.startswith(p.lower()) for p in prefixes):
            return v
    return None


# ---------------------------------------------------------------- regions
@case("get_region_inspector", order=37, requires=("region",))
def c_ri(ctx: Ctx) -> None:
    _select(ctx.track_a)
    res = ctx.call("get_region_inspector")
    ind = _ri()
    check(isinstance(res.get("params"), list) and res["params"], f"no inspector params: {res}")
    check(res.get("param_count") == len(res["params"]), "param_count mismatch")
    names = [str(p.get("name")) for p in res["params"]]
    ctx.note("params", names)
    check(any("gain" in n.lower() for n in names) or any("mute" in n.lower() for n in names),
          f"inspector does not show region parameters: {names}")
    check(len(ind) >= 2, "independent inspector read returned nothing")


@case("set_region_gain", order=38, requires=("region",))
def c_rgain(ctx: Ctx) -> None:
    _select(ctx.track_a)
    orig_raw = _find_key(_ri(), "Gain")
    orig = (_num(orig_raw) / 10.0) if isinstance(orig_raw, int) else _num(orig_raw)
    try:
        ctx.call("set_region_gain", gain_db=-4.5, track=ctx.track_a, region_index=0)
        time.sleep(0.3)
        got = _find_key(_ri(), "Gain")
        ctx.note("gain", got)
        g = (_num(got) / 10.0) if isinstance(got, int) else _num(got)
        check(g is not None and abs(g - (-4.5)) < 0.15, f"Region Inspector gain {got!r} ({g} dB) != -4.5 dB")
    finally:
        ctx.call("set_region_gain", gain_db=orig or 0.0, track=ctx.track_a, region_index=0)


@case("set_region_fades", order=39, requires=("region",))
def c_rfades(ctx: Ctx) -> None:
    _select(ctx.track_a)
    before = _ri()
    o_in = _num(_find_key(before, "Fade In", "Fade-In"))
    o_out = _num(_find_key(before, "Fade Out", "Fade-Out"))
    try:
        ctx.call("set_region_fades", fade_in_ms=120, fade_out_ms=250, track=ctx.track_a, region_index=0)
        time.sleep(0.3)
        after = _ri()
        fi = _num(_find_key(after, "Fade In", "Fade-In"))
        fo = _num(_find_key(after, "Fade Out", "Fade-Out"))
        ctx.note("fades", {"in": _find_key(after, "Fade In", "Fade-In"), "out": _find_key(after, "Fade Out", "Fade-Out")})
        check(fi is not None and abs(fi - 120) <= 1, f"fade-in read-back {fi} != 120 ms")
        check(fo is not None and abs(fo - 250) <= 1, f"fade-out read-back {fo} != 250 ms")
    finally:
        ctx.call("set_region_fades", fade_in_ms=int(o_in or 0), fade_out_ms=int(o_out or 0), track=ctx.track_a, region_index=0)


@case("set_region_delay", order=39, requires=("region",))
def c_rdelay(ctx: Ctx) -> None:
    _select(ctx.track_a)
    orig = _find_key(_ri(), "Delay")
    try:
        ctx.call("set_region_delay", delay_value=150, track=ctx.track_a, region_index=0)
        time.sleep(0.3)
        got = _find_key(_ri(), "Delay")
        ctx.note("delay", {"before": orig, "after": got})
        check(got is not None and "150" in str(got), f"delay read-back {got!r} does not show 150")
    finally:
        try:
            ctx.call("set_region_delay", delay_value=0, track=ctx.track_a, region_index=0)
        except Exception:
            pass


@case("toggle_region_mute", order=39, requires=("region",))
def c_rmute(ctx: Ctx) -> None:
    _select(ctx.track_a)
    try:
        for want in (True, False):
            ctx.call("toggle_region_mute", muted=want)
            time.sleep(0.3)
            got = _find_key(_ri(), "Mute")
            ctx.note(f"mute_{want}", got)
            truthy = str(got).lower() in ("1", "true", "on")
            check(truthy is want, f"region mute read-back {got!r} != {want}")
    finally:
        ctx.call("toggle_region_mute", muted=False)


@case("split_at_playhead", order=52, requires=("region",))
def c_split(ctx: Ctx) -> None:
    a = ctx.track_a
    n0 = obs.region_count(a)
    _select(a)
    ctx.call("set_playhead", bar=2, beat=3)
    try:
        res = ctx.call("split_at_playhead")
        time.sleep(0.5)
        n1 = obs.region_count(a)
        ctx.note("split", {"result": res, "before": n0, "after": n1, "regions": obs.lane_regions().get(a)})
        check(n1 == n0 + 1, f"region count on {a!r} {n0} -> {n1}, expected +1")
    finally:
        if obs.region_count(a) > n0:
            ctx.call("undo")
            time.sleep(0.4)
        ctx.call("set_playhead", bar=1)


# ---------------------------------------------------------------- plugins
PLUGIN = "Channel EQ"


def _plugins(track: str) -> list[str]:
    return obs.track_plugins(track)


def _has_plugin(track: str, name: str) -> bool:
    return any(name.lower() in p.lower() for p in _plugins(track))


def _ensure_plugin(ctx: Ctx, track: str, name: str = PLUGIN) -> None:
    if not _has_plugin(track, name):
        ctx.call("insert_plugin", track_name=track, plugin_name=name)


def _remove_named(ctx: Ctx, track: str, name: str) -> None:
    for _ in range(4):
        plugs = _plugins(track)
        idx = next((i for i, p in enumerate(plugs) if name.lower() in p.lower()), None)
        if idx is None:
            return
        try:
            res = ctx.call("remove_plugin", track_name=track, slot_or_name=name)
        except Exception:
            return
        if isinstance(res, dict) and res.get("removed") and not any(name.lower() in str(p.get("name", "")).lower() for p in (res.get("after") or [])):
            return
        time.sleep(0.1)


@case("insert_plugin", order=41, requires=("tracks",))
def c_insert(ctx: Ctx) -> None:
    a = ctx.track_a
    before = _plugins(a)
    try:
        ctx.call("insert_plugin", track_name=a, plugin_name=PLUGIN)
        time.sleep(0.6)
        after = _plugins(a)
        ctx.note("plugins", {"before": before, "after": after})
        check(len(after) == len(before) + 1 and _has_plugin(a, PLUGIN), f"insert not visible: {before} -> {after}")
    finally:
        _remove_named(ctx, a, PLUGIN)


@case("list_track_plugins", order=42, requires=("tracks",))
def c_list_plugins(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    try:
        res = ctx.call("list_track_plugins", track_name=a)
        plugs = res.get("plugins") or res.get("inserts")
        check(isinstance(plugs, list), f"plugins list missing: {list(res)}")
        names = [str(p.get("name") if isinstance(p, dict) else p) for p in plugs]
        ctx.note("plugins", names)
        check(any(PLUGIN.lower() in n.lower() for n in names), f"{PLUGIN} not listed: {names}")
        strip = obs.mixer_strip(a) or {}
        check(len(names) == len(strip.get("plugins") or names), "plugin count differs from mixer strip read")
    finally:
        _remove_named(ctx, a, PLUGIN)


@case("remove_plugin", order=43, requires=("tracks",), depends_on=("insert_plugin",), timeout_s=45.0)
def c_remove(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    before = _plugins(a)
    ctx.call("remove_plugin", track_name=a, slot_or_name=PLUGIN)
    time.sleep(0.5)
    after = _plugins(a)
    ctx.note("plugins", {"before": before, "after": after})
    if _has_plugin(a, PLUGIN):
        _remove_named(ctx, a, PLUGIN)
        raise AssertionError(f"{PLUGIN} still present after remove_plugin: {after}")
    check(len(after) == len(before) - 1, f"plugin count {len(before)} -> {len(after)}")


@case("open_plugin", order=43, requires=("tracks",), depends_on=("insert_plugin",))
def c_open_plugin(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    try:
        res = ctx.call("open_plugin", track_name=a, slot_or_name=PLUGIN)
        time.sleep(0.6)
        wins = obs.logic_windows()
        ctx.note("windows", wins)
        check(any(PLUGIN.lower() in w.lower() or a.lower() in w.lower() for w in wins),
              f"no plugin window title mentions {PLUGIN!r} or {a!r}: {wins}")
        ctx.call("close_plugin_windows")
    finally:
        try:
            ctx.call("close_plugin_windows")
        except Exception:
            pass
        _remove_named(ctx, a, PLUGIN)


@case("close_plugin_windows", order=44, requires=("tracks",), depends_on=("insert_plugin",))
def c_close_windows(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    try:
        ctx.call("open_plugin", track_name=a, slot_or_name=PLUGIN)
        time.sleep(0.6)
        opened = obs.logic_windows()
        ctx.call("close_plugin_windows")
        time.sleep(0.5)
        after = obs.logic_windows()
        ctx.note("windows", {"opened": opened, "after": after})
        check(len(after) < len(opened) or not any(PLUGIN.lower() in w.lower() for w in after),
              f"plugin window still open: {after}")
    finally:
        _remove_named(ctx, a, PLUGIN)


def _params(ctx: Ctx, track: str) -> list[dict[str, Any]]:
    res = ctx.call("get_plugin_params", track_name=track, slot_or_name=PLUGIN)
    ps = res.get("params") or res.get("parameters") or []
    return [p for p in ps if isinstance(p, dict)]


@case("get_plugin_params", order=44, requires=("tracks",), depends_on=("insert_plugin",))
def c_get_params(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    try:
        ctx.call("open_plugin", track_name=a, slot_or_name=PLUGIN, controls_view=True)
        res = ctx.call("get_plugin_params", track_name=a, slot_or_name=PLUGIN)
        ps = res.get("params") or res.get("parameters")
        ctx.note("params_count", len(ps) if isinstance(ps, list) else None)
        check(isinstance(ps, list) and ps, f"no parameters returned: {list(res)}")
        check(all(isinstance(p, dict) and ("name" in p) for p in ps), "parameter entries lack names")
    finally:
        try:
            ctx.call("close_plugin_windows")
        except Exception:
            pass
        _remove_named(ctx, a, PLUGIN)


def _param_value(ps: list[dict[str, Any]], name: str) -> Any:
    for p in ps:
        if str(p.get("name", "")).lower() == name.lower():
            for k in ("value_description", "display", "value_display", "value", "ax_value"):
                if k in p and p[k] is not None:
                    return p[k]
    return None


@case("set_plugin_param", order=45, requires=("tracks",), depends_on=("insert_plugin",), timeout_s=30.0)
def c_set_param(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    try:
        ctx.call("open_plugin", track_name=a, slot_or_name=PLUGIN, controls_view=True)
        ps = _params(ctx, a)
        cand = next((p for p in ps if "gain" in str(p.get("name", "")).lower()), None) or (ps[0] if ps else None)
        check(cand is not None, "no plugin parameter found")
        pname = str(cand["name"])
        before = _param_value(ps, pname)
        ctx.call("set_plugin_param", param_name=pname, value_display="3.0", track_name=a, slot_or_name=PLUGIN)
        time.sleep(0.4)
        after = _param_value(_params(ctx, a), pname)
        ctx.note("param", {"name": pname, "before": before, "after": after})
        check(after is not None and str(after) != str(before) or (_num(after) is not None and abs(_num(after) - 3.0) < 0.2),
              f"parameter {pname!r} did not change to 3.0: {before!r} -> {after!r}")
        if _num(after) is not None:
            check(abs(_num(after) - 3.0) < 0.3, f"parameter {pname!r} reads {after!r}, expected 3.0")
    finally:
        try:
            ctx.call("close_plugin_windows")
        except Exception:
            pass
        _remove_named(ctx, a, PLUGIN)


def _bypass_states(track: str) -> list[Any]:
    from ..plugins import list_track_plugins
    res = list_track_plugins(track)
    plugs = res.get("plugins") or res.get("inserts") or []
    return [p.get("bypassed") if isinstance(p, dict) else None for p in plugs]


@case("toggle_plugin_bypass", order=45, requires=("tracks",), depends_on=("insert_plugin",))
def c_bypass(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    try:
        ctx.call("toggle_plugin_bypass", track_name=a, slot_or_name=PLUGIN, bypassed=True)
        time.sleep(0.3)
        s1 = _bypass_states(a)
        ctx.call("toggle_plugin_bypass", track_name=a, slot_or_name=PLUGIN, bypassed=False)
        time.sleep(0.3)
        s2 = _bypass_states(a)
        ctx.note("bypass", {"bypassed": s1, "unbypassed": s2})
        if all(v is None for v in s1 + s2):
            raise SkipCase("plugin bypass state not exposed by the insert list read-back")
        check(any(v is True for v in s1), f"no bypassed plugin after bypass=True: {s1}")
        check(not any(v is True for v in s2), f"plugin still bypassed after bypass=False: {s2}")
    finally:
        _remove_named(ctx, a, PLUGIN)


@case("reorder_plugin", order=46, requires=("tracks",), depends_on=("insert_plugin",), timeout_s=90.0)
def c_reorder(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a, "Channel EQ")
    _ensure_plugin(ctx, a, "Compressor")
    try:
        before = _plugins(a)
        check(len(before) >= 2, f"setup: need two plugins, have {before}")
        ctx.call("reorder_plugin", track=a, from_slot=1, to_slot=2)
        time.sleep(0.6)
        after = _plugins(a)
        ctx.note("order", {"before": before, "after": after})
        check(sorted(before) == sorted(after), "plugin set changed during reorder")
        check(before != after, f"plugin order unchanged: {before}")
    finally:
        _remove_named(ctx, a, "Channel EQ")
        _remove_named(ctx, a, "Compressor")


@case("set_plugin_sidechain", order=46, requires=("tracks",), depends_on=("insert_plugin",))
def c_sidechain(ctx: Ctx) -> None:
    a, b = ctx.track_a, ctx.track_b
    _ensure_plugin(ctx, a, "Compressor")
    try:
        ctx.call("open_plugin", track_name=a, slot_or_name="Compressor")
        res = ctx.call("set_plugin_sidechain", track=a, slot_or_name="Compressor", source=b)
        ctx.note("sidechain", res)
        txt = str(res).lower()
        check(b.lower() in txt, f"sidechain result does not mention source {b!r}: {res}")
        check(res.get("verified") is not False, f"sidechain not verified: {res}")
        try:
            ctx.call("set_plugin_sidechain", track=a, slot_or_name="Compressor", source="None")
        except Exception:
            pass
    finally:
        try:
            ctx.call("close_plugin_windows")
        except Exception:
            pass
        _remove_named(ctx, a, "Compressor")


@case("write_plugin_param_ride", order=70, requires=("tracks",), timeout_s=35.0)
def c_param_ride(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    try:
        u0 = obs.undo_status().get("undo_title")
        # Channel EQ Low Shelf Gain uses raw AXSlider units 0..480 (240 = 0.0 dB, 300 = +6.0 dB).
        res = ctx.call("write_plugin_param_ride", track=a, slot_or_name=PLUGIN, param_name="Low Shelf Gain",
                       start_bar=1, end_bar=3, start_value=240.0, end_value=300.0, steps=8)
        u1 = obs.undo_status()
        ctx.note("ride", {"result": res, "undo_before": u0, "undo_after": u1})
        check(isinstance(res, dict) and res.get("ok") is True and res.get("verified") is True, f"ride failed: {res}")
        check((res.get("outcome") or {}).get("status") != "failed", f"ride outcome failed: {res}")
        check((res.get("updates") or 0) > 0, f"ride sent 0 updates: {res}")
        ut = str(u1.get("undo_title") or "").lower()
        check(u1.get("can_undo") and ("automation" in ut or u1.get("undo_title") != u0),
              f"no automation write recorded in undo history: {u0!r} -> {u1}")
    finally:
        try:
            ctx.call("close_plugin_windows")
        except Exception:
            pass
        _remove_named(ctx, a, PLUGIN)


# ---------------------------------------------------------------- sends
def _sends(ctx: Ctx, track: str) -> list[dict[str, Any]]:
    res = ctx.call("list_track_sends", track_name=track)
    s = res.get("sends") or []
    return [x for x in s if isinstance(x, dict)]


def _ensure_send(ctx: Ctx, track: str, bus: str = "Bus 4") -> None:
    if not _sends(ctx, track):
        ctx.call("add_track_send", track_name=track, bus=bus)
        time.sleep(0.4)


def _clear_sends(ctx: Ctx, track: str) -> None:
    for _ in range(6):
        cur = _sends(ctx, track)
        if not cur:
            return
        slot = cur[0].get("index") or cur[0].get("slot") or 1
        try:
            r = ctx.call("remove_track_send", track_name=track, send_index_or_bus=slot)
            if isinstance(r, dict) and r.get("removed") is False:
                return
        except Exception:
            return


@case("add_track_send", order=41, requires=("tracks",))
def c_add_send(ctx: Ctx) -> None:
    a = ctx.track_a
    _clear_sends(ctx, a)
    try:
        ctx.call("add_track_send", track_name=a, bus="Bus 4", db=-12.0)
        time.sleep(0.4)
        s = _sends(ctx, a)
        ctx.note("sends", s)
        check(len(s) >= 1, "no send present after add_track_send")
        check(any("4" in str(x.get("bus") or x.get("destination") or "") for x in s), f"send to Bus 4 not found: {s}")
    finally:
        _clear_sends(ctx, a)


@case("list_track_sends", order=42, requires=("tracks",), depends_on=("add_track_send",))
def c_list_sends(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_send(ctx, a)
    try:
        res = ctx.call("list_track_sends", track_name=a)
        check(isinstance(res.get("sends"), list), "sends missing")
        check(len(res["sends"]) >= 1, "fixture send not listed")
        _clear_sends(ctx, a)
        res2 = ctx.call("list_track_sends", track_name=a)
        check(len(res2.get("sends") or []) == 0, "sends still listed after removal")
    finally:
        _clear_sends(ctx, a)


@case("remove_track_send", order=43, requires=("tracks",), depends_on=("add_track_send",))
def c_remove_send(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_send(ctx, a)
    n0 = len(_sends(ctx, a))
    ctx.call("remove_track_send", track_name=a, send_index_or_bus=1)
    time.sleep(0.3)
    n1 = len(_sends(ctx, a))
    ctx.note("sends", {"before": n0, "after": n1})
    check(n1 == n0 - 1, f"send count {n0} -> {n1}")


def _send_db(s: list[dict[str, Any]]) -> float | None:
    if not s:
        return None
    for k in ("db", "level_db", "level"):
        if k in s[0]:
            return _num(s[0][k])
    return None


@case("set_send_level", order=44, requires=("tracks",), depends_on=("add_track_send",))
def c_send_level(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_send(ctx, a)
    try:
        ctx.call("add_track_send", track_name=a, bus="Bus 6") if len(_sends(ctx, a)) < 2 else None
        for target in (-8.0, -15.5):
            ctx.call("set_send_level", track_name=a, send_index_or_bus=1, db=target)
            time.sleep(0.3)
            got = _send_db(_sends(ctx, a))
            ctx.note(f"send_{target}", got)
            check(got is not None and abs(got - target) <= 0.6, f"send level read-back {got} != {target}")
    finally:
        _clear_sends(ctx, a)


@case("toggle_send_bypass", order=44, requires=("tracks",), depends_on=("add_track_send",))
def c_send_bypass(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_send(ctx, a)
    try:
        for want in (True, False):
            ctx.call("toggle_send_bypass", track_name=a, send_index_or_bus=1, bypassed=want)
            time.sleep(0.3)
            s = _sends(ctx, a)
            got = s[0].get("bypassed") if s else None
            ctx.note(f"bypass_{want}", s)
            check(got is want, f"send bypass read-back {got} != {want}")
    finally:
        _clear_sends(ctx, a)


@case("set_send_destination", order=45, requires=("tracks",), destructive=True, depends_on=("add_track_send",))
def c_send_dest(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_send(ctx, a, "Bus 4")
    try:
        before = _sends(ctx, a)
        res = ctx.call("set_send_destination", track_name=a, slot=1, bus="Bus 7", confirm=False)
        mid = _sends(ctx, a)
        ctx.note("dry_run", {"result": res, "sends": mid})
        check([x.get("bus") for x in mid] == [x.get("bus") for x in before], "dry run changed the send destination")
        ctx.call("set_send_destination", track_name=a, slot=1, bus="Bus 7", confirm=True)
        time.sleep(0.3)
        after = _sends(ctx, a)
        ctx.note("after", after)
        check(any("7" in str(x.get("bus") or "") for x in after), f"send destination not Bus 7: {after}")
    finally:
        _clear_sends(ctx, a)


@case("set_send_position", order=45, requires=("tracks",), depends_on=("add_track_send",), timeout_s=35.0)
def c_send_pos(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_send(ctx, a)
    try:
        s1 = ctx.call("set_send_position", track_name=a, slot=1, position="pre_fader")
        check(s1.get("verified") is True and not s1.get("error"), f"set_send_position(pre_fader) unverified/failed: {s1}")
        r1 = ctx.call("get_send_position", track_name=a, slot=1)
        s2 = ctx.call("set_send_position", track_name=a, slot=1, position="post_pan")
        check(s2.get("verified") is True and not s2.get("error"), f"set_send_position(post_pan) unverified/failed: {s2}")
        r2 = ctx.call("get_send_position", track_name=a, slot=1)
        ctx.note("positions", {"pre": r1, "post_pan": r2})
        check("pre" in str(r1).lower(), f"send position not pre fader: {r1}")
        check("post pan" in str(r2).lower() or "post_pan" in str(r2).lower(), f"send position not post pan: {r2}")
    finally:
        try:
            ctx.call("set_send_position", track_name=a, slot=1, position="post_pan")
        except Exception:
            pass
        _clear_sends(ctx, a)


@case("get_send_position", order=45, requires=("tracks",), depends_on=("add_track_send",))
def c_get_send_pos(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_send(ctx, a)
    try:
        res = ctx.call("get_send_position", track_name=a, slot=1)
        txt = str(res).lower()
        ctx.note("position", res)
        check(any(k in txt for k in ("post pan", "post_pan", "post fader", "post_fader", "pre fader", "pre_fader")),
              f"no send position reported: {res}")
    finally:
        _clear_sends(ctx, a)


@case("write_send_ride", order=70, requires=("tracks",), timeout_s=35.0)
def c_send_ride(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_send(ctx, a)
    try:
        u0 = obs.undo_status()
        res = ctx.call("write_send_ride", track_name=a, slot=1,
                       points=[{"bar": 1, "db": -20.0}, {"bar": 3, "db": -8.0}], start_bar=1)
        u = obs.undo_status()
        ctx.note("ride", {"result": res, "undo_before": u0, "undo": u})
        check(isinstance(res, dict) and res.get("ok") is not False and not res.get("error"), f"send ride failed: {res}")
        check(res.get("verified") is True, f"send ride not verified: {res}")
        check((res.get("outcome") or {}).get("status") != "failed", f"send ride outcome failed: {res}")
        check((res.get("updates_sent") or 0) > 0, f"send ride sent 0 updates: {res}")
        ut = str(u.get("undo_title") or "").lower()
        check(u.get("can_undo") and ("automation" in ut or u.get("undo_title") != u0.get("undo_title")),
              f"no automation write recorded in undo history: {u0} -> {u}")
    finally:
        _clear_sends(ctx, a)
