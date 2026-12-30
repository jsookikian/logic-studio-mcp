"""Session organization: classify tracks into instrument groups and plan calm colors, icons, stacks and starter chains.

NOT YET LIVE-VERIFIED. Dry run by default (confirm=False).

color_mode:
- "respect" (default): keep a group's existing colors when they are already consistent (similar hue
  within the group, distinct from other groups) and none are red/near-red; recolor only tracks that
  are default/uncolored, red/near-red, or inconsistent with their group.
- "fill_missing": only color tracks that are default/uncolored or red/near-red.
- "recolor_all": apply the palette to every classified track.

The palette lives in DEFAULT_PALETTE and can be overridden in the local config file
(~/.config/logic-studio-mcp/config.toml, [palette] table). Red is never used.
"""
from __future__ import annotations

from .locale_strings import ui as _L

import colorsys
import re
from typing import Any

from .save import _read_user_config

COLOR_MODES = ("respect", "fill_missing", "recolor_all")

# Palette entries are Logic color-grid positions "row,col" (rows 0..3 top->bottom = lighter->darker
# shades are assumed; columns follow the named hues in appearance.NAMED_COLORS: orange col 2,
# yellow col 4, green col 8, teal col 12, blue col 15, purple col 19) or a named color.
# Exact shades for brown/tan/navy/grey are NOT live-verified.
DEFAULT_PALETTE: dict[str, str] = {
    "drums": "1,2",            # warm tan/brown (orange hue)
    "drums_deep": "2,2",       # kick / snare slightly deeper
    "drums_light": "0,2",      # overheads / room lighter
    "drums_bus": "3,2",        # drum stack / bus: darker shade of the group
    "bass": "2,15",            # deep blue / navy
    "bass_bus": "3,15",
    "guitars": "1,8",          # green
    "guitars_lead": "0,8",     # lead guitar brighter
    "guitars_bus": "3,8",
    "keys": "1,19",            # purple / lavender
    "keys_bus": "3,19",
    "vocals": "1,4",           # lead vocal warm yellow / gold
    "vocals_backing": "0,3",   # backing vocals lighter gold / orange
    "vocals_bus": "3,4",
    "fx": "1,23",              # FX / reverb returns grey (unverified swatch)
    "other": "2,23",           # unknown: neutral slate (unverified swatch)
}

DEFAULT_ICONS: dict[str, tuple[str, str]] = {
    # group -> (icon category, icon name). Icon names are matched against AX descriptions; unverified.
    "drums": ("Drums", "drum"),
    "bass": ("Bass", "bass"),
    "guitars": ("Guitar", "guitar"),
    "keys": ("Keyboards", "piano"),
    "vocals": ("Other", "vocal"),
    "fx": ("Other", "audio track"),
    "other": ("Other", "audio track"),
}

STARTER_CHAINS: dict[str, list[str]] = {
    "drums": ["Channel EQ", "Compressor"],
    "bass": ["Channel EQ", "Compressor"],
    "guitars": ["Channel EQ"],
    "keys": ["Channel EQ"],
    "vocals": ["Channel EQ", "Compressor"],
    "fx": [],
    "other": [],
}

_SKIP = {_L("master"), _L("stereo out"), _L("output 1-2")}

_DRUM_WORDS = ("kick", "snare", "overhead", "oh", "room", "tom", "hat", "hihat", "drum", "ride", "crash", "cymbal")
_BACKING_WORDS = ("backing", "bv", "bgv", "bgvs", "harmony", "harmonies", "choir")


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", name.lower()) if t]


