"""Verification cases: I/O routing, channel strip settings, import/export, automation, polarity, templates."""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

from . import observe as obs
from .audio import audio_stats
from .cases_core import case
from .cases_regions_plugins import _ensure_plugin, _plugins, _remove_named
from .model import Ctx, SkipCase, check

AUDIO_EXTS = {".wav", ".aif", ".aiff", ".caf", ".mp3", ".m4a"}


def _io(track: str) -> dict[str, Any]:
    from ..track_io import get_track_io
    return get_track_io(track)


def _io_text(io: dict[str, Any], which: str) -> str:
    v = io.get(which)
    if isinstance(v, dict):
        v = v.get("path") or v.get("value") or v.get("checked") or v
    if isinstance(v, list):
        v = " > ".join(map(str, v))
    return str(v or "")


def _choices(track: str, which: str) -> list[str]:
    from ..track_io import list_track_io_options
    res = list_track_io_options(track, which=which)
    items = res.get(which) or res.get("options") or res.get("items") or []
    if isinstance(items, dict):
        items = items.get("items") or items.get("choices") or []
    out = []
    for it in items:
        if isinstance(it, dict):
            out.append(str(it.get("path_str") or it.get("path") or it.get("title")))
        else:
            out.append(str(it))
    return out


def _pick_other(choices: list[str], current: str, prefix: str) -> str | None:
    cur_l = current.strip().lower()
    cur_leaf = cur_l.split(">")[-1].split("→")[0].strip()
    for c in choices:
        cl = c.strip().lower()
        c_leaf = cl.split(">")[-1].split("→")[0].strip()
        if cl.startswith(prefix.lower()) and cl != cur_l and c_leaf != cur_leaf and "no " not in cl:
            return c
    return None


# ---------------------------------------------------------------- I/O
@case("get_track_io", order=30, requires=("tracks",))
def c_get_io(ctx: Ctx) -> None:
    a = ctx.track_a
    res = ctx.call("get_track_io", track_name=a, include_choices=True)
    ctx.note("io", res)
    check(isinstance(res, dict), "not a dict")
    check(res.get("input") is not None or res.get("output") is not None, f"neither input nor output reported: {list(res)}")
    check(a.lower() in str(res.get("track", a)).lower(), "track name mismatch")
    err = ctx.call_expect_error("get_track_io", track_name="No Such Track LSMV")
    check(err, "unknown track did not produce an error")


@case("list_track_io_options", order=30, requires=("tracks",))
def c_io_opts(ctx: Ctx) -> None:
    a = ctx.track_a
    res = ctx.call("list_track_io_options", track_name=a, which="both")
    ctx.note("options", res)
    ins = [str(c) for c in ((res.get("input") or {}).get("choices") or [])]
    outs = [str(c) for c in ((res.get("output") or {}).get("choices") or [])]
    check(ins or outs, f"no I/O choices listed: {list(res)}")
    check(any("output" in o.lower() or "bus" in o.lower() for o in outs) if outs else True,
          f"output choices look wrong: {outs[:10]}")


def _io_case(ctx: Ctx, tool: str, which: str, mcu: bool = False) -> None:
    a = ctx.track_a
    from ..track_io import list_track_io_options
    opts = list_track_io_options(a, which=which)
    slot_info = opts.get(which) or {}
    before = str(slot_info.get("current") or "") or _io_text(_io(a), which)
    choices = [str(c) for c in (slot_info.get("choices") or [])]
    target = _pick_other(choices, before, "input" if which == "input" else "bus")
    if target is None:
        raise SkipCase(f"no alternative {which} choice found (choices: {choices[:12]})")
    kw_name = "input_source" if which == "input" else "output"
    try:
        if not mcu:
            before_btn = _io_text(_io(a), which)
            ctx.call(tool, track_name=a, path=target, confirm=False)
            mid = _io_text(_io(a), which)
            check(mid == before_btn, f"dry run changed {which}: {before_btn!r} -> {mid!r}")
            ctx.call(tool, track_name=a, path=target, confirm=True)
        else:
            ctx.call(tool, **{"track_name": a, kw_name: target})
        time.sleep(0.4)
        after = _io_text(_io(a), which)
        ctx.note("io", {"before": before, "target": target, "after": after})
        leaf = target.split(">")[-1].split("→")[0].strip().lower()
        before_leaf = before.split(">")[-1].split("→")[0].strip().lower()
        after_leaf = after.split(">")[-1].split("→")[0].strip().lower()
        check(leaf != before_leaf, f"test did not pick a different {which}: before={before!r} target={target!r}")
        check(leaf in after.lower() or after_leaf == leaf, f"{which} read-back {after!r} does not match {target!r}")
    finally:
        if before:
            try:
                if mcu:
                    ctx.call(tool, **{"track_name": a, kw_name: before})
                else:
                    ctx.call(tool, track_name=a, path=before, confirm=True)
            except Exception as exc:
                ctx.note("restore_error", str(exc))
    err = ctx.call_expect_error(tool, **({"track_name": "Master", "path": target} if not mcu else {"track_name": "Master", kw_name: target}))
    check(err, f"{tool} did not reject Master")


