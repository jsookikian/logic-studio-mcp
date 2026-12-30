"""Verification cases: tracks, stacks, appearance, markers, undo."""
from __future__ import annotations

import time
from typing import Any

from . import observe as obs
from .cases_core import case
from .model import BlockedCase, Ctx, SkipCase, check

TMP = "LSMV Tmp"


def _has(names: list[str], want: str) -> bool:
    return any(n.strip().lower() == want.lower() for n in names)


def _remove_if_present(ctx: Ctx, name: str) -> None:
    if _has(obs.track_names(), name):
        try:
            ctx.call("delete_track", track=name, force=True)
        except Exception:
            pass


@case("list_tracks_and_regions", order=7)
def c_list_tracks(ctx: Ctx) -> None:
    res = ctx.call("list_tracks_and_regions")
    check(isinstance(res, dict), "not a dict")
    tracks = res.get("tracks")
    check(isinstance(tracks, list) and tracks, "tracks missing or empty")
    check(res.get("track_count") == len(tracks), "track_count mismatch")
    ax = [s["name"] for s in obs.mixer_strips()]
    got = [str(t.get("name")) for t in tracks]
    ctx.note("tracks", got)
    check(len(got) == len(ax), f"tool lists {len(got)} strips, AX shows {len(ax)}")
    for t in tracks:
        check(isinstance(t.get("name"), str), "track name not str")


@case("create_audio_track", order=12)
def c_create_audio(ctx: Ctx) -> None:
    _remove_if_present(ctx, TMP)
    before = obs.track_names()
    try:
        res = ctx.call("create_audio_track", name=TMP)
        after = obs.track_names()
        ctx.note("headers", {"before": before, "after": after, "result": res})
        check(len(after) == len(before) + 1, f"header count {len(before)} -> {len(after)}")
        check(_has(after, TMP), f"{TMP!r} not in track headers {after}")
    finally:
        _remove_if_present(ctx, TMP)


@case("rename_track", order=13, requires=("tracks",))
def c_rename(ctx: Ctx) -> None:
    b = ctx.track_b
    new = "LSMV Renamed"
    try:
        ctx.call("rename_track", track_name=b, new_name=new)
        names = obs.track_names()
        ctx.note("after_rename", names)
        check(_has(names, new) and not _has(names, b), f"rename not visible in headers: {names}")
    finally:
        if _has(obs.track_names(), new):
            ctx.call("rename_track", track_name=new, new_name=b)
    check(_has(obs.track_names(), b), "could not restore fixture track name")
    err = ctx.call_expect_error("rename_track", track_name="Master", new_name="X")
    check(err, "rename_track did not reject Master")


@case("delete_track", order=60)
def c_delete(ctx: Ctx) -> None:
    _remove_if_present(ctx, TMP)
    ctx.call("create_audio_track", name=TMP)
    check(_has(obs.track_names(), TMP), "setup: temp track missing")
    before = obs.track_names()
    ctx.call("delete_track", track=TMP)
    after = obs.track_names()
    ctx.note("headers", {"before": before, "after": after})
    check(not _has(after, TMP), f"{TMP!r} still present after delete")
    check(len(after) == len(before) - 1, "track count did not drop by one")
    for m in ("Master", "Stereo Out"):
        err = ctx.call_expect_error("delete_track", track=m)
        check(err, f"delete_track did not reject {m}")


@case("create_track_stack", order=55, requires=("tracks",))
def c_stack(ctx: Ctx) -> None:
    before = obs.track_names()
    try:
        res = ctx.call("create_track_stack", tracks=[ctx.track_a, ctx.track_b], stack_type="summing", name="LSMV Stack")
        after = obs.track_names()
        ctx.note("stack", {"result": res, "before": before, "after": after})
        check(len(after) > len(before) or _has(after, "LSMV Stack"), f"no stack track appeared: {after}")
        check(_has(after, "LSMV Stack") or any("stack" in n.lower() for n in after if n not in before),
              f"stack track not found: {after}")
    finally:
        names = obs.track_names()
        stk = "LSMV Stack" if _has(names, "LSMV Stack") else next((n for n in names if n not in before), None)
        if stk:
            try:
                ctx.call("flatten_track_stack", stack_track=stk)
            except Exception:
                pass


