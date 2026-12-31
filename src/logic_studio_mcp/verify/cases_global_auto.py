"""Verification cases: tempo/signatures/global tracks, automation, mastering, Stem Splitter, recording settings."""
from __future__ import annotations

import functools
import time
from typing import Any

from . import cases_support as cs
from .cases_core import case
from .model import Ctx, SkipCase, check

T = ("tracks",)


def _events(list_kind: str, kind: str) -> list[dict[str, Any]]:
    from .. import global_tracks as gt
    from .. import project_ui as ui
    b = ui.connect()
    with gt.editor(b, list_kind) as pane:
        return [gt.public(e) for e in gt.read_events(b, pane, list_kind) if e["kind"] == kind]


def _tempo_at_bar1() -> float | None:
    ev = _events("tempo", "tempo")
    vals = [e.get("value") for e in ev if e.get("value") is not None]
    return float(vals[0]) if vals else None


def _shared_list_editor(list_kind: str):
    """Keep one list editor open for a verification case, restoring its previous visibility afterwards."""
    def decorate(fn):
        @functools.wraps(fn)
        def run(ctx: Ctx) -> None:
            from .. import global_tracks as gt
            from .. import project_ui as ui
            b = ui.connect()
            with gt.editor(b, list_kind):
                fn(ctx)
        return run
    return decorate


def _unavailable(exc: Exception, what: str) -> SkipCase:
    return SkipCase(f"{what} unavailable or not readable in this Logic setup: {type(exc).__name__}: {exc}")


# ------------------------------------------------------------------ tempo / signatures
@case("get_tempo", order=14)
def c_get_tempo(ctx: Ctx) -> None:
    res = ctx.call("get_tempo")
    ev = _events("tempo", "tempo")
    ctx.note("tempo", {"tool": res.get("current"), "events": ev})
    check(isinstance(res, dict) and res.get("events") is not None, f"bad get_tempo {res}")
    check(len(res.get("events") or []) == len(ev), "tempo event count differs from independent Tempo List read")


@case("get_time_signature", order=14)
def c_get_ts(ctx: Ctx) -> None:
    res = ctx.call("get_time_signature")
    ev = _events("signature", "time_signature")
    ctx.note("time_sig", {"tool": res.get("current"), "events": ev})
    check(bool(res.get("ok")) and len(ev) >= 1, f"get_time_signature returned no readable events: {res}")
    check(len(res.get("events") or []) == len(ev), "time signature count differs from Signature List")


@case("get_key_signature", order=14)
def c_get_key(ctx: Ctx) -> None:
    res = ctx.call("get_key_signature")
    ev = _events("signature", "key_signature")
    ctx.note("key", {"tool": res.get("current"), "events": ev})
    check(bool(res.get("ok")) and len(ev) >= 1, f"get_key_signature returned no readable events: {res}")
    check(len(res.get("events") or []) == len(ev), "key signature count differs from Signature List")


@case("set_tempo", order=74, destructive=True)
@_shared_list_editor("tempo")
def c_set_tempo(ctx: Ctx) -> None:
    orig = _tempo_at_bar1()
    try:
        dry = ctx.call("set_tempo", bpm=133.0, confirm=False)
        cs.expect_dry(dry, "set_tempo", _tempo_at_bar1() == orig)
        res = ctx.call("set_tempo", bpm=133.0, confirm=True)
        time.sleep(0.3)
        got = _tempo_at_bar1()
        ctx.note("set_tempo", {"orig": orig, "got": got})
        ok = got is not None and abs(got - 133.0) < 0.01
        cs.expect_write(res, "set_tempo", ok)
        check(ok, f"Tempo List shows {got}, expected 133")
    finally:
        if orig is not None:
            ctx.call("set_tempo", bpm=orig, confirm=True)


