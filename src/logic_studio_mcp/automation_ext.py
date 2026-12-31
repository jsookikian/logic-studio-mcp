"""Popup-based automation modes, automation lanes and offline automation point editing. Not yet live-verified."""
from __future__ import annotations
import functools

import re
from contextlib import contextmanager
from typing import Any, Iterator

from . import popup_menu as pm
from . import project_ui as ui
from .global_tracks import _cell_fields, _select_event, _write_position, parse_position

MODES = ("Off", "Read", "Touch", "Latch", "Write", "Trim")


def normalize_mode(value: Any) -> str:
    n = ui.norm(value)
    for m in MODES:
        if n == m.lower():
            return m
    raise ValueError(f"mode must be one of {list(MODES)}")


def parse_mode(value: Any) -> str | None:
    """Normalize Logic's mode text, including Trim combinations such as 'T-Touch'."""
    n = ui.norm(value).split(",")[0].strip()
    if n.startswith("trim"):
        return "Trim"
    if re.fullmatch(r"t[- ]?(touch|latch|read|write)", n):
        return "Trim"
    for m in MODES:
        if n == m.lower():
            return m
    return None


def mode_plan(current: str | None, target: str) -> list[str]:
    """Popup selections needed to reach target. Trim is used together with Touch or Latch."""
    t = normalize_mode(target)
    if current == t:
        return []
    if t == "Trim":
        return ["Trim"] if current in ("Touch", "Latch") else ["Touch", "Trim"]
    return [t]


def automation_parameter(parameter: str = "volume", plugin: str | None = None) -> dict[str, Any]:
    if not isinstance(parameter, str) or not parameter.strip():
        raise ValueError("parameter is required")
    p = parameter.strip()
    if plugin is not None:
        if not isinstance(plugin, str) or not plugin.strip():
            raise ValueError("plugin must be a non-empty name")
        return {"kind": "plugin", "name": p, "plugin": plugin.strip()}
    n = ui.norm(p)
    if n in ("volume", "fader", "vol"):
        return {"kind": "volume", "name": "Volume", "plugin": None}
    if n in ("pan", "panorama", "balance"):
        return {"kind": "pan", "name": "Pan", "plugin": None}
    raise ValueError("Use parameter 'volume' or 'pan', or pass plugin=<plugin name> with the plugin parameter")


def resolve_parameter(items: list[dict[str, Any]], spec: dict[str, Any]) -> list[str]:
    """Pick the exact Automation Parameter menu path for a volume, pan or plugin parameter."""
    leaves = [i for i in items if not i.get("has_submenu")]
    kind = spec["kind"]
    if kind in ("volume", "pan"):
        names = {"volume", "vol", "fader"} if kind == "volume" else {"pan", "panorama", "balance"}
        hits = [i for i in leaves if ui.norm(i["title"]) in names
                and (len(i["path"]) == 1 or ui.norm(i["path"][0]) == "main")]
        main = [i for i in hits if len(i["path"]) > 1]
        if main:
            hits = main
    else:
        plugin = ui.norm(spec["plugin"])
        param = ui.norm(spec["name"])
        hits = []
        for i in leaves:
            if len(i["path"]) < 2 or ui.norm(i["title"]) != param:
                continue
            for parent in i["path"][:-1]:
                pn = ui.norm(parent)
                unnumbered = re.sub(r"^\d+\s*[:.\-]?\s+", "", pn)
                if pn == plugin or unnumbered == plugin:
                    hits.append(i)
                    break
    if len(hits) > 1:
        # Logic often lists the currently-selected parameter twice (header + list); deduplicate identical paths
        uniq: list[dict[str, Any]] = []
        seen_p: set[tuple[str, ...]] = set()
        for h in hits:
            k = tuple(ui.norm(x) for x in h["path"])
            if k not in seen_p:
                seen_p.add(k)
                uniq.append(h)
        hits = uniq
        if len(hits) > 1 and kind in ("volume", "pan"):
            # Volume and Pan have synonym aliases; prefer the canonical name at the same menu level.
            canonical = [h for h in hits if ui.norm(h["title"]) == kind]
            levels = {tuple(ui.norm(x) for x in h["path"][:-1]) for h in hits}
            if len(canonical) == 1 and len(levels) == 1:
                hits = canonical
    if len(hits) != 1:
        raise ValueError(
            f"Automation parameter {spec} {'is ambiguous' if hits else 'was not found'}. "
            f"Available: {[pm.path_str(i['path']) for i in leaves][:100]}")
    return list(hits[0]["path"])


def normalize_pan(value: Any) -> str:
    s = ui.fmt(value).strip().upper()
    if s in ("C", "CENTER", "CENTRE", "0", "+0", "-0"):
        return "0"
    m = re.fullmatch(r"([LR])\s*(\d+)", s)
    if m:
        n = int(m.group(2)) * (-1 if m.group(1) == "L" else 1)
    else:
        n = ui.integer(value if not isinstance(value, str) else ui.parse_number(value), "pan", -64, 63)
    if not -64 <= n <= 63:
        raise ValueError("pan must be between -64 (L64) and 63 (R63)")
    return str(n)


def automation_value(spec: dict[str, Any], value: Any) -> str:
    if value is None or isinstance(value, bool):
        raise ValueError("automation value must be a number or numeric text")
    if spec["kind"] == "volume":
        s = ui.fmt(value).strip().lower().replace("−", "-")
        s = re.sub(r"\s*db$", "", s)
        if s in ("-inf", "-∞", "-infinity"):
            return "-inf"
        return ui.fmt(ui.number(s, "volume (dB)", -144, 6))
    if spec["kind"] == "pan":
        return normalize_pan(value)
    s = ui.fmt(value).strip()
    if not s:
        raise ValueError("automation value is empty")
    return s


def values_match(spec: dict[str, Any], actual: Any, wanted: Any) -> bool:
    if actual is None or wanted is None:
        return False
    try:
        if spec["kind"] == "pan":
            return normalize_pan(str(actual)) == normalize_pan(str(wanted))
    except ValueError:
        return False
    a = ui.parse_number(str(actual)) if not isinstance(actual, (int, float)) else float(actual)
    w = ui.parse_number(str(wanted)) if not isinstance(wanted, (int, float)) else float(wanted)
    if a is not None and w is not None:
        if a == w:
            return True
        if spec["kind"] == "volume":
            return abs(a - w) <= 0.05 or _db_to_fader(a) == _db_to_fader(w)
        tol = max(0.01, abs(w) * 0.005)
        return abs(a - w) <= tol
    return ui.norm(actual) == ui.norm(wanted)


def plan_points(points: list[dict[str, Any]], existing: list[dict[str, Any]], spec: dict[str, Any],
                replace: bool = False) -> list[dict[str, Any]]:
    if not isinstance(points, list) or not points or len(points) > 200:
        raise ValueError("points must be a list of 1 to 200 objects with bar, value and optional beat")
    out = []
    seen = set()
    for p in points:
        if not isinstance(p, dict) or "bar" not in p or "value" not in p:
            raise ValueError("Each point needs 'bar' and 'value'")
        unknown = set(p) - {"bar", "beat", "value"}
        if unknown:
            raise ValueError(f"Unknown point fields: {sorted(unknown)}")
        at = ui.position(p["bar"], p.get("beat", 1))
        if at in seen:
            raise ValueError(f"Duplicate point at {at[0]} {at[1]}")
        seen.add(at)
        value = automation_value(spec, p["value"])
        hits = [e for e in existing if pos(e) == at]
        if len(hits) > 1:
            raise ValueError(f"Several existing automation points at {at[0]} {at[1]}")
        if hits:
            action = "none" if values_match(spec, hits[0]["value"], value) else ("edit" if replace else "conflict")
        else:
            action = "create"
        out.append({"bar": at[0], "beat": at[1], "value": value, "action": action,
                    "previous": hits[0]["value"] if hits else None})
    return sorted(out, key=lambda x: (x["bar"], x["beat"]))


def pos(e: dict[str, Any]) -> tuple[int, int, int, int]:
    return int(e["bar"]), int(e["beat"]), int(e.get("div", 1)), int(e.get("tick", 1))