@case("flatten_track_stack", order=56, requires=("tracks",))
def c_flatten(ctx: Ctx) -> None:
    before = obs.track_names()
    ctx.call("create_track_stack", tracks=[ctx.track_a, ctx.track_b], stack_type="summing", name="LSMV Stack2")
    mid = obs.track_names()
    stk = "LSMV Stack2" if _has(mid, "LSMV Stack2") else next((n for n in mid if n not in before), None)
    check(stk, f"setup: stack not created: {mid}")
    ctx.call("flatten_track_stack", stack_track=stk)
    after = obs.track_names()
    ctx.note("flatten", {"before": before, "stacked": mid, "after": after})
    check(not _has(after, stk), f"stack track {stk!r} still present after flatten")
    check(_has(after, ctx.track_a) and _has(after, ctx.track_b), "member tracks missing after flatten")


@case("create_aux_track", order=57)
def c_aux(ctx: Ctx) -> None:
    before = [s["name"] for s in obs.mixer_strips()]
    name = "LSMV Aux"
    created = None
    try:
        res = ctx.call("create_aux_track", bus=12, name=name)
        after = [s["name"] for s in obs.mixer_strips()]
        ctx.note("aux", {"result": res, "before": before, "after": after})
        new = [n for n in after if n not in before]
        check(len(after) > len(before), "no mixer strip added")
        created = name if _has(after, name) else (new[0] if new else None)
        check(created, "created aux not identifiable")
    finally:
        if created:
            try:
                ctx.call("delete_track", track=created, force=True)
            except Exception:
                pass


@case("set_channel_format", order=30, requires=("tracks",))
def c_format(ctx: Ctx) -> None:
    from ..track_io import get_track_io
    a = ctx.track_a
    io0 = get_track_io(a)
    orig = str(io0.get("channel_format") or io0.get("format") or io0.get("channel_mode") or "")
    seq = ("Stereo", "Mono") if "mono" in orig.lower() else ("Mono", "Stereo")
    try:
        for fmt in seq:
            ctx.call("set_channel_format", track=a, channel_format=fmt)
            time.sleep(0.25)
            io = get_track_io(a)
            got = str(io.get("channel_format") or io.get("format") or io.get("channel_mode") or "")
            ctx.note(f"format_{fmt}", {"channel_mode": got})
            check(fmt.lower() in got.lower(), f"channel format read-back {got!r} != {fmt}")
    finally:
        if orig and orig.lower() != seq[-1].lower():
            try:
                ctx.call("set_channel_format", track=a, channel_format=orig)
            except Exception:
                pass


@case("set_track_group", order=31, requires=("tracks",))
def c_group(ctx: Ctx) -> None:
    a = ctx.track_a
    try:
        res = ctx.call("set_track_group", track=a, group=1)
        ctx.note("group_set", res)
        txt = str(res.get("after") or res.get("group_after") or res)
        check("1" in txt, f"group read-back does not show group 1: {res}")
        res2 = ctx.call("set_track_group", track=a, group=None)
        ctx.note("group_clear", res2)
    finally:
        try:
            ctx.call("set_track_group", track=a, group=None)
        except Exception:
            pass


def _power_or_freeze_button(track: str, kind: str) -> Any:
    from ..plugins import _attr, _children
    from ..architecture import _get_strip_for_track  # noqa: F401
    app = obs.logic_app()
    from ..appearance import _track_headers
    for h in _track_headers(app):
        d = str(_attr(h, "AXDescription") or "")
        if track.lower() in d.lower():
            for ch in _children(h):
                cd = str(_attr(ch, "AXDescription") or "").lower()
                if kind in cd:
                    return _attr(ch, "AXValue")
    return None