@case("set_track_input", order=58, requires=("tracks",), destructive=True, changes_io=True, timeout_s=60.0)
def c_set_in(ctx: Ctx) -> None:
    _io_case(ctx, "set_track_input", "input")


@case("set_track_output", order=58, requires=("tracks",), destructive=True, changes_io=True, timeout_s=60.0)
def c_set_out(ctx: Ctx) -> None:
    _io_case(ctx, "set_track_output", "output")


@case("set_track_input_mcu", order=58, requires=("tracks",), changes_io=True, timeout_s=60.0)
def c_set_in_mcu(ctx: Ctx) -> None:
    _io_case(ctx, "set_track_input_mcu", "input", mcu=True)


@case("set_track_output_mcu", order=58, requires=("tracks",), changes_io=True, timeout_s=60.0)
def c_set_out_mcu(ctx: Ctx) -> None:
    _io_case(ctx, "set_track_output_mcu", "output", mcu=True)


# ---------------------------------------------------------------- channel strip settings
SETTING = "LSMV Verify Strip"


def _setting_files() -> list[Path]:
    base = Path("~/Music/Audio Music Apps/Channel Strip Settings").expanduser()
    return list(base.rglob(f"{SETTING}*")) if base.is_dir() else []


@case("save_channel_strip_setting", order=62, requires=("tracks",), destructive=True)
def c_save_css(ctx: Ctx) -> None:
    a = ctx.track_a
    _ensure_plugin(ctx, a)
    try:
        res = ctx.call("save_channel_strip_setting", track_name=a, name=SETTING, confirm=False)
        check(res.get("dry_run") is True, f"confirm=False was not a dry run: {res}")
        check(not _setting_files(), "dry run created a setting file")
        res2 = ctx.call("save_channel_strip_setting", track_name=a, name=SETTING, confirm=True, overwrite=True)
        time.sleep(0.5)
        files = _setting_files()
        listing = ctx.call("list_channel_strip_settings", track_name=a)
        ctx.note("save", {"result": res2, "files": [str(f) for f in files]})
        in_menu = SETTING.lower() in str(listing.get("items")).lower()
        check(files or in_menu, "saved channel strip setting not found on disk or in the Setting menu")
    finally:
        for f in _setting_files():
            try:
                f.unlink()
            except Exception:
                pass
        _remove_named(ctx, a, "Channel EQ")


@case("list_channel_strip_settings", order=61, requires=("tracks",))
def c_list_css(ctx: Ctx) -> None:
    res = ctx.call("list_channel_strip_settings", track_name=ctx.track_a)
    items = res.get("items")
    check(isinstance(items, list) and items, f"no setting menu items: {res}")
    titles = " ".join(str(i.get("title", i)) if isinstance(i, dict) else str(i) for i in items).lower()
    ctx.note("items", items)
    check("save" in titles or "copy" in titles or "setting" in titles, "Setting menu items do not look like Logic's Setting menu")
    check(res.get("menu_closed") in (True, None), "Setting menu left open")


