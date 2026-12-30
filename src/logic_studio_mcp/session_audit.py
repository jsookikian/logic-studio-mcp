"""Read-only session audit. Analysis is separated from the live Accessibility collector.

Not yet live-verified.
"""
from __future__ import annotations

from .locale_strings import ui as _L

import math
import plistlib
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

LIVE_VERIFIED = False

CATEGORIES = (
    "empty_track", "unused_aux", "unused_bus", "muted_track", "hidden_track",
    "orphan_send", "bypassed_plugin", "clipping", "over_level", "missing_audio",
    "offline_audio", "duplicate_name", "no_input", "heavy_chain", "unsaved",
)
HEAVY_EFFECTS = re.compile(
    r"space designer|chroma ?verb|sculpture|alchemy|linear phase|multipressor|"
    r"convolution|reverb|pitch|melodyne|ozone|soothe|spectral|denois|rx \d|"
    r"adaptive limiter|vintage", re.I)


def norm(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "").strip()).casefold()


def is_master(name: Any) -> bool:
    return norm(name) in (_L("master"), _L("master channel"))


def is_output(s: dict[str, Any]) -> bool:
    return s.get("kind") in (_L("master"), _L("output")) or is_master(s.get("name")) or bool(
        re.fullmatch(r"stereo out(put)?|mono out(put)?|surround|output \d+(-\d+)?", norm(s.get("name"))))


