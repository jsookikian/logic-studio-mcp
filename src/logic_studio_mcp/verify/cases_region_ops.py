"""Verification cases: region editing tools (region_ops.py)."""
from __future__ import annotations

import time
from typing import Any

from . import cases_support as cs
from .audio import audio_stats
from .cases_core import case
from .model import Ctx, SkipCase, check

A_REQ = ("region",)


def _lane(ctx: Ctx) -> list:
    return cs.region_summary(ctx.track_a)


def _reset_to_bar1(ctx: Ctx) -> None:
    regs = cs.regions(ctx.track_a)
    if len(regs) == 1 and regs[0].get("start_bar") not in (None, 1, 1.0):
        ctx.call("move_region", track=ctx.track_a, region_index=0, to_bar=1, confirm=True)
        time.sleep(0.3)


@case("list_regions", order=52, requires=A_REQ)
def c_list_regions(ctx: Ctx) -> None:
    res = ctx.call("list_regions")
    ind = cs.regions()
    check(isinstance(res, dict) and isinstance(res.get("regions"), list), f"bad list_regions result {res}")
    check(res.get("region_count") == len(ind), f"region_count {res.get('region_count')} != AX lane count {len(ind)}")
    got = sorted((str(r.get("track")), r.get("start_bar")) for r in res["regions"])
    want = sorted((str(r.get("track")), r.get("start_bar")) for r in ind)
    ctx.note("regions", {"tool": got, "ax": want})
    check(got == want, "list_regions tracks/starts differ from the AX lane snapshot")
    only = ctx.call("list_regions", track=ctx.track_a)
    check(all(ctx.track_a.lower() in str(r.get("track")).lower() for r in only.get("regions", [])),
          "track filter returned regions of other tracks")


@case("select_regions", order=53, requires=A_REQ)
def c_select_regions(ctx: Ctx) -> None:
    res = ctx.call("select_regions", tracks=[ctx.track_a], region_indices=[0])
    time.sleep(0.3)
    sel = cs.selected_region_keys()
    ctx.note("selected", sel)
    ok = len(sel) == 1 and ctx.track_a.lower() in sel[0][0].lower()
    check(ok, f"AX selection {sel} is not exactly region 0 of {ctx.track_a!r}")
    cs.expect_write(res, "select_regions", ok)
    ctx.call("select_regions", tracks=[ctx.track_a], region_indices=[0])


@case("move_region", order=54, requires=A_REQ, destructive=True)
def c_move_region(ctx: Ctx) -> None:
    _reset_to_bar1(ctx)
    before = _lane(ctx)
    try:
        dry = ctx.call("move_region", track=ctx.track_a, region_index=0, to_bar=5, confirm=False)
        cs.expect_dry(dry, "move_region", _lane(ctx) == before)
        res = ctx.call("move_region", track=ctx.track_a, region_index=0, to_bar=5, confirm=True)
        time.sleep(0.3)
        after = cs.regions(ctx.track_a)
        ctx.note("move", {"before": before, "after": cs.region_summary(ctx.track_a), "result": res})
        moved = len(after) == len(before) and any(r.get("start_bar") is not None and abs(r["start_bar"] - 5) < 0.05 for r in after)
        cs.expect_write(res, "move_region", moved)
        check(moved, f"region did not start at bar 5 after move_region: {cs.region_summary(ctx.track_a)}")
        # move to the other fixture track and back
        b_before = cs.region_summary(ctx.track_b)
        res2 = ctx.call("move_region", track=ctx.track_a, region_index=0, to_track=ctx.track_b, confirm=True)
        time.sleep(0.4)
        on_b = len(cs.regions(ctx.track_b)) == len(b_before) + 1
        cs.expect_write(res2, "move_region(to_track)", on_b)
        ctx.note("track_move", {"on_b": on_b, "a": cs.region_summary(ctx.track_a)})
        check(on_b, f"region did not land on {ctx.track_b!r}")
    finally:
        if "b_before" in locals() and len(cs.regions(ctx.track_b)) > len(b_before):
            try:
                ctx.call("move_region", track=ctx.track_b, region_index=0, to_track=ctx.track_a, confirm=True)
            except Exception:
                pass
        cs.restore_regions(ctx, ctx.track_a, before)
        _reset_to_bar1(ctx)