def classify_track(name: str) -> dict[str, Any]:
    """Classify a track name into a group and a role (main/deep/light/lead/backing/bus/fx)."""
    low = name.lower().strip()
    toks = _tokens(name)
    tset = set(toks)
    if low in _SKIP:
        return {"group": "skip", "role": "system"}
    is_bus = bool(tset & {"bus", "stack", "submix", "grp", "group"})
    is_fx = bool(tset & {"verb", "reverb", "delay", "fx", "return", "returns", "echo", "send"})
    vocal = bool(tset & {"vox", "vocal", "vocals", "voc", "sing", "singer", "lv", "bv", "bgv", "bgvs"}) or any(
        w in low for w in ("vocal", "vox")
    )
    if is_fx and not is_bus:
        return {"group": "fx", "role": "fx"}
    if vocal:
        backing = bool(tset & set(_BACKING_WORDS)) or "drum voc" in low or "bass voc" in low or "bv" in tset
        role = "bus" if is_bus else ("backing" if backing else "lead")
        return {"group": "vocals", "role": role}
    if tset & set(_DRUM_WORDS) or "overhead" in low or "drum" in low:
        if is_bus:
            role = "bus"
        elif tset & {"kick", "snare"} or "kick" in low or "snare" in low:
            role = "deep"
        elif tset & {"oh", "overhead", "overheads", "room"} or "overhead" in low or "room" in low:
            role = "light"
        else:
            role = "main"
        return {"group": "drums", "role": role}
    if "bass" in low and "drum" not in low:
        return {"group": "bass", "role": "bus" if is_bus else "main"}
    if tset & {"gtr", "guitar", "guitars", "gt", "gtrs"} or "guitar" in low or "gtr" in low:
        lead = bool(tset & {"lead", "solo", "ld"})
        return {"group": "guitars", "role": "bus" if is_bus else ("lead" if lead else "main")}
    if tset & {"keys", "key", "piano", "organ", "synth", "synths", "rhodes", "wurli", "keyboard"} or "piano" in low:
        return {"group": "keys", "role": "bus" if is_bus else "main"}
    if is_fx:
        return {"group": "fx", "role": "fx"}
    if is_bus:
        return {"group": "other", "role": "bus"}
    return {"group": "other", "role": "main"}


def load_palette() -> dict[str, str]:
    pal = dict(DEFAULT_PALETTE)
    cfg = _read_user_config().get("palette")
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            if isinstance(v, str) and v.strip() and not _is_red_spec(v):
                pal[str(k)] = v.strip()
    return pal


def _is_red_spec(spec: str) -> bool:
    s = spec.strip().lower()
    if "red" in s:
        return True
    if "," in s:
        try:
            _, col = [int(x) for x in s.split(",", 1)]
            return col in (0, 1)  # red hues sit in the first columns of the Logic grid
        except ValueError:
            return False
    return False


def palette_for(group: str, role: str, palette: dict[str, str]) -> str:
    if group == "fx":
        return palette["fx"]
    key = {
        "deep": f"{group}_deep",
        "light": f"{group}_light",
        "lead": f"{group}_lead",
        "backing": f"{group}_backing",
        "bus": f"{group}_bus",
    }.get(role, group)
    return palette.get(key) or palette.get(group) or palette["other"]


# ---------------------------------------------------------------------------
# Color analysis
# ---------------------------------------------------------------------------

def _hsv(rgb: Any) -> tuple[float, float, float] | None:
    if not rgb or len(rgb) < 3:
        return None
    r, g, b = [max(0.0, min(255.0, float(c))) / 255.0 for c in rgb[:3]]
    return colorsys.rgb_to_hsv(r, g, b)


def color_state(rgb: Any) -> str:
    """'unknown' (unreadable), 'default' (uncolored/low saturation), 'red', or 'colored'."""
    hsv = _hsv(rgb)
    if hsv is None:
        return "unknown"
    h, s, v = hsv
    if s < 0.18:
        return "default"
    deg = h * 360.0
    if (deg <= 15.0 or deg >= 345.0) and s >= 0.35:
        return "red"
    return "colored"


def _hue_deg(rgb: Any) -> float | None:
    hsv = _hsv(rgb)
    return None if hsv is None else hsv[0] * 360.0