@case("load_channel_strip_setting", order=63, requires=("tracks",), destructive=True)
def c_load_css(ctx: Ctx) -> None:
    a, b = ctx.track_a, ctx.track_b
    _ensure_plugin(ctx, a)
    try:
        ctx.call("save_channel_strip_setting", track_name=a, name=SETTING, confirm=True, overwrite=True)
        listing = ctx.call("list_channel_strip_settings", track_name=b)
        path = None
        for it in listing.get("items") or []:
            s = str(it.get("path_str") if isinstance(it, dict) else it)
            if SETTING.lower() in s.lower():
                path = s
                break
        if path is None:
            raise SkipCase("saved test setting not found in the Setting menu")
        if any(SETTING.lower() in str(c).lower() for c in (listing.get("checked") or [])):
            from .. import file_ops as _fo, popup_menu as _pm
            _b, _btn, _ = _fo._setting_button(b)
            _pm.select_popup_path(_b, _btn, "Reset Channel Strip", verify=False, probe_submenus=False, force=True)
            time.sleep(0.2)
        before = _plugins(b)
        dry = ctx.call("load_channel_strip_setting", track_name=b, setting=path, confirm=False)
        check(dry.get("dry_run") is True and _plugins(b) == before, "dry run changed the insert chain")
        ctx.call("load_channel_strip_setting", track_name=b, setting=path, confirm=True)
        after = _plugins(b)
        if not any("channel eq" in p.lower() for p in after):
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                time.sleep(0.08)
                after = _plugins(b)
                if any("channel eq" in p.lower() for p in after):
                    break
        ctx.note("load", {"path": path, "before": before, "after": after})
        check(any("channel eq" in p.lower() for p in after), f"loaded setting's Channel EQ not on {b!r}: {after}")
    finally:
        _remove_named(ctx, b, "Channel EQ")
        _remove_named(ctx, a, "Channel EQ")
        for f in _setting_files():
            try:
                f.unlink()
            except Exception:
                pass


@case("copy_channel_strip_setting", order=63, requires=("tracks",))
def c_copy_css(ctx: Ctx) -> None:
    a, b = ctx.track_a, ctx.track_b
    _ensure_plugin(ctx, a, "Compressor")
    try:
        before = _plugins(b)
        res = ctx.call("copy_channel_strip_setting", from_track=a, to_track=b)
        after = _plugins(b)
        if not any("compressor" in p.lower() for p in after):
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                time.sleep(0.08)
                after = _plugins(b)
                if any("compressor" in p.lower() for p in after):
                    break
        ctx.note("copy", {"result": res, "before": before, "after": after})
        check(any("compressor" in p.lower() for p in after), f"Compressor not copied to {b!r}: {after}")
    finally:
        _remove_named(ctx, b, "Compressor")
        _remove_named(ctx, a, "Compressor")


# ---------------------------------------------------------------- import / export / bounce
@case("import_audio_file", order=14, requires=("tone", "tracks"), destructive=True)
def c_import(ctx: Ctx) -> None:
    b = ctx.track_b
    tone = ctx.fixtures["tone_b"]
    n0 = obs.region_count(b)
    dry = ctx.call("import_audio_file", path=tone, track_name=b, bar=1, confirm=False)
    check(dry.get("dry_run") is True, "confirm=False was not a dry run")
    check(obs.region_count(b) == n0, "dry run imported audio")
    res = ctx.call("import_audio_file", path=tone, track_name=b, bar=9, confirm=True, sample_rate_mismatch="convert")
    time.sleep(0.6)
    regs_after = obs.lane_regions().get(b) or []
    n1 = len(regs_after)
    stem = Path(tone).stem.lower()
    ctx.note("import", {"result": res, "before": n0, "after": n1, "regions": regs_after})
    check(n1 > n0 or any(stem in r.lower() for r in regs_after),
          f"no region added on {b!r} after import ({n0} -> {n1}, regions={regs_after})")


@case("import_audio_files", order=14, requires=("tone", "tracks"), destructive=True)
def c_import_files(ctx: Ctx) -> None:
    b = ctx.track_b
    tone = ctx.fixtures["tone_b"]
    n0 = obs.region_count(b)
    dry = ctx.call("import_audio_files", paths=[tone], track_name=b, bar=1, confirm=False)
    check(dry.get("dry_run") is True, "confirm=False was not a dry run")
    check(obs.region_count(b) == n0, "dry run imported audio")
    res = ctx.call("import_audio_files", paths=[tone], track_name=b, bar=13, confirm=True, sample_rate_mismatch="convert")
    time.sleep(0.6)
    regs_after = obs.lane_regions().get(b) or []
    n1 = len(regs_after)
    ctx.note("import_files", {"result": res, "before": n0, "after": n1, "regions": regs_after})
    check(bool(res.get("ok")) and (n1 > n0 or res.get("imported_count", 0) >= 1),
          f"import_audio_files did not import onto {b!r}: {res}")