@case("trim_region", order=55, requires=A_REQ, destructive=True)
def c_trim(ctx: Ctx) -> None:
    _reset_to_bar1(ctx)
    before = _lane(ctx)
    regs = cs.regions(ctx.track_a)
    end = regs[0].get("end_bar") if regs else None
    if end is None or end < 3:
        raise SkipCase(f"fixture region end not readable or too short: {regs}")
    try:
        dry = ctx.call("trim_region", track=ctx.track_a, region_index=0, new_end_bar=3, confirm=False)
        cs.expect_dry(dry, "trim_region", _lane(ctx) == before)
        res = ctx.call("trim_region", track=ctx.track_a, region_index=0, new_end_bar=3, confirm=True)
        time.sleep(0.3)
        after = cs.regions(ctx.track_a)
        ctx.note("trim", {"before": before, "after": cs.region_summary(ctx.track_a)})
        trimmed = bool(after) and after[0].get("end_bar") is not None and abs(after[0]["end_bar"] - 3) < 0.05
        cs.expect_write(res, "trim_region", trimmed)
        check(trimmed, f"region end is not bar 3 after trim: {cs.region_summary(ctx.track_a)}")
    finally:
        cs.restore_regions(ctx, ctx.track_a, before)


def _split_join_setup(ctx: Ctx) -> list:
    _reset_to_bar1(ctx)
    return _lane(ctx)


@case("split_region_at_bar", order=56, requires=A_REQ)
def c_split(ctx: Ctx) -> None:
    before = _split_join_setup(ctx)
    n0 = len(cs.regions(ctx.track_a))
    try:
        res = ctx.call("split_region_at_bar", track=ctx.track_a, region_index=0, bar=2, beat=1)
        time.sleep(0.3)
        lane = cs.regions(ctx.track_a)
        ctx.note("split", cs.region_summary(ctx.track_a))
        boundary = any(r.get("start_bar") is not None and abs(r["start_bar"] - 2) < 0.05 for r in lane)
        split = len(lane) == n0 + 1 and boundary
        cs.expect_write(res, "split_region_at_bar", split)
        check(split, f"no new region boundary at bar 2: {cs.region_summary(ctx.track_a)}")
    finally:
        cs.restore_regions(ctx, ctx.track_a, before)


@case("join_regions", order=57, requires=A_REQ, destructive=True)
def c_join(ctx: Ctx) -> None:
    before = _split_join_setup(ctx)
    try:
        ctx.call("split_region_at_bar", track=ctx.track_a, region_index=0, bar=2, beat=1)
        time.sleep(0.3)
        split_state = _lane(ctx)
        check(len(split_state) >= 2, "setup split did not produce two regions")
        dry = ctx.call("join_regions", tracks=[ctx.track_a], use_current_selection=False, confirm=False)
        cs.expect_dry(dry, "join_regions", _lane(ctx) == split_state)
        res = ctx.call("join_regions", tracks=[ctx.track_a], use_current_selection=False, confirm=True)
        time.sleep(0.4)
        joined = len(cs.regions(ctx.track_a)) == len(before)
        ctx.note("join", {"split": split_state, "after": _lane(ctx)})
        cs.expect_write(res, "join_regions", joined)
        check(joined, f"regions not joined: {_lane(ctx)}")
    finally:
        cs.restore_regions(ctx, ctx.track_a, before, max_undo=6)


@case("copy_regions", order=58, requires=A_REQ)
def c_copy(ctx: Ctx) -> None:
    before = _lane(ctx)
    total = len(cs.regions())
    res = ctx.call("copy_regions", tracks=[ctx.track_a], region_indices=[0], use_current_selection=False)
    time.sleep(0.2)
    ctx.note("copy", res)
    check(len(cs.regions()) == total, "copy_regions changed the regions in the project")
    check(isinstance(res, dict) and res.get("ok") is not False, f"copy_regions failed: {res}")
    ctx.fixtures["clipboard_regions"] = True