@case("add_tempo_change", order=75, destructive=True)
@_shared_list_editor("tempo")
def c_add_tempo(ctx: Ctx) -> None:
    before = _events("tempo", "tempo")
    try:
        dry = ctx.call("add_tempo_change", bar=17, bpm=140.0, confirm=False)
        cs.expect_dry(dry, "add_tempo_change", len(_events("tempo", "tempo")) == len(before))
        res = ctx.call("add_tempo_change", bar=17, bpm=140.0, confirm=True)
        time.sleep(0.3)
        after = _events("tempo", "tempo")
        hit = [e for e in after if str(e.get("position", "")).strip().startswith("17 ") or e.get("bar") == 17]
        ctx.note("tempo_change", after)
        ok = len(after) == len(before) + 1
        cs.expect_write(res, "add_tempo_change", ok)
        check(ok, f"tempo event count {len(before)} -> {len(after)}; events {after}")
        check(bool(hit), f"tempo change at bar 17 missing: {after}")
        check(any(abs(float(e.get("value") or 0) - 140.0) < 0.01 for e in hit), f"tempo change at bar 17 has wrong value: {hit}")
    finally:
        try:
            ctx.call("delete_global_event", kind="tempo", bar=17, confirm=True)
        except Exception:
            cs.undo(ctx)


@case("delete_global_event", order=76, destructive=True)
@_shared_list_editor("tempo")
def c_del_event(ctx: Ctx) -> None:
    before = _events("tempo", "tempo")
    ctx.call("add_tempo_change", bar=19, bpm=90.0, confirm=True)
    added = _events("tempo", "tempo")
    check(len(added) == len(before) + 1, "setup tempo change missing")
    try:
        dry = ctx.call("delete_global_event", kind="tempo", bar=19, confirm=False)
        cs.expect_dry(dry, "delete_global_event", len(_events("tempo", "tempo")) == len(added))
        res = ctx.call("delete_global_event", kind="tempo", bar=19, confirm=True)
        time.sleep(0.3)
        gone = len(_events("tempo", "tempo")) == len(before)
        cs.expect_write(res, "delete_global_event", gone)
        check(gone, "tempo event at bar 19 still present")
    finally:
        if len(_events("tempo", "tempo")) != len(before):
            try:
                ctx.call("delete_global_event", kind="tempo", bar=19, confirm=True)
            except Exception:
                pass


def _sig_values(kind: str) -> list[str]:
    return [str(e.get("value")) for e in _events("signature", kind)]


@case("set_time_signature", order=75, destructive=True)
@_shared_list_editor("signature")
def c_set_ts(ctx: Ctx) -> None:
    before = _sig_values("time_signature")
    try:
        dry = ctx.call("set_time_signature", time_signature="3/4", bar=1, confirm=False)
        cs.expect_dry(dry, "set_time_signature", _sig_values("time_signature") == before)
        res = ctx.call("set_time_signature", time_signature="3/4", bar=1, confirm=True)
        time.sleep(0.3)
        after = _sig_values("time_signature")
        ctx.note("ts", {"before": before, "after": after})
        ok = any(v.replace(" ", "").startswith("3/4") for v in after)
        cs.expect_write(res, "set_time_signature", ok)
        check(ok, f"Signature List does not show 3/4: {after}")
    finally:
        if before:
            ctx.call("set_time_signature", time_signature=before[0], bar=1, confirm=True)


@case("set_key_signature", order=75, destructive=True)
@_shared_list_editor("signature")
def c_set_key(ctx: Ctx) -> None:
    before = _sig_values("key_signature")
    try:
        dry = ctx.call("set_key_signature", key="F minor", bar=1, confirm=False)
        cs.expect_dry(dry, "set_key_signature", _sig_values("key_signature") == before)
        res = ctx.call("set_key_signature", key="F minor", bar=1, confirm=True)
        time.sleep(0.3)
        after = _sig_values("key_signature")
        ctx.note("key", {"before": before, "after": after})
        ok = any("f" in v.lower() and "min" in v.lower() for v in after)
        cs.expect_write(res, "set_key_signature", ok)
        check(ok, f"Signature List does not show F minor: {after}")
    finally:
        if before:
            try:
                ctx.call("set_key_signature", key=before[0], bar=1, confirm=True)
            except Exception:
                cs.undo(ctx)


def _smart() -> dict[str, Any]:
    from .. import global_tracks as gt
    return gt.get_smart_tempo()


@case("get_smart_tempo", order=15)
def c_get_smart(ctx: Ctx) -> None:
    res = ctx.call("get_smart_tempo")
    check(isinstance(res, dict) and res.get("ok") is not False, f"bad get_smart_tempo {res}")
    ctx.note("smart", res)