def _audio_files(d: Path) -> list[Path]:
    return sorted(p for p in d.rglob("*") if p.suffix.lower() in AUDIO_EXTS) if d.is_dir() else []


def _assert_audio(ctx: Ctx, files: list[Path], min_dur: float = 0.5) -> None:
    check(files, "no audio files produced")
    stats = [audio_stats(f) for f in files]
    ctx.note("audio", stats)
    good = [s for s in stats if s.get("readable")]
    if not good:
        check(all(s["bytes"] > 1000 for s in stats), "produced files are empty")
        return
    check(any(s.get("duration_s", 0) >= min_dur for s in good), f"all files shorter than {min_dur}s: {good}")
    check(any(not s.get("silent") for s in good), "all produced files are silent")


@case("export_all_tracks", order=75, requires=("region",), destructive=True, timeout_s=300)
def c_export(ctx: Ctx) -> None:
    out = ctx.path("export_all")
    dry = ctx.call("export_all_tracks", output_dir=str(out), start_bar=1, end_bar=4, confirm=False)
    check(dry.get("dry_run") is True, "confirm=False was not a dry run")
    check(not _audio_files(out), "dry run exported files")
    res = ctx.call("export_all_tracks", output_dir=str(out), start_bar=1, end_bar=4, confirm=True)
    ctx.note("export", res)
    _assert_audio(ctx, _audio_files(out))


@case("bounce_section", order=76, requires=("region",), timeout_s=300)
def c_bounce(ctx: Ctx) -> None:
    out = ctx.path("bounce", "lsmv_bounce.wav")
    res = ctx.call("bounce_section", start_bar=1, end_bar=4, output_path=str(out))
    ctx.note("bounce", res)
    files = _audio_files(out.parent)
    _assert_audio(ctx, files)


@case("batch_bounce", order=77, requires=("region",), timeout_s=600)
def c_batch(ctx: Ctx) -> None:
    out = ctx.path("batch")
    res = ctx.call("batch_bounce", tunes=[{"name": "LSMV One", "start_bar": 1, "end_bar": 3},
                                          {"name": "LSMV Two", "start_bar": 3, "end_bar": 5}],
                   output_dir=str(out), format="wav", analyze=True)
    ctx.note("batch", res)
    files = [f for f in _audio_files(out) if f.suffix.lower() == ".wav"]
    check(len(files) >= 2, f"expected 2 bounced files, found {[f.name for f in files]}")
    _assert_audio(ctx, files)


# ---------------------------------------------------------------- automation
@case("get_automation_mode", order=47, requires=("tracks",))
def c_get_auto(ctx: Ctx) -> None:
    res = ctx.call("get_automation_mode", track_name=ctx.track_a)
    txt = str(res).lower()
    ctx.note("mode", res)
    check(any(m in txt for m in ("read", "off", "touch", "latch", "write", "trim")), f"no automation mode reported: {res}")


@case("set_automation_mode", order=48, requires=("tracks",))
def c_set_auto(ctx: Ctx) -> None:
    a = ctx.track_a
    orig = str(ctx.call("get_automation_mode", track_name=a).get("mode") or "Read")
    try:
        for mode in ("Touch", "Read"):
            ctx.call("set_automation_mode", track_name=a, mode=mode)
            time.sleep(0.4)
            got = str(ctx.call("get_automation_mode", track_name=a).get("mode") or "")
            strip = obs.mixer_strip(a) or {}
            ctx.note(f"mode_{mode}", {"got": got, "strip": strip.get("automation")})
            check(mode.lower() in got.lower() or mode.lower() in str(strip.get("automation", "")).lower(),
                  f"automation mode read-back {got!r} != {mode}")
    finally:
        try:
            ctx.call("set_automation_mode", track_name=a, mode=orig if orig.lower() in ("read", "off", "touch", "latch") else "Read")
        except Exception:
            pass
    err = ctx.call_expect_error("set_automation_mode", track_name="Master", mode="Read")
    check(err, "set_automation_mode did not reject Master")


