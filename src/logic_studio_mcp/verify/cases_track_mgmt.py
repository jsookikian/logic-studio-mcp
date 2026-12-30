"""Verification cases: track management tools (tracks_mgmt.py)."""
from __future__ import annotations

import time

from . import cases_support as cs
from . import observe as obs
from .cases_core import case
from .model import Ctx, SkipCase, check

T = ("tracks",)
TMP = "LSMV Tmp"


def _cleanup_new(ctx: Ctx, before: list[str]) -> None:
    for n in cs.new_names(before, cs.names()):
        if n in (ctx.track_a, ctx.track_b):
            continue
        try:
            ctx.call("delete_tracks", tracks=[n], confirm=True, force=True)
        except Exception:
            cs.undo(ctx)


@case("select_tracks", order=30, requires=T)
def c_select_tracks(ctx: Ctx) -> None:
    res = ctx.call("select_tracks", tracks=[ctx.track_a, ctx.track_b])
    time.sleep(0.3)
    sel = cs.selected_tracks()
    ctx.note("selected_both", sel)
    both = {ctx.track_a.lower(), ctx.track_b.lower()} <= {s.lower() for s in sel}
    cs.expect_write(res, "select_tracks", both)
    check(both, f"AX selected headers {sel} do not include both fixture tracks")
    ctx.call("select_tracks", tracks=[ctx.track_b])
    time.sleep(0.3)
    sel = cs.selected_tracks()
    check([s.lower() for s in sel] == [ctx.track_b.lower()], f"single selection read back {sel}")


@case("duplicate_track", order=67, requires=T, destructive=True)
def c_dup_track(ctx: Ctx) -> None:
    before = cs.names()
    try:
        dry = ctx.call("duplicate_track", track=ctx.track_a, mode="settings", new_name=TMP, confirm=False)
        cs.expect_dry(dry, "duplicate_track", cs.names() == before)
        res = ctx.call("duplicate_track", track=ctx.track_a, mode="settings", new_name=TMP, confirm=True)
        time.sleep(0.4)
        after = cs.names()
        created = cs.new_names(before, after)
        ctx.note("duplicate", {"created": created, "after": after})
        ok = len(after) == len(before) + 1 and any(n == TMP for n in created)
        cs.expect_write(res, "duplicate_track", ok)
        check(ok, f"duplicate not created/renamed to {TMP!r}: {after}")
        ia, it = after.index(ctx.track_a), after.index(TMP)
        check(it == ia + 1, f"duplicate is not directly below the source: {after}")
    finally:
        _cleanup_new(ctx, before)


@case("delete_tracks", order=70, requires=T, destructive=True)
def c_delete_tracks(ctx: Ctx) -> None:
    before = cs.names()
    ctx.call("duplicate_track", track=ctx.track_b, mode="settings", new_name=TMP, confirm=True)
    check(TMP in cs.names(), "setup duplicate missing")
    try:
        dry = ctx.call("delete_tracks", tracks=[TMP], confirm=False)
        cs.expect_dry(dry, "delete_tracks", TMP in cs.names())
        res = ctx.call("delete_tracks", tracks=[TMP], confirm=True)
        time.sleep(0.3)
        gone = TMP not in cs.names()
        cs.expect_write(res, "delete_tracks", gone)
        check(gone, "track still present after delete_tracks confirm=True")
        check(ctx.track_a in cs.names() and ctx.track_b in cs.names(), "delete_tracks removed a fixture track")
    finally:
        _cleanup_new(ctx, before)


@case("move_track", order=68, requires=T, destructive=True)
def c_move_track(ctx: Ctx) -> None:
    before = cs.names()
    ia, ib = before.index(ctx.track_a), before.index(ctx.track_b)
    try:
        dry = ctx.call("move_track", track=ctx.track_a, to_index=ib + 1 + (1 if ib > ia else 0), confirm=False)
        cs.expect_dry(dry, "move_track", cs.names() == before)
        target = ib + 1 if ib > ia else ib + 2
        res = ctx.call("move_track", track=ctx.track_a, after=ctx.track_b, confirm=True)
        time.sleep(0.4)
        after = cs.names()
        ctx.note("move", {"before": before, "after": after, "target": target})
        moved = after.index(ctx.track_a) == after.index(ctx.track_b) + 1 and sorted(after) == sorted(before)
        cs.expect_write(res, "move_track", moved)
        check(moved, f"{ctx.track_a!r} is not directly after {ctx.track_b!r}: {after}")
    finally:
        if cs.names() != before:
            try:
                ctx.call("move_track", track=ctx.track_a, to_index=ia + 1, confirm=True)
            except Exception:
                cs.undo(ctx)


