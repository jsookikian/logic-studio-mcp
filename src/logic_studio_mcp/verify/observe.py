"""Independent read-backs of real Logic state (AX, MCU, file system).

Observers read Logic directly through low-level accessibility helpers instead of trusting the
return value of the tool under test. Every observer is lazy-imported so the harness can be
imported and unit-tested offline on any platform.
"""
from __future__ import annotations

from .. import log as _log

import plistlib
import subprocess
from pathlib import Path
from typing import Any


def _regions_mod():
    from .. import regions
    return regions


_LOGIC_APP_CACHE: tuple[float, Any] = (0.0, None)


def clear_cache() -> None:
    global _LOGIC_APP_CACHE
    _LOGIC_APP_CACHE = (0.0, None)


def logic_app() -> Any:
    global _LOGIC_APP_CACHE
    import time
    now = time.monotonic()
    if _LOGIC_APP_CACHE[1] is not None and (now - _LOGIC_APP_CACHE[0]) < 2.0:
        return _LOGIC_APP_CACHE[1]
    from ..plugins import _get_logic_app
    el = _get_logic_app(activate=False)[1]
    _LOGIC_APP_CACHE = (now, el)
    return el


def open_project_state() -> dict[str, Any]:
    from ..save import get_open_project
    return get_open_project(timeout_s=3.0)


def track_names() -> list[str]:
    """Track header names in arrange order (AX)."""
    from ..appearance import _header_names
    return list(_header_names(logic_app()))


from ..preconditions import Preconditions as _Pre, with_preconditions as _with_pre


@_with_pre(_Pre(panes={'Mixer': True}, preserve_windows=False))
def mixer_strips() -> list[dict[str, Any]]:
    """Mixer channel strips read through AX: name, volume text, mute, solo, plugin names."""
    from ..plugins import _attr, _children, _get_mixer_layout_area, _get_strip_plugins
    la = _get_mixer_layout_area(logic_app())
    out = []
    for idx, strip in enumerate(_children(la), 1):
        item: dict[str, Any] = {"index": idx, "name": str(_attr(strip, "AXDescription") or "").strip()}
        for ch in _children(strip):
            d = str(_attr(ch, "AXDescription") or "")
            if d == "mute":
                item["mute"] = str(_attr(ch, "AXValue") or "") == "on"
            elif d == "solo":
                item["solo"] = str(_attr(ch, "AXValue") or "") == "on"
            elif d == "volume fader level":
                item["volume"] = str(_attr(ch, "AXTitle") or "")
        try:
            item["plugins"] = [p["name"] for p in _get_strip_plugins(strip)]
        except Exception:
            item["plugins"] = []
        out.append(item)
    return out


def mixer_strip(name: str) -> dict[str, Any] | None:
    q = name.strip().lower()
    strips = mixer_strips()
    for s in strips:
        if s["name"].lower() == q:
            return s
    for s in strips:
        if q and q in s["name"].lower():
            return s
    return None


def lane_regions() -> dict[str, list[str]]:
    """Regions per track lane in the Tracks area (AX layout items), with their descriptions."""
    r = _regions_mod()
    out: dict[str, list[str]] = {}
    for name, la in r._track_lanes(logic_app()):
        regs = [str(r._attr(it, "AXDescription") or "") for it in r._lane_regions(la)]
        if name not in out:
            out[name] = regs
        elif regs:
            out[name].extend(regs)
    return out


def region_count(track: str | None = None) -> int:
    lanes = lane_regions()
    if track is None:
        return sum(len(v) for v in lanes.values())
    q = track.strip().lower()
    for name, regs in lanes.items():
        if name.lower() == q:
            return len(regs)
    for name, regs in lanes.items():
        if q in name.lower():
            return len(regs)
    return 0


def selected_regions() -> list[tuple[str, int, str]]:
    r = _regions_mod()
    return list(r._selected_regions(logic_app()))


def region_inspector() -> dict[str, Any]:
    return _regions_mod().get_region_inspector()


def inspector_param(name_prefix: str) -> Any:
    for row in region_inspector().get("params", []):
        if str(row.get("name", "")).lower().startswith(name_prefix.lower()):
            return row.get("value")
    return None