def _hue_dist(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def _circular_mean(hues: list[float]) -> float:
    import math

    x = sum(math.cos(math.radians(h)) for h in hues)
    y = sum(math.sin(math.radians(h)) for h in hues)
    return math.degrees(math.atan2(y, x)) % 360.0


def plan_colors(
    tracks: list[dict[str, Any]],
    color_mode: str = "respect",
    palette: dict[str, str] | None = None,
    hue_tolerance_deg: float = 30.0,
    distinct_deg: float = 20.0,
) -> list[dict[str, Any]]:
    """Decide keep/change per track. tracks: [{name, color_rgb?}] (color_rgb optional)."""
    if color_mode not in COLOR_MODES:
        raise ValueError(f"color_mode must be one of {COLOR_MODES}, got {color_mode!r}")
    pal = palette or load_palette()
    rows: list[dict[str, Any]] = []
    for t in tracks:
        name = str(t.get("name") or "")
        cls = classify_track(name)
        rgb = t.get("color_rgb")
        rows.append({
            "track": name,
            "group": cls["group"],
            "role": cls["role"],
            "current_rgb": list(rgb) if rgb else None,
            "current_state": color_state(rgb) if rgb is not None else "unknown",
        })

    # Group-level assessment for respect mode.
    group_ok: dict[str, tuple[bool, str, float | None]] = {}
    group_hue: dict[str, float] = {}
    groups = sorted({r["group"] for r in rows if r["group"] not in ("skip", "fx", _L("other"))})
    for g in groups:
        members = [r for r in rows if r["group"] == g and r["role"] != _L("bus")]
        colored = [r for r in members if r["current_state"] == "colored"]
        if not members:
            group_ok[g] = (False, "no member tracks", None)
            continue
        if any(r["current_state"] == _L("red") for r in members):
            group_ok[g] = (False, "group contains red/near-red", None)
            continue
        if len(colored) < len(members):
            group_ok[g] = (False, "some tracks are default/uncolored or unreadable", None)
            continue
        hues = [_hue_deg(r["current_rgb"]) for r in colored]
        hues = [h for h in hues if h is not None]
        mean = _circular_mean(hues)
        if any(_hue_dist(h, mean) > hue_tolerance_deg for h in hues):
            group_ok[g] = (False, "hues within the group are inconsistent", mean)
            continue
        group_hue[g] = mean
        group_ok[g] = (True, "consistent", mean)
    for g in list(group_hue):
        for g2, h2 in group_hue.items():
            if g2 != g and _hue_dist(group_hue[g], h2) < distinct_deg:
                group_ok[g] = (False, f"hue not distinct from group '{g2}'", group_hue[g])

    for r in rows:
        g, role, state = r["group"], r["role"], r["current_state"]
        target = None if g == "skip" else palette_for(g, role, pal)
        r["palette_color"] = target
        if g == "skip":
            r.update(action="keep", reason="system channel (never modified)")
            continue
        if color_mode == "recolor_all":
            r.update(action="change", color=target, reason="recolor_all: apply palette")
            continue
        if state in (_L("default"), _L("red")):
            why = "default/uncolored" if state == _L("default") else "red/near-red (red is not allowed)"
            r.update(action="change", color=target, reason=f"{why}: apply palette")
            continue
        if color_mode == "fill_missing":
            why = "already colored" if state == "colored" else "color unreadable; left alone in fill_missing"
            r.update(action="keep", reason=why)
            continue
        # respect
        if state == "unknown":
            r.update(action="keep", reason="current color unreadable; left alone in respect mode")
            continue
        if g in ("fx", _L("other")):
            r.update(action="keep", reason=f"{g} track already colored; kept in respect mode")
            continue
        ok, why, mean = group_ok.get(g, (False, "not assessed", None))
        if ok:
            r.update(action="keep", reason=f"group '{g}' already colored consistently and distinct; kept")
            continue
        if role != _L("bus") and mean is not None and why.startswith("hue not distinct"):
            r.update(action="change", color=target, reason=f"group '{g}': {why}; apply palette")
            continue
        if role != _L("bus") and mean is not None and why.startswith("hues within"):
            h = _hue_deg(r["current_rgb"])
            if h is not None and _hue_dist(h, mean) <= hue_tolerance_deg:
                # keep majority-consistent members only if the majority is consistent; simpler: recolor outliers only
                members = [x for x in rows if x["group"] == g and x["role"] != _L("bus") and x["current_state"] == "colored"]
                hs = [_hue_deg(x["current_rgb"]) for x in members]
                close = sum(1 for x in hs if x is not None and _hue_dist(x, h) <= hue_tolerance_deg)
                if close > len(hs) / 2:
                    r.update(action="keep", reason=f"consistent with the majority of group '{g}'")
                    continue
            r.update(action="change", color=target, reason=f"inconsistent with group '{g}': apply palette")
            continue
        if role == _L("bus"):
            r.update(action="keep", reason="group bus already colored; kept")
            continue
        r.update(action="change", color=target, reason=f"group '{g}': {why}; apply palette")
    for r in rows:
        if r.get("action") == _L("change") and r.get("color") and _is_red_spec(str(r["color"])):
            r["color"] = pal["other"]
            r["reason"] += " (red avoided)"
    return rows


STACK_GROUPS = ("drums", "bass", "guitars", "keys", "vocals")
ALL_STACK_GROUPS = STACK_GROUPS + ("fx", "other")


def _validate_stack_groups(stack_groups: list[str] | None) -> list[str]:
    if stack_groups is None:
        return list(STACK_GROUPS)
    if isinstance(stack_groups, str):
        raise ValueError("stack_groups must be a list of group names, not a string.")
    unknown = [g for g in stack_groups if g not in ALL_STACK_GROUPS]
    if unknown:
        raise ValueError(f"Unknown stack group(s): {unknown}. Valid groups: {', '.join(ALL_STACK_GROUPS)}.")
    return list(dict.fromkeys(stack_groups))


def build_session_plan(
    track_names: list[str],
    colors: dict[str, Any] | None = None,
    plugins: dict[str, list[str]] | None = None,
    color_mode: str = "respect",
    apply_icons: bool = True,
    apply_stacks: bool = True,
    apply_plugins: bool = True,
    stack_groups: list[str] | None = None,
) -> dict[str, Any]:
    selected_stacks = _validate_stack_groups(stack_groups)
    colors = colors or {}
    plugins = plugins or {}
    tracks = [{"name": n, "color_rgb": colors.get(n)} for n in track_names]
    color_rows = plan_colors(tracks, color_mode=color_mode)
    groups: dict[str, list[str]] = {}
    for r in color_rows:
        if r["group"] != "skip" and r["role"] != _L("bus"):
            groups.setdefault(r["group"], []).append(r["track"])
    existing_buses = {r["group"] for r in color_rows if r["role"] == _L("bus")}
    stacks = []
    if apply_stacks:
        for g in selected_stacks:
            if len(groups.get(g, [])) >= 2 and g not in existing_buses:
                name = "FX" if g == "fx" else g.title()
                stacks.append({"action": "create_track_stack", "stack_type": "summing", "name": name, "tracks": groups[g]})
    icons = []
    if apply_icons:
        for r in color_rows:
            if r["group"] == "skip":
                continue
            cat, icon = DEFAULT_ICONS.get(r["group"], DEFAULT_ICONS["other"])
            icons.append({"track": r["track"], "category": cat, "icon": icon})
    chains = []
    if apply_plugins:
        for r in color_rows:
            if r["group"] == "skip" or r["role"] == _L("bus"):
                continue
            chain = STARTER_CHAINS.get(r["group"], [])
            existing = plugins.get(r["track"])
            if not chain:
                continue
            if existing:
                chains.append({"track": r["track"], "plugins": [], "skipped": f"already has plugins: {existing}"})
            else:
                chains.append({"track": r["track"], "plugins": chain})
    return {
        "color_mode": color_mode,
        "groups": groups,
        "colors": color_rows,
        "icons": icons,
        "stacks": stacks,
        "starter_chains": chains,
    }


def _read_tracks_live() -> tuple[list[str], dict[str, Any], dict[str, list[str]]]:
    from .appearance import _header_names, read_track_appearance
    from .plugins import _get_logic_app

    _, app = _get_logic_app(activate=False)
    names = [n for n in _header_names(app)]
    colors: dict[str, Any] = {}
    for n in names:
        try:
            colors[n] = read_track_appearance(n).get("color_bar_rgb")
        except Exception:
            colors[n] = None
    plugins: dict[str, list[str]] = {}
    try:
        from .regions import list_tracks_and_regions

        for t in list_tracks_and_regions().get("tracks", []):
            plugins[str(t.get("name"))] = list(t.get("plugins") or [])
    except Exception:
        pass
    return names, colors, plugins


def organize_session(
    confirm: bool = False,
    color_mode: str = "respect",
    apply_icons: bool = True,
    apply_stacks: bool = True,
    apply_plugins: bool = True,
    stack_groups: list[str] | None = None,
) -> dict[str, Any]:
    """Plan (confirm=False) or apply (confirm=True) grouping colors, icons, per-group summing stacks and starter chains.

    stack_groups selects which groups get a summing stack when they have two or more tracks.
    Default: every classified instrument group (not fx or unclassified tracks).

    Composes existing tools: set_track_color, set_track_icon, create_track_stack, insert_plugin.
    Never touches Master. NOT YET LIVE-VERIFIED.
    """
    _validate_stack_groups(stack_groups)
    names, colors, plugins = _read_tracks_live()
    plan = build_session_plan(names, colors, plugins, color_mode, apply_icons, apply_stacks, apply_plugins, stack_groups=stack_groups)
    if not confirm:
        return {"dry_run": True, "live_verified": False, "plan": plan}
    from .appearance import set_track_color, set_track_icon
    from .architecture import create_track_stack
    from .plugins import insert_plugin

    results: dict[str, list[Any]] = {"colors": [], "icons": [], "starter_chains": [], "stacks": []}
    for c in plan["colors"]:
        if c.get("action") != "change":
            continue
        try:
            res = set_track_color(c["track"], c["color"])
            results["colors"].append({"track": c["track"], "color": c["color"], "ok": bool(res.get("verified", True))})
        except Exception as exc:
            results["colors"].append({"track": c["track"], "error": str(exc)})
    for ic in plan["icons"]:
        try:
            set_track_icon(ic["track"], ic["icon"], category=ic["category"])
            results["icons"].append({"track": ic["track"], "icon": ic["icon"]})
        except Exception as exc:
            results["icons"].append({"track": ic["track"], "error": str(exc)})
    for ch in plan["starter_chains"]:
        for p in ch["plugins"]:
            try:
                insert_plugin(ch["track"], p)
                results["starter_chains"].append({"track": ch["track"], "plugin": p})
            except Exception as exc:
                results["starter_chains"].append({"track": ch["track"], "plugin": p, "error": str(exc)})
    for st in plan["stacks"]:
        try:
            res = create_track_stack(st["tracks"], stack_type=st["stack_type"], name=st["name"])
            results["stacks"].append({"name": st["name"], "ok": res.get("ok"), "stack_track": res.get("stack_track")})
        except Exception as exc:
            results["stacks"].append({"name": st["name"], "error": str(exc)})
    return {"dry_run": False, "live_verified": False, "plan": plan, "results": results}


def mix_to_template(
    template_name: str,
    confirm_organize: bool = False,
    confirm_template: bool = False,
    color_mode: str = "respect",
    source_project_path: str | None = None,
    overwrite: bool = False,
    stack_groups: list[str] | None = None,
    allow_unsaved_changes: bool = False,
) -> dict[str, Any]:
    """Orchestrate: organize_session -> (agent mixes) -> create_template_from_project.

    With both confirm flags False, returns the workflow plan only. confirm_organize=True applies the
    session organization. The template is saved only when confirm_template=True, which should be
    passed only after the mix is finished. NOT YET LIVE-VERIFIED.
    """
    from .templates import create_template_from_project

    out: dict[str, Any] = {
        "live_verified": False,
        "workflow": [
            "1. organize_session(confirm=False) to review grouping, colors, icons, stacks and starter chains; then confirm_organize=True",
            "2. Mix the session (static balance, EQ, dynamics, reverb where needed, etc.)",
            "3. create_template_from_project(template_name, confirm=False) to review; then confirm_template=True to save the template",
        ],
    }
    if stack_groups is None:
        out["organize"] = organize_session(confirm=confirm_organize, color_mode=color_mode)
    else:
        out["organize"] = organize_session(confirm=confirm_organize, color_mode=color_mode, stack_groups=stack_groups)
    out["template"] = create_template_from_project(
        template_name=template_name,
        source_project_path=source_project_path,
        confirm=confirm_template,
        overwrite=overwrite,
        allow_unsaved_changes=allow_unsaved_changes,
    )
    return out