@case("set_track_power", order=32, requires=("tracks",))
def c_power(ctx: Ctx) -> None:
    a = ctx.track_a
    v0 = _power_or_freeze_button(a, "on/off")
    if v0 is None:
        v0 = _power_or_freeze_button(a, "power")
    try:
        ctx.call("set_track_power", track=a, enabled=False)
        time.sleep(0.3)
        v1 = _power_or_freeze_button(a, "on/off")
        if v1 is None:
            v1 = _power_or_freeze_button(a, "power")
        ctx.note("power", {"before": v0, "off": v1})
        if v0 is None and v1 is None:
            raise SkipCase("track On/Off button not exposed in the header (enable it in Track Header Configuration)")
        check(str(v1) != str(v0) or str(v1) in ("0", "off", "False"), f"power button did not change: {v0} -> {v1}")
    finally:
        ctx.call("set_track_power", track=a, enabled=True)


@case("set_track_freeze", order=33, requires=("tracks",))
def c_freeze(ctx: Ctx) -> None:
    a = ctx.track_a
    try:
        res = ctx.call("set_track_freeze", track=a, frozen=True)
        time.sleep(1.0)
        v = _power_or_freeze_button(a, "freeze")
        ctx.note("freeze", {"result": res, "button": v})
        if v is None:
            check(isinstance(res, dict) and res.get("verified") is True, f"freeze button not readable and tool not verified: {res}")
        else:
            check(str(v) in ("1", "on", "True"), f"freeze button reads {v!r} after freeze")
    finally:
        try:
            ctx.call("set_track_freeze", track=a, frozen=False)
        except Exception:
            pass


# ---------------------------------------------------------------- appearance
@case("list_track_colors", order=7)
def c_colors(ctx: Ctx) -> None:
    res = ctx.call("list_track_colors")
    check(isinstance(res, dict), "not a dict")
    named = res.get("named_colors")
    check(isinstance(named, dict) and "blue" in named and "green" in named, f"named_colors missing: {list(res)}")


@case("set_track_color", order=34, requires=("tracks",))
def c_set_color(ctx: Ctx) -> None:
    a = ctx.track_a
    before = obs.appearance(a).get("color_bar_rgb")
    try:
        ctx.call("set_track_color", track_name=a, color="blue")
        time.sleep(0.5)
        blue = obs.appearance(a).get("color_bar_rgb")
        ctx.call("set_track_color", track_name=a, color="green")
        time.sleep(0.5)
        green = obs.appearance(a).get("color_bar_rgb")
        ctx.note("colors", {"before": before, "blue": blue, "green": green})
        check(blue and green and tuple(blue) != tuple(green), "color bar pixels identical for blue and green")
        check(blue[2] > blue[0] and blue[2] > blue[1], f"blue color bar is not bluish: {blue}")
        check(green[1] > green[0] and green[1] > green[2], f"green color bar is not greenish: {green}")
        err = ctx.call_expect_error("set_track_color", track_name=a, color="red")
        ctx.note("red_rejected", err)
    finally:
        try:
            ctx.call("set_track_color", track_name=a, color="default")
        except Exception:
            pass


@case("read_track_appearance", order=35, requires=("tracks",))
def c_read_appearance(ctx: Ctx) -> None:
    a = ctx.track_a
    res = ctx.call("read_track_appearance", track_name=a)
    check(isinstance(res, dict), "not a dict")
    rgb = res.get("color_bar_rgb")
    check(isinstance(rgb, (list, tuple)) and len(rgb) == 3 and all(isinstance(v, (int, float)) for v in rgb),
          f"color_bar_rgb malformed: {rgb}")
    ctx.call("set_track_color", track_name=a, color="purple")
    time.sleep(0.5)
    res2 = ctx.call("read_track_appearance", track_name=a)
    ctx.note("appearance", {"first": rgb, "purple": res2.get("color_bar_rgb")})
    p = res2.get("color_bar_rgb")
    check(p and p[2] > p[1] and p[0] > p[1], f"after setting purple, read-back is not purple-ish: {p}")
    try:
        ctx.call("set_track_color", track_name=a, color="default")
    except Exception:
        pass


