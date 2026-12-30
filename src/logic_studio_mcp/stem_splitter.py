"""Stem Splitter for one audio region. Not yet live-verified."""
from __future__ import annotations

import time
from typing import Any

from . import popup_menu as pm
from . import project_ui as ui

STEMS = ("Vocals", "Drums", "Bass", "Guitar", "Piano", "Other")


def normalize_stems(stems: list[str]) -> list[str]:
    if not isinstance(stems, list) or not stems:
        raise ValueError(f"stems must be a non-empty list chosen from {list(STEMS)}")
    out: list[str] = []
    for s in stems:
        n = ui.choice(s, STEMS, "stem")
        if n in out:
            raise ValueError(f"Duplicate stem {n!r}")
        out.append(n)
    return [s for s in STEMS if s in out]


def plan_stem_checks(available: dict[str, bool], stems: list[str], submix: bool | None = None) -> dict[str, bool]:
    wanted = normalize_stems(stems)
    missing = [s for s in wanted if s not in available]
    if missing:
        raise RuntimeError(f"Stem Splitter does not expose these stems: {missing}. Guitar and Piano require a supporting Logic version.")
    plan = {s: s in wanted for s in STEMS if s in available}
    if submix is not None:
        ui.require_bool(submix, "submix")
        if "Submix" not in available:
            raise RuntimeError("Stem Splitter does not expose the Submix checkbox")
        plan["Submix"] = submix
    return plan


def _dialog(b: Any) -> Any | None:
    for w in b.windows():
        if "stem splitter" in ui.norm(b.title(w)) and " - tracks" not in ui.norm(b.title(w)):
            return w
        for ch in b.children(w):
            if b.role(ch) == "AXSheet" and ui.find_control(b, ch, ("Apply",), roles=("AXButton",)) is not None:
                if ui.find_control(b, ch, ("Submix",), roles=("AXCheckBox",)) is not None:
                    return ch
    for d in ui.dialogs(b):
        nodes = ui.walk(b, d, depth=8, budget=1000)
        if ui.find_control(b, nodes, ("Submix",), roles=("AXCheckBox",)) is not None and ui.find_control(
                b, nodes, ("Vocals",), roles=("AXCheckBox",)) is not None:
            return d
    return None


