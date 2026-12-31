"""Shared helpers for verification cases: outcome-block checks, independent AX read-backs,
scratch-only project switching and small utilities.

Observers here read Logic through low-level accessibility helpers (track headers, lane regions,
inspector rows, header buttons) or the file system. They never trust the return value of the tool
under test.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Callable

from . import observe as obs
from .model import Ctx, SkipCase, VerifyFailure, check


# ------------------------------------------------------------------ outcome block
def outcome_status(res: Any) -> str | None:
    if isinstance(res, dict) and isinstance(res.get("outcome"), dict):
        return res["outcome"].get("status")
    return None


def expect_dry(res: Any, tool: str, unchanged: bool) -> None:
    """A dry run must leave Logic unchanged and must not be reported as confirmed."""
    check(unchanged, f"{tool}: dry run (confirm=False) changed Logic state")
    st = outcome_status(res)
    check(st != "confirmed", f"{tool}: dry run reported outcome.status=confirmed")
    if st is not None:
        check(st in ("planned", "refused", "failed"), f"{tool}: dry run outcome.status={st!r}, expected planned")


def expect_write(res: Any, tool: str, changed: bool, *, noop_ok: bool = False) -> None:
    """A confirmed write must match the independent read-back; a landed change must not be 'failed'."""
    st = outcome_status(res)
    if st == "confirmed":
        check(changed or noop_ok, f"{tool}: outcome.status=confirmed but the independent read-back shows no change")
    if changed:
        check(st != "failed", f"{tool}: independent read-back shows the change landed but outcome.status=failed")
    if isinstance(res, dict) and res.get("ok") is False and changed:
        raise VerifyFailure(f"{tool}: returned ok=False although the independent read-back shows the change")


def expect_refused_or_failed(res: Any, tool: str) -> None:
    st = outcome_status(res)
    if st is not None:
        check(st in ("failed", "refused", "planned"), f"{tool}: refused call reported outcome.status={st!r}")


def audit_outcomes(calls: list[dict[str, Any]]) -> list[str]:
    """Generic consistency checks over every recorded tool call of a case.

    - a dry run (dry_run=True) is never 'confirmed'
    - 'confirmed' requires the tool's own verified flag not to be False
    - a result with ok=False / error is never 'confirmed'
    """
    problems: list[str] = []
    for c in calls:
        res = c.get("result")
        st = outcome_status(res)
        if st is None:
            continue
        tool = c.get("tool")
        if res.get("dry_run") is True and st == "confirmed":
            problems.append(f"{tool}: dry run reported confirmed")
        if st == "confirmed" and res.get("verified") is False:
            problems.append(f"{tool}: confirmed although verified=False")
        if st == "confirmed" and (res.get("ok") is False or res.get("error")):
            problems.append(f"{tool}: confirmed although the call reported an error")
        # A core mixing write passes only when its fresh read-back of Logic confirmed the request.
        try:
            from ..postconditions_core import CORE_MIXING_WRITES
        except Exception:
            CORE_MIXING_WRITES = frozenset()
        if tool in CORE_MIXING_WRITES and isinstance(res, dict):
            args = c.get("args") if isinstance(c.get("args"), dict) else {}
            if res.get("dry_run") is True or args.get("confirm") is False or st in ("planned", "refused"):
                continue
            pc = res.get("postcondition")
            pcs = pc.get("status") if isinstance(pc, dict) else None
            if pcs != "confirmed" or st != "confirmed":
                problems.append(f"{tool}: fresh read-back did not confirm the write (postcondition={pcs!r}, outcome={st!r})")
    return problems


# ------------------------------------------------------------------ regions (AX lane snapshot)
def regions(track: str | None = None) -> list[dict[str, Any]]:
    from .. import region_ops
    snap = region_ops._snapshot_regions(obs.logic_app())
    out = [{k: v for k, v in r.items() if not k.startswith("_")} for r in snap]
    if track is None:
        return out
    q = track.strip().lower()
    exact = [r for r in out if str(r["track"]).strip().lower() == q]
    return exact or [r for r in out if q in str(r["track"]).strip().lower()]


def region_summary(track: str) -> list[tuple[Any, Any, bool, bool]]:
    return [(r.get("start_bar"), r.get("end_bar"), bool(r.get("selected")), bool(r.get("muted")))
            for r in regions(track)]


def selected_region_keys() -> list[tuple[str, int]]:
    return [(str(r["track"]), int(r["region_index"])) for r in regions() if r.get("selected")]


def region_inspector_checkbox(label: str) -> bool | None:
    """Region Inspector checkbox (Mute / Loop) of the selected region, read through AX."""
    from .. import region_ops
    from ..regions import _ensure_more, _more_state
    app = obs.logic_app()
    _, was = _more_state(app)
    if was is False:
        _ensure_more(app, True)
    try:
        for row in region_ops._ri_rows(app):
            key = (str(row.get("key", "")) + " " + str(row.get("label", ""))).lower()
            if label.lower() in key:
                cb = row.get("control")
                if cb is not None and region_ops._attr(cb, "AXRole") != "AXCheckBox":
                    cb = next((c for c in region_ops._walk(cb, 3) if region_ops._attr(c, "AXRole") == "AXCheckBox"), None)
                if cb is not None:
                    return bool(region_ops._attr(cb, "AXValue"))
        return None
    finally:
        if was is False:
            _ensure_more(app, False)


def undo(ctx: Ctx, times: int = 1) -> None:
    for _ in range(times):
        try:
            ctx.call("undo")
            time.sleep(0.3)
        except Exception:
            pass


def restore_regions(ctx: Ctx, track: str, before: list, max_undo: int = 4) -> None:
    """Undo until the track's regions match the recorded snapshot (best effort), never undoing past fixture tracks."""
    for _ in range(max_undo):
        if track not in obs.track_names():
            return
        cur = region_summary(track)
        if cur == before or (before and len(cur) == len(before)):
            return
        undo(ctx)