@case("list_track_icons", order=7)
def c_icons(ctx: Ctx) -> None:
    res = ctx.call("list_track_icons")
    check(isinstance(res, dict), "not a dict")
    check(isinstance(res.get("categories"), list) and res["categories"], "no icon categories")
    icons = res.get("icons")
    check(isinstance(icons, dict) and any(icons.values()), "no icons listed")
    ctx.note("categories", res.get("categories"))
    check(res.get("popover_closed") in (True, None), "icon popover left open")


@case("set_track_icon", order=36, requires=("tracks",))
def c_set_icon(ctx: Ctx) -> None:
    a = ctx.track_a
    listing = ctx.call("list_track_icons", category="Guitar")
    names = (listing.get("icons") or {}).get("Guitar") or []
    if len(names) < 1:
        raise SkipCase("no Guitar icons listed")
    before_app = obs.appearance(a)
    before = before_app.get("icon_rgb")
    before_grid = before_app.get("icon_grid")
    chosen = names[1] if len(names) > 1 else names[0]
    ctx.call("set_track_icon", track_name=a, icon=chosen, category="Guitar")
    time.sleep(0.4)
    after = obs.appearance(a)
    ctx.note("icon", {"chosen": chosen, "before": before, "after": after.get("icon_rgb")})
    check(after.get("icon_rgb") is not None, "icon pixels unreadable")
    changed = (after.get("icon_grid") != before_grid) or (tuple(after.get("icon_rgb")) != tuple(before or ()))
    if not changed and len(names) > 1:
        chosen = names[0]
        ctx.call("set_track_icon", track_name=a, icon=chosen, category="Guitar")
        time.sleep(0.4)
        after = obs.appearance(a)
        changed = (after.get("icon_grid") != before_grid) or (tuple(after.get("icon_rgb")) != tuple(before or ()))
    check(changed, "icon area pixels unchanged after setting an icon")


# ---------------------------------------------------------------- markers
def _marker_named(name: str) -> dict[str, Any] | None:
    return next((m for m in obs.markers() if str(m.get("name")) == name), None)


def _delete_named(ctx: Ctx, *names: str) -> None:
    for n in names:
        if _marker_named(n):
            try:
                ctx.call("delete_marker", index_or_name=n)
            except Exception:
                pass


@case("list_markers", order=8)
def c_list_markers(ctx: Ctx) -> None:
    res = ctx.call("list_markers")
    check(isinstance(res, dict) and isinstance(res.get("markers"), list), "markers list missing")
    check(res.get("count") == len(res["markers"]), "count mismatch")
    for m in res["markers"]:
        check(isinstance(m.get("bar"), int) and isinstance(m.get("name"), str), f"bad marker entry {m}")
    ctx.note("markers", res["markers"])


@case("create_marker_at_playhead", order=40)
def c_marker_ph(ctx: Ctx) -> None:
    ctx.call("set_playhead", bar=11)
    before = obs.markers()
    try:
        ctx.call("create_marker_at_playhead")
        after = obs.markers()
        ctx.note("markers", {"before": before, "after": after})
        check(len(after) == len(before) + 1, f"marker count {len(before)} -> {len(after)}")
        check(any(m["bar"] == 11 for m in after), "no marker at bar 11")
    finally:
        new = [m for m in obs.markers() if m["bar"] == 11]
        for m in new:
            try:
                ctx.call("delete_marker", index_or_name=m["index"])
            except Exception:
                pass