@case("write_fader_ride", order=70, requires=("tracks",), timeout_s=30.0)
def c_fader_ride(ctx: Ctx) -> None:
    a = ctx.track_a
    u0 = obs.undo_status()
    res = ctx.call("write_fader_ride", track_name=a, start_bar=1, end_bar=3,
                   points=[{"bar": 1, "db": -6.0}, {"bar": 3, "db": 0.0}])
    u = obs.undo_status()
    ctx.note("ride", {"result": res, "undo_before": u0, "undo": u})
    check(isinstance(res, dict) and res.get("ok") is not False and not res.get("error"), f"fader ride failed: {res}")
    check((res.get("outcome") or {}).get("status") != "failed", f"fader ride outcome failed: {res}")
    check((res.get("updates_sent") or 0) > 0, f"fader ride sent 0 updates: {res}")
    check(res.get("restore_verified") is True, f"fader ride did not restore Read mode: {res}")
    ut = str(u.get("undo_title") or "").lower()
    check(u.get("can_undo") and ("automation" in ut or u.get("undo_title") != u0.get("undo_title")),
          f"no automation write recorded in undo history: {u0} -> {u}")
    try:
        ctx.call("set_automation_mode", track_name=a, mode="Read")
    except Exception:
        pass


# ---------------------------------------------------------------- polarity
@case("set_polarity", order=49, requires=("tracks",))
def c_polarity(ctx: Ctx) -> None:
    a = ctx.track_a
    try:
        res = ctx.call("set_polarity", track=a, inverted=True)
        time.sleep(0.4)
        plugs = _plugins(a)
        ctx.note("inverted", {"result": res, "plugins": plugs})
        check(any("gain" in p.lower() for p in plugs), f"stock Gain not inserted for polarity: {plugs}")
        check(res.get("verified") is not False, f"polarity not verified: {res}")
        res2 = ctx.call("set_polarity", track=a, inverted=False, remove_if_neutral=True)
        time.sleep(0.4)
        ctx.note("restored", {"result": res2, "plugins": _plugins(a)})
        check(res2.get("verified") is not False, f"polarity restore not verified: {res2}")
    finally:
        _remove_named(ctx, a, "Gain")
        try:
            ctx.call("close_plugin_windows")
        except Exception:
            pass


@case("toggle_mono_out", order=80, timeout_s=25.0)
def c_mono_out(ctx: Ctx) -> None:
    target = next((s["name"] for s in obs.mixer_strips() if s["name"].lower() in ("stereo out", "output 1-2")), None)
    before = obs.track_plugins(target) if target else []
    try:
        res = ctx.call("toggle_mono_out", enabled=True)
        time.sleep(0.4)
        after = obs.track_plugins(target) if target else []
        ctx.note("mono_on", {"result": res, "before": before, "after": after})
        check(res.get("verified") is not False, f"mono out not verified: {res}")
        if target:
            check(any("gain" in p.lower() for p in after), f"Gain not present on {target}: {after}")
    finally:
        ctx.call("toggle_mono_out", enabled=False, remove_when_off=not any("gain" in p.lower() for p in before))
        try:
            ctx.call("close_plugin_windows")
        except Exception:
            pass


# ---------------------------------------------------------------- templates / organize
TPL = "LSMV Verify Template"
TPL2 = "LSMV Verify Mix Template"


def _tpl_path(name: str) -> Path:
    return Path("~/Music/Audio Music Apps/Project Templates").expanduser() / f"{name}.logicx"


def _cleanup_tpl(name: str) -> None:
    p = _tpl_path(name)
    if p.exists():
        shutil.rmtree(p, ignore_errors=True)


def _save_scratch(ctx: Ctx) -> None:
    st = obs.open_project_state()
    check("_lsm_verify_scratch" in (str(st.get("project_path")) + str(st.get("title"))), "not on scratch")
    ctx.call("save_project", sync_template=False)


@case("create_template_from_project", order=85, requires=("region",), destructive=True, timeout_s=300)
def c_template(ctx: Ctx) -> None:
    _cleanup_tpl(TPL)
    _save_scratch(ctx)
    try:
        dry = ctx.call("create_template_from_project", template_name=TPL, source_project_path=str(ctx.scratch), confirm=False)
        check(dry.get("dry_run") is True, "confirm=False was not a dry run")
        check(not _tpl_path(TPL).exists(), "dry run created a template")
        res = ctx.call("create_template_from_project", template_name=TPL, source_project_path=str(ctx.scratch),
                       confirm=True, allow_unsaved_changes=True, reopen_source=True)
        time.sleep(1.0)
        ctx.note("template", res)
        tp = _tpl_path(TPL)
        check(tp.exists(), f"template not created at {tp}")
        meta = obs.project_metadata(tp)
        check(meta, "template has no MetaData.plist")
        st = obs.open_project_state()
        if not st.get("open"):
            from ..save import open_project
            open_project(str(ctx.scratch), timeout_s=40)
            st = obs.open_project_state()
        check("_lsm_verify_scratch" in (str(st.get("project_path")) + str(st.get("title"))),
              f"scratch not reopened after template creation: {st}")
        check(obs.region_count() > 0, "regions disappeared from the scratch project (source was modified)")
    finally:
        _cleanup_tpl(TPL)