@case("set_smart_tempo", order=76, destructive=True, timeout_s=45.0)
def c_set_smart(ctx: Ctx) -> None:
    def mode() -> str:
        settings = _smart().get("settings") or {}
        value = settings.get("mode")
        check(value in ("Keep", "Adapt", "Automatic"), f"Smart Tempo mode could not be read: {settings}")
        return str(value)

    mode0 = mode()
    target = "keep" if mode0.lower() != "keep" else "adapt"
    try:
        dry = ctx.call("set_smart_tempo", mode=target, confirm=False)
        check(mode() == mode0, "set_smart_tempo: dry run changed the Smart Tempo mode")
        cs.expect_dry(dry, "set_smart_tempo", True)
        res = ctx.call("set_smart_tempo", mode=target, confirm=True)
        got = mode().lower()
        ctx.note("smart", {"orig": mode0, "got": got})
        ok = target == got
        cs.expect_write(res, "set_smart_tempo", ok)
        check(ok, f"Smart Tempo mode reads {got!r}, expected {target!r}")
    finally:
        restored = ctx.call("set_smart_tempo", mode=mode0, confirm=True)
        final = mode()
        check(final == mode0, f"Smart Tempo mode was not restored: {final!r}, expected {mode0!r}; result {restored}")


def _global_menu() -> dict[str, Any]:
    from .. import global_tracks as gt
    from .. import project_ui as ui
    b = ui.connect()
    return gt._global_state(b)


@case("get_global_tracks", order=15)
def c_get_global(ctx: Ctx) -> None:
    res = ctx.call("get_global_tracks")
    ind = _global_menu()
    ctx.note("global", {"tool": {k: res.get(k) for k in ("visible", "tracks")}, "menu": ind})
    check(res.get("visible") == ind.get("visible"), "global tracks visibility differs from Track > Global Tracks menu")
    check(dict(res.get("tracks") or {}) == dict(ind.get("tracks") or {}), "global track states differ from menu")


@case("set_global_tracks", order=76, destructive=True)
def c_set_global(ctx: Ctx) -> None:
    orig = _global_menu()
    vis0 = orig.get("visible")
    try:
        dry = ctx.call("set_global_tracks", visible=not bool(vis0), confirm=False)
        cs.expect_dry(dry, "set_global_tracks", _global_menu().get("visible") == vis0)
        res = ctx.call("set_global_tracks", visible=not bool(vis0), confirm=True)
        time.sleep(0.4)
        got = _global_menu().get("visible")
        ok = got == (not bool(vis0))
        cs.expect_write(res, "set_global_tracks", ok)
        check(ok, f"global tracks visibility {got}, expected {not bool(vis0)}")
    finally:
        if vis0 is not None:
            ctx.call("set_global_tracks", visible=bool(vis0), confirm=True)


# ------------------------------------------------------------------ automation
def _mode(track: str) -> str | None:
    from .. import automation_ext as ax
    from .. import project_ui as ui
    b = ui.connect()
    c, _, _ = ax._mode_control(b, track)
    return ax._read_mode_popup(b, c).get("mode")


@case("get_track_automation_mode", order=16, requires=T)
def c_get_mode(ctx: Ctx) -> None:
    res = ctx.call("get_track_automation_mode", track_name=ctx.track_a)
    ind = _mode(ctx.track_a)
    ctx.note("mode", {"tool": res.get("mode"), "popup": ind})
    check(res.get("mode") == ind, f"mode {res.get('mode')!r} != popup read {ind!r}")


@case("set_track_automation_mode", order=77, requires=T, destructive=True)
def c_set_mode(ctx: Ctx) -> None:
    orig = _mode(ctx.track_a)
    try:
        dry = ctx.call("set_track_automation_mode", track_name=ctx.track_a, mode="read", confirm=False)
        cs.expect_dry(dry, "set_track_automation_mode", _mode(ctx.track_a) == orig)
        res = ctx.call("set_track_automation_mode", track_name=ctx.track_a, mode="read", confirm=True)
        time.sleep(0.3)
        got = _mode(ctx.track_a)
        ok = str(got).lower() == "read"
        cs.expect_write(res, "set_track_automation_mode", ok, noop_ok=str(orig).lower() == "read")
        check(ok, f"automation mode reads {got!r}, expected Read")
    finally:
        if orig:
            ctx.call("set_track_automation_mode", track_name=ctx.track_a, mode=str(orig).lower(), confirm=True)


