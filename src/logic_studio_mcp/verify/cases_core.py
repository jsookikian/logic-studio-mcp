"""Verification cases: project, mixer/MCU, transport, tracks, markers, history, reload."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import observe as obs
from .model import Case, Ctx, SkipCase, check

CASES: list[Case] = []


def case(tool: str, **kw: Any):
    def deco(fn):
        CASES.append(Case(tool=tool, run=fn, module=kw.pop("module", fn.__module__.rsplit(".", 1)[-1]), **kw))
        return fn
    return deco


def _close(a: Any, b: float, tol: float) -> bool:
    try:
        return abs(float(a) - b) <= tol
    except Exception:
        return False


def _parse_db(text: Any) -> float | None:
    s = str(text or "").replace("dB", "").strip()
    if s in ("-inf", "-∞", "−∞"):
        return -144.0
    try:
        return float(s.replace("−", "-").replace("+", ""))
    except Exception:
        return None


# ---------------------------------------------------------------- project / session
@case("get_open_project", order=1)
def c_get_open_project(ctx: Ctx) -> None:
    res = ctx.call("get_open_project")
    st = obs.open_project_state()
    check(isinstance(res, dict), "result is not a dict")
    check(res.get("running") is True, f"Logic not reported running: {res}")
    check(res.get("open") is True, f"no project reported open: {res}")
    check(st.get("open") is True, "independent AX read says no project open")
    title = str(res.get("title") or "")
    check(title, "empty window title")
    check("_lsm_verify_scratch" in (title + str(res.get("project_path") or "")).replace("/", ":"),
          f"open project is not the scratch project: {title!r}")
    ctx.note("title", title)


@case("save_project", order=90)
def c_save_project(ctx: Ctx) -> None:
    st = obs.open_project_state()
    check("_lsm_verify_scratch" in str(st.get("project_path") or st.get("title")), "not on scratch; refusing to save")
    before = obs.project_data_mtime(ctx.scratch)
    # make the scratch dirty in a harmless way
    ctx.call("set_playhead", bar=3)
    res = ctx.call("save_project", sync_template=False)
    after = obs.project_data_mtime(ctx.scratch)
    ctx.note("save_result", res)
    ctx.note("mtime", {"before": before, "after": after})
    check(isinstance(res, dict), "save_project did not return a dict")
    check(after > before and after > 0, f"ProjectData mtime did not advance after save (before={before}, after={after})")
    check(res.get("ok") is True and res.get("project_data_updated") is True, f"save_project did not confirm disk write: {res}")
    check(res.get("template_synced") in (False, None), "template was synced although sync_template=False")


@case("open_project", order=91)
def c_open_project(ctx: Ctx) -> None:
    res = ctx.call("open_project", project_path=str(ctx.scratch))
    st = obs.open_project_state()
    ctx.note("open_result", res)
    check(st.get("open") is True, "no project open after open_project")
    check("_lsm_verify_scratch" in (str(st.get("title")) + str(st.get("project_path"))),
          f"scratch not frontmost after open_project: {st}")
    err = ctx.call_expect_error("open_project", project_path=str(ctx.run_dir / "does_not_exist.logicx"))
    check(err, "open_project accepted a missing project path")


@case("close_project_without_saving", order=95)
def c_close_project(ctx: Ctx) -> None:
    st = obs.open_project_state()
    check("_lsm_verify_scratch" in (str(st.get("title")) + str(st.get("project_path"))), "not on scratch; refusing to close")
    res = ctx.call("close_project_without_saving")
    time.sleep(0.5)
    after = obs.open_project_state()
    ctx.note("close_result", res)
    check(after.get("open") is False, f"project still open after close: {after}")
    from ..save import open_project
    r = open_project(str(ctx.scratch), timeout_s=40.0)
    check(r.get("ok"), f"could not reopen scratch after close test: {r.get('error')}")
    time.sleep(1.0)
    obs_st = obs.open_project_state()
    check(obs_st.get("open"), "scratch not open after reopen")


@case("reload_server", order=2)
def c_reload(ctx: Ctx) -> None:
    before = sorted(ctx.tools)
    res = ctx.call("reload_server")
    ctx.note("reload", res)
    check(isinstance(res, dict), "reload_server did not return a dict")
    check(res.get("ok") is True, f"reload failed: {res.get('errors')}")
    import logic_studio_mcp.server as srv
    after = sorted(srv.mcp._tool_manager._tools)
    check(set(before) <= set(after), f"tools disappeared after reload: {sorted(set(before) - set(after))}")
    ctx.tools.update(srv.mcp._tool_manager._tools)


# ---------------------------------------------------------------- MCU mixer
def _chan(ctx: Ctx) -> int:
    ch = obs.mcu_channel_for(ctx.track_a)
    if ch is None:
        raise SkipCase(f"fixture track {ctx.track_a!r} is not visible on the current MCU bank")
    return ch


@case("get_mixer_state", order=5)
def c_get_mixer_state(ctx: Ctx) -> None:
    res = ctx.call("get_mixer_state")
    check(isinstance(res, dict), "not a dict")
    chans = res.get("channels")
    check(isinstance(chans, list) and len(chans) == 8, "channels is not a list of 8")
    for c in chans:
        check(isinstance(c, dict) and "name" in c and "fader_raw" in c, f"bad channel entry {c}")
        check(isinstance(c.get("mute"), bool) and isinstance(c.get("solo"), bool), "mute/solo not bool")
    m = res.get("master_readonly")
    check(isinstance(m, dict) and isinstance(m.get("fader_raw"), int), "master_readonly missing")
    strips = [s["name"] for s in obs.mixer_strips()]
    names = [str(c.get("name") or "") for c in chans if c.get("name")]
    ctx.note("mcu_names", names)
    ctx.note("ax_strips", strips)
    check(names, "MCU LCD shows no channel names")
    check(isinstance(res.get("transport"), dict), "transport missing")


def _chan_or_default(ctx: Ctx) -> int:
    ch = obs.mcu_channel_for(ctx.track_a)
    return int(ch) if ch is not None else 1


@case("set_fader_db", order=20, requires=("tracks",))
def c_set_fader(ctx: Ctx) -> None:
    from ..routing import read_inspector_strip_controls
    ch = _chan_or_default(ctx)
    orig = read_inspector_strip_controls(ctx.track_a).get("fader_db")
    try:
        for target in (-6.0, -2.5):
            ctx.call("set_fader_db", channel=ch, db=target, track_name=ctx.track_a)
            time.sleep(0.2)
            st = read_inspector_strip_controls(ctx.track_a)
            got = st.get("fader_db")
            ctx.note(f"fader_{target}", st.get("volume_text"))
            check(got is not None and abs(got - target) <= 0.35, f"Inspector AX volume {got!r} != requested {target} dB")
        err = ctx.call_expect_error("set_fader_db", channel=9, db=0.0)
        check(err, "set_fader_db accepted channel 9 (Master)")
    finally:
        if orig is not None and orig > -100:
            ctx.call("set_fader_db", channel=ch, db=orig, track_name=ctx.track_a)


@case("set_pan", order=21, requires=("tracks",))
def c_set_pan(ctx: Ctx) -> None:
    from ..routing import read_inspector_strip_controls
    ch = _chan_or_default(ctx)
    try:
        for target in (-20, 25, 0):
            ctx.call("set_pan", channel=ch, pan=target, track_name=ctx.track_a)
            time.sleep(0.2)
            got = read_inspector_strip_controls(ctx.track_a).get("pan")
            ctx.note(f"pan_{target}", got)
            check(got is not None and abs(int(got) - target) <= 2, f"Inspector AX pan {got} != {target}")
    finally:
        ctx.call("set_pan", channel=ch, pan=0, track_name=ctx.track_a)


@case("set_mute", order=22, requires=("tracks",))
def c_set_mute(ctx: Ctx) -> None:
    from ..routing import read_inspector_strip_controls
    ch = _chan_or_default(ctx)
    try:
        for want in (True, False):
            ctx.call("set_mute", channel=ch, mute=want, track_name=ctx.track_a)
            time.sleep(0.2)
            got = read_inspector_strip_controls(ctx.track_a).get("mute")
            ctx.note(f"mute_{want}", got)
            check(got is want, f"Inspector AX mute {got} != {want}")
    finally:
        ctx.call("set_mute", channel=ch, mute=False, track_name=ctx.track_a)


@case("set_solo", order=23, requires=("tracks",))
def c_set_solo(ctx: Ctx) -> None:
    from ..routing import read_inspector_strip_controls
    ch = _chan_or_default(ctx)
    try:
        for want in (True, False):
            ctx.call("set_solo", channel=ch, solo=want, track_name=ctx.track_a)
            time.sleep(0.2)
            got = read_inspector_strip_controls(ctx.track_a).get("solo")
            ctx.note(f"solo_{want}", got)
            check(got is want, f"Inspector AX solo {got} != {want}")
    finally:
        ctx.call("set_solo", channel=ch, solo=False, track_name=ctx.track_a)


@case("bank_channels", order=24)
def c_bank(ctx: Ctx) -> None:
    # Ensure MCU is synced in a non-empty view first (never false-pass on all-blank LCD!)
    m = obs.mcu()
    if hasattr(m, "_ensure_nonempty_view"):
        m._ensure_nonempty_view()
    before = [c.get("name") for c in obs.mcu_state(0.1).get("channels", [])]
    check(any(before), f"MCU LCD shows all-blank channels before banking: {before}")
    n_before = len(obs.track_names())
    # Try banking right by 1; if already at the rightmost boundary, test left then right
    res_r = ctx.call("bank_channels", direction="right", step=1)
    mid = [c.get("name") for c in res_r.get("channels", [])]
    if mid != before:
        res_b = ctx.call("bank_channels", direction="left", step=1)
        back = [c.get("name") for c in res_b.get("channels", [])]
        direction_tested = "right->left"
    else:
        res_l = ctx.call("bank_channels", direction="left", step=1)
        mid = [c.get("name") for c in res_l.get("channels", [])]
        res_b = ctx.call("bank_channels", direction="right", step=1)
        back = [c.get("name") for c in res_b.get("channels", [])]
        direction_tested = "left->right"
    ctx.note("bank", {"direction": direction_tested, "before": before, "mid": mid, "back": back})
    check(len(obs.track_names()) == n_before, "track count changed while banking")
    total_strips = len(obs.mixer_strips())
    if total_strips > 8:
        check(mid != before, f"banking ({direction_tested}) did not change visible MCU channels (strips={total_strips}): {before}")
    check(back == before, f"banking back did not restore the bank: {back} != {before}")


@case("transport", order=25)
def c_transport(ctx: Ctx) -> None:
    try:
        ctx.call("transport", action="play")
        time.sleep(0.6)
        st = obs.mcu_state()
        ctx.note("playing", st.get("transport"))
        check(st["transport"].get("playing") is True, "MCU PLAY LED not lit after play")
        ctx.call("transport", action="stop")
        time.sleep(0.5)
        st = obs.mcu_state()
        check(st["transport"].get("playing") is False, "still playing after stop")
        cyc0 = bool(st["transport"].get("cycle"))
        ctx.call("transport", action="cycle")
        time.sleep(0.4)
        cyc1 = bool(obs.mcu_state()["transport"].get("cycle"))
        check(cyc1 != cyc0, "cycle LED did not toggle")
        ctx.call("transport", action="cycle")
        time.sleep(0.4)
        check(bool(obs.mcu_state()["transport"].get("cycle")) == cyc0, "cycle not restored")
        err = ctx.call_expect_error("transport", action="fly")
        check(err, "invalid transport action was accepted")
    finally:
        ctx.call("transport", action="stop")


# ---------------------------------------------------------------- playhead / cycle
@case("get_playhead", order=6)
def c_get_playhead(ctx: Ctx) -> None:
    res = ctx.call("get_playhead")
    ind = obs.playhead()
    check(isinstance(res, dict) and all(isinstance(res.get(k), int) for k in ("bar", "beat")), f"bad playhead {res}")
    check(res["bar"] == ind["bar"] and res["beat"] == ind["beat"], f"playhead mismatch {res} vs {ind}")


@case("set_playhead", order=10)
def c_set_playhead(ctx: Ctx) -> None:
    orig = obs.playhead()
    try:
        for bar in (5, 9):
            ctx.call("set_playhead", bar=bar, beat=1)
            time.sleep(0.3)
            ph = obs.playhead()
            ctx.note(f"playhead_{bar}", ph)
            check(ph["bar"] == bar and ph["beat"] == 1, f"playhead {ph} != bar {bar}")
    finally:
        ctx.call("set_playhead", bar=max(1, int(orig.get("bar") or 1)), beat=1)


def _cycle_locators() -> dict[str, Any]:
    from ..plugins import _attr, _children
    r = obs._regions_mod()
    app = obs.logic_app()
    _, lcd = r._get_control_bar_and_lcd(app)
    out: dict[str, Any] = {}
    orig_dm = None
    dm_pb = next((c for c in _children(lcd) if _attr(c, "AXRole") == "AXPopUpButton" and "display mode" in str(_attr(c, "AXDescription") or "").lower()), None)
    try:
        try:
            left, right = r._find_cycle_locators(lcd)
        except Exception:
            if dm_pb is not None:
                orig_dm = str(_attr(dm_pb, "AXValue") or "")
                if orig_dm != "Custom":
                    r._set_display_mode(lcd, "Custom")
                    _, lcd = r._get_control_bar_and_lcd(app)
            left, right = r._find_cycle_locators(lcd)
    except Exception as exc:
        return {"error": str(exc)}
    for label, grp in (("left", left), ("right", right)):
        vals = {}
        for k in _children(grp):
            d = str(_attr(k, "AXDescription") or "")
            v = _attr(k, "AXValue")
            if d and v is not None:
                try:
                    vals[d] = int(round(float(v)))
                except Exception:
                    pass
        out[label] = vals
    if orig_dm and orig_dm != "Custom" and dm_pb is not None:
        try:
            r._set_display_mode(lcd, orig_dm)
        except Exception:
            pass
    return out


@case("set_cycle_range", order=11)
def c_cycle(ctx: Ctx) -> None:
    before = _cycle_locators()
    cyc0 = bool(obs.mcu_state()["transport"].get("cycle"))
    try:
        ctx.call("set_cycle_range", start_bar=3, end_bar=7, enabled=True)
        time.sleep(0.4)
        loc = _cycle_locators()
        ctx.note("locators", {"before": before, "after": loc})
        check(loc.get("left", {}).get("bar") == 3, f"left locator {loc.get('left')} != bar 3")
        check(loc.get("right", {}).get("bar") == 7, f"right locator {loc.get('right')} != bar 7")
        check(bool(obs.mcu_state()["transport"].get("cycle")) is True, "cycle not enabled")
        ctx.call("set_cycle_range", start_bar=3, end_bar=7, enabled=False)
        time.sleep(0.3)
        check(bool(obs.mcu_state()["transport"].get("cycle")) is False, "cycle not disabled")
    finally:
        lb = before.get("left", {}).get("bar")
        rb = before.get("right", {}).get("bar")
        if lb and rb and rb > lb:
            try:
                ctx.call("set_cycle_range", start_bar=lb, end_bar=rb, enabled=cyc0)
            except Exception:
                pass


@case("repair_control_surfaces", order=12)
def c_repair_control_surfaces(ctx: Ctx) -> None:
    res = ctx.call("repair_control_surfaces", dry_run=True)
    ctx.note("repair_control_surfaces", res)
    check(res.get("ok") is True, f"repair_control_surfaces not ok: {res}")
    check(int(res.get("duplicates_found", -1)) == 0, f"expected 0 duplicate Mackie Control #2 surfaces, got {res.get('duplicates_found')}")
    kept = res.get("kept_devices") or []
    check(any(("Mackie Control" in d or "LogicStudioMCP" in d) for d in kept), f"Mackie Control / LogicStudioMCP not found in kept_devices: {kept}")


@case("recover_connections", order=13)
def c_recover_connections(ctx: Ctx) -> None:
    res = ctx.call("recover_connections", auto_fix=True)
    ctx.note("recover_connections", res)
    check(res.get("ok") is True, f"recover_connections not ok: {res}")
    cs = res.get("control_surfaces") or {}
    check(int(cs.get("mackie_duplicates", 0)) == 0, f"duplicate Mackie surfaces remain: {cs}")
    check(bool((res.get("daemon") or {}).get("running")), f"MCU daemon not running: {res.get('daemon')}")


@case("get_ui_state", order=11)
def c_get_ui_state(ctx: Ctx) -> None:
    res = ctx.call("get_ui_state")
    check(res.get("ok") is True, f"get_ui_state failed: {res}")
    check(isinstance(res.get("panes"), dict), f"get_ui_state missing panes: {res}")
    check(isinstance(res.get("windows"), list), f"get_ui_state missing windows: {res}")


@case("prepare_ui_state", order=12)
def c_prepare_ui_state(ctx: Ctx) -> None:
    res = ctx.call("prepare_ui_state", transport_stopped=True, focus_main_window=True)
    check(res.get("ok") is True and res.get("verified") is True, f"prepare_ui_state failed: {res}")
    snap_id = res.get("snapshot_id")
    check(bool(snap_id), f"prepare_ui_state missing snapshot_id: {res}")
    ctx.call("restore_ui_state", snapshot_id=snap_id)


@case("restore_ui_state", order=13)
def c_restore_ui_state(ctx: Ctx) -> None:
    before = ctx.call("get_ui_state")
    was_mixer = bool((before.get("panes") or {}).get("Mixer"))
    prep = ctx.call("prepare_ui_state", panes={"Mixer": not was_mixer})
    check(prep.get("verified") is True, f"prepare_ui_state did not toggle Mixer: {prep}")
    res = ctx.call("restore_ui_state", snapshot_id=prep["snapshot_id"])
    check(res.get("ok") is True, f"restore_ui_state failed: {res}")
    after_mixer = bool(((res.get("after") or {}).get("panes") or {}).get("Mixer"))
    check(after_mixer == was_mixer, f"Mixer not restored: before={was_mixer} after={after_mixer}")


@case("check_logic_health", order=3)
def case_check_logic_health(ctx: VerifyContext) -> None:
    res = ctx.call("check_logic_health", timeout_s=3.0)
    assert res.get("ok") is True and res.get("status") == "healthy", f"unexpected health: {res}"
    assert isinstance(res.get("pid"), int) and res["pid"] > 0
    ctx.evidence["health"] = {"status": res["status"], "pid": res["pid"], "ax_elapsed_ms": res.get("ax_elapsed_ms")}


@case("recover_logic_hang", order=4, destructive=True)
def case_recover_logic_hang(ctx: VerifyContext) -> None:
    res = ctx.call("recover_logic_hang", confirm=False)
    assert res.get("ok") is True and res.get("action") == "none", f"expected no-op on healthy Logic: {res}"
    ctx.evidence["recover_dry"] = {"action": res.get("action"), "reason": res.get("reason")}