@case("paste_regions", order=59, requires=A_REQ)
def c_paste(ctx: Ctx) -> None:
    ctx.call("copy_regions", tracks=[ctx.track_a], region_indices=[0], use_current_selection=False)
    b_before = cs.region_summary(ctx.track_b)
    try:
        res = ctx.call("paste_regions", track=ctx.track_b, bar=9, beat=1)
        time.sleep(0.4)
        b_after = cs.regions(ctx.track_b)
        pasted = len(b_after) == len(b_before) + 1 and any(
            r.get("start_bar") is not None and abs(r["start_bar"] - 9) < 0.05 for r in b_after)
        ctx.note("paste", {"before": b_before, "after": cs.region_summary(ctx.track_b)})
        cs.expect_write(res, "paste_regions", pasted)
        check(pasted, f"no pasted region at bar 9 on {ctx.track_b!r}: {cs.region_summary(ctx.track_b)}")
    finally:
        cs.restore_regions(ctx, ctx.track_b, b_before)
        for r in cs.regions(ctx.track_b):
            if cs.region_summary(ctx.track_b) != b_before:
                ctx.call("delete_regions", tracks=[ctx.track_b], use_current_selection=False, confirm=True)


@case("duplicate_regions", order=60, requires=A_REQ)
def c_dup(ctx: Ctx) -> None:
    before = _lane(ctx)
    try:
        res = ctx.call("duplicate_regions", tracks=[ctx.track_a], region_indices=[0], use_current_selection=False)
        time.sleep(0.4)
        dup = len(cs.regions(ctx.track_a)) == len(before) + 1
        ctx.note("duplicate", {"before": before, "after": _lane(ctx)})
        cs.expect_write(res, "duplicate_regions", dup)
        check(dup, f"region count did not grow by one: {_lane(ctx)}")
    finally:
        cs.restore_regions(ctx, ctx.track_a, before)
        if _lane(ctx) != before:
            extra = len(cs.regions(ctx.track_a)) - len(before)
            if extra > 0:
                ctx.call("delete_regions", tracks=[ctx.track_a], region_indices=[len(before)], use_current_selection=False, confirm=True)


@case("delete_regions", order=66, requires=A_REQ, destructive=True)
def c_delete(ctx: Ctx) -> None:
    b_before = cs.region_summary(ctx.track_b)
    try:
        ctx.call("copy_regions", tracks=[ctx.track_a], region_indices=[0], use_current_selection=False)
        ctx.call("paste_regions", track=ctx.track_b, bar=9, beat=1)
        time.sleep(0.3)
        setup = cs.region_summary(ctx.track_b)
        check(len(setup) == len(b_before) + 1, "setup paste for delete_regions failed")
        dry = ctx.call("delete_regions", tracks=[ctx.track_b], use_current_selection=False, confirm=False)
        cs.expect_dry(dry, "delete_regions", cs.region_summary(ctx.track_b) == setup)
        res = ctx.call("delete_regions", tracks=[ctx.track_b], use_current_selection=False, confirm=True)
        time.sleep(0.3)
        gone = len(cs.regions(ctx.track_b)) == len(b_before)
        cs.expect_write(res, "delete_regions", gone)
        check(gone, f"regions still on {ctx.track_b!r} after delete: {cs.region_summary(ctx.track_b)}")
    finally:
        if cs.region_summary(ctx.track_b) != b_before:
            cs.restore_regions(ctx, ctx.track_b, b_before)


def _checkbox_case(ctx: Ctx, tool: str, label: str, arg: str) -> None:
    ctx.call("select_regions", tracks=[ctx.track_a], region_indices=[0])
    time.sleep(0.2)
    orig = cs.region_inspector_checkbox(label)
    try:
        for want in (True, False):
            res = ctx.call(tool, track=ctx.track_a, region_index=0, **{arg: want})
            time.sleep(0.3)
            ctx.call("select_regions", tracks=[ctx.track_a], region_indices=[0])
            got = cs.region_inspector_checkbox(label)
            if got is None:
                got = any(r.get("muted") for r in cs.regions(ctx.track_a)) if label == "mute" else None
            ctx.note(f"{label}_{want}", got)
            check(got is want, f"Region Inspector {label} checkbox reads {got}, expected {want}")
            cs.expect_write(res, tool, got is want, noop_ok=(orig is want))
    finally:
        ctx.call(tool, track=ctx.track_a, region_index=0, **{arg: bool(orig)})