def _clear_test_markers(ctx: Ctx, *bars: int) -> None:
    for m in list(obs.markers()):
        nm = str(m.get("name") or "")
        if nm.startswith("LSMV") or (bars and int(m.get("bar", -1)) in bars):
            try:
                ctx.call("delete_marker", index_or_name=m["index"])
            except Exception:
                pass



@case("create_marker", order=41)
def c_create_marker(ctx: Ctx) -> None:
    _clear_test_markers(ctx, 13)
    try:
        ctx.call("create_marker", bar=13, beat=1, name="LSMV M1", length_bars=2)
        m = _marker_named("LSMV M1")
        ctx.note("marker", m)
        check(m is not None, "marker 'LSMV M1' not found in Marker List")
        check(m["bar"] == 13, f"marker at bar {m['bar']} != 13")
    finally:
        _delete_named(ctx, "LSMV M1")


@case("rename_marker", order=42)
def c_rename_marker(ctx: Ctx) -> None:
    _clear_test_markers(ctx, 15)
    ctx.call("create_marker", bar=15, name="LSMV M2")
    try:
        if not _marker_named("LSMV M2"):
            raise BlockedCase("setup marker 'LSMV M2' was not created", blocked_by="create_marker")
        ctx.call("rename_marker", index_or_name="LSMV M2", new_name="LSMV M2 renamed")
        check(_marker_named("LSMV M2 renamed") is not None, "renamed marker not found")
        check(_marker_named("LSMV M2") is None, "old marker name still present")
    finally:
        _clear_test_markers(ctx, 15)


@case("edit_marker", order=43)
def c_edit_marker(ctx: Ctx) -> None:
    _clear_test_markers(ctx, 17, 19)
    ctx.call("create_marker", bar=17, name="LSMV M3")
    try:
        if not _marker_named("LSMV M3"):
            raise BlockedCase("setup marker 'LSMV M3' was not created", blocked_by="create_marker")
        ctx.call("edit_marker", index_or_name="LSMV M3", new_bar=19, new_length=3)
        m = _marker_named("LSMV M3")
        ctx.note("edited", m)
        check(m is not None and m["bar"] == 19, f"marker not moved to bar 19: {m}")
    finally:
        _clear_test_markers(ctx, 17, 19)


@case("delete_marker", order=44, depends_on=("create_marker",))
def c_delete_marker(ctx: Ctx) -> None:
    _clear_test_markers(ctx, 21)
    ctx.call("create_marker", bar=21, name="LSMV M4")
    try:
        if not _marker_named("LSMV M4"):
            raise BlockedCase("setup marker 'LSMV M4' was not created", blocked_by="create_marker")
        ctx.call("delete_marker", index_or_name="LSMV M4")
        check(_marker_named("LSMV M4") is None, "marker still present after delete_marker")
    finally:
        _clear_test_markers(ctx, 21)


@case("delete_markers", order=45, destructive=True)
def c_delete_markers(ctx: Ctx) -> None:
    for bar, n in ((23, "LSMV D1"), (25, "LSMV D2")):
        if not _marker_named(n):
            ctx.call("create_marker", bar=bar, name=n)
    try:
        res = ctx.call("delete_markers", indices_or_names=["LSMV D1", "LSMV D2"], confirm=False)
        ctx.note("dry_run", res)
        check(_marker_named("LSMV D1") and _marker_named("LSMV D2"), "dry run deleted markers")
        ctx.call("delete_markers", indices_or_names=["LSMV D1", "LSMV D2"], confirm=True)
        check(not _marker_named("LSMV D1") and not _marker_named("LSMV D2"), "confirm=True did not delete markers")
    finally:
        _delete_named(ctx, "LSMV D1", "LSMV D2")