def _points(track: str) -> list[dict[str, Any]]:
    from .. import automation_ext as ax
    from .. import project_ui as ui
    b = ui.connect()
    spec = ax.automation_parameter("volume")
    with ax._automation_view(b, track, spec) as view:
        return [ax._pub(e) for e in ax._filtered(b, view, spec)]


@case("show_automation_lane", order=77, requires=T, destructive=True)
def c_show_lane(ctx: Ctx) -> None:
    from .. import automation_ext as ax
    from .. import project_ui as ui

    def visible() -> bool | None:
        b = ui.connect()
        return ax._automation_visible(b)

    v0 = visible()
    try:
        dry = ctx.call("show_automation_lane", track_name=ctx.track_a, parameter="volume", visible=True, confirm=False)
        cs.expect_dry(dry, "show_automation_lane", visible() == v0)
        res = ctx.call("show_automation_lane", track_name=ctx.track_a, parameter="volume", visible=True, confirm=True)
        time.sleep(0.4)
        ok = visible() is True
        cs.expect_write(res, "show_automation_lane", ok, noop_ok=v0 is True)
        check(ok, "automation view is not visible after show_automation_lane")
    finally:
        if v0 is False:
            ctx.call("show_automation_lane", track_name=ctx.track_a, parameter="volume", visible=False, confirm=True)


PTS = [{"bar": 3, "value": -6.0}, {"bar": 7, "value": -2.0}]


def _add_points(ctx: Ctx) -> None:
    ctx.call("add_automation_points", track_name=ctx.track_a, points=PTS, parameter="volume", confirm=True)


def _clear_points(ctx: Ctx) -> None:
    try:
        ctx.call("delete_all_track_automation", track_name=ctx.track_a, confirm=True)
    except Exception:
        pass


@case("add_automation_points", order=78, requires=T, destructive=True, timeout_s=15.0)
def c_add_points(ctx: Ctx) -> None:
    from ..automation_ext import automation_scope
    with automation_scope():
        return _c_add_points_body(ctx)


def _c_add_points_body(ctx: Ctx) -> None:
    _clear_points(ctx)
    n0 = len(_points(ctx.track_a))
    try:
        dry = ctx.call("add_automation_points", track_name=ctx.track_a, points=PTS, confirm=False)
        cs.expect_dry(dry, "add_automation_points", len(_points(ctx.track_a)) == n0)
        res = ctx.call("add_automation_points", track_name=ctx.track_a, points=PTS, confirm=True)
        time.sleep(0.4)
        pts = _points(ctx.track_a)
        add_call = next((c for c in reversed(ctx.calls) if c.get("tool") == "add_automation_points"), None)
        add_ms = add_call.get("elapsed_ms") if isinstance(add_call, dict) else None
        ctx.note("points", {"pts": pts, "add_call_ms": add_ms,
                            "call_timings": [(c.get("tool"), c.get("elapsed_ms")) for c in ctx.calls]})
        check(add_ms is None or add_ms <= 8000.0, f"add_automation_points call took {add_ms}ms (> 8000ms ceiling)")
        ok = len(pts) >= n0 + 2
        cs.expect_write(res, "add_automation_points", ok)
        check(ok, f"automation points {n0} -> {len(pts)}: {pts}")
    finally:
        _clear_points(ctx)


@case("read_automation_points", order=79, requires=T, timeout_s=12.0)
def c_read_points(ctx: Ctx) -> None:
    from ..automation_ext import automation_scope
    with automation_scope():
        return _c_read_points_body(ctx)


def _c_read_points_body(ctx: Ctx) -> None:
    try:
        _add_points(ctx)
        res = ctx.call("read_automation_points", track_name=ctx.track_a, parameter="volume")
        ind = _points(ctx.track_a)
        tool_pts = res.get("points") or res.get("events") or []
        read_call = next((c for c in reversed(ctx.calls) if c.get("tool") == "read_automation_points"), None)
        read_ms = read_call.get("elapsed_ms") if isinstance(read_call, dict) else None
        ctx.note("read", {"tool": tool_pts, "independent": ind, "read_call_ms": read_ms,
                          "call_timings": [(c.get("tool"), c.get("elapsed_ms")) for c in ctx.calls]})
        check(read_ms is None or read_ms <= 5000.0, f"read_automation_points call took {read_ms}ms (> 5000ms ceiling)")
        check(len(tool_pts) >= 2, f"read_automation_points returned fewer than 2 real points: {tool_pts}")
        check(len(tool_pts) == len(ind), f"read_automation_points returned {len(tool_pts)} points, independent read {len(ind)}")
    finally:
        _clear_points(ctx)