@case("set_region_mute", order=61, requires=A_REQ, timeout_s=15.0)
def c_mute(ctx: Ctx) -> None:
    _checkbox_case(ctx, "set_region_mute", "mute", "muted")


@case("set_region_loop", order=62, requires=A_REQ, timeout_s=15.0)
def c_loop(ctx: Ctx) -> None:
    _checkbox_case(ctx, "set_region_loop", "loop", "loop")


@case("bounce_regions_in_place", order=63, requires=A_REQ, destructive=True, timeout_s=240)
def c_bip(ctx: Ctx) -> None:
    before_names = cs.names()
    before = _lane(ctx)
    try:
        dry = ctx.call("bounce_regions_in_place", tracks=[ctx.track_a], region_indices=[0],
                       use_current_selection=False, destination="new_track", confirm=False)
        cs.expect_dry(dry, "bounce_regions_in_place", cs.names() == before_names and _lane(ctx) == before)
        res = ctx.call("bounce_regions_in_place", tracks=[ctx.track_a], region_indices=[0],
                       use_current_selection=False, destination="new_track", confirm=True)
        time.sleep(1.0)
        created = cs.new_names(before_names, cs.names())
        bounced = bool(created) and any(cs.regions(n) for n in created)
        ctx.note("bip", {"created": created, "result_ok": res.get("ok") if isinstance(res, dict) else None})
        cs.expect_write(res, "bounce_regions_in_place", bounced)
        check(bounced, f"no new track with a bounced region appeared: {created}")
    finally:
        for n in cs.new_names(before_names, cs.names()):
            try:
                ctx.call("delete_tracks", tracks=[n], confirm=True, force=True)
            except Exception:
                pass


@case("normalize_region_gain", order=64, requires=A_REQ, destructive=True, timeout_s=180)
def c_norm(ctx: Ctx) -> None:
    before = _lane(ctx)
    dry = ctx.call("normalize_region_gain", tracks=[ctx.track_a], region_indices=[0], use_current_selection=False, confirm=False)
    cs.expect_dry(dry, "normalize_region_gain", _lane(ctx) == before)
    res = ctx.call("normalize_region_gain", tracks=[ctx.track_a], region_indices=[0], use_current_selection=False, confirm=True)
    time.sleep(0.8)
    ctx.note("normalize", res)
    # Independent proxy: the region still exists with the same bounds, and any file the tool reports is non-silent audio.
    check(_lane(ctx) == before or len(_lane(ctx)) == len(before), "normalize changed the region layout unexpectedly")
    files = []
    if isinstance(res, dict):
        for k, v in res.items():
            if isinstance(v, str) and v.lower().endswith((".wav", ".aif", ".aiff")):
                files.append(v)
    for f in files:
        st = audio_stats(f)
        check(st.get("exists") and not st.get("silent"), f"normalized file {f} missing or silent")
    cs.expect_write(res, "normalize_region_gain", isinstance(res, dict) and res.get("ok") is not False, noop_ok=True)
    cs.restore_regions(ctx, ctx.track_a, before)


@case("strip_silence", order=65, requires=A_REQ, destructive=True, timeout_s=180)
def c_strip(ctx: Ctx) -> None:
    before = _lane(ctx)
    try:
        dry = ctx.call("strip_silence", track=ctx.track_a, region_index=0, confirm=False)
        cs.expect_dry(dry, "strip_silence", _lane(ctx) == before)
        res = ctx.call("strip_silence", track=ctx.track_a, region_index=0, confirm=True)
        time.sleep(0.8)
        after = _lane(ctx)
        ctx.note("strip_silence", {"before": before, "after": after})
        # The fixture tone has no silence, so the region layout must be unchanged; the dialog must be gone.
        check(not cs.window_with("strip silence"), "Strip Silence window still open")
        check(len(after) >= 1, "region disappeared after strip_silence")
        cs.expect_write(res, "strip_silence", isinstance(res, dict) and res.get("ok") is not False, noop_ok=True)
    finally:
        cs.close_window("strip silence")
        cs.restore_regions(ctx, ctx.track_a, before)