def parameter_matches(text: Any, spec: dict[str, Any]) -> bool:
    n = ui.norm(text)
    if not n:
        return False
    if spec["kind"] == "volume":
        return n in ("volume", "vol", "volume automation") or bool(re.search(r"\bvolume\b", n))
    if spec["kind"] == "pan":
        return bool(re.search(r"\b(pan|panorama|balance)\b", n))
    return ui.norm(spec["name"]) == n or ui.norm(spec["name"]) in n.split(" > ") or n.endswith(": " + ui.norm(spec["name"]))


# ---------------------------------------------------------------------------
# Mode popups
# ---------------------------------------------------------------------------

def _header_name(b: Any, h: Any) -> str:
    d = str(b.attr(h, "AXDescription") or "")
    return d.split("“", 1)[1].split("”", 1)[0] if "“" in d else d


def _splitter(b: Any, header: Any) -> Any | None:
    for n in ui.walk(b, header, depth=3, budget=60):
        if b.role(n) == "AXSplitter" and "zoom" in ui.norm(b.attr(n, "AXDescription")):
            return n
    return None


def _header_mode_control(b: Any, header: Any) -> Any | None:
    for n in ui.walk(b, header, depth=4, budget=150):
        if b.role(n) in ("AXPopUpButton", "AXMenuButton") and ui.norm(b.attr(n, "AXDescription")) == "automation mode":
            return n
    return None


def _collapsed_stacks(b: Any) -> list[tuple[Any, str]]:
    from .appearance import _track_headers
    out = []
    for h in _track_headers(b.app):
        tri = next((c for c in b.children(h) if b.role(c) == "AXDisclosureTriangle"), None)
        if tri is not None and not bool(b.attr(tri, "AXValue")):
            out.append((h, _header_name(b, h)))
    return out


def _expand_stack_named(name: str) -> None:
    from .tracks_mgmt import set_stack_collapsed
    set_stack_collapsed(name, False, confirm=True)


def _collapse_stack_named(name: str) -> None:
    from .tracks_mgmt import set_stack_collapsed
    set_stack_collapsed(name, True, confirm=True)


def _scroll_header_visible(b: Any, header: Any) -> None:
    try:
        if "AXScrollToVisible" in (b.actions(header) or []):
            b.perform(header, "AXScrollToVisible")
            b.sleep(0.15)
    except Exception:
        pass



def _revealing(need_controls: bool):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(track_name: str, *args: Any, **kwargs: Any):
            ui.reject_master(track_name)
            b = ui.connect()
            with _TrackReveal(b, track_name, need_controls=need_controls):
                return fn(track_name, *args, **kwargs)
        return wrapper
    return deco

class _TrackReveal:
    """Make a track header reachable: expand collapsed stacks that hide it, scroll it into view,
    and raise a short track's individual zoom so its automation controls exist. Restores what it changed."""

    def __init__(self, b: Any, track: str, need_controls: bool = True):
        self.b = b
        self.track = track
        self.need_controls = need_controls
        self.expanded: list[str] = []
        self.zoom_before: float | None = None
        self.zoomed = False

    def __enter__(self) -> "_TrackReveal":
        b = self.b
        ui.reject_master(self.track)
        try:
            h, name = _header(b, self.track)
        except ValueError as exc:
            if "found 0" not in str(exc):
                raise
            # The track may be inside a collapsed stack, which removes its header from the Tracks area.
            for _h, sname in _collapsed_stacks(b):
                _expand_stack_named(sname)
                self.expanded.append(sname)
                try:
                    h, name = _header(b, self.track)
                    break
                except ValueError as exc2:
                    if "found 0" not in str(exc2):
                        raise
            else:
                self.restore()
                raise ValueError(f"Expected one track named {self.track!r}, found 0") from exc
        ui.reject_master(name)
        self.name = name
        _scroll_header_visible(b, h)
        if self.need_controls:
            h, name = _header(b, name)
            if _parameter_control(b, h) is None and _header_mode_control(b, h) is None:
                sp = _splitter(b, h)
                if sp is not None:
                    before = b.attr(sp, "AXValue")
                    try:
                        self.zoom_before = float(before)
                    except Exception:
                        self.zoom_before = 0.0
                    b.set_attr(sp, "AXValue", 40)
                    self.zoomed = True
                    b.sleep(0.25)
                    h, name = _header(b, name)
                    if _parameter_control(b, h) is None:
                        # One more try at the top of the individual-zoom range.
                        sp = _splitter(b, h) or sp
                        b.set_attr(sp, "AXValue", 50)
                        b.sleep(0.25)
        return self

    def restore(self) -> None:
        b = self.b
        if self.zoomed:
            try:
                h, _ = _header(b, getattr(self, "name", self.track))
                sp = _splitter(b, h)
                if sp is not None and self.zoom_before is not None:
                    b.set_attr(sp, "AXValue", self.zoom_before)
                    b.sleep(0.15)
            except Exception:
                pass
            self.zoomed = False
        for sname in reversed(self.expanded):
            try:
                _collapse_stack_named(sname)
            except Exception:
                pass
        self.expanded = []

    def __exit__(self, *exc: Any) -> None:
        self.restore()


def _event_list_track(b: Any, win: Any) -> str | None:
    """Track whose automation the open Automation Event List is showing, from its Region Path."""
    if win is None:
        return None
    for n in ui.walk(b, win, depth=5, budget=250):
        if str(b.attr(n, "AXDescription") or "") == "Region Path":
            v = str(b.attr(n, "AXValue") or "")
            if ":" in v:
                return v.rsplit(":", 1)[1].strip()
    title = str(b.title(win) or "")
    m = re.search(r"Track Automation Root Folder:(.*) - Event List\s*$", title)
    if m:
        return m.group(1).strip()
    return None


def _select_track_exact(b: Any, track: str) -> None:
    from .architecture import _select_headers
    _select_headers(b.app, [track])
    b.sleep(0.2)


def _bind_event_list(b: Any, track: str) -> tuple[Any | None, dict[str, Any]]:
    """Return an Automation Event List that belongs to exactly `track`.

    A list left open for another track does not follow the selection, so it is closed and reopened
    for the selected target. If the reopened list still names a different track, refuse.
    Returns (window, restore_info).
    """
    ui.reject_master(track)
    old = _automation_window(b)
    old_track = _event_list_track(b, old) if old is not None else None
    info: dict[str, Any] = {"previous": old, "previous_track": old_track, "replaced": False, "opened": False}
    if old is not None and old_track is not None and ui.norm(old_track) == ui.norm(track):
        return old, info
    if old is not None:
        ui.close_aux_window(b, old)
        b.sleep(0.2)
        info["replaced"] = True
    _select_track_exact(b, track)
    win = _open_event_list(b, track)
    info["opened"] = old is None
    if win is None:
        return None, info
    got = _event_list_track(b, win)
    if got is None or ui.norm(got) != ui.norm(track):
        raise RuntimeError(
            f"Automation Event List shows {got!r}, not {track!r}; refusing to read or write automation"
        )
    return win, info


def _restore_event_list(b: Any, track: str, info: dict[str, Any], keep_if_preexisting_same: bool = True) -> None:
    win = _automation_window(b)
    prev_track = info.get("previous_track")
    if info.get("replaced") and prev_track:
        if win is not None:
            try:
                ui.close_aux_window(b, win)
            except Exception:
                pass
        try:
            _select_track_exact(b, prev_track)
            _open_event_list(b, prev_track)
        except Exception:
            pass
        return
    if info.get("opened") and win is not None:
        try:
            ui.close_aux_window(b, win)
        except Exception:
            pass


def _strip(b: Any, track: str) -> tuple[Any, str]:
    from .plugins import _find_channel_strip
    strip, name = _find_channel_strip(b.app, track, strict=True)
    ui.reject_master(name)
    return strip, name


def _mode_control(b: Any, track: str) -> tuple[Any, str, Any]:
    strip, name = _strip(b, track)
    for ch in b.children(strip):
        desc = ui.norm(b.attr(ch, "AXDescription"))
        if "automation" not in desc:
            continue
        kids = b.children(ch)
        for k in kids:
            if b.role(k) in ui.POPUPS and ui.norm(b.attr(k, "AXDescription")) in ("list", "automation", "automation mode"):
                return k, name, ch
        if b.role(ch) in ("AXPopUpButton", "AXMenuButton", "AXButton"):
            return ch, name, ch
        candidates = [k for k in kids if b.role(k) in ("AXPopUpButton", "AXMenuButton")]
        if len(candidates) == 1:
            return candidates[0], name, ch
    raise RuntimeError(f"No automation popup found on channel strip {name!r}")


