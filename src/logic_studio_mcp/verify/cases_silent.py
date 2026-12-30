"""Verification cases: silent control routes (TouchOSC surface, MIDI key commands, route layer)."""
from __future__ import annotations

import subprocess
import time

from . import cases_support as cs
from . import observe as obs
from .cases_core import case
from .model import Ctx, SkipCase, check

T = ("tracks",)
BIND_CMD = "Open Automation Event List"


def _dns_sd_running() -> bool:
    try:
        out = subprocess.run(["pgrep", "-f", "dns-sd -P"], capture_output=True, text=True, timeout=5)
        return bool(out.stdout.strip())
    except Exception:
        return False


def _catalog() -> dict:
    from ..midi_keycmds import KeyCommandCatalog
    try:
        return dict(KeyCommandCatalog().load() or {})
    except Exception:
        return {}


def _bound(command_fragment: str) -> bool:
    cat = _catalog()
    text = str(cat).lower()
    return command_fragment.lower() in text


@case("osc_surface_status", order=18)
def c_osc_status(ctx: Ctx) -> None:
    res = ctx.call("osc_surface_status")
    check(isinstance(res, dict) and "surface" in res, f"bad status {res}")
    ctx.note("osc", {k: res.get(k) for k in ("enabled", "lan_ip", "logic_running", "surface")})
    check(res.get("logic_running") is True, "status says Logic is not running")


@case("setup_osc_surface", order=89, destructive=True, timeout_s=180)
def c_setup_osc(ctx: Ctx) -> None:
    dry = ctx.call("setup_osc_surface", confirm=False)
    cs.expect_dry(dry, "setup_osc_surface", True)
    check(isinstance(dry, dict) and dry.get("dry_run") is True, f"setup dry run not marked dry_run: {dry}")
    res = ctx.call("setup_osc_surface", confirm=True, auto_accept_connect_alert=True)
    time.sleep(2.0)
    st = ctx.call("osc_surface_status")
    surf = st.get("surface") or {}
    ctx.note("setup", {"result": {k: res.get(k) for k in list(res)[:12]} if isinstance(res, dict) else res,
                       "surface": surf, "adverts": st.get("bonjour_adverts")})
    running = bool(surf.get("running")) or bool(st.get("bonjour_adverts")) or _dns_sd_running()
    cs.expect_write(res, "setup_osc_surface", running)
    check(running, "OSC surface is not running and no Bonjour advert found after setup")
    ctx.fixtures["osc_connected"] = bool(surf.get("connected"))


@case("teardown_osc_surface", order=90, destructive=True)
def c_teardown_osc(ctx: Ctx) -> None:
    dry = ctx.call("teardown_osc_surface", confirm=False)
    cs.expect_dry(dry, "teardown_osc_surface", True)
    res = ctx.call("teardown_osc_surface", confirm=True)
    time.sleep(0.5)
    st = ctx.call("osc_surface_status")
    surf = st.get("surface") or {}
    ctx.note("teardown", {"surface": surf, "result": res})
    stopped = not surf.get("running")
    cs.expect_write(res, "teardown_osc_surface", stopped, noop_ok=True)
    check(stopped, f"OSC surface still running after teardown: {surf}")
    check(obs.open_project_state().get("running") is True, "Logic stopped running after OSC teardown")


def _ensure_eq(ctx: Ctx) -> None:
    plugs = obs.track_plugins(ctx.track_a)
    if not any("channel eq" in p.lower() for p in plugs):
        ctx.call("insert_plugin", track_name=ctx.track_a, plugin_name="Channel EQ")
        time.sleep(0.6)
    if not any("channel eq" in p.lower() for p in obs.track_plugins(ctx.track_a)):
        raise SkipCase(f"could not insert Channel EQ on {ctx.track_a!r}")


@case("get_channel_eq_band", order=89, requires=T)
def c_get_eq(ctx: Ctx) -> None:
    _ensure_eq(ctx)
    res = ctx.call("get_channel_eq_band", track_name=ctx.track_a, band="peak1")
    check(isinstance(res, dict) and res.get("ok") is not False, f"get_channel_eq_band failed: {res}")
    ctx.note("eq", res)