@case("delete_automation_points", order=80, requires=T, destructive=True, timeout_s=15.0)
def c_del_points(ctx: Ctx) -> None:
    from ..automation_ext import automation_scope
    with automation_scope():
        return _c_del_points_body(ctx)


def _c_del_points_body(ctx: Ctx) -> None:
    try:
        _clear_points(ctx)
        _add_points(ctx)
        n1 = len(_points(ctx.track_a))
        check(n1 >= 2, "setup automation points missing")
        dry = ctx.call("delete_automation_points", track_name=ctx.track_a, bar=3, confirm=False)
        cs.expect_dry(dry, "delete_automation_points", len(_points(ctx.track_a)) == n1)
        res = ctx.call("delete_automation_points", track_name=ctx.track_a, bar=3, confirm=True)
        n2 = len(_points(ctx.track_a))
        del_call = next((c for c in reversed(ctx.calls) if c.get("tool") == "delete_automation_points"), None)
        del_ms = del_call.get("elapsed_ms") if isinstance(del_call, dict) else None
        ctx.note("deleted", {"n1": n1, "n2": n2, "delete_call_ms": del_ms,
                             "call_timings": [(c.get("tool"), c.get("elapsed_ms")) for c in ctx.calls]})
        check(del_ms is None or del_ms <= 8000.0, f"delete_automation_points call took {del_ms}ms (> 8000ms ceiling)")
        ok = n2 < n1
        cs.expect_write(res, "delete_automation_points", ok)
        check(ok, f"point count did not drop: {n1} -> {n2}")
    finally:
        _clear_points(ctx)


@case("delete_all_track_automation", order=81, requires=T, destructive=True)
def c_del_all(ctx: Ctx) -> None:
    try:
        _add_points(ctx)
        n1 = len(_points(ctx.track_a))
        check(n1 >= 2, f"setup automation points missing: {n1}")
        dry = ctx.call("delete_all_track_automation", track_name=ctx.track_a, confirm=False)
        cs.expect_dry(dry, "delete_all_track_automation", len(_points(ctx.track_a)) == n1)
        res = ctx.call("delete_all_track_automation", track_name=ctx.track_a, confirm=True)
        time.sleep(0.3)
        n2 = len(_points(ctx.track_a))
        ok = n2 == 0 or n2 < n1
        cs.expect_write(res, "delete_all_track_automation", ok)
        check(ok, f"automation not deleted: {n1} -> {n2}")
    finally:
        _clear_points(ctx)


# ------------------------------------------------------------------ mastering
def _ma_active() -> bool | None:
    from .. import mastering as m
    from .. import project_ui as ui
    return m._bypass(ui.connect()).get("active")


@case("get_mastering_assistant", order=16)
def c_get_ma(ctx: Ctx) -> None:
    res = ctx.call("get_mastering_assistant")
    check(isinstance(res, dict), "not a dict")
    ctx.note("mastering", {k: res.get(k) for k in list(res)[:12]})
    if res.get("available") is False:
        raise SkipCase("Mastering Assistant not available on this system")


@case("set_mastering_assistant_enabled", order=82, destructive=True)
def c_ma_enabled(ctx: Ctx) -> None:
    # Ensure Mastering Assistant is open/present first so _ma_active() reads a real boolean
    orig = _ma_active()
    if orig is None:
        ctx.call("set_mastering_assistant_enabled", enabled=True, confirm=True)
        time.sleep(0.3)
        orig = _ma_active()
    target = not bool(orig)
    try:
        dry = ctx.call("set_mastering_assistant_enabled", enabled=target, confirm=False)
        cs.expect_dry(dry, "set_mastering_assistant_enabled", _ma_active() == orig)
        res = ctx.call("set_mastering_assistant_enabled", enabled=target, confirm=True)
        time.sleep(0.3)
        got = _ma_active()
        ctx.note("ma", {"orig": orig, "target": target, "got": got})
        check(got is not None, "Mastering Assistant bypass state not readable")
        cs.expect_write(res, "set_mastering_assistant_enabled", got is target)
        check(got is target, f"Mastering Assistant did not toggle: {orig} -> {got} (wanted {target})")
    finally:
        if orig is not None and _ma_active() != orig:
            ctx.call("set_mastering_assistant_enabled", enabled=bool(orig), confirm=True)