def _read_mode_popup(b: Any, control: Any) -> dict[str, Any]:
    data = pm.read_popup(b, control)
    checked = [str(p[-1]) for p in data.get("checked_paths") or []]
    modes = [parse_mode(c) for c in checked]
    modes = [m for m in modes if m]
    mode = "Trim" if "Trim" in modes else (modes[0] if len(modes) == 1 else None)
    return {"mode": mode, "checked": checked,
            "available": [i["title"] for i in data["items"] if not i.get("has_submenu") and parse_mode(i["title"])]}


def _header_mode_value(b: Any, track: str) -> tuple[str, str | None]:
    h, name = _header(b, track)
    ui.reject_master(name)
    c = _header_mode_control(b, h)
    if c is None:
        from .automation import get_automation_mode
        res = get_automation_mode(name)
        return name, parse_mode(res.get("mode"))
    return name, parse_mode(b.attr(c, "AXValue"))


@_revealing(True)
def get_track_automation_mode(track_name: str) -> dict[str, Any]:
    """Read a track's automation mode from the Automation Mode popup in its track header."""
    ui.reject_master(track_name)
    b = ui.connect()
    name, mode = _header_mode_value(b, track_name)
    return {"ok": mode is not None, "track": name, "mode": mode, "checked": [mode] if mode else [],
            "available": [], "source": "track_header", "live_verified": False}


@_revealing(True)
def set_track_automation_mode(track_name: str, mode: str, confirm: bool = False) -> dict[str, Any]:
    """Set Off, Read, Touch, Latch, Write or Trim. Uses the Mackie Control automation buttons and verifies the track-header Automation Mode value. Trim uses Touch when the track is not already in Touch or Latch. Write is not forced because it opens a warning. Master is blocked. Dry run unless confirm=True."""
    ui.reject_master(track_name)
    ui.require_bool(confirm, "confirm")
    target = normalize_mode(mode)
    b = ui.connect()
    name, before_mode = _header_mode_value(b, track_name)
    before = {"mode": before_mode}
    steps = mode_plan(before_mode, target)
    if not confirm:
        return ui.preview("set_track_automation_mode", {"track": name, "mode": target, "steps": steps}, before)
    if target == "Write":
        return ui.result("set_track_automation_mode", False, track=name, before=before,
                         error="Write opens a Logic warning dialog and was not applied.")
    from .automation import set_automation_mode
    _select_track_exact(b, name)
    error = None
    for step in steps:
        res = set_automation_mode(name, step)
        if not res.get("verified"):
            error = res.get("error") or f"Could not set automation mode {step}"
            break
    _, after_mode = _header_mode_value(b, name)
    out = ui.result("set_track_automation_mode", after_mode == target and error is None,
                    track=name, before=before, after={"mode": after_mode}, method="mcu")
    if error:
        out["error"] = error
    return out


def _automation_visible(b: Any) -> bool | None:
    items = ui.submenu_items(b, ["Mix"])
    titles = {ui.norm(i["title"]): i for i in items}
    if "hide automation" in titles:
        return True
    if "show automation" in titles:
        # Logic Pro 11.2.2 keeps the title "Show Automation" and toggles its checkmark.
        return bool(titles["show automation"]["checked"])
    if "show/hide automation" in titles:
        return bool(titles["show/hide automation"]["checked"])
    return None



def _header(b: Any, track: str) -> tuple[Any, str]:
    from .appearance import _track_headers
    hits = []
    for h in _track_headers(b.app):
        d = str(b.attr(h, "AXDescription") or "")
        nm = d.split("“", 1)[1].split("”", 1)[0] if "“" in d else d
        if ui.norm(nm) == ui.norm(track):
            hits.append((h, nm))
    if len(hits) != 1:
        raise ValueError(f"Expected one track named {track!r}, found {len(hits)}")
    return hits[0]


def _lane(b: Any, track: str) -> Any | None:
    from .regions import _track_lanes
    from .plugins import _rect
    lanes = _track_lanes(b.app)
    want = ui.norm(track)
    hits = [la for n, la in lanes if ui.norm(n) == want]
    if hits:
        return hits[0]
    sub = [la for n, la in lanes if want and want in ui.norm(n)]
    if sub:
        return sub[0]
    # In Logic 11.2.2 Automation view, some AXLayoutArea lanes lose AXDescription; match by header Y-coordinate.
    try:
        h, _ = _header(b, track)
        hr = _rect(h)
        if hr is not None:
            hy = hr[1] + hr[3] * 0.5
            best = None
            best_dy = 9999.0
            for _, la in lanes:
                lr = _rect(la)
                if lr is None:
                    continue
                dy = abs((lr[1] + lr[3] * 0.5) - hy)
                if dy < best_dy:
                    best_dy = dy
                    best = la
            if best is not None and best_dy <= max(20.0, hr[3] * 0.6):
                return best
    except Exception:
        pass
    return None


def _parameter_control(b: Any, header: Any) -> Any | None:
    nodes = ui.walk(b, header, depth=4, budget=150)
    c = ui.find_control(b, nodes, ("Automation Parameter", "Displayed Parameter", "Automation Param",
                                   "Displayed Par.", "Automation parameter menu"))
    if c is not None:
        return c
    # Identify by menu contents only among popup controls in this track header.
    for n in nodes:
        if n is header or b.role(n) not in ("AXPopUpButton", "AXMenuButton"):
            continue
        ls = ui.labels(b, n)
        if any("automation mode" == x for x in ls):
            continue
        data = pm.read_popup(b, n, expand=True)
        paths = [[ui.norm(x) for x in i["path"]] for i in data["items"]]
        if ["main", "volume"] in paths or any(p[-1:] == ["volume"] and len(p) <= 2 for p in paths):
            return n
    return None


def _show_lane(b: Any, track: str) -> tuple[Any, str, Any]:
    import time as _t
    h, name = _header(b, track)
    c = _parameter_control(b, h)
    if c is not None:
        return h, name, c
    # Brief poll when Automation view was just enabled by Preconditions (avoids slow Mix menu walk)
    _dl = _t.monotonic() + 0.45
    while c is None and _t.monotonic() < _dl:
        _t.sleep(0.03)
        h, name = _header(b, track)
        c = _parameter_control(b, h)
    if c is not None:
        return h, name, c
    vis = _automation_visible(b)
    if vis is None:
        raise RuntimeError("Could not determine automation visibility from the Mix menu")
    if not vis:
        ui.press_menu(b, [["Mix", "Show Automation"], ["Mix", "Show/Hide Automation"]])
        b.sleep(0.2)
    h, name = _header(b, track)
    c = _parameter_control(b, h)
    if c is None and not vis:
        # Logic can take longer than the initial wait to rebuild track headers after showing automation.
        import time
        deadline = time.monotonic() + 2.0
        while c is None and time.monotonic() < deadline:
            b.sleep(0.2)
            h, name = _header(b, track)
            nodes = ui.walk(b, h, depth=4, budget=150)
            c = ui.find_control(b, nodes, ("Automation Parameter", "Displayed Parameter", "Automation Param",
                                           "Displayed Par.", "Automation parameter menu"))
    if c is None:
        raise RuntimeError(f"Automation Parameter popup not found in track header {name!r}")
    return h, name, c


def _checked(b: Any, c: Any) -> list[str] | None:
    data = pm.read_popup(b, c)
    ch = data.get("checked_paths") or []
    unique: list[list[str]] = []
    for p in ch:
        if not any([ui.norm(x) for x in p] == [ui.norm(x) for x in q] for q in unique):
            unique.append(list(p))
    return unique[0] if len(unique) == 1 else None