def db(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(float(v)) else None
    s = str(v).strip().replace("dB", "").replace("−", "-").replace(",", ".").strip()
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def bus_of(v: Any) -> str | None:
    if v is None:
        return None
    m = re.search(r"(?:^|>|:)\s*Bus\s+(\d+)\b", str(v).strip(), re.I)
    return f"Bus {int(m.group(1))}" if m else None


def known_route(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    if norm(s) in ("", _L("input"), _L("output"), "none_unknown"):
        return None
    parts = [p.strip() for p in s.split(">")]
    s = parts[-1]
    for prefix in ("input:", "output:"):
        if s.casefold().startswith(prefix):
            s = s[len(prefix):].strip()
    return s or None


def _receiver(dest: Any, strips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    d = known_route(dest)
    if not d:
        return []
    b = bus_of(d)
    out = []
    for s in strips:
        inp = known_route(s.get("input"))
        if b and inp and bus_of(inp) == b:
            out.append(s)
        elif not b and norm(s.get("name")) == norm(d):
            out.append(s)
    return out


def analyze(snapshot: dict[str, Any], *, max_plugins: int = 6, fader_ceiling_db: float = 0.0,
            dsp_ceiling_percent: float = 50.0) -> dict[str, Any]:
    """Turn a session snapshot into findings. Unknown fields are reported, never treated as healthy."""
    if max_plugins < 1:
        raise ValueError("max_plugins must be >= 1")
    strips: list[dict[str, Any]] = snapshot.get("strips") or []
    findings: list[dict[str, Any]] = []
    unavailable: list[dict[str, str]] = list(snapshot.get("unavailable") or [])

    def add(category: str, severity: str, message: str, s: dict[str, Any] | None = None,
            **details: Any) -> None:
        f: dict[str, Any] = {"id": f"f{len(findings) + 1}", "category": category, "severity": severity,
                             "message": message}
        if s is not None:
            f["track"] = s["name"]
            f["strip_index"] = s.get("index")
            f["protected"] = is_master(s.get("name")) or s.get("kind") == _L("master")
        if details:
            f["details"] = details
        findings.append(f)

    def missing(check: str, reason: str) -> None:
        item = {"check": check, "reason": reason}
        if item not in unavailable:
            unavailable.append(item)

    names = Counter(norm(s.get("name")) for s in strips)
    unknown_inputs = [s["name"] for s in strips if not is_output(s) and s.get("kind") not in (_L("instrument"), _L("midi"))
                      and known_route(s.get("input")) is None]
    if unknown_inputs:
        missing("routing", f"Input not readable for {len(unknown_inputs)} channel strip(s): "
                + ", ".join(unknown_inputs[:20]))

    # Every connection into a bus.
    fed_buses: dict[str, list[str]] = defaultdict(list)
    used_sources: dict[str, list[str]] = defaultdict(list)
    for s in strips:
        for snd in s.get("sends") or []:
            b = bus_of(snd.get("bus"))
            if b:
                fed_buses[b].append(s["name"])
            else:
                used_sources[norm(snd.get("bus"))].append(s["name"])
        b = bus_of(known_route(s.get("output")))
        if b:
            fed_buses[b].append(s["name"])
        for sc in s.get("sidechains") or []:
            sb = bus_of(sc)
            if sb:
                fed_buses[sb].append(s["name"] + " (sidechain)")

    for s in strips:
        name = s["name"]
        kind = s.get("kind") or "track"
        incoming = list(fed_buses.get(bus_of(known_route(s.get("input"))) or "", []))
        incoming += used_sources.get(norm(name), [])

        if kind == _L("aux"):
            if not incoming:
                complete = snapshot.get("routing_complete", False)
                if complete:
                    add("unused_aux", "info", f"Aux {name!r} receives no output, send or known sidechain.", s,
                        input=s.get("input"))
                else:
                    missing("unused_aux", "Not all outputs or inputs could be read; aux usage is incomplete.")
        elif not is_output(s) and kind != _L("folder"):
            if s.get("region_count") == 0 and not incoming:
                add("empty_track", "info", f"Track {name!r} has no regions.", s)
            elif s.get("region_count") is None and s.get("has_header", True):
                missing("empty_track", "Some track lanes were not visible, so their regions could not be counted.")

        if s.get("muted") is True:
            add("muted_track", "info", f"{name!r} is muted.", s)
        if s.get("hidden") is True:
            add("hidden_track", "info", f"{name!r} is hidden.", s)

        if (not is_output(s) and kind in (_L("track"), _L("audio"))
                and known_route(s.get("input")) is not None
                and norm(known_route(s.get("input"))) in (_L("no input"), _L("none"), _L("off"))):
            add("no_input", "warning", f"{name!r} has no input assigned.", s)

        for snd in s.get("sends") or []:
            dest = snd.get("bus")
            if not dest or norm(dest) in ("no send", "none"):
                add("orphan_send", "warning", f"Send {snd.get('index')} on {name!r} has no destination.", s,
                    send=dict(snd), confirmed=True)
                continue
            if _receiver(dest, strips):
                continue
            if unknown_inputs or not snapshot.get("routing_complete", False):
                missing("orphan_send", "Some send destinations could not be checked because routing is incomplete.")
            else:
                add("orphan_send", "warning", f"Send {snd.get('index')} on {name!r} goes to {dest!r}, "
                    "but no channel strip receives it.", s, send=dict(snd), confirmed=True)

        active = []
        for p in s.get("plugins") or []:
            if p.get("bypassed") is True:
                add("bypassed_plugin", "info", f"{p.get('name')} on {name!r} is bypassed.", s,
                    plugin=p.get("name"), slot=p.get("slot"))
            else:
                active.append(p)

        peak = db(s.get("peak_db"))
        if s.get("clipped") is True or (peak is not None and peak >= 0.0):
            add("clipping", "warning", f"{name!r} shows clipping or a peak at or above 0 dBFS.", s,
                peak_db=peak)
        level = db(s.get("fader_db"))
        if level is not None and level > fader_ceiling_db:
            add("over_level", "warning", f"{name!r} fader is at {level:g} dB, above "
                f"{fader_ceiling_db:g} dB.", s, fader_db=level, ceiling_db=fader_ceiling_db)

        heavy = []
        dsp = 0.0
        unknown_dsp = []
        for p in active:
            pn = str(p.get("name") or "")
            info: dict[str, Any] = {}
            try:
                from .uad_dsp import classify_plugin
                info = classify_plugin(pn)
            except Exception:
                pass
            if info.get("uses_sharc_dsp"):
                if info.get("load_known"):
                    dsp += float(info.get("estimated_sharc_percent_single_core") or 0)
                else:
                    unknown_dsp.append(pn)
            if HEAVY_EFFECTS.search(pn):
                heavy.append(pn)
        if not s.get("frozen") and (len(active) >= max_plugins or dsp >= dsp_ceiling_percent
                                    or len(heavy) >= 2 or unknown_dsp and len(active) + len(unknown_dsp) >= max_plugins):
            add("heavy_chain", "info", f"{name!r} has a potentially heavy active plugin chain "
                f"({len(active)} active plugins).", s, active_plugins=len(active), heavy_plugins=heavy,
                estimated_dsp_percent=round(dsp, 1), unknown_dsp_plugins=unknown_dsp,
                estimate=True)

    # Bus outputs that go nowhere.
    if snapshot.get("routing_complete", False) and not unknown_inputs:
        for b, sources in sorted(fed_buses.items(), key=lambda x: int(x[0].split()[1])):
            if not _receiver(b, strips):
                add("unused_bus", "warning", f"{b} is fed by {', '.join(sources)} but no channel strip receives it.",
                    bus=b, sources=sources)

    dup_seen = set()
    for s in strips:
        k = norm(s.get("name"))
        if names[k] > 1 and k not in dup_seen:
            dup_seen.add(k)
            add("duplicate_name", "warning", f"{names[k]} channel strips share the name {s['name']!r}.", s,
                indices=[x.get("index") for x in strips if norm(x.get("name")) == k])
    header_counts = Counter(norm(h.get("name")) for h in snapshot.get("headers") or [])
    for k, c in header_counts.items():
        if c > 1 and k not in dup_seen:
            hs = [h for h in snapshot["headers"] if norm(h.get("name")) == k]
            findings.append({"id": f"f{len(findings) + 1}", "category": "duplicate_name", "severity": "warning",
                             "message": f"{c} tracks share the name {hs[0]['name']!r}.", "track": hs[0]["name"],
                             "protected": is_master(hs[0]["name"]),
                             "details": {"header_indices": [h["index"] for h in hs]}})

    for a in snapshot.get("audio_files") or []:
        if a.get("status") in ("missing", "offline"):
            cat = "offline_audio" if a["status"] == "offline" else "missing_audio"
            findings.append({"id": f"f{len(findings) + 1}", "category": cat,
                             "severity": "info" if a.get("unused") else "error",
                             "message": f"{'Offline' if cat == 'offline_audio' else 'Missing'} audio file: {a['name']}",
                             "details": dict(a)})

    proj = snapshot.get("project") or {}
    if proj.get("dirty") is True:
        findings.append({"id": f"f{len(findings) + 1}", "category": "unsaved", "severity": "warning",
                         "message": "The project has unsaved changes. Nothing is saved automatically."})
    elif proj.get("dirty") is None:
        missing("unsaved", "Could not determine whether the project has unsaved changes.")

    counts = {c: 0 for c in CATEGORIES}
    for f in findings:
        counts[f["category"]] = counts.get(f["category"], 0) + 1
    return {"ok": True, "read_only": True, "project": proj, "strip_count": len(strips),
            "counts": counts, "severity_counts": dict(Counter(f["severity"] for f in findings)),
            "findings": findings, "complete": not unavailable, "unavailable": unavailable,
            "live_verified": LIVE_VERIFIED}


def read_metadata(project: Path) -> dict[str, Any]:
    """Read the saved project's active alternative metadata when known."""
    alt = "000"
    active = project / "Resources" / "ProjectInformation.plist"
    for p in (active, project / "Alternatives" / "ProjectInformation.plist"):
        if p.is_file():
            try:
                info = plistlib.loads(p.read_bytes())
                v = info.get("ActiveVariant")
                if isinstance(v, int):
                    alt = f"{v:03d}"
            except Exception:
                pass
    mp = project / "Alternatives" / alt / "MetaData.plist"
    return plistlib.loads(mp.read_bytes())


def audio_references(project: Path) -> list[dict[str, Any]]:
    """Check saved audio references without changing the project."""
    meta = read_metadata(project)
    out = []
    seen = set()
    for key, unused in (("AudioFiles", False), ("UnusedAudioFiles", True)):
        for raw in meta.get(key) or []:
            if isinstance(raw, dict):
                raw = raw.get("path") or raw.get("Path") or raw.get("file") or ""
            if not isinstance(raw, str) or not raw or raw in seen:
                continue
            seen.add(raw)
            text = unquote(urlparse(raw).path) if raw.startswith("file://") else raw
            p = Path(text).expanduser()
            name = p.name
            if p.is_absolute():
                candidates = [p]
            else:
                candidates = [project / p, project / "Media" / p, project.parent / p,
                              project / "Media" / "Audio Files" / name, project.parent / "Audio Files" / name]
            found = next((c for c in candidates if c.is_file()), None)
            item: dict[str, Any] = {"name": name, "reference": raw, "unused": unused,
                                    "path": str(found or candidates[0]),
                                    "status": "ok" if found else "missing"}
            if not found:
                if p.is_absolute() and len(p.parts) >= 3 and p.parts[1] == "Volumes":
                    vol = Path("/", "Volumes", p.parts[2])
                    if not vol.exists():
                        item["status"] = "offline"
                        item["volume"] = str(vol)
                alternatives = [project / "Media" / "Audio Files" / name, project.parent / "Audio Files" / name]
                alt = next((c for c in alternatives if c.is_file()), None)
                if alt is not None:
                    item["local_copy"] = str(alt)
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# Live collector
# ---------------------------------------------------------------------------

def header_name(desc: Any) -> str:
    d = str(desc or "")
    for a, b in (("“", "”"), ("„", "“"), ("«", "»"), ("「", "」")):
        if a in d:
            rest = d.split(a, 1)[1]
            if b in rest:
                return rest.split(b, 1)[0].strip()
    return d.strip()


def _bool(v: Any) -> bool | None:
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip().casefold()
        if s in (_L("on"), "1", "true", _L("yes"), _L("active"), _L("hidden")):
            return True
        if s in (_L("off"), "0", "false", _L("no"), _L("inactive"), ""):
            return False
    try:
        return bool(int(v))
    except (TypeError, ValueError):
        return None


def classify_kind(name: str, descriptions: str, input_value: Any) -> str:
    d = norm(descriptions)
    if is_master(name) or re.search(r"\bmaster channel\b", d):
        return "master"
    if re.fullmatch(r"stereo out(put)?|mono out(put)?|surround|output \d+(-\d+)?", norm(name)):
        return "output"
    if re.search(r"\b(aux|auxiliary)\b", d) or re.fullmatch(r"aux(iliary)?( \d+)?", norm(name)):
        return "aux"
    if _L("folder") in d:
        return "folder"
    if _L("software instrument") in d or _L("drummer") in d or _L("session player") in d:
        return "instrument"
    if _L("external midi") in d:
        return "midi"
    if _L("audio track") in d or _L("audio channel") in d:
        return "audio"
    if bus_of(known_route(input_value)):
        return "aux"
    return "track"


def _mixer_passive(b: Any) -> Any | None:
    from .plugins import _find_layout_area, _get_main_window
    win = _get_main_window(b.app)
    for c in b.children(win):
        if b.role(c) == "AXGroup" and b.attr(c, "AXDescription") == _L("Mixer"):
            return _find_layout_area(c)
    return None


def _slot_direct(b: Any, slot: dict[str, Any] | None) -> str | None:
    if not slot:
        return None
    el = slot["el"]
    for v in (slot.get("title"), b.attr(el, "AXValueDescription"), slot.get("value"), slot.get("desc")):
        if isinstance(v, str) and known_route(v):
            return known_route(v)
    return None


def read_strip_io(b: Any, strip: Any, deep: bool) -> dict[str, Any]:
    from . import popup_menu as pm, track_io
    buttons = track_io._strip_buttons(b, strip)
    slots = track_io.pick_slots(buttons)
    out: dict[str, Any] = {}
    for which in ("input", "output"):
        slot = slots.get(which)
        value = _slot_direct(b, slot)
        if value is None and deep and slot is not None:
            r = track_io._read_slot(b, slot)
            value = pm.path_str(r.get("path")) if r.get("path") else None
            if not r.get("menu_closed", True):
                raise RuntimeError("An input/output menu did not close; audit stopped")
        out[which] = value
    return out


def collect(deep_io: bool = True, inspect_hidden: bool = False) -> dict[str, Any]:
    """Read the open project. Never saves, selects tracks or changes project data."""
    from . import appearance, popup_menu as pm, regions, routing
    from .architecture import _strip_name
    from .plugins import _get_logic_app, _get_main_window, _get_strip_plugins
    from .save import get_open_project

    info = get_open_project()
    if not info.get("open"):
        raise RuntimeError("No Logic Pro project is open")
    _, app = _get_logic_app(activate=False)
    b = pm.AXBackend(app)
    unavailable: list[dict[str, str]] = []
    hide_button = None
    toggled = False

    # Find the Hide View toggle without changing it.
    try:
        win = _get_main_window(app)
        stack = [(c, 0) for c in b.children(win)]
        deadline = time.monotonic() + 2.0
        budget = 1200
        while stack and budget > 0 and time.monotonic() < deadline:
            budget -= 1
            e, depth = stack.pop()
            role = b.role(e)
            label = norm(f"{b.attr(e, 'AXDescription') or ''} {b.attr(e, 'AXTitle') or ''}")
            if role in ("AXCheckBox", "AXButton", "AXToggleButton") and _L("hide view") in label:
                hide_button = e
                break
            desc = str(b.attr(e, "AXDescription") or "")
            if depth < 8 and desc not in (_L("Library"), _L("Apple Loops"), _L("Tracks contents"), _L("Mixer")):
                stack.extend((c, depth + 1) for c in b.children(e))
    except Exception:
        pass

    try:
        if inspect_hidden:
            if hide_button is not None:
                if _bool(b.attr(hide_button, "AXValue")) is not True:
                    b.perform(hide_button, "AXPress")
                    time.sleep(0.25)
                    toggled = True
            else:
                from .file_ops import find_menu_bar_path, press_menu_bar_path
                path = find_menu_bar_path(b, [[_L("Track"), _L("Toggle Hide View")]])
                if path and press_menu_bar_path(b, path).get("pressed"):
                    toggled = True
                else:
                    unavailable.append({"check": "hidden_track", "reason": "Toggle Hide View is unavailable."})

        headers: list[dict[str, Any]] = []
        try:
            for i, h in enumerate(appearance._track_headers(app)):
                desc = str(b.attr(h, "AXDescription") or "")
                item: dict[str, Any] = {"index": i, "name": header_name(desc), "description": desc,
                                        "hidden": True if re.search(r"(^|,|\))\s*hidden\b", desc, re.I) else None,
                                        "frozen": None}
                for ch in b.children(h):
                    label = norm(f"{b.attr(ch, 'AXDescription') or ''} {b.attr(ch, 'AXTitle') or ''}")
                    if b.role(ch) in ("AXCheckBox", "AXButton", "AXToggleButton"):
                        if label in (_L("hide"), "h", _L("hide track")) or label.startswith(_L("hide")):
                            item["hidden"] = _bool(b.attr(ch, "AXValue"))
                        elif _L("freeze") in label:
                            item["frozen"] = _bool(b.attr(ch, "AXValue"))
                headers.append(item)
        except Exception as exc:
            unavailable.append({"check": "headers", "reason": str(exc)})

        lanes: dict[str, list[int]] = defaultdict(list)
        try:
            for name, lane in regions._track_lanes(app):
                lanes[norm(header_name(str(b.attr(lane, "AXDescription") or "")) or name)].append(
                    len(regions._lane_regions(lane)))
        except Exception as exc:
            unavailable.append({"check": "empty_track", "reason": str(exc)})

        strips: list[dict[str, Any]] = []
        la = _mixer_passive(b)
        if la is None:
            unavailable.append({"check": "mixer", "reason": "The Mixer is not visible. Show the Mixer and audit again."})
        else:
            by_header: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for h in headers:
                by_header[norm(h["name"])].append(h)
            occurrences: Counter = Counter()
            for i, el in enumerate(c for c in b.children(la) if b.role(c) == "AXLayoutItem"):
                name = str(_strip_name(el) or "").strip()
                k = norm(name)
                hs = by_header.get(k, [])
                occurrence = occurrences[k]
                occurrences[k] += 1
                h = hs[occurrence] if occurrence < len(hs) else None
                s: dict[str, Any] = {"index": i, "name": name, "has_header": h is not None,
                                     "header_index": h["index"] if h else None,
                                     "region_count": None, "muted": None, "solo": None,
                                     "hidden": h.get("hidden") if h else None,
                                     "frozen": h.get("frozen") if h else None}
                ls = lanes.get(k, [])
                if occurrence < len(ls) and len(ls) == max(1, len(hs)):
                    s["region_count"] = ls[occurrence]
                elif occurrence < len(ls):
                    # Ambiguous duplicate lanes: do not infer that any one is empty.
                    s["region_count"] = None
                for ch in b.children(el):
                    d = norm(b.attr(ch, "AXDescription"))
                    if d == _L("mute"):
                        s["muted"] = _bool(b.attr(ch, "AXValue"))
                    elif d == _L("solo"):
                        s["solo"] = _bool(b.attr(ch, "AXValue"))
                    elif d == _L("volume fader level"):
                        s["fader_db"] = db(b.attr(ch, "AXTitle"))
                        if s["fader_db"] is None:
                            s["fader_db"] = db(b.attr(ch, "AXValueDescription"))
                    elif _L("peak") in d or _L("clip") in d or _L("overload") in d:
                        vals = [b.attr(ch, a) for a in ("AXValueDescription", "AXTitle", "AXValue")]
                        text = " ".join(str(v) for v in vals if v is not None)
                        parsed = next((db(v) for v in vals if db(v) is not None), None)
                        if _L("peak") in d and parsed is not None:
                            s["peak_db"] = parsed
                        if re.search(r"\b(clip|clipped|clipping|overload)\b", text, re.I):
                            s["clipped"] = True
                        elif (_L("clip") in d or _L("overload") in d) and b.role(ch) in ("AXCheckBox", "AXButton"):
                            s["clipped"] = _bool(b.attr(ch, "AXValue")) or False
                    elif _L("side chain") in d or _L("sidechain") in d:
                        v = b.attr(ch, "AXValue") or b.attr(ch, "AXTitle")
                        if isinstance(v, str) and v:
                            s.setdefault("sidechains", []).append(v)

                kind_desc = " ".join([str(b.attr(el, "AXRoleDescription") or ""),
                                      (h or {}).get("description", "").split("“", 1)[0]])
                initial = classify_kind(name, kind_desc, None)
                if is_master(name):
                    s.update({"input": None, "output": None})
                else:
                    try:
                        s.update(read_strip_io(b, el, deep_io))
                    except RuntimeError:
                        raise
                s["kind"] = initial if initial != _L("track") else classify_kind(name, kind_desc, s.get("input"))
                s["plugins"] = [{"name": p["name"], "slot": p["slot"], "bypassed": p["bypassed"]}
                                for p in _get_strip_plugins(el)]
                s["sends"] = [{"index": x["index"], "bus": x["bus"], "level_db": x["level_db"],
                               "bypassed": x["bypassed"]} for x in routing._get_strip_sends(el)]
                strips.append(s)

        if not any(h.get("hidden") is not None for h in headers):
            unavailable.append({"check": "hidden_track",
                                "reason": "Hidden-track state is not exposed. Use inspect_hidden=True to temporarily show hidden tracks."})
        if strips and not any("peak_db" in s or _L("clipped") in s for s in strips):
            unavailable.append({"check": "clipping",
                                "reason": "Channel strips did not expose peak or clip indicators; fader levels were still checked."})
    finally:
        if toggled:
            if hide_button is not None:
                b.perform(hide_button, "AXPress")
                time.sleep(0.2)
            else:
                from .file_ops import press_menu_bar_path
                press_menu_bar_path(b, [_L("Track"), _L("Toggle Hide View")])

    audio: list[dict[str, Any]] = []
    if info.get("project_path"):
        try:
            audio = audio_references(Path(info["project_path"]))
        except Exception as exc:
            unavailable.append({"check": "missing_audio", "reason": f"Could not read saved audio references: {exc}"})
    else:
        unavailable.append({"check": "missing_audio", "reason": "The project has not been saved to disk."})

    complete_routes = bool(strips) and all(
        known_route(s.get("output")) is not None
        for s in strips if not is_output(s))
    return {"project": {"path": info.get("project_path"), "title": info.get("title"),
                        "dirty": info.get("dirty"), "audio_source": "last saved project"},
            "identity_info": info, "strips": strips, "headers": headers, "audio_files": audio,
            "routing_complete": complete_routes, "unavailable": unavailable}


def audit_session(deep_io: bool = True, inspect_hidden: bool = False, max_plugins: int = 6,
                  fader_ceiling_db: float = 0.0, categories: list[str] | None = None) -> dict[str, Any]:
    if categories is not None:
        bad = sorted(set(categories) - set(CATEGORIES))
        if bad:
            raise ValueError(f"Unknown categories: {bad}")
    snap = collect(deep_io=deep_io, inspect_hidden=inspect_hidden)
    report = analyze(snap, max_plugins=max_plugins, fader_ceiling_db=fader_ceiling_db)
    if categories is not None:
        report["findings"] = [f for f in report["findings"] if f["category"] in categories]
        report["counts"] = {c: sum(f["category"] == c for f in report["findings"]) for c in categories}
        report["severity_counts"] = dict(Counter(f["severity"] for f in report["findings"]))
    return report
