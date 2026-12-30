"""Verification cases: project-file tools (project_files.py).

Every confirmed project operation runs only on throwaway copies under the run's temp folder and
restores the scratch project afterwards. User templates are never modified: templates used here are
copies of the scratch project.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import cases_support as cs
from . import observe as obs
from .cases_core import case
from .model import Ctx, SkipCase, check

ORDER = 91


def _sample_rate_ui() -> int | None:
    from .. import project_files as pf
    b = pf._backend()
    win = pf._open_settings(b, "Audio")
    if win is None:
        return None
    try:
        for p in pf._read_settings_pane(b, win)["popups"]:
            v = pf.norm(p["value"])
            if "hz" in v or "sample" in p["label"]:
                try:
                    return pf.parse_sample_rate(v)
                except Exception:
                    return None
        return None
    finally:
        pf._close_window(b, win)


def _saved_copy(ctx: Ctx, folder: Path, name: str) -> Path:
    """Save a copy of the scratch project to a throwaway path (scratch stays open)."""
    dest = folder / f"{name}.logicx"
    ctx.call("save_copy_as", path=str(dest), confirm=True)
    time.sleep(0.5)
    check(dest.exists(), f"could not create throwaway copy {dest}")
    check(cs.front_is_scratch(ctx), "scratch is no longer front after save_copy_as")
    return dest


@case("save_copy_as", order=ORDER, destructive=True)
def c_save_copy(ctx: Ctx) -> None:
    d = cs.temp_dir(ctx, "save_copy")
    dest = d / "LSMV Copy.logicx"
    before = obs.project_data_mtime(ctx.scratch)
    dry = ctx.call("save_copy_as", path=str(dest), confirm=False)
    cs.expect_dry(dry, "save_copy_as", not dest.exists() and cs.front_is_scratch(ctx))
    res = ctx.call("save_copy_as", path=str(dest), confirm=True)
    time.sleep(0.5)
    ctx.note("copy", {"exists": dest.exists(), "front": cs.front()})
    cs.expect_write(res, "save_copy_as", dest.exists())
    check(dest.exists() and (dest / "Alternatives").is_dir(), f"copy package not written at {dest}")
    check(cs.front_is_scratch(ctx), "save_copy_as changed the open project")
    check(obs.project_data_mtime(ctx.scratch) == before, "save_copy_as modified the scratch project file")


@case("save_project_as", order=ORDER + 1, destructive=True)
def c_save_as(ctx: Ctx) -> None:
    d = cs.temp_dir(ctx, "save_as")
    dest = d / "LSMV SaveAs.logicx"
    scratch_before = cs.package_fingerprint(ctx.scratch)
    try:
        dry = ctx.call("save_project_as", path=str(dest), confirm=False)
        cs.expect_dry(dry, "save_project_as", not dest.exists() and cs.front_is_scratch(ctx))
        res = ctx.call("save_project_as", path=str(dest), confirm=True)
        time.sleep(0.8)
        st = cs.front()
        ctx.note("save_as", {"exists": dest.exists(), "front": st})
        switched = dest.exists() and cs.front_is(dest)
        cs.expect_write(res, "save_project_as", switched)
        check(dest.exists(), f"Save As did not write {dest}")
        check(switched, f"open project did not become the Save As destination: {st}")
        check(cs.package_fingerprint(ctx.scratch) == scratch_before, "Save As modified the original scratch package")
    finally:
        cs.restore_scratch(ctx)


@case("new_empty_project", order=ORDER + 2, destructive=True)
def c_new_empty(ctx: Ctx) -> None:
    try:
        dry = ctx.call("new_empty_project", confirm=False)
        cs.expect_dry(dry, "new_empty_project", cs.front_is_scratch(ctx))
        res = ctx.call("new_empty_project", confirm=True, close_current_without_saving=True)
        time.sleep(1.0)
        st = cs.front()
        ctx.note("new_empty", st)
        fresh = bool(st.get("open")) and not cs.front_is_scratch(ctx)
        cs.expect_write(res, "new_empty_project", fresh)
        check(fresh, f"no new project became front: {st}")
        check(len(cs.names()) >= 1, "new empty project shows no tracks")
    finally:
        cs.restore_scratch(ctx)


@case("new_from_template", order=ORDER + 3, destructive=True)
def c_new_from_template(ctx: Ctx) -> None:
    d = cs.temp_dir(ctx, "from_template")
    tpl = cs.copy_package(ctx.scratch, d / "LSMV Template Copy.logicx")
    tpl_before = cs.package_fingerprint(tpl)
    dest = d / "LSMV From Template.logicx"
    try:
        dry = ctx.call("new_from_template", template=str(tpl), destination_path=str(dest), confirm=False)
        cs.expect_dry(dry, "new_from_template", not dest.exists() and cs.front_is_scratch(ctx))
        res = ctx.call("new_from_template", template=str(tpl), destination_path=str(dest), confirm=True,
                       close_current_without_saving=True)
        time.sleep(1.0)
        st = cs.front()
        ctx.note("new_from_template", {"exists": dest.exists(), "front": st})
        ok = dest.exists() and cs.front_is(dest)
        cs.expect_write(res, "new_from_template", ok)
        check(dest.exists(), "template copy was not created at destination")
        check(ok, f"new project from template is not front: {st}")
        check(cs.package_fingerprint(tpl) == tpl_before, "the template copy was modified")
    finally:
        cs.restore_scratch(ctx)


@case("list_recent_projects", order=ORDER)
def c_recent(ctx: Ctx) -> None:
    from .. import project_files as pf
    res = ctx.call("list_recent_projects")
    items = res.get("recent_projects")
    check(isinstance(items, list), f"bad result {res}")
    b = pf._backend()
    ind = [i for i in pf._submenu_titles(b, ["File", "Open Recent"]) if pf.norm(i) != "clear menu"]
    ctx.note("recent", {"tool": items, "menu": ind})
    check(list(items) == list(ind), "recent list differs from an independent read of File > Open Recent")


@case("open_recent_project", order=ORDER + 3, destructive=True)
def c_open_recent(ctx: Ctx) -> None:
    d = cs.temp_dir(ctx, "open_recent")
    name = "LSMV Recent"
    try:
        _saved_copy(ctx, d, name)
        recent = ctx.call("list_recent_projects").get("recent_projects") or []
        if not any(name.lower() in str(r).lower() for r in recent):
            raise SkipCase(f"{name!r} did not appear in File > Open Recent: {recent}")
        dry = ctx.call("open_recent_project", name_or_index=name, confirm=False)
        cs.expect_dry(dry, "open_recent_project", cs.front_is_scratch(ctx))
        res = ctx.call("open_recent_project", name_or_index=name, confirm=True, close_current_without_saving=True)
        time.sleep(1.0)
        st = cs.front()
        ctx.note("open_recent", st)
        ok = cs.front_is(name)
        cs.expect_write(res, "open_recent_project", ok)
        check(ok, f"recent project {name!r} is not front: {st}")
    finally:
        cs.restore_scratch(ctx)


@case("close_project", order=ORDER + 2, destructive=True)
def c_close(ctx: Ctx) -> None:
    try:
        dry = ctx.call("close_project", confirm=False)
        cs.expect_dry(dry, "close_project", cs.front_is_scratch(ctx))
        res = ctx.call("close_project", confirm=True, discard_unsaved=True)
        time.sleep(0.8)
        cs._dismiss_save_prompt()
        closed = not cs.front().get("open")
        ctx.note("closed", cs.front())
        cs.expect_write(res, "close_project", closed)
        check(closed, f"scratch still open after close_project: {cs.front()}")
    finally:
        cs.restore_scratch(ctx)


@case("get_project_settings", order=20)
def c_settings(ctx: Ctx) -> None:
    res = ctx.call("get_project_settings")
    ind = _sample_rate_ui()
    meta = obs.project_metadata(ctx.scratch)
    ctx.note("settings", {"tool": res.get("sample_rate"), "ui": ind, "saved": meta.get("SampleRate")})
    check(isinstance(res, dict), "not a dict")
    if ind is not None and res.get("sample_rate") is not None:
        check(int(res["sample_rate"]) == int(ind), f"sample rate {res.get('sample_rate')} != settings UI {ind}")
    check(not cs.window_with("settings"), "a settings window was left open")


@case("set_project_sample_rate", order=ORDER, destructive=True)
def c_set_rate(ctx: Ctx) -> None:
    orig = _sample_rate_ui()
    if orig is None:
        raise SkipCase("could not read the project sample rate from Project Settings > Audio")
    target = 44100 if orig != 44100 else 48000
    try:
        dry = ctx.call("set_project_sample_rate", sample_rate=target, confirm=False)
        cs.expect_dry(dry, "set_project_sample_rate", _sample_rate_ui() == orig)
        res = ctx.call("set_project_sample_rate", sample_rate=target, confirm=True)
        got = _sample_rate_ui()
        ctx.note("rate", {"orig": orig, "target": target, "got": got})
        cs.expect_write(res, "set_project_sample_rate", got == target)
        check(got == target, f"settings UI shows {got}, expected {target}")
    finally:
        ctx.call("set_project_sample_rate", sample_rate=orig, confirm=True)
        check(_sample_rate_ui() == orig, "sample rate not restored")