def _set_lane(b: Any, track: str, spec: dict[str, Any]) -> dict[str, Any]:
    _, name, c = _show_lane(b, track)
    # Fast path: if the Automation Parameter popup already displays the exact requested absolute parameter,
    # skip opening the popup twice (never matches 'Relative' as absolute).
    cur_disp = str(b.attr(c, "AXValue") or "").strip()
    if spec["kind"] in ("volume", "pan") and ui.norm(cur_disp) == ui.norm(spec["name"]):
        return {"track": name, "requested_path": [spec["name"]], "shown": [cur_disp], "verified": True}
    data = pm.read_popup(b, c)
    path = resolve_parameter(data["items"], spec)
    ui.press_popup_item(b, c, path)
    _, _, c2 = _show_lane(b, name)
    after = _checked(b, c2)
    verified = pm.paths_equal(after, path)
    if after is None:
        # Logic exposes the displayed parameter directly on the popup. Use it only when no single
        # checked menu path was found; relative automation must never verify as absolute.
        displayed = ui.norm(b.attr(c2, "AXValue"))
        equivalents = {" > ".join(ui.norm(x) for x in path)}
        if spec["kind"] in ("volume", "pan"):
            equivalents.add(ui.norm(spec["name"]))
        if displayed and displayed in equivalents:
            after = [str(b.attr(c2, "AXValue"))]
            verified = True
    return {"track": name, "requested_path": path, "shown": after,
            "verified": verified}