def _checks(b: Any, d: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for n in ui.walk(b, d, depth=10, budget=1500):
        if b.role(n) != "AXCheckBox":
            continue
        ls = ui.labels(b, n)
        for s in (*STEMS, "Submix"):
            if ui.norm(s) in ls:
                if s in out:
                    raise RuntimeError(f"Stem Splitter shows more than one {s!r} checkbox")
                out[s] = n
    return out


def _read_checks(b: Any, d: Any) -> dict[str, bool]:
    out = {}
    for s, c in _checks(b, d).items():
        v = ui.bool_value(b.attr(c, "AXValue"))
        if v is None:
            raise RuntimeError(f"Could not read Stem Splitter checkbox {s!r}")
        out[s] = v
    return out


def _cancel(b: Any, d: Any) -> None:
    c = ui.find_control(b, d, ("Cancel",), roles=("AXButton",))
    if c is not None:
        b.perform(c, "AXPress")
    else:
        ui.close_aux_window(b, d)


def _headers(b: Any) -> list[str]:
    from .appearance import _header_names
    return list(_header_names(b.app))


def split_stems(stems: list[str], track_name: str | None = None, region_index: int | None = None,
                submix: bool | None = None, timeout_seconds: float = 300, confirm: bool = False) -> dict[str, Any]:
    """Run Stem Splitter on one audio region. stems: Vocals, Drums, Bass, Other, and Guitar/Piano in Logic 11.2. Uses the single selected region unless track_name and zero-based region_index are given. Creates a summing stack and mutes the original region. Dry run unless confirm=True."""
    from . import regions
    ui.require_bool(confirm, "confirm")
    wanted = normalize_stems(stems)
    timeout = ui.number(timeout_seconds, "timeout_seconds", 1, 1800)
    if submix is not None:
        ui.require_bool(submix, "submix")
    if (track_name is None) != (region_index is None):
        raise ValueError("Pass both track_name and region_index, or neither to use the selected region")
    if track_name is not None:
        ui.reject_master(track_name)
    b = ui.connect()
    if track_name is not None:
        lanes = [(n, la) for n, la in regions._track_lanes(b.app) if ui.norm(n) == ui.norm(track_name)]
        if len(lanes) != 1:
            raise ValueError(f"Expected one track lane named {track_name!r}")
        name, lane = lanes[0]
        regs = regions._lane_regions(lane)
        idx = ui.integer(region_index, "region_index", 0, 100000)
        if idx >= len(regs):
            raise IndexError(f"region_index {idx} out of range; {name!r} has {len(regs)} regions")
        target = (name, idx, str(b.attr(regs[idx], "AXDescription") or ""))
    else:
        sel = regions._selected_regions(b.app)
        if len(sel) != 1:
            raise RuntimeError(f"Select exactly one audio region or pass track_name and region_index (found {len(sel)})")
        target = sel[0]
        ui.reject_master(target[0])
        name, idx = target[0], target[1]
    plan = {"track": name, "region_index": idx, "region": target[2], "stems": wanted,
            "remaining_stems": [s for s in STEMS if s not in wanted], "submix": submix,
            "effect": "Creates a summing stack with the extracted stems and mutes the original region"}
    if not confirm:
        return ui.preview("split_stems", plan)
    if _dialog(b) is not None:
        raise RuntimeError("A Stem Splitter window is already open")
    selected = regions.select_region(name, idx)
    if not selected.get("verified") or ui.norm(selected.get("track")) != ui.norm(name):
        raise RuntimeError("Could not verify the target region selection")
    lane = next(la for n, la in regions._track_lanes(b.app) if ui.norm(n) == ui.norm(name))
    region = regions._lane_regions(lane)[idx]
    before = _headers(b)

    route = None
    for p in (["Functions", "Stem Splitter"], ["Functions", "Processing", "Stem Splitter"],
              ["Edit", "Processing", "Stem Splitter"], ["Mix", "Stem Splitter"]):
        st = ui.menu_state(b, [p])
        if st and st["enabled"]:
            route = ui.press_menu(b, [p])
            break
    if route is None:
        route = ui.press_context(b, region, [["Processing", "Stem Splitter"], ["Stem Splitter"]])
    d = ui.wait_for(b, lambda: _dialog(b), 4.0)
    if d is None:
        raise RuntimeError("Stem Splitter window did not open")
    try:
        checks = plan_stem_checks(_read_checks(b, d), wanted, submix)
        # Enable requested stems before disabling others, so at least one stem stays selected.
        for wanted_state in (True, False):
            for s, v in checks.items():
                if v != wanted_state:
                    continue
                now = _read_checks(b, d)
                if now.get(s) != v:
                    ui.press(b, _checks(b, d)[s])
        now = _read_checks(b, d)
        bad = [s for s, v in checks.items() if now.get(s) != v]
        if bad:
            raise RuntimeError(f"Stem Splitter selections did not match: {bad}")
        apply = ui.find_control(b, d, ("Apply",), roles=("AXButton",))
        if apply is None:
            raise RuntimeError("Stem Splitter Apply button not found")
        ui.press(b, apply)
    except Exception:
        _cancel(b, d)
        raise

    expected = len(wanted) + (1 if now.get("Submix") and len(wanted) < len([s for s in STEMS if s in now]) else 0)
    start = time.monotonic()
    added: list[str] = []
    stable = 0
    previous: list[str] | None = None
    while time.monotonic() - start < timeout:
        after = _headers(b)
        remaining = list(before)
        added = []
        for h in after:
            if h in remaining:
                remaining.remove(h)
            else:
                added.append(h)
        # Logic adds a summing stack plus one subtrack per extracted stem.
        if _dialog(b) is None and len(after) - len(before) >= expected + 1:
            stable = stable + 1 if after == previous else 0
            if stable >= 1:
                return ui.result("split_stems", True, plan=plan, route=route, new_tracks=added,
                                 tracks_before=len(before), tracks_after=len(after))
            previous = after
        b.sleep(1.0)
    return ui.result("split_stems", False, plan=plan, route=route, new_tracks=added,
                     error="Stem extraction completion was not verified before the timeout. Do not retry until checking the project.")