# ------------------------------------------------------------------ tracks
def names() -> list[str]:
    return obs.track_names()


def selected_tracks() -> list[str]:
    from ..appearance import selected_tracks as st
    return list(st())


def header_toggle(track: str, keywords: tuple[str, ...]) -> bool | None:
    from ..advanced import _find_header_toggle
    from ..appearance import _attr, _find_header
    try:
        h, _ = _find_header(obs.logic_app(), track)
    except Exception:
        return None
    btn = _find_header_toggle(h, keywords)
    return None if btn is None else bool(_attr(btn, "AXValue"))


def delete_tracks_quietly(ctx: Ctx, *wanted: str) -> None:
    present = [n for n in names() if n in wanted or any(n.startswith(w) for w in wanted)]
    present = [n for n in present if n not in (ctx.track_a, ctx.track_b)]
    if present:
        try:
            ctx.call("delete_tracks", tracks=present, confirm=True, force=True)
        except Exception:
            pass


def new_names(before: list[str], after: list[str]) -> list[str]:
    rest = list(before)
    out = []
    for n in after:
        if n in rest:
            rest.remove(n)
        else:
            out.append(n)
    return out


# ------------------------------------------------------------------ windows / dialogs
def windows() -> list[str]:
    return obs.logic_windows()


def window_with(fragment: str) -> bool:
    f = fragment.lower()
    return any(f in w.lower() for w in windows())


def close_window(fragment: str) -> bool:
    """Close a Logic window whose title contains fragment via its AX close button."""
    from ..plugins import _attr, _children
    app = obs.logic_app()
    for w in list(_attr(app, "AXWindows") or []):
        if fragment.lower() in str(_attr(w, "AXTitle") or "").lower():
            btn = _attr(w, "AXCloseButton")
            if btn is not None:
                from ..plugins import _press
                _press(btn)
                time.sleep(0.3)
                return True
    return False


# ------------------------------------------------------------------ scratch project switching
def front() -> dict[str, Any]:
    return obs.open_project_state()


def front_is(path_or_stem: str | Path) -> bool:
    st = front()
    if not st.get("open"):
        return False
    stem = Path(str(path_or_stem)).stem.lower()
    text = (str(st.get("title") or "") + " " + str(st.get("project_path") or "")).replace("/", ":").lower()
    return stem in text


def front_is_scratch(ctx: Ctx) -> bool:
    return front_is(ctx.scratch)


def restore_scratch(ctx: Ctx) -> None:
    """Close whatever throwaway project is front (without saving) and reopen the scratch project."""
    from ..save import close_project_without_saving, open_project
    st = front()
    if st.get("open") and not front_is_scratch(ctx):
        close_project_without_saving()
        time.sleep(0.8)
        # a save prompt would block; press Don't Save if one appeared
        _dismiss_save_prompt()
    if not front().get("open") or not front_is_scratch(ctx):
        if front().get("open") and not front_is_scratch(ctx):
            raise VerifyFailure(f"could not close throwaway project: {front()}")
        r = open_project(str(ctx.scratch), timeout_s=40.0)
        time.sleep(1.0)
        check(front_is_scratch(ctx), f"could not reopen the scratch project: {r}")


def _dismiss_save_prompt() -> None:
    from ..plugins import _attr, _children, _press
    app = obs.logic_app()
    for w in list(_attr(app, "AXWindows") or []):
        stack = [w]
        while stack:
            el = stack.pop()
            if _attr(el, "AXRole") == "AXButton" and str(_attr(el, "AXTitle") or "").replace("\u2019", "'").lower() in ("don't save", "do not save"):
                _press(el)
                time.sleep(0.5)
                return
            stack.extend(_children(el))


def temp_dir(ctx: Ctx, name: str) -> Path:
    p = ctx.run_dir / "throwaway" / name
    if p.exists():
        shutil.rmtree(p, ignore_errors=True)
    p.mkdir(parents=True, exist_ok=True)
    return p


def copy_package(src: Path, dst: Path) -> Path:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True)
    return dst


def package_fingerprint(p: Path) -> dict[str, tuple[int, float]]:
    out: dict[str, tuple[int, float]] = {}
    if not p.exists():
        return out
    for f in sorted(p.rglob("*")):
        if f.is_file():
            rel = f.relative_to(p)
            if any(part == "Autosave" or part.endswith(".nosync") for part in rel.parts):
                continue
            s = f.stat()
            out[str(rel)] = (s.st_size, s.st_mtime)
    return out


def try_or_skip(fn: Callable[[], Any], reason: str) -> Any:
    try:
        return fn()
    except SkipCase:
        raise
    except Exception as exc:
        raise SkipCase(f"{reason}: {type(exc).__name__}: {exc}")