@_revealing(True)
def show_automation_lane(track_name: str, parameter: str = "volume", plugin: str | None = None,
                         visible: bool = True, confirm: bool = False) -> dict[str, Any]:
    """Show a track's automation for volume, pan, or a plugin parameter (parameter + plugin), via Mix > Show Automation. visible=False hides automation on all tracks. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    ui.require_bool(visible, "visible")
    if not isinstance(track_name, str) or not track_name.strip():
        raise ValueError("track_name is required")
    spec = automation_parameter(parameter, plugin) if visible else None
    b = ui.connect()
    before = _automation_visible(b)
    if not confirm:
        return ui.preview("show_automation_lane", {"track": track_name, "parameter": spec, "visible": visible},
                          {"visible": before})
    if not visible:
        if before:
            ui.press_menu(b, [["Mix", "Hide Automation"], ["Mix", "Show/Hide Automation"], ["Mix", "Show Automation"]])
        after = _automation_visible(b)
        return ui.result("show_automation_lane", after is False, visible=after)
    data = _set_lane(b, track_name, spec)
    return ui.result("show_automation_lane", data["verified"], visible=_automation_visible(b), **{
        k: v for k, v in data.items() if k != "verified"})


# ---------------------------------------------------------------------------
# Points
# ---------------------------------------------------------------------------

def _column_titles(b: Any, table: Any) -> list[str]:
    cols = b.attr(table, "AXColumns")
    out: list[str] = []
    if cols is not None:
        for c in list(cols):
            title = b.title(c)
            if not title:
                header = b.attr(c, "AXHeader")
                if header is not None:
                    title = b.title(header) or str(b.attr(header, "AXValue") or "") or str(b.attr(header, "AXDescription") or "")
            out.append(ui.norm(title))
    if not any(out):
        headers = [n for n in b.children(table) if b.role(n) == "AXButton"]
        out = [ui.norm(b.title(h)) for h in headers]
    return out


def parse_automation_cells(cells: list[str], columns: list[str] | None = None,
                           column_cells: list[list[str]] | None = None) -> dict[str, Any] | None:
    """Parse one Automation Event List row. Column-aligned cells are preferred when available."""
    pi = next((i for i, c in enumerate(cells) if parse_position(c) is not None), None)
    if pi is None:
        return None
    p = parse_position(cells[pi])
    assert p is not None
    value_index = None
    names: list[str] = []
    if columns and column_cells and len(columns) == len(column_cells):
        value_texts: list[str] = []
        offset = 0
        for col, vals in zip(columns, column_cells):
            if col in ("value", "val", "automation value"):
                if vals:
                    value_index = offset
                    value_texts = vals
            elif col not in ("position", "pos", "smpte", "length", "length/info", "ch", "channel", "mute", "m"):
                names.extend(vals)
            offset += len(vals)
        if value_index is not None and value_texts:
            return {"bar": p[0], "beat": p[1], "div": p[2], "tick": p[3],
                    "position": " ".join(map(str, p)), "labels": names,
                    "value": value_texts[0], "_value_index": value_index}
    # Without column metadata, only accept an explicitly labelled value.
    for i, c in enumerate(cells):
        m = re.match(r"^(?:value|val)\s*[:=]\s*(.+)$", c, re.I)
        if m:
            return {"bar": p[0], "beat": p[1], "div": p[2], "tick": p[3],
                    "position": " ".join(map(str, p)), "labels": [x for j, x in enumerate(cells) if j not in (pi, i)],
                    "value": m.group(1).strip(), "_value_index": i}
    return None


def parse_lane_point(description: str, value: Any = None, value_description: Any = None) -> dict[str, Any] | None:
    """Parse an accessibility-exposed automation point on a track lane."""
    d = str(description or "")
    if "automation" not in d.lower():
        return None
    m = re.search(r"(?:position|at|pos)\s*[:=]?\s*(-?\d+\s+\d+\s+\d+\s+\d+)", d, re.I)
    if not m:
        m = re.search(r"(?:^|[,;]\s*)(-?\d+\s+\d+\s+\d+\s+\d+)(?=\s*(?:$|[,;]))", d)
    if not m:
        return None
    p = parse_position(m.group(1))
    if p is None:
        return None
    v = value_description if value_description not in (None, "") else None
    if v is None:
        vm = re.search(r"(?:value|val)\s*[:=]\s*([^,;]+)", d, re.I)
        if vm:
            v = vm.group(1).strip()
    if v is None and value is not None:
        v = ui.plain(value)
    if v is None:
        return None
    labels = []
    for part in re.split(r"[,;]", d):
        part = part.strip()
        am = re.match(r"^(?:automation\s*(?:point|event)?)\s*[:=]\s*(.+)$", part, re.I)
        bm = re.match(r"^(.+?)\s+automation(?:\s+(?:point|event))?$", part, re.I)
        if am:
            labels.append(am.group(1).strip())
        elif bm:
            labels.append(bm.group(1).strip())
    return {"bar": p[0], "beat": p[1], "div": p[2], "tick": p[3],
            "position": " ".join(map(str, p)), "labels": labels, "value": ui.fmt(v)}


def _automation_window(b: Any) -> Any | None:
    for w in b.windows():
        t = ui.norm(b.title(w))
        if ("automation event" in t or ("automation" in t and "event list" in t) or "track automation list" in t or t.startswith("automation list")) and " - tracks" not in t:
            return w
    return None


def _open_event_list(b: Any, track: str) -> Any | None:
    win = _automation_window(b)
    if win is not None:
        return win
    try:
        from .automation import open_automation_event_list as _open_ael
        _open_ael()
        win = _automation_window(b)
        if win is not None:
            return win
    except Exception:
        pass
    return None


import contextvars as _contextvars

_AUTO_SCOPE: _contextvars.ContextVar = _contextvars.ContextVar("lsm_automation_scope", default=None)

_AUTO_PRE_KW = dict(
    transport_stopped=True,
    focus_main_window=True,
    focus_tracks_area=True,
    panes={"Mixer": False, "Editors": False},
    automation_view=True,
    preserve_windows=True,
)


@contextmanager
def automation_scope() -> Iterator[dict[str, Any]]:
    """Share one automation-view + Automation Event List setup across several calls.

    The scope turns on automation view once and keeps the event list open; nested
    _automation_view calls reuse both. On exit the list is closed if the scope opened it and the
    automation view is restored to its prior state.
    """
    if _AUTO_SCOPE.get() is not None:
        yield _AUTO_SCOPE.get()
        return
    from .preconditions import Preconditions, ensure_preconditions
    state: dict[str, Any] = {"window": None, "opened": False}
    token = _AUTO_SCOPE.set(state)
    try:
        with ensure_preconditions(Preconditions(**_AUTO_PRE_KW)):
            try:
                yield state
            finally:
                win = state.get("window")
                if win is not None and state.get("opened"):
                    try:
                        ui.close_aux_window(ui.connect(), win)
                    except Exception:
                        pass
    finally:
        _AUTO_SCOPE.reset(token)


@contextmanager
def _automation_view(b: Any, track: str, spec: dict[str, Any] | None) -> Iterator[dict[str, Any]]:
    scope = _AUTO_SCOPE.get()
    if scope is not None:
        ui.reject_master(track)
        name = track
        try:
            from .preconditions import _get_selected_track_names
            from .plugins import _get_logic_app, _get_main_window
            _, _app = _get_logic_app(activate=False)
            sel = _get_selected_track_names(_get_main_window(_app))
            if [x.strip().lower() for x in sel] != [track.strip().lower()]:
                from .architecture import _select_headers
                _select_headers(_app, [track])
        except Exception:
            pass
        if spec is not None:
            shown = _set_lane(b, name, spec)
            if not shown["verified"]:
                raise RuntimeError(f"Could not verify the displayed automation parameter: {shown}")
        win, _info = _bind_event_list(b, name)
        if win is not None:
            scope["window"] = win
            if _info.get("opened") or _info.get("replaced"):
                scope["opened"] = True
        if win is not None:
            yield {"source": "automation_event_list", "window": win, "track": name}
        else:
            yield {"source": "automation_lane", "window": None, "track": name}
        return
    from .preconditions import Preconditions, ensure_preconditions
    ui.reject_master(track)
    with ensure_preconditions(
        Preconditions(
            transport_stopped=True,
            focus_main_window=True,
            focus_tracks_area=True,
            panes={"Mixer": False, "Editors": False},
            automation_view=True,
            selected_tracks=track,
            preserve_windows=True,
        )
    ):
        name = track
        if spec is not None:
            shown = _set_lane(b, name, spec)
            if not shown["verified"]:
                raise RuntimeError(f"Could not verify the displayed automation parameter: {shown}")
        win, bind_info = _bind_event_list(b, name)
        preexisting = not (bind_info.get("opened") or bind_info.get("replaced"))
        scope = _AUTO_SCOPE.get()
        if scope is not None and win is not None:
            scope["window"] = win
            scope["opened"] = not preexisting
        try:
            if win is not None:
                yield {"source": "automation_event_list", "window": win, "track": name}
            else:
                yield {"source": "automation_lane", "window": None, "track": name}
        finally:
            # Inside automation_scope() the outermost scope closes the list once.
            if _AUTO_SCOPE.get() is None:
                _restore_event_list(b, name, bind_info)



# Calibrated directly against Logic Pro 11.2.2 7-bit Volume Fader Automation Events (0..127)
# vs live MCU 14-bit fader playback readback.
_AEL_VOLUME_TABLE: tuple[tuple[int, float], ...] = (
    (0, -96.0),
    (1, -72.0),
    (2, -60.0),
    (5, -48.0),
    (11, -36.0),
    (22, -24.0),
    (31, -18.0),
    (44, -12.0),
    (53, -9.0),
    (63, -6.0),
    (75, -3.0),
    (84, -1.0),
    (90, 0.0),
    (98, 1.5),
    (106, 3.0),
    (127, 6.0),
)


def _db_to_fader(db: float) -> int:
    if db <= _AEL_VOLUME_TABLE[0][1]:
        return 0
    if db >= _AEL_VOLUME_TABLE[-1][1]:
        return 127
    for (v0, d0), (v1, d1) in zip(_AEL_VOLUME_TABLE, _AEL_VOLUME_TABLE[1:]):
        if d0 <= db <= d1:
            if d1 == d0:
                return v0
            return max(0, min(127, int(round(v0 + (v1 - v0) * (db - d0) / (d1 - d0)))))
    return 127


def _fader_to_db(val: int) -> float:
    v = max(0, min(127, int(val)))
    for (v0, d0), (v1, d1) in zip(_AEL_VOLUME_TABLE, _AEL_VOLUME_TABLE[1:]):
        if v0 <= v <= v1:
            if v1 == v0:
                return round(d0, 2)
            return round(d0 + (d1 - d0) * (v - v0) / (v1 - v0), 2)
    return 6.0


def _step_ael_slider(b: Any, slider: Any, target: int, refetch: Any = None) -> int:
    """Move a Logic Event List AXSlider (AXIncrement=+10, set_attr=+1/-1) to target int.

    Logic rebuilds the row's AXSlider handles after set_attr on position cells, so refetch()
    re-acquires the live slider whenever AXValue returns None.
    """
    sl = slider

    def _cur() -> int | None:
        nonlocal sl
        v = b.attr(sl, "AXValue")
        if v is None and refetch is not None:
            sl2 = refetch()
            if sl2 is not None:
                sl = sl2
                v = b.attr(sl, "AXValue")
        return int(round(float(v))) if v is not None else None

    cur = _cur()
    if cur is None:
        return 0
    for _ in range(260):
        diff = target - cur
        if diff == 0:
            return cur
        if abs(diff) < 10:
            break
        b.perform(sl, "AXIncrement" if diff > 0 else "AXDecrement")
        nxt = _cur()
        if nxt is None or nxt == cur:
            break
        if (diff > 0 and nxt > target) or (diff < 0 and nxt < target):
            cur = nxt
            break
        cur = nxt
    stuck = 0
    for _ in range(260):
        if cur == target:
            break
        # Logic 11.2.2 moves an Event List slider by one step toward the written AXValue; writing the
        # absolute target can be ignored, so write one step past the current value in the needed direction.
        step_to = cur + (1 if target > cur else -1)
        b.set_attr(sl, "AXValue", float(step_to))
        nxt = _cur()
        if nxt is None or nxt == cur:
            b.sleep(0.04)
            if refetch is not None:
                sl2 = refetch()
                if sl2 is not None:
                    sl = sl2
            b.set_attr(sl, "AXValue", float(step_to))
            nxt = _cur()
        if nxt is None or nxt == cur:
            b.sleep(0.04)
            b.set_attr(sl, "AXValue", float(target))
            nxt = _cur()
        if nxt is None or nxt == cur:
            stuck += 1
            if stuck >= 4:
                break
            continue
        stuck = 0
        cur = nxt
    return cur


def _row_sliders(b: Any, cell: Any) -> list[Any]:
    return [n for n in ui.walk(b, cell, depth=4, budget=30) if b.role(n) == "AXSlider"]


def _cell_desc(b: Any, cell: Any) -> str:
    for n in ui.walk(b, cell, depth=3, budget=15):
        d = b.attr(n, "AXDescription")
        if isinstance(d, str) and d.strip():
            return d.strip()
        t = b.title(n)
        if isinstance(t, str) and t.strip():
            return t.strip()
    return ""


def _fast_first_desc(b: Any, cell: Any) -> str:
    ch = b.children(cell)
    if ch:
        d = b.attr(ch[0], "AXDescription")
        if isinstance(d, str) and d.strip():
            return d.strip()
        t = b.title(ch[0])
        if isinstance(t, str) and t.strip():
            return t.strip()
    return _cell_desc(b, cell)


def _fast_cell_slider(b: Any, cell: Any) -> Any | None:
    ch = b.children(cell)
    if len(ch) == 1 and b.role(ch[0]) == "AXSlider":
        return ch[0]
    sl = _row_sliders(b, cell)
    return sl[0] if sl else None


def _parse_logic_ael_row(b: Any, tbl: Any, row: Any, columns: list[str], *, read_only: bool = False) -> dict[str, Any] | None:
    """Parse Logic 11.2.2's AXSlider-based Automation Event List row."""
    cells = b.children(row)
    if len(cells) != len(columns):
        return None
    col_map = {c: cells[i] for i, c in enumerate(columns)}
    pos_cell = col_map.get("position")
    val_cell = col_map.get("val") or col_map.get("value")
    if pos_cell is None or val_cell is None:
        return None
    pos_ch = b.children(pos_cell)
    val_ch = b.children(val_cell)
    if not pos_ch and not val_ch:
        # Off-screen rows materialize children when selected; check immediately before sleeping.
        b.set_attr(tbl, "AXSelectedRows", [row])
        cells = b.children(row)
        if len(cells) == len(columns):
            col_map = {c: cells[i] for i, c in enumerate(columns)}
            pos_cell = col_map.get("position")
            val_cell = col_map.get("val") or col_map.get("value")
            pos_ch = b.children(pos_cell) if pos_cell is not None else []
            val_ch = b.children(val_cell) if val_cell is not None else []
        if not pos_ch and not val_ch:
            b.sleep(0.015)
            cells = b.children(row)
            if len(cells) != len(columns):
                return None
            col_map = {c: cells[i] for i, c in enumerate(columns)}
            pos_cell = col_map.get("position")
            val_cell = col_map.get("val") or col_map.get("value")
            pos_ch = b.children(pos_cell) if pos_cell is not None else []
            val_ch = b.children(val_cell) if val_cell is not None else []

    # Fast path for val slider (direct AXSlider child in Logic 11.2.2)
    val_sl0 = val_ch[0] if (len(val_ch) == 1 and b.role(val_ch[0]) == "AXSlider") else _fast_cell_slider(b, val_cell)
    if val_sl0 is None:
        return None

    # Fast path for position: in read_only mode, AXGroup's AXDescription holds "bar beat div tick "
    p: tuple[int, int, int, int] | None = None
    pos_sl: list[Any] = []
    if read_only and pos_ch:
        desc = b.attr(pos_ch[0], "AXDescription")
        if isinstance(desc, str):
            p = parse_position(desc)
    if p is None:
        if pos_ch and b.role(pos_ch[0]) == "AXGroup":
            gch = b.children(pos_ch[0])
            pos_sl = [c for c in gch if b.role(c) == "AXSlider"]
        if len(pos_sl) < 4:
            pos_sl = _row_sliders(b, pos_cell)
        if len(pos_sl) < 4:
            return None
        p = tuple(int(round(float(b.attr(s, "AXValue") or 0))) for s in pos_sl[:4])  # type: ignore[assignment]

    num_cell = col_map.get("num")
    num_sl0 = _fast_cell_slider(b, num_cell) if num_cell is not None else None
    num_val = int(round(float(b.attr(num_sl0, "AXValue") or 0))) if num_sl0 is not None else None
    raw_val = int(round(float(b.attr(val_sl0, "AXValue") or 0)))
    status = _fast_first_desc(b, col_map["status"]) if "status" in col_map else ""
    info = _fast_first_desc(b, col_map["length/info"]) if "length/info" in col_map else ""
    labels = [x for x in (status, info) if x]
    if status.lower() == "fader":
        if num_val == 7 and not any("volume" in x.lower() for x in labels):
            labels.append("Volume")
        elif num_val == 10 and not any("pan" in x.lower() for x in labels):
            labels.append("Pan")
    if any("volume" in x.lower() for x in labels):
        disp_val = ui.fmt(_fader_to_db(raw_val))
    elif any("pan" in x.lower() for x in labels):
        disp_val = str(raw_val - 64)
    else:
        disp_val = str(raw_val)
    return {
        "bar": p[0], "beat": p[1], "div": p[2], "tick": p[3],
        "position": " ".join(map(str, p)),
        "labels": labels,
        "value": disp_val,
        "_raw_val": raw_val,
        "_num_val": num_val,
        "_row": row,
        "_table": tbl,
        "_pos_sliders": pos_sl[:4],
        "_num_slider": num_sl0,
        "_val_slider": val_sl0,
        "_value_el": val_sl0,
        "_pos_el": pos_sl[0] if pos_sl else pos_cell,
    }