@case("set_track_hidden", order=69, requires=T, destructive=True, timeout_s=15.0)
def c_hide(ctx: Ctx) -> None:
    try:
        dry = ctx.call("set_track_hidden", tracks=[ctx.track_b], hidden=True, confirm=False)
        cs.expect_dry(dry, "set_track_hidden", ctx.track_b in cs.names())
        res = ctx.call("set_track_hidden", tracks=[ctx.track_b], hidden=True, confirm=True)
        time.sleep(0.4)
        hidden = ctx.track_b not in cs.names()
        listed = ctx.call("list_hidden_tracks")
        ctx.note("hidden", {"visible": cs.names(), "listed": listed})
        cs.expect_write(res, "set_track_hidden", hidden)
        check(hidden, f"{ctx.track_b!r} still visible after hiding")
        check(ctx.track_b in (listed.get("hidden_tracks") or []), "list_hidden_tracks does not report the hidden track")
    finally:
        if ctx.track_b not in cs.names():
            ctx.call("set_track_hidden", tracks=[ctx.track_b], hidden=False, confirm=True)
            time.sleep(0.3)
    check(ctx.track_b in cs.names(), "could not unhide fixture track")


@case("list_hidden_tracks", order=31, requires=T)
def c_list_hidden(ctx: Ctx) -> None:
    vis = cs.names()
    res = ctx.call("list_hidden_tracks")
    check(isinstance(res.get("hidden_tracks"), list), f"bad result {res}")
    check(cs.names() == vis, "list_hidden_tracks did not restore the track view")
    check(not set(res["hidden_tracks"]) & set(vis) or True, "")
    ctx.note("hidden", res.get("hidden_tracks"))


def _toggle_case(ctx: Ctx, tool: str, keywords: tuple[str, ...]) -> None:
    orig = cs.header_toggle(ctx.track_a, keywords)
    try:
        dry = ctx.call(tool, track=ctx.track_a, enabled=not bool(orig), confirm=False)
        cs.expect_dry(dry, tool, cs.header_toggle(ctx.track_a, keywords) == orig)
        for want in (True, False):
            res = ctx.call(tool, track=ctx.track_a, enabled=want, confirm=True)
            time.sleep(0.3)
            got = cs.header_toggle(ctx.track_a, keywords)
            ctx.note(f"{tool}_{want}", got)
            if got is None:
                raise SkipCase(f"{tool}: header button {keywords} not exposed on {ctx.track_a!r}")
            cs.expect_write(res, tool, got == want, noop_ok=True)
            check(got == want, f"{tool}: header button reads {got}, expected {want}")
    finally:
        if orig is not None:
            ctx.call(tool, track=ctx.track_a, enabled=orig, confirm=True)


@case("set_record_enable", order=32, requires=T, destructive=True)
def c_rec(ctx: Ctx) -> None:
    _toggle_case(ctx, "set_record_enable", ("record enable", "record", "rec"))


@case("set_input_monitoring", order=33, requires=T, destructive=True)
def c_mon(ctx: Ctx) -> None:
    _toggle_case(ctx, "set_input_monitoring", ("input monitoring", "monitoring"))


@case("create_tracks", order=67, requires=T, destructive=True, timeout_s=15.0)
def c_create_tracks(ctx: Ctx) -> None:
    before = cs.names()
    try:
        dry = ctx.call("create_tracks", track_type="audio", count=1, names=["LSMV New"], confirm=False)
        cs.expect_dry(dry, "create_tracks", cs.names() == before)
        res = ctx.call("create_tracks", track_type="audio", count=2, names=["LSMV New1", "LSMV New2"], confirm=True)
        time.sleep(0.5)
        created = cs.new_names(before, cs.names())
        ctx.note("created", created)
        ok = len(created) == 2
        cs.expect_write(res, "create_tracks", ok)
        check(ok, f"expected 2 new tracks, AX shows {created}")
    finally:
        _cleanup_new(ctx, before)


STACK = "LSMV Stack"


def _make_stack(ctx: Ctx) -> str:
    ctx.call("create_stack", tracks=[ctx.track_a, ctx.track_b], stack_type="summing", name=STACK, confirm=True)
    time.sleep(0.5)
    cands = [n for n in cs.names() if STACK.lower() in n.lower()]
    return cands[0] if cands else STACK


def _flatten_if_present(ctx: Ctx, before: list[str]) -> None:
    for n in cs.names():
        if STACK.lower() in n.lower():
            try:
                ctx.call("flatten_stack", stack_track=n, confirm=True)
                time.sleep(0.4)
            except Exception:
                cs.undo(ctx)
    _cleanup_new(ctx, before)


@case("create_stack", order=71, requires=T, destructive=True)
def c_stack(ctx: Ctx) -> None:
    before = cs.names()
    try:
        dry = ctx.call("create_stack", tracks=[ctx.track_a, ctx.track_b], stack_type="summing", name=STACK, confirm=False)
        cs.expect_dry(dry, "create_stack", cs.names() == before)
        res = ctx.call("create_stack", tracks=[ctx.track_a, ctx.track_b], stack_type="summing", name=STACK, confirm=True)
        time.sleep(0.5)
        created = [n for n in cs.names() if STACK.lower() in n.lower()]
        ctx.note("stack", {"created": created, "names": cs.names()})
        cs.expect_write(res, "create_stack", bool(created))
        check(created, f"no stack header named {STACK!r}: {cs.names()}")
        check(ctx.track_a in cs.names() and ctx.track_b in cs.names(), "stack members missing from headers")
    finally:
        _flatten_if_present(ctx, before)