@case("set_channel_eq_band", order=89, requires=T, destructive=True, timeout_s=15.0)
def c_set_eq(ctx: Ctx) -> None:
    _ensure_eq(ctx)
    try:
        res = ctx.call("set_channel_eq_band", track_name=ctx.track_a, band="peak1", parameter="gain", value_display="+3.0 dB")
        after = ctx.call("get_channel_eq_band", track_name=ctx.track_a, band="peak1")
        eq_call = next((c for c in reversed(ctx.calls) if c.get("tool") == "set_channel_eq_band"), None)
        eq_ms = eq_call.get("elapsed_ms") if isinstance(eq_call, dict) else None
        ctx.note("eq", {"after": after, "route": res.get("route") if isinstance(res, dict) else None,
                        "set_eq_call_ms": eq_ms,
                        "call_timings": [(c.get("tool"), c.get("elapsed_ms")) for c in ctx.calls]})
        check(eq_ms is None or eq_ms <= 8000.0, f"set_channel_eq_band call took {eq_ms}ms (> 8000ms ceiling)")
        # Re-read the band and check only its displayed gain (OSC echo or AX Controls view).
        from ..osc_surface import parse_display_number
        params = after.get("parameters") if isinstance(after, dict) else None
        gain = None
        if isinstance(params, dict):
            gain = (params.get("gain") or {}).get("display")
        elif isinstance(params, list):
            for p_ in params:
                if "gain" in str(p_.get("name", "")).lower():
                    gain = p_.get("value_description")
                    break
        number = parse_display_number(str(gain))[0] if gain is not None else None
        ok = number is not None and abs(number - 3.0) <= 0.3
        cs.expect_write(res, "set_channel_eq_band", ok, noop_ok=True)
        check(isinstance(res, dict) and res.get("ok") is not False, f"set_channel_eq_band failed: {res}")
        check(ok, f"Peak 1 gain read-back does not show +3 dB: {after}")
    finally:
        try:
            ctx.call("set_channel_eq_band", track_name=ctx.track_a, band="peak1", parameter="gain", value_display="0.0 dB")
        except Exception:
            pass
        try:
            ctx.call("remove_plugin", track_name=ctx.track_a, slot_or_name="Channel EQ")
        except Exception:
            pass


@case("select_track", order=30, requires=T)
def c_select_track(ctx: Ctx) -> None:
    for want in (ctx.track_b, ctx.track_a):
        res = ctx.call("select_track", track_name=want)
        time.sleep(0.3)
        sel = cs.selected_tracks()
        ctx.note(f"selected_{want}", sel)
        ok = [s.lower() for s in sel] == [want.lower()]
        cs.expect_write(res, "select_track", ok, noop_ok=True)
        check(ok, f"AX selected headers {sel} != [{want!r}]")


@case("get_routing_config", order=18)
def c_routes(ctx: Ctx) -> None:
    res = ctx.call("get_routing_config")
    check(isinstance(res, dict) and res, f"bad routing config {res}")
    ctx.note("routes", res)


@case("list_key_command_bindings", order=18)
def c_list_bindings(ctx: Ctx) -> None:
    res = ctx.call("list_key_command_bindings")
    check(isinstance(res, dict), "not a dict")
    ctx.note("bindings", res)


@case("bind_key_command", order=89, destructive=True, timeout_s=180)
def c_bind(ctx: Ctx) -> None:
    was = _bound("open_automation_event_list") or _bound(BIND_CMD)
    dry = ctx.call("bind_key_command", command=BIND_CMD, confirm=False)
    cs.expect_dry(dry, "bind_key_command", (_bound("open_automation_event_list") or _bound(BIND_CMD)) == was)
    res = ctx.call("bind_key_command", command=BIND_CMD, confirm=True)
    time.sleep(0.5)
    now = _bound("open_automation_event_list") or _bound(BIND_CMD)
    ctx.note("bind", {"result": res, "catalog_has": now})
    cs.close_window("key commands")
    cs.expect_write(res, "bind_key_command", now, noop_ok=was)
    check(now, f"binding catalog does not contain {BIND_CMD!r} after bind")