def _event_rows(b: Any, win: Any, *, read_only: bool = False, max_bar: int | None = None) -> list[dict[str, Any]]:
    tbl = next((n for n in ui.walk(b, win, depth=5, budget=120) if b.role(n) in ("AXTable", "AXOutline")), None)
    if tbl is None:
        tbl = next((n for n in ui.walk(b, win, depth=7) if b.role(n) in ("AXTable", "AXOutline")), None)
    if tbl is None:
        raise RuntimeError("Automation Event List exposes no table")
    columns = _column_titles(b, tbl)
    rows = b.attr(tbl, "AXRows")
    rows = list(rows) if rows is not None else []
    if not rows:
        rows = [r for r in b.children(tbl) if b.role(r) == "AXRow"]
    out = []
    for row in rows:
        logic_e = _parse_logic_ael_row(b, tbl, row, columns, read_only=read_only)
        if logic_e is not None:
            if max_bar is not None and logic_e["bar"] > max_bar:
                break
            out.append(logic_e)
            continue
        cells = b.children(row)
        col_fields = [_cell_fields(b, c) for c in cells]
        fields = [f for group in col_fields for f in group]
        e = parse_automation_cells([f[0] for f in fields], columns, [[f[0] for f in g] for g in col_fields])
        if e is None and not any(str(f[0] or "").strip() for f in fields):
            # Empty placeholder row (Logic lists a blank row while the table rebuilds); not an event.
            continue
        if e is None:
            b.set_attr(tbl, "AXSelectedRows", [row])
            b.sleep(0.05)
            logic_e = _parse_logic_ael_row(b, tbl, row, columns)
            if logic_e is not None:
                out.append(logic_e)
                continue
            raise RuntimeError("An automation row could not be parsed unambiguously; no further edits were made. "
                               f"Row text: {[f[0] for f in fields]}; columns: {columns}")
        e["_row"] = row
        e["_table"] = tbl
        e["_value_el"] = fields[e["_value_index"]][1]
        e["_pos_el"] = next(el for text, el in fields if parse_position(text) is not None)
        out.append(e)
    return out


def _lane_points(b: Any, track: str) -> list[dict[str, Any]]:
    lane = _lane(b, track)
    if lane is None:
        raise RuntimeError(f"Track lane {track!r} not found")
    out = []
    for n in ui.walk(b, lane, depth=5, budget=3000, skip=()):
        d = str(b.attr(n, "AXDescription") or b.title(n) or "")
        e = parse_lane_point(d, b.attr(n, "AXValue") if b.role(n) in ("AXSlider", "AXValueIndicator") else None,
                             b.attr(n, "AXValueDescription") if "automation" in d.lower() else None)
        if e is not None:
            e["_row"] = n
            e["_value_el"] = n
            e["_pos_el"] = n
            out.append(e)
    return out


def _read_all(b: Any, view: dict[str, Any], *, read_only: bool = False) -> list[dict[str, Any]]:
    if view["window"] is not None:
        return _event_rows(b, view["window"], read_only=read_only)
    return _lane_points(b, view["track"])


def point_matches(e: dict[str, Any], spec: dict[str, Any]) -> bool:
    labels = [str(x) for x in e.get("labels", [])]
    if spec["kind"] == "plugin":
        names = [ui.norm(x) for x in labels]
        joined = " ".join(names)
        param = ui.norm(spec["name"])
        plugin = ui.norm(spec["plugin"])
        return (param in names or any(x.endswith(": " + param) or x.endswith(" > " + param) for x in names)) and plugin in joined
    return any(parameter_matches(x, spec) for x in labels)


def _filtered(b: Any, view: dict[str, Any], spec: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in _read_all(b, view) if point_matches(e, spec)]


def _pub(e: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in e.items() if not k.startswith("_")}


UNAVAILABLE = (
    "Logic did not expose readable automation points. The Automation Event List is normally opened only by the "
    "Track Automation Event List command, and no keystroke fallback is used. Existing real-time alternatives are "
    "write_fader_ride, write_send_ride and write_plugin_param_ride."
)


@_revealing(False)
def read_automation_points(track_name: str, parameter: str = "volume", plugin: str | None = None,
                           start_bar: int | None = None, end_bar: int | None = None) -> dict[str, Any]:
    """Read automation points for volume, pan or a plugin parameter. Selects the track and shows that automation lane. If Logic exposes no points, reports that and does not claim the lane is empty."""
    ui.reject_master(track_name)
    spec = automation_parameter(parameter, plugin)
    if start_bar is not None:
        ui.integer(start_bar, "start_bar")
    if end_bar is not None:
        ui.integer(end_bar, "end_bar")
    if start_bar is not None and end_bar is not None and end_bar < start_bar:
        raise ValueError("end_bar must be >= start_bar")
    b = ui.connect()
    # Fast AEL-only path when not inside automation_scope: opening the Automation Event List
    # does not require closing Mixer/Editors, toggling Automation View, or switching track lanes.
    if _AUTO_SCOPE.get() is None:
        from .preconditions import Preconditions, ensure_preconditions
        with ensure_preconditions(
            Preconditions(
                transport_stopped=True,
                focus_main_window=True,
                selected_tracks=track_name,
                preserve_windows=True,
            )
        ):
            win, bind_info = _bind_event_list(b, track_name)
            if win is not None:
                try:
                    everything = _event_rows(b, win, read_only=True, max_bar=end_bar)
                finally:
                    _restore_event_list(b, track_name, bind_info)
                pts = [e for e in everything if point_matches(e, spec)]
                pts = [e for e in pts if (start_bar is None or e["bar"] >= start_bar) and (end_bar is None or e["bar"] <= end_bar)]
                return {"ok": True, "available": True, "track": track_name, "parameter": spec,
                        "source": "automation_event_list", "count": len(pts), "points": [_pub(e) for e in pts],
                        "other_parameter_points": [_pub(e) for e in everything if not point_matches(e, spec)],
                        "note": None, "live_verified": False}
    with _automation_view(b, track_name, spec) as view:
        everything = _read_all(b, view, read_only=True)
        pts = [e for e in everything if point_matches(e, spec)]
        pts = [e for e in pts if (start_bar is None or e["bar"] >= start_bar) and (end_bar is None or e["bar"] <= end_bar)]
        available = view["window"] is not None or bool(everything)
        return {"ok": available, "available": available, "track": view["track"], "parameter": spec,
                "source": view["source"], "count": len(pts), "points": [_pub(e) for e in pts],
                "other_parameter_points": [_pub(e) for e in everything if not point_matches(e, spec)],
                "note": None if available or view["window"] is None and everything else UNAVAILABLE,
                "live_verified": False}