def playhead() -> dict[str, Any]:
    return _regions_mod().get_playhead()


def markers() -> list[dict[str, Any]]:
    from ..markers import list_markers
    return list(list_markers().get("markers") or [])


def undo_status() -> dict[str, Any]:
    from ..history import get_undo_status
    return get_undo_status()


_MCU: Any = None


def mcu() -> Any:
    """Shared MCU connection for read-back (the server's own connection when it has one)."""
    global _MCU
    try:
        from .. import server as _srv
        obj = getattr(_srv, "_mcu", None)
        if obj is not None and hasattr(obj, "get_mixer_state"):
            if not getattr(obj, "_connected", False):
                obj.connect()
            return obj
    except Exception:
        pass
    if _MCU is None:
        from ..mcu import LogicMcu
        _MCU = LogicMcu()
        _MCU.connect()
    return _MCU


def mcu_state(wait_s: float = 0.25) -> dict[str, Any]:
    m = mcu()
    if getattr(m, "state", None) is not None and getattr(m.state, "rx_count", 0) > 0:
        return m.get_mixer_state(wait_s=min(wait_s, 0.05))
    return m.get_mixer_state(wait_s=wait_s)


def master_fader() -> dict[str, Any]:
    m = mcu()
    if getattr(m, "_use_daemon", False):
        try:
            m._pull_daemon_state()
        except Exception:
            pass
    st = getattr(m, "state", None)
    if st is not None and getattr(st, "rx_count", 0) > 0:
        raw = int(st.faders[8])
        return {"fader_raw": raw, "fader_db": m.fader_table.raw_to_db(raw)}
    return dict(mcu_state(0.4).get("master_readonly") or {})


def mcu_channel_for(track: str) -> int | None:
    """MCU channel (1..8) whose LCD name matches the track; auto-banks across Logic banks if needed."""
    import time as _time
    q = "".join(c for c in track.lower() if c.isalnum())

    def _match(st: dict[str, Any]) -> int | None:
        for ch in st.get("channels", []):
            n = "".join(c for c in str(ch.get("name") or "").lower() if c.isalnum())
            if n and (n == q or q.startswith(n) or n.startswith(q[: max(1, len(n))])):
                return int(ch["channel"])
        return None

    m = mcu()
    st = mcu_state()
    found = _match(st)
    if found is not None:
        return found
    # Instant check only (do not spend 6s banking MCU when Inspector AX handles any track)
    return None


def appearance(track: str) -> dict[str, Any]:
    from ..appearance import read_track_appearance
    return read_track_appearance(track)


def track_plugins(track: str) -> list[str]:
    from .. import plugins as P
    try:
        _, app_el = P._get_logic_app(activate=False)
        strip, _ = P._find_channel_strip(app_el, track)
        slots = P._get_strip_plugins(strip)
        return [str(s["name"]) for s in slots]
    except Exception:
        pass
    res = P.list_track_plugins(track)
    plugs = res.get("plugins") or res.get("inserts") or []
    names = []
    for p in plugs:
        names.append(str(p.get("name") if isinstance(p, dict) else p))
    return names


def project_metadata(project: str | Path) -> dict[str, Any]:
    p = Path(project)
    mp = p / "Alternatives" / "000" / "MetaData.plist"
    if not mp.is_file():
        return {}
    try:
        return dict(plistlib.loads(mp.read_bytes()))
    except Exception:
        return {}


def project_data_mtime(project: str | Path) -> float:
    p = Path(project) / "Alternatives" / "000" / "ProjectData"
    return p.stat().st_mtime if p.is_file() else 0.0


def logic_version() -> str | None:
    try:
        out = _log.subprocess_run(
            ["defaults", "read", "/Applications/Logic Pro.app/Contents/Info", "CFBundleShortVersionString"],
            capture_output=True, text=True, timeout=5,
        )
        v = out.stdout.strip()
        return v or None
    except Exception:
        return None


def logic_windows() -> list[str]:
    from ..plugins import _attr
    app = logic_app()
    return [str(_attr(w, "AXTitle") or "") for w in list(_attr(app, "AXWindows") or [])]