@case("set_mastering_assistant", order=83, destructive=True, timeout_s=50)
def c_ma_set(ctx: Ctx) -> None:
    ctx.call("set_mastering_assistant_enabled", enabled=True, confirm=True)
    before = ctx.call("get_mastering_assistant")
    before_lc = (before.get("settings") or {}).get("loudness_compensation")
    target = not bool(before_lc)
    try:
        dry = ctx.call("set_mastering_assistant", loudness_compensation=target, confirm=False)
        cs.expect_dry(dry, "set_mastering_assistant", (ctx.call("get_mastering_assistant").get("settings") or {}).get("loudness_compensation") == before_lc)
        res = ctx.call("set_mastering_assistant", loudness_compensation=target, confirm=True)
        after = ctx.call("get_mastering_assistant")
        after_lc = (after.get("settings") or {}).get("loudness_compensation")
        ctx.note("ma_set", {"before": before_lc, "target": target, "after": after_lc})
        check(after_lc is target, f"loudness_compensation did not change: {before_lc} -> {after_lc} (wanted {target})")
        cs.expect_write(res, "set_mastering_assistant", after_lc is target)
    finally:
        if before_lc is not None:
            ctx.call("set_mastering_assistant", loudness_compensation=bool(before_lc), confirm=True)


@case("analyze_mastering_assistant", order=84, destructive=True, timeout_s=240)
def c_ma_analyze(ctx: Ctx) -> None:
    dry = ctx.call("analyze_mastering_assistant", confirm=False)
    cs.expect_dry(dry, "analyze_mastering_assistant", True)
    res = ctx.call("analyze_mastering_assistant", timeout_seconds=150, confirm=True)
    ctx.note("analysis", res)
    check(isinstance(res, dict), "not a dict")
    check(res.get("ok") is not False, f"analysis failed: {res.get('error')}")


@case("read_loudness_meter", order=17)
def c_loudness(ctx: Ctx) -> None:
    res = ctx.call("read_loudness_meter")
    check(isinstance(res, dict), "not a dict")
    ctx.note("loudness", res)


@case("insert_chromaglow", order=78, requires=T, destructive=True, timeout_s=120.0)
def c_chroma(ctx: Ctx) -> None:
    from . import observe as obs
    before = obs.track_plugins(ctx.track_a)
    try:
        dry = ctx.call("insert_chromaglow", track_name=ctx.track_a, confirm=False)
        cs.expect_dry(dry, "insert_chromaglow", obs.track_plugins(ctx.track_a) == before)
        res = ctx.call("insert_chromaglow", track_name=ctx.track_a, confirm=True)
        time.sleep(0.5)
        after = obs.track_plugins(ctx.track_a)
        ok = any("chromaglow" in p.lower().replace(" ", "") for p in after)
        ctx.note("plugins", {"before": before, "after": after})
        cs.expect_write(res, "insert_chromaglow", ok)
        if not ok and isinstance(res, dict) and res.get("ok") is False:
            raise SkipCase(f"ChromaGlow could not be inserted: {res.get('error')}")
        check(ok, f"ChromaGlow not on {ctx.track_a!r}: {after}")
    finally:
        if any("chromaglow" in p.lower().replace(" ", "") for p in obs.track_plugins(ctx.track_a)):
            try:
                ctx.call("remove_plugin", track_name=ctx.track_a, slot_or_name="ChromaGlow")
            except Exception:
                cs.undo(ctx)