def _write_auto_value(b: Any, e: dict[str, Any], spec: dict[str, Any], value: str) -> None:
    if e.get("_val_slider") is not None:
        if spec["kind"] == "volume":
            target = _db_to_fader(float(value))
        elif spec["kind"] == "pan":
            target = max(0, min(127, int(round(float(value))) + 64))
        else:
            target = int(round(float(value)))
        tbl = e.get("_table")
        row = e.get("_row")
        want_pos = pos(e)
        cols = _column_titles(b, tbl) if tbl is not None else []
        def _refetch_val() -> Any:
            if tbl is None:
                return None
            for r in list(b.attr(tbl, "AXRows") or []):
                pe = _parse_logic_ael_row(b, tbl, r, cols)
                if pe is not None and point_matches(pe, spec) and pos(pe) == want_pos and pe.get("_val_slider") is not None:
                    return pe["_val_slider"]
            return None
        if tbl is not None and row is not None:
            b.set_attr(tbl, "AXSelectedRows", [row])
            b.sleep(0.02)
        sl = _refetch_val() or e["_val_slider"]
        got = _step_ael_slider(b, sl, target, refetch=_refetch_val)
        if got != target:
            b.sleep(0.05)
            sl2 = _refetch_val()
            if sl2 is not None:
                _step_ael_slider(b, sl2, target, refetch=_refetch_val)
        return
    ui.write_value(b, e["_value_el"], value)


def _create_point(b: Any, view: dict[str, Any], spec: dict[str, Any], point: dict[str, Any]) -> None:
    """Create one event at the playhead through the Automation Event List."""
    from .regions import get_playhead
    win = view["window"]
    if win is None:
        raise RuntimeError(UNAVAILABLE)
    before = _read_all(b, view)
    table = next((n for n in ui.walk(b, win, depth=7) if b.role(n) in ("AXTable", "AXOutline")), None)
    in_table = ui.walk(b, table, depth=3) if table is not None else []
    nodes = [n for n in ui.walk(b, win, depth=6) if not ui.contains(in_table, n)]
    add = ui.find_control(b, nodes, ("Create new Event", "Add Event", "Add Automation Point", "Create Event", "Create", "Add"),
                          roles=ui.BUTTONS)
    # In Logic 11.2.2's AEL, select "Fader" in the event-type popup beside "Create new Event"
    type_popup = next((n for n in nodes if b.role(n) == "AXPopUpButton"
                       and str(b.attr(n, "AXValue") or "") in ("Notes", "Controller", "Fader", "Fader MIDI", "Progr. Change", "Pitch Bend", "Meta Events")), None)
    # Only move playhead if this isn't Logic's slider-based AEL (which lets us set bar/beat/div/tick directly)
    need_playhead = type_popup is None
    original = get_playhead() if need_playhead else None
    try:
        if need_playhead:
            ui.move_playhead(point["bar"], point["beat"])
        if type_popup is not None and str(b.attr(type_popup, "AXValue") or "") != "Fader":
            pm.select_popup_path(b, type_popup, ["Fader"], verify=False)
            b.sleep(0.03)
        if add is not None:
            ui.press(b, add)
        else:
            raise RuntimeError("The Automation Event List exposes no Add Event button. " + UNAVAILABLE)
        after = _read_all(b, view)
        remaining = [_pub(e) for e in before]
        added = []
        for e in after:
            p = _pub(e)
            if p in remaining:
                remaining.remove(p)
            else:
                added.append(e)
        if len(after) != len(before) + 1 or len(added) != 1:
            raise RuntimeError("Could not identify exactly one new automation point")
        e = added[0]
        # Set Fader parameter number if Logic created Fader #0 (7=Volume, 10=Pan)
        if e.get("_num_slider") is not None and not point_matches(e, spec):
            want_num = 7 if spec["kind"] == "volume" else (10 if spec["kind"] == "pan" else None)
            if want_num is not None:
                _step_ael_slider(b, e["_num_slider"], want_num)
                b.sleep(0.02)
                # Re-read row after changing parameter number
                after2 = _read_all(b, view)
                rem2 = [_pub(x) for x in before]
                added2 = []
                for x in after2:
                    px = _pub(x)
                    if px in rem2:
                        rem2.remove(px)
                    else:
                        added2.append(x)
                if len(added2) == 1:
                    e = added2[0]
        if not point_matches(e, spec):
            raise RuntimeError(f"Logic created an automation point for a different parameter: {e.get('labels')}")
        if pos(e) != ui.position(point["bar"], point["beat"]):
            if e.get("_pos_sliders") and len(e["_pos_sliders"]) >= 4:
                _tbl = e["_table"]
                _cols = _column_titles(b, _tbl)
                _pos_ci = _cols.index("position") if "position" in _cols else 2
                _before_pos = [(x["bar"], x["beat"], x["div"], x["tick"], x["value"]) for x in before]
                def _refetch_pos(seg_idx: int) -> Any:
                    rem = list(_before_pos)
                    for r in list(b.attr(_tbl, "AXRows") or []):
                        pe = _parse_logic_ael_row(b, _tbl, r, _cols)
                        if pe is None:
                            continue
                        key = (pe["bar"], pe["beat"], pe["div"], pe["tick"], pe["value"])
                        if key in rem:
                            rem.remove(key)
                            continue
                        if pe.get("_pos_sliders") and len(pe["_pos_sliders"]) > seg_idx:
                            return pe["_pos_sliders"][seg_idx]
                    return None
                b.set_attr(e["_table"], "AXSelectedRows", [e["_row"]])
                b.sleep(0.02)
                for seg_i, want in enumerate((point["bar"], point["beat"], 1, 1)):
                    sl_live = _refetch_pos(seg_i) or e["_pos_sliders"][seg_i]
                    _step_ael_slider(b, sl_live, int(want), refetch=lambda idx=seg_i: _refetch_pos(idx))
                b.sleep(0.02)
            else:
                _write_position(b, e, point["bar"], point["beat"])
        hits = [x for x in _event_rows(b, win) if point_matches(x, spec) and pos(x) == ui.position(point["bar"], point["beat"])]
        if len(hits) != 1:
            raise RuntimeError("New automation point did not reach the requested position")
        _write_auto_value(b, hits[0], spec, point["value"])
    finally:
        if original is not None:
            ui.restore_playhead(original)