@case("bind_default_key_commands", order=89, destructive=True, timeout_s=300)
def c_bind_defaults(ctx: Ctx) -> None:
    before = _catalog()
    dry = ctx.call("bind_default_key_commands", commands=["Pause"], confirm=False)
    cs.expect_dry(dry, "bind_default_key_commands", _catalog() == before)
    res = ctx.call("bind_default_key_commands", commands=["Pause"], confirm=True)
    time.sleep(0.5)
    now = _bound("pause")
    ctx.note("bind_defaults", {"result": res, "pause_bound": now})
    cs.close_window("key commands")
    cs.expect_write(res, "bind_default_key_commands", now)
    check(now, "Pause binding missing from catalog after bind_default_key_commands")


def _midi_bound(cmd_id: str) -> bool:
    from .. import midi_keycmds as kc
    b = _catalog().get(cmd_id)
    if not isinstance(b, dict):
        return False
    return bool(b.get("verified")) and kc._is_midi_assignment(b.get("ax_assignment"))


def _cycle_state() -> bool:
    from .. import project_ui as ui
    b = ui.connect()
    mw = ui.main_window(b)
    bar = next((c for c in b.children(mw) if ui.norm(b.attr(c, "AXDescription")) == "control bar"), None)
    if bar is None:
        raise RuntimeError("Control Bar not found for Cycle readback")
    cb = next((c for c in b.children(bar) if b.role(c) == "AXCheckBox" and ui.norm(b.title(c) or b.attr(c, "AXDescription")) == "cycle"), None)
    if cb is None:
        raise RuntimeError("Cycle checkbox not found in Control Bar")
    return bool(ui.bool_value(b.attr(cb, "AXValue")))


@case("run_key_command", order=90, destructive=True)
def c_run_kc(ctx: Ctx) -> None:
    cmd = "Cycle Mode"
    if not _midi_bound("toggle_cycle"):
        ctx.call("bind_key_command", command=cmd, confirm=True)
        cs.close_window("key commands")
    before = _cycle_state()
    dry = ctx.call("run_key_command", command=cmd, confirm=False)
    cs.expect_dry(dry, "run_key_command", _cycle_state() == before)
    try:
        res = ctx.call("run_key_command", command=cmd, confirm=True)
        time.sleep(0.5)
        after = _cycle_state()
        toggled = after != before
        ctx.note("run", {"command": cmd, "before": before, "after": after, "result": res})
        cs.expect_write(res, "run_key_command", toggled)
        check(toggled, f"Cycle Mode did not toggle after run_key_command ({before} -> {after})")
    finally:
        if _cycle_state() != before:
            ctx.call("run_key_command", command=cmd, confirm=True)


@case("open_automation_event_list", order=90)
def c_open_ael(ctx: Ctx) -> None:
    def _ael_open() -> bool:
        return any("automation" in w.lower() and "event list" in w.lower() for w in cs.windows())
    if _ael_open():
        cs.close_window("event list")
    try:
        res = ctx.call("open_automation_event_list")
        time.sleep(0.4)
        opened = _ael_open()
        ctx.note("ael", {"result": res, "windows": cs.windows()})
        cs.expect_write(res, "open_automation_event_list", opened)
        check(opened, "Automation Event List window not open")
    finally:
        cs.close_window("event list")


@case("unbind_key_command", order=91, destructive=True)
def c_unbind(ctx: Ctx) -> None:
    if not _bound("pause"):
        ctx.call("bind_default_key_commands", commands=["Pause"], confirm=True)
        cs.close_window("key commands")
    dry = ctx.call("unbind_key_command", command="Pause", confirm=False)
    cs.expect_dry(dry, "unbind_key_command", _bound("pause"))
    res = ctx.call("unbind_key_command", command="Pause", confirm=True)
    time.sleep(0.3)
    gone = not _bound("pause")
    ctx.note("unbind", {"result": res, "gone": gone})
    cs.expect_write(res, "unbind_key_command", gone)
    check(gone, "Pause binding still in catalog after unbind")