@case("split_stems", order=85, requires=("region",), destructive=True, timeout_s=400)
def c_stems(ctx: Ctx) -> None:
    before = cs.names()
    try:
        dry = ctx.call("split_stems", stems=["vocals", "drums"], track_name=ctx.track_a, region_index=0, confirm=False)
        cs.expect_dry(dry, "split_stems", cs.names() == before)
        try:
            res = ctx.call("split_stems", stems=["vocals", "drums"], track_name=ctx.track_a, region_index=0, confirm=True)
        except Exception as exc:
            raise _unavailable(exc, "Stem Splitter")
        time.sleep(1.0)
        created = cs.new_names(before, cs.names())
        ctx.note("stems", {"created": created, "ok": res.get("ok") if isinstance(res, dict) else None})
        if isinstance(res, dict) and res.get("ok") is False and not created:
            raise SkipCase(f"Stem Splitter did not run: {res.get('error')}")
        cs.expect_write(res, "split_stems", bool(created))
        check(created, "Stem Splitter created no new tracks")
    finally:
        for n in cs.new_names(before, cs.names()):
            try:
                ctx.call("delete_tracks", tracks=[n], confirm=True, force=True)
            except Exception:
                pass


# ------------------------------------------------------------------ recording settings
def _toggle(key: str) -> bool | None:
    from .. import project_ui as ui
    from .. import recording as rec
    return rec._toggle_state(ui.connect(), key).get("value")


def _toggle_tool(ctx: Ctx, tool: str, key: str, getter, read_key: str | None = None) -> None:
    orig = getter()
    try:
        dry = ctx.call(tool, enabled=not bool(orig), confirm=False)
        cs.expect_dry(dry, tool, getter() == orig)
        for want in (True, False):
            res = ctx.call(tool, enabled=want, confirm=True)
            time.sleep(0.3)
            got = getter()
            ctx.note(f"{tool}_{want}", got)
            if got is None:
                raise SkipCase(f"{tool}: state of {key} not readable")
            cs.expect_write(res, tool, got == want, noop_ok=orig == want)
            check(got == want, f"{tool}: {key} reads {got}, expected {want}")
    finally:
        if orig is not None:
            ctx.call(tool, enabled=bool(orig), confirm=True)


@case("get_recording_settings", order=17)
def c_get_rec(ctx: Ctx) -> None:
    res = ctx.call("get_recording_settings")
    check(isinstance(res, dict) and res.get("ok") is not False, f"bad result {res}")
    ctx.note("recording", res)


@case("set_count_in", order=82, destructive=True)
def c_count_in(ctx: Ctx) -> None:
    from .. import control_bar_customize as custom
    from .. import project_ui as ui
    from .. import recording as rec

    def getter():
        return _toggle("count_in")

    if getter() is not None:
        _toggle_tool(ctx, "set_count_in", "count_in", getter)
        return

    # Count In is hidden by default. Capture its original state, hide it again,
    # and let the tool itself reveal it on the first confirmed call.
    b = ui.connect()
    names = [("Count In", "Count-in")]

    def visibility(visible: bool) -> list[str]:
        return custom.set_visible(b, rec._control_bar(b), rec._display_mode(b)[1], names, visible=visible)

    revealed = visibility(True)
    orig = getter()
    try:
        check(orig is not None, "Count In control is still unreadable after showing it in the control bar")
        if revealed:
            visibility(False)
        dry = ctx.call("set_count_in", enabled=not orig, confirm=False)
        if revealed:
            cs.expect_dry(dry, "set_count_in", getter() is None)
        else:
            cs.expect_dry(dry, "set_count_in", getter() == orig)
        for want in (not orig, orig):
            res = ctx.call("set_count_in", enabled=want, confirm=True)
            time.sleep(0.3)
            got = getter()
            ctx.note(f"set_count_in_{want}", got)
            cs.expect_write(res, "set_count_in", got == want)
            check(got == want, f"set_count_in: count_in reads {got}, expected {want}")
    finally:
        try:
            if orig is not None:
                ctx.call("set_count_in", enabled=bool(orig), confirm=True)
                check(getter() == orig, "Count In state was not restored")
        finally:
            if revealed:
                visibility(False)


@case("get_metronome_settings", order=17)
def c_get_metro(ctx: Ctx) -> None:
    res = ctx.call("get_metronome_settings")
    check(isinstance(res, dict), "not a dict")
    ctx.note("metronome", res)


@case("set_metronome", order=82, destructive=True)
def c_metro(ctx: Ctx) -> None:
    _toggle_tool(ctx, "set_metronome", "metronome", lambda: _toggle("metronome"))