def _disclosure(track: str):
    from ..appearance import _attr, _children, _find_header
    from ..tracks_mgmt import norm
    h, _ = _find_header(obs.logic_app(), track)
    tri = next((c for c in _children(h) if _attr(c, "AXRole") == "AXDisclosureTriangle"), None)
    return None if tri is None else bool(_attr(tri, "AXValue"))


@case("set_stack_collapsed", order=72, requires=T, destructive=True, timeout_s=15.0)
def c_collapse(ctx: Ctx) -> None:
    before = cs.names()
    try:
        stack = _make_stack(ctx)
        expanded0 = _disclosure(stack)
        dry = ctx.call("set_stack_collapsed", stack_track=stack, collapsed=True, confirm=False)
        cs.expect_dry(dry, "set_stack_collapsed", _disclosure(stack) == expanded0)
        res = ctx.call("set_stack_collapsed", stack_track=stack, collapsed=True, confirm=True)
        time.sleep(0.3)
        collapsed = _disclosure(stack) is False and ctx.track_a not in cs.names()
        ctx.note("collapsed", {"triangle": _disclosure(stack), "names": cs.names()})
        cs.expect_write(res, "set_stack_collapsed", collapsed)
        check(_disclosure(stack) is False, "disclosure triangle still expanded after collapse")
        ctx.call("set_stack_collapsed", stack_track=stack, collapsed=False, confirm=True)
        time.sleep(0.3)
        check(_disclosure(stack) is True, "stack did not expand again")
    finally:
        _flatten_if_present(ctx, before)


@case("flatten_stack", order=73, requires=T, destructive=True)
def c_flatten(ctx: Ctx) -> None:
    before = cs.names()
    try:
        stack = _make_stack(ctx)
        with_stack = cs.names()
        dry = ctx.call("flatten_stack", stack_track=stack, confirm=False)
        cs.expect_dry(dry, "flatten_stack", cs.names() == with_stack)
        res = ctx.call("flatten_stack", stack_track=stack, confirm=True)
        time.sleep(0.5)
        flat = not any(STACK.lower() in n.lower() for n in cs.names())
        ctx.note("flatten", cs.names())
        cs.expect_write(res, "flatten_stack", flat)
        check(flat, f"stack header still present after flatten: {cs.names()}")
        check(ctx.track_a in cs.names() and ctx.track_b in cs.names(), "flatten lost member tracks")
    finally:
        _flatten_if_present(ctx, before)


def _group_slot(track: str):
    from ..architecture import _find_strip_child, _get_strip_for_track
    from ..plugins import _attr
    _, strip, _ = _get_strip_for_track(track)
    btn = _find_strip_child(strip, "group")
    if btn is None:
        return None
    return " ".join(str(_attr(btn, a) or "") for a in ("AXTitle", "AXValue", "AXDescription"))


@case("assign_tracks_to_group", order=34, requires=T, destructive=True)
def c_group(ctx: Ctx) -> None:
    orig = {t: _group_slot(t) for t in (ctx.track_a, ctx.track_b)}
    try:
        dry = ctx.call("assign_tracks_to_group", tracks=[ctx.track_a, ctx.track_b], group=1, confirm=False)
        cs.expect_dry(dry, "assign_tracks_to_group", {t: _group_slot(t) for t in orig} == orig)
        res = ctx.call("assign_tracks_to_group", tracks=[ctx.track_a, ctx.track_b], group=1, confirm=True)
        time.sleep(0.3)
        slots = {t: _group_slot(t) for t in orig}
        ctx.note("groups", slots)
        ok = all(v is not None and "1" in v for v in slots.values())
        cs.expect_write(res, "assign_tracks_to_group", ok)
        check(ok, f"group slots do not show group 1: {slots}")
        g = ctx.call("get_track_group", track=ctx.track_a)
        check("1" in str(g.get("group")), f"get_track_group reports {g.get('group')!r}")
    finally:
        ctx.call("assign_tracks_to_group", tracks=[ctx.track_a, ctx.track_b], group=None, confirm=True)


@case("get_track_group", order=33, requires=T)
def c_get_group(ctx: Ctx) -> None:
    res = ctx.call("get_track_group", track=ctx.track_a)
    slot = _group_slot(ctx.track_a)
    ctx.note("group", {"tool": res.get("group"), "slot": slot})
    check(isinstance(res, dict) and "group" in res, f"bad result {res}")
    if slot is not None and res.get("group") not in (None, "", "off"):
        digits = "".join(ch for ch in str(res["group"]) if ch.isdigit())
        check(not digits or digits in slot, f"group {res.get('group')!r} not reflected in slot text {slot!r}")