@case("organize_session", order=64, requires=("tracks",), destructive=True, timeout_s=300)
def c_organize(ctx: Ctx) -> None:
    names0 = obs.track_names()
    dry = ctx.call("organize_session", confirm=False)
    check(dry.get("dry_run") is True and isinstance(dry.get("plan"), dict), f"confirm=False was not a dry-run plan: {dry}")
    check(obs.track_names() == names0, "dry run changed tracks")
    res = ctx.call("organize_session", confirm=True)
    ctx.note("organize", res)
    check(res.get("dry_run") is False and isinstance(res.get("results"), dict), f"confirm=True did not apply: {res}")
    errors = [x for v in res["results"].values() for x in v if isinstance(x, dict) and x.get("error")]
    check(not errors, f"organize_session reported errors: {errors}")
    plan = res.get("plan") or {}
    for c in plan.get("colors", []):
        if c.get("action") == "change" and str(c.get("color", "")).lower() == "red":
            raise AssertionError("organize_session planned red")
    names1 = obs.track_names()
    check(set(names0) <= set(names1) or len(names1) >= len(names0) - 0, f"tracks lost: {names0} -> {names1}")


@case("mix_to_template", order=86, requires=("region",), destructive=True, timeout_s=400)
def c_mix_tpl(ctx: Ctx) -> None:
    _cleanup_tpl(TPL2)
    _save_scratch(ctx)
    try:
        dry = ctx.call("mix_to_template", template_name=TPL2, confirm_organize=False, confirm_template=False,
                       source_project_path=str(ctx.scratch))
        check(not _tpl_path(TPL2).exists(), "plan-only call created a template")
        check(isinstance(dry.get("workflow"), list), "workflow missing")
        res = ctx.call("mix_to_template", template_name=TPL2, confirm_organize=False, confirm_template=True,
                       source_project_path=str(ctx.scratch), overwrite=True, allow_unsaved_changes=True)
        time.sleep(1.0)
        ctx.note("mix_to_template", res)
        check(_tpl_path(TPL2).exists(), "confirm_template=True did not create the template")
        st = obs.open_project_state()
        if not st.get("open"):
            from ..save import open_project
            open_project(str(ctx.scratch), timeout_s=40)
    finally:
        _cleanup_tpl(TPL2)


# ---------------------------------------------------------------- track mapping
@case("track_mapping", order=78, requires=("region",), timeout_s=300)
def c_mapping(ctx: Ctx) -> None:
    _save_scratch(ctx)
    res = ctx.call("track_mapping", project_path=str(ctx.scratch), min_active_sec=1.0, create_markers=False)
    ctx.note("mapping", res)
    check(isinstance(res, dict), "not a dict")
    takes = res.get("takes") or res.get("tunes") or res.get("mappings")
    check(takes is None or isinstance(takes, list), "takes is not a list")
    check(str(ctx.scratch) in str(res.get("project_path", ctx.scratch)), "mapping read a different project")
    before = len(obs.markers())
    res2 = ctx.call("track_mapping", project_path=str(ctx.scratch), min_active_sec=1.0, create_markers=True)
    after = obs.markers()
    ctx.note("mapping_markers", {"result": res2, "before": before, "after": after})
    check(len(after) >= before, "marker count dropped")


@case("detect_tunes", order=78, requires=("region",), timeout_s=300)
def c_detect(ctx: Ctx) -> None:
    _save_scratch(ctx)
    res = ctx.call("detect_tunes", project_path=str(ctx.scratch), min_tune_sec=1.0, min_silence_sec=2.0)
    ctx.note("detect", res)
    check(isinstance(res, dict), "not a dict")
    tunes = res.get("tunes")
    check(isinstance(tunes, list), f"tunes list missing: {list(res)}")
    for t in tunes:
        check(isinstance(t, dict), "tune entry not a dict")