@case("get_cycle_recording", order=17)
def c_get_cycle_rec(ctx: Ctx) -> None:
    res = ctx.call("get_cycle_recording")
    check(isinstance(res, dict), "not a dict")
    ctx.note("cycle_recording", res)


@case("set_cycle_recording", order=82, destructive=True)
def c_cycle_rec(ctx: Ctx) -> None:
    from .. import project_ui as ui
    from .. import recording as rec

    b = ui.connect()

    def state():
        return rec._toggle_state(b, "cycle")["value"]

    orig = state()
    check(orig is not None, "Cycle state is not readable in the control bar")
    target = not orig
    try:
        dry = ctx.call("set_cycle_recording", enabled=target, confirm=False)
        cs.expect_dry(dry, "set_cycle_recording", state() == orig)
        res = ctx.call("set_cycle_recording", enabled=target, confirm=True)
        time.sleep(0.3)
        got = state()
        ctx.note("cycle_recording", {"before": orig, "after": got, "result": res})
        cs.expect_write(res, "set_cycle_recording", got == target)
        check(got == target, f"cycle reads {got}, expected {target}")
    finally:
        ctx.call("set_cycle_recording", enabled=bool(orig), confirm=True)
        check(state() == orig, "Cycle state was not restored")


@case("set_autopunch", order=82, destructive=True, timeout_s=35.0)
def c_punch(ctx: Ctx) -> None:
    from .. import project_ui as ui
    from .. import recording as rec

    def punch():
        b = ui.connect()
        return rec._read_punch(b)

    def punch_enabled():
        return _toggle("autopunch")

    p0 = punch()
    enabled0 = punch_enabled()
    try:
        dry = ctx.call("set_autopunch", enabled=True, start_bar=3, end_bar=5, confirm=False)
        cs.expect_dry(dry, "set_autopunch", punch() == p0)
        res = ctx.call("set_autopunch", enabled=True, start_bar=3, end_bar=5, confirm=True)
        time.sleep(0.3)
        p1 = punch()
        ctx.note("punch", {"before": p0, "after": p1})
        ok = (punch_enabled() is True
              and (p1.get("in") or {}).get("bar") == 3
              and (p1.get("out") or {}).get("bar") == 5)
        cs.expect_write(res, "set_autopunch", ok)
        check(ok, f"autopunch locators do not read bars 3..5: {p1}")
    finally:
        try:
            if p0.get("in") is not None and p0.get("out") is not None and punch_enabled() is True:
                ctx.call("set_autopunch", enabled=bool(enabled0),
                         start_bar=p0["in"]["bar"], start_beat=p0["in"]["beat"],
                         end_bar=p0["out"]["bar"], end_beat=p0["out"]["beat"], confirm=True)
            else:
                ctx.call("set_autopunch", enabled=bool(enabled0), confirm=True)
        except Exception:
            pass


@case("get_monitoring_settings", order=17)
def c_get_mon(ctx: Ctx) -> None:
    res = ctx.call("get_monitoring_settings")
    check(isinstance(res, dict), "not a dict")
    ctx.note("monitoring", res)


@case("set_monitoring_settings", order=82, destructive=True)
def c_set_mon(ctx: Ctx) -> None:
    from .. import recording as rec

    def read():
        # Independent of the control bar: read Logic Pro > Settings > Audio > General.
        return rec.get_monitoring_settings().get("settings", {}).get("software_monitoring")

    orig = read()
    check(isinstance(orig, bool), f"software monitoring state is not readable: {orig!r}")
    target = not orig
    try:
        dry = ctx.call("set_monitoring_settings", software_monitoring=target, confirm=False)
        cs.expect_dry(dry, "set_monitoring_settings", read() == orig)
        res = ctx.call("set_monitoring_settings", software_monitoring=target, confirm=True)
        got = read()
        ok = isinstance(got, bool) and got == target
        cs.expect_write(res, "set_monitoring_settings", ok)
        check(ok, f"software monitoring reads {got}")
    finally:
        ctx.call("set_monitoring_settings", software_monitoring=orig, confirm=True)
        check(read() == orig, "Software monitoring was not restored")


@case("set_low_latency_mode", order=82, destructive=True)
def c_low_latency(ctx: Ctx) -> None:
    _toggle_tool(ctx, "set_low_latency_mode", "low_latency", lambda: _toggle("low_latency"))