@case("create_markers_from_map", order=46, destructive=True)
def c_markers_map(ctx: Ctx) -> None:
    items = [{"bar": 27, "name": "LSMV Map1"}, {"bar": 29, "name": "LSMV Map2"}]
    try:
        res = ctx.call("create_markers_from_map", items=items, confirm=False)
        ctx.note("dry_run", res)
        check(not _marker_named("LSMV Map1"), "dry run created markers")
        ctx.call("create_markers_from_map", items=items, confirm=True)
        m1, m2 = _marker_named("LSMV Map1"), _marker_named("LSMV Map2")
        ctx.note("created", [m1, m2])
        check(m1 and m1["bar"] == 27 and m2 and m2["bar"] == 29, "markers from map missing or misplaced")
    finally:
        _delete_named(ctx, "LSMV Map1", "LSMV Map2")


@case("jump_to_marker", order=47)
def c_jump(ctx: Ctx) -> None:
    _delete_named(ctx, "LSMV Jump")
    ctx.call("create_marker", bar=31, name="LSMV Jump")
    try:
        ctx.call("set_playhead", bar=1)
        ctx.call("jump_to_marker", index_or_name="LSMV Jump")
        time.sleep(0.4)
        ph = obs.playhead()
        ctx.note("playhead", ph)
        check(ph["bar"] == 31, f"playhead at bar {ph['bar']} after jump, expected 31")
    finally:
        _delete_named(ctx, "LSMV Jump")
        ctx.call("set_playhead", bar=1)


# ---------------------------------------------------------------- history
@case("get_undo_status", order=8)
def c_undo_status(ctx: Ctx) -> None:
    res = ctx.call("get_undo_status")
    ind = obs.undo_status()
    check(isinstance(res.get("can_undo"), bool) and isinstance(res.get("undo_title"), str), f"bad undo status {res}")
    check(res["can_undo"] == ind["can_undo"], "undo enabled state differs from independent read")


@case("undo", order=48, requires=("tracks",))
def c_undo(ctx: Ctx) -> None:
    b = ctx.track_b
    ctx.call("rename_track", track_name=b, new_name="LSMV Undo")
    check(_has(obs.track_names(), "LSMV Undo"), "setup rename failed")
    try:
        res = ctx.call("undo")
        time.sleep(0.4)
        names = obs.track_names()
        ctx.note("undo", {"result": res, "names": names})
        check(_has(names, b) and not _has(names, "LSMV Undo"), f"undo did not revert rename: {names}")
    finally:
        if _has(obs.track_names(), "LSMV Undo"):
            ctx.call("rename_track", track_name="LSMV Undo", new_name=b)


@case("redo", order=49, requires=("tracks",))
def c_redo(ctx: Ctx) -> None:
    b = ctx.track_b
    ctx.call("rename_track", track_name=b, new_name="LSMV Redo")
    ctx.call("undo")
    time.sleep(0.3)
    check(_has(obs.track_names(), b), "setup undo failed")
    try:
        res = ctx.call("redo")
        time.sleep(0.4)
        names = obs.track_names()
        ctx.note("redo", {"result": res, "names": names})
        check(_has(names, "LSMV Redo"), f"redo did not reapply rename: {names}")
    finally:
        if _has(obs.track_names(), "LSMV Redo"):
            ctx.call("undo")
            time.sleep(0.3)
        if _has(obs.track_names(), "LSMV Redo"):
            ctx.call("rename_track", track_name="LSMV Redo", new_name=b)


@case("list_undo_history", order=50, requires=("tracks",))
def c_undo_history(ctx: Ctx) -> None:
    b = ctx.track_b
    ctx.call("rename_track", track_name=b, new_name="LSMV Hist")
    try:
        res = ctx.call("list_undo_history", close=True)
        ctx.note("history", res)
        check(isinstance(res.get("steps"), list), "steps missing")
        check(res.get("count") == len(res["steps"]), "count mismatch")
        check(len(res["steps"]) >= 1, "undo history is empty after an edit")
        wins = obs.logic_windows()
        check(not any("undo" in w.lower() for w in wins), f"Undo History window left open: {wins}")
    finally:
        if _has(obs.track_names(), "LSMV Hist"):
            ctx.call("rename_track", track_name="LSMV Hist", new_name=b)