@_revealing(True)
def add_automation_points(track_name: str, points: list[dict[str, Any]], parameter: str = "volume",
                          plugin: str | None = None, replace: bool = False, confirm: bool = False) -> dict[str, Any]:
    """Add automation points [{'bar': 5, 'beat': 1, 'value': -6}] for volume (dB), pan (-64 to 63) or a plugin parameter. replace=True edits existing points at the same positions. Dry run unless confirm=True; reads select the track and show its automation."""
    ui.reject_master(track_name)
    ui.require_bool(confirm, "confirm")
    ui.require_bool(replace, "replace")
    spec = automation_parameter(parameter, plugin)
    plan_points(points, [], spec, replace)
    b = ui.connect()
    with _automation_view(b, track_name, spec) as view:
        existing = _filtered(b, view, spec)
        plan = plan_points(points, existing, spec, replace)
        if not confirm:
            out = ui.preview("add_automation_points", {"track": view["track"], "parameter": spec, "points": plan,
                             "source": view["source"]}, [_pub(e) for e in existing])
            if any(p["action"] == "conflict" for p in plan):
                out["ok"] = False
                out["error"] = "Some positions already have automation. Pass replace=True to edit them."
            if view["window"] is None and any(p["action"] == "create" for p in plan):
                out["warning"] = UNAVAILABLE
            return out
        if any(p["action"] == "conflict" for p in plan):
            raise ValueError("Some positions already have automation. Pass replace=True to edit them; nothing was changed.")
        if view["window"] is None and any(p["action"] == "create" for p in plan):
            raise RuntimeError(UNAVAILABLE + " Nothing was changed.")
        error = None
        try:
            for p in plan:
                if p["action"] == "create":
                    _create_point(b, view, spec, p)
                elif p["action"] == "edit":
                    hits = [e for e in _filtered(b, view, spec) if pos(e) == ui.position(p["bar"], p["beat"])]
                    if len(hits) != 1:
                        raise RuntimeError("Automation point changed or disappeared")
                    _write_auto_value(b, hits[0], spec, p["value"])
        except Exception as exc:
            error = str(exc)
        after = _filtered(b, view, spec)
        ok = all(any(pos(e) == ui.position(p["bar"], p["beat"]) and values_match(spec, e["value"], p["value"])
                     for e in after) for p in plan)
        out = ui.result("add_automation_points", ok and error is None, track=view["track"], parameter=spec,
                        plan=plan, after=[_pub(e) for e in after])
        if error:
            out["error"] = error
        return out


def select_points_for_delete(points: list[dict[str, Any]], bar: int | None = None, beat: int = 1,
                             start_bar: int | None = None, end_bar: int | None = None) -> list[dict[str, Any]]:
    if bar is not None:
        if start_bar is not None or end_bar is not None:
            raise ValueError("Use either bar/beat or start_bar/end_bar, not both")
        at = ui.position(bar, beat)
        return [p for p in points if pos(p) == at]
    if start_bar is None or end_bar is None:
        raise ValueError("Pass bar, or both start_bar and end_bar (inclusive)")
    s, e = ui.integer(start_bar, "start_bar"), ui.integer(end_bar, "end_bar")
    if e < s:
        raise ValueError("end_bar must be >= start_bar")
    return [p for p in points if s <= p["bar"] <= e]


@_revealing(True)
def delete_automation_points(track_name: str, parameter: str = "volume", plugin: str | None = None,
                             bar: int | None = None, beat: int = 1, start_bar: int | None = None,
                             end_bar: int | None = None, confirm: bool = False) -> dict[str, Any]:
    """Delete automation points of one parameter at a bar/beat or within an inclusive bar range. Dry run unless confirm=True."""
    ui.reject_master(track_name)
    ui.require_bool(confirm, "confirm")
    spec = automation_parameter(parameter, plugin)
    select_points_for_delete([], bar, beat, start_bar, end_bar)
    b = ui.connect()
    with _automation_view(b, track_name, spec) as view:
        before = _read_all(b, view)
        targets = select_points_for_delete([e for e in before if point_matches(e, spec)], bar, beat, start_bar, end_bar)
        plan = {"track": view["track"], "parameter": spec, "delete": [_pub(e) for e in targets]}
        if not confirm:
            return ui.preview("delete_automation_points", plan)
        if not targets:
            if view["window"] is None and not before:
                return ui.result("delete_automation_points", False, error=UNAVAILABLE)
            return ui.result("delete_automation_points", True, **plan, changed=False)
        error = None
        try:
            for t in targets:
                current = [e for e in _read_all(b, view) if _pub(e) == _pub(t)]
                if len(current) != 1:
                    raise RuntimeError("Automation point is missing or ambiguous")
                e = current[0]
                if view["window"] is not None:
                    _select_event(b, e)
                    selected = b.attr(e["_table"], "AXSelectedRows")
                    if selected is None or len(list(selected)) != 1 or not ui.same(list(selected)[0], e["_row"]):
                        raise RuntimeError("Could not verify exclusive selection of the automation point")
                    ael_edit = next((n for n in ui.walk(b, view["window"], depth=6, budget=300)
                                     if b.role(n) == "AXMenuButton" and ui.norm(b.attr(n, "AXDescription")) == "edit"), None)
                    if ael_edit is not None:
                        pm.select_popup_path(b, ael_edit, ["Delete"], verify=False)
                        b.sleep(0.15)
                    else:
                        ui.press_menu(b, [["Edit", "Delete"]])
                else:
                    ui.double_click(b, e["_row"])
        except Exception as exc:
            error = str(exc)
        after = [_pub(e) for e in _read_all(b, view)]
        expected = [_pub(e) for e in before]
        for t in targets:
            expected.remove(_pub(t))
        out = ui.result("delete_automation_points", after == expected and error is None, **plan, after=after)
        if error:
            out["error"] = error
        return out


DELETE_ALL_PATH = ["Mix", "Delete Automation", "Delete All Automation on Selected Track"]


def delete_all_track_automation(track_name: str, confirm: bool = False) -> dict[str, Any]:
    """Delete all automation on exactly one track with Mix > Delete Automation > Delete All Automation on Selected Track. Never uses the all-tracks command. Master is blocked. Dry run unless confirm=True."""
    ui.reject_master(track_name)
    ui.require_bool(confirm, "confirm")
    b = ui.connect()
    _, name = _header(b, track_name)
    ui.reject_master(name)
    if not confirm:
        return ui.preview("delete_all_track_automation",
                          {"track": name, "command": " > ".join(DELETE_ALL_PATH),
                           "effect": "Removes all automation parameters from this track"})
    from .appearance import selected_tracks
    _, name = ui.select_track(b, name)
    if [ui.norm(x) for x in selected_tracks()] != [ui.norm(name)]:
        raise RuntimeError("Track selection changed; nothing was deleted")
    before = ui.menu_state(b, [DELETE_ALL_PATH])
    if before is None:
        raise RuntimeError("Delete All Automation on Selected Track menu command not found")
    if not before["enabled"]:
        return ui.result("delete_all_track_automation", False, track=name,
                         error="The delete command is disabled; the track may have no automation. Nothing was changed.")
    def _undo_title() -> str:
        try:
            from . import history
            return str(history.get_undo_status().get("undo_title") or "")
        except Exception:
            return ""

    for w in b.windows():
        if " - tracks" in str(b.title(w) or "").lower():
            b.perform(w, "AXRaise")
            break
    undo_before = _undo_title()
    ds = ui.dialogs(b)
    ui.press_menu(b, [DELETE_ALL_PATH])
    fresh = [d for d in ui.dialogs(b) if not ui.contains(ds, d)]
    if fresh:
        return ui.result("delete_all_track_automation", False, track=name,
                         error="Logic opened a dialog that was left for the user to answer.",
                         dialog_text=ui.texts(b, fresh[0]))
    remaining_items = ui.submenu_items(b, ["Mix", "Delete Automation"])
    relevant = [i for i in remaining_items if ui.norm(i["title"]) in (
        "delete all automation on selected track", "delete visible automation on selected track")]
    lane = _lane_points(b, name)
    open_win = _automation_window(b)
    open_rows = _event_rows(b, open_win) if open_win is not None else []
    # Closed Cocoa menus often keep stale AXEnabled=True after AXPress; accept either disabled
    # menu items OR Logic's Edit > Undo title confirming Delete Automation ran.
    commands_disabled = bool(relevant) and all(not i["enabled"] for i in relevant)
    undo_after = ""
    undo_confirmed = False
    for _ in range(10):
        undo_after = _undo_title()
        ua_low = undo_after.lower()
        if undo_after and "delete" in ua_low and "automation" in ua_low:
            undo_confirmed = True
            break
        b.sleep(0.05)
    if not (commands_disabled or undo_confirmed) and not lane and not open_rows:
        # Independent fallback: verify via AEL that 0 automation events remain on this track
        try:
            with _automation_view(b, name, None) as v:
                if v["window"] is not None and len(_read_all(b, v)) == 0:
                    undo_confirmed = True
        except Exception:
            pass
    ok = (commands_disabled or undo_confirmed) and not lane and not open_rows
    out = ui.result("delete_all_track_automation", ok, track=name,
                    verification="per-track Delete Automation commands, Edit > Undo confirmation, and exposed lane/list points")
    if not ok:
        out["note"] = "Deletion could not be fully verified. Check the track's automation before retrying."
    return out
