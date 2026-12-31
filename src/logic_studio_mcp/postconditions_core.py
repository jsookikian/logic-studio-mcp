"""Fresh-read postconditions for core mixing write tools.

After a core mixing write returns, the shared outcome layer calls :func:`check` which
performs ONE cheap fresh read of the target from Logic through the readers below and
compares that observation with the value the caller requested. The tool's own returned
dictionary is never used as evidence (only to identify the resolved target, e.g. the slot
number a plugin landed in). Missing observations are reported as unverified, never confirmed.

No bounces or audio analysis are added; bounce_section only stats the file it wrote.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

CORE_MIXING_WRITES = frozenset({
    "set_fader_db", "set_pan", "set_mute", "set_solo",
    "set_channel_eq_band", "set_plugin_param",
    "insert_plugin", "remove_plugin", "toggle_plugin_bypass",
    "add_track_send", "set_send_level", "set_send_position",
    "create_aux_track", "create_track_stack", "create_stack",
    "flatten_stack", "flatten_track_stack", "set_stack_collapsed",
    "write_fader_ride", "write_send_ride", "write_plugin_param_ride",
    "bounce_section",
})

_MISSING = object()


# ----------------------------------------------------------------- helpers
def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("\u2212", "-").replace("\u221e", "inf")
    if "inf" in s.lower():
        return float("-inf") if s.startswith("-") else float("inf")
    m = re.search(r"[+-]?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip().lower())


def _plugin_key(name: Any) -> str:
    """Normalize a plugin name for exact comparison (drops a trailing format suffix only)."""
    s = _norm(name)
    if ">" in s:
        parts = [p.strip() for p in s.split(">") if p.strip()]
        parts = [p for p in parts if p not in ("mono", "stereo", "mono->stereo", "dual mono", "5.1")]
        s = parts[-1] if parts else s
    s = re.sub(r"\s*\((mono|stereo|mono->stereo)\)$", "", s)
    return s


def _bus_num(b: Any) -> int | None:
    s = _norm(b)
    m = re.search(r"(\d+)", s)
    return int(m.group(1)) if m else None


# ----------------------------------------------------------------- shared readers (fresh observations)
def read_strip_controls(track: str | None, channel: int | None) -> dict[str, Any]:
    """Fresh read of fader dB, pan, mute, solo.

    Prefers the Inspector AX strip when it currently shows the track (independent of MCU,
    no selection change). Otherwise uses the Mackie Control feedback state for the bank
    channel, but only when the LCD name matches the requested track.
    """
    obs: dict[str, Any] = {"source": None}
    if track:
        try:
            from .plugins import _get_logic_app, _get_main_window
            from .routing import _attr, _children, _scan_inspector_for_track, _parse_fader_level_db
            from .locale_strings import ui as _L
            _, app = _get_logic_app(activate=False)
            win = _get_main_window(app)
            insp = next((c for c in _children(win) if _attr(c, "AXDescription") == _L("Inspector")), None)
            hit = _scan_inspector_for_track(insp, track) if insp is not None else None
            if hit is not None and _norm(hit[1]) == _norm(track):
                d: dict[str, Any] = {"source": "inspector_ax", "track": hit[1]}
                for c in _children(hit[0]):
                    role = _attr(c, "AXRole")
                    desc = _norm(_attr(c, "AXDescription"))
                    if role == "AXButton" and desc == "mute":
                        d["mute"] = _norm(_attr(c, "AXValue")) in ("on", "1", "true")
                    elif role == "AXButton" and desc == "solo":
                        d["solo"] = _norm(_attr(c, "AXValue")) in ("on", "1", "true")
                    elif role == "AXSlider" and desc == "pan":
                        v = _attr(c, "AXValue")
                        d["pan"] = int(round(float(v))) if v is not None else None
                    elif role == "AXTextField" and desc == "volume fader level":
                        d["fader_db"] = _parse_fader_level_db(str(_attr(c, "AXTitle") or _attr(c, "AXValue") or ""))
                if any(k in d for k in ("mute", "pan", "fader_db")):
                    return d
        except Exception as exc:
            obs["inspector_error"] = f"{type(exc).__name__}: {exc}"
    try:
        from .verify import observe
        st = observe.mcu_state(0.2)
        chans = st.get("channels") or []
        ch = None
        if channel is not None and 1 <= int(channel) <= 8:
            ch = chans[int(channel) - 1]
            if track and not _mcu_name_matches(ch.get("name"), track):
                obs["mcu_name_mismatch"] = ch.get("name")
                ch = None
        elif track:
            for c in chans:
                if _mcu_name_matches(c.get("name"), track):
                    ch = c
                    break
        if ch is not None:
            return {"source": "mcu_feedback", "track": ch.get("name"), "fader_db": ch.get("fader_db"),
                    "pan": ch.get("pan"), "mute": ch.get("mute"), "solo": ch.get("solo")}
    except Exception as exc:
        obs["mcu_error"] = f"{type(exc).__name__}: {exc}"
    return obs


def _mcu_name_matches(lcd: Any, track: Any) -> bool:
    """Exact match, prefix truncation, or Logic's 6-char MCU LCD abbreviation."""
    from .mcu import mcu_name_match_score
    return mcu_name_match_score(lcd, track) > 0


def read_plugins(track: str) -> dict[str, Any]:
    """Fresh read of Audio FX slots on a track: Inspector AX if visible there, else Mixer AX."""
    try:
        from . import plugins as P
        ins = P.inspector_track_plugins(track)
        if ins is not None:
            return {"source": "inspector_ax_slots", "slots": ins}
    except Exception:
        pass
    # Mixer fallback only when the Mixer pane is already visible: reading must never open panes.
    if not _mixer_visible():
        return {"source": None, "error": "track not shown in Inspector and Mixer pane hidden"}
    try:
        from . import plugins as P
        _, app = P._get_logic_app(activate=False)
        strip, matched = P._find_channel_strip(app, track, strict=True)
        if _norm(matched) != _norm(track):
            return {"source": None, "error": f"Mixer strip {matched!r} is not an exact match for {track!r}"}
        slots = P._get_strip_plugins(strip)
        return {"source": "mixer_ax_slots", "slots": [{"slot": s.get("slot"), "name": s.get("name"),
                                                        "bypassed": s.get("bypassed")} for s in slots],
                "track": matched}
    except Exception as exc:
        return {"source": None, "error": f"{type(exc).__name__}: {exc}"}


def _mixer_visible() -> bool:
    try:
        from .preconditions import get_pane_states
        from .plugins import _get_logic_app
        _, app = _get_logic_app(activate=False)
        return get_pane_states(app, ("Mixer",)).get("Mixer") is True
    except Exception:
        return False


def read_sends(track: str) -> dict[str, Any]:
    try:
        from .routing import _inspector_sends
        ins = _inspector_sends(track)
        if ins is not None:
            return {"source": "inspector_ax_sends", "sends": ins}
    except Exception:
        pass
    if not _mixer_visible():
        return {"source": None, "error": "track not shown in Inspector and Mixer pane hidden"}
    try:
        from . import plugins as P
        from .routing import _get_strip_sends
        _, app = P._get_logic_app(activate=False)
        strip, _m = P._find_channel_strip(app, track, strict=True)
        if _norm(_m) != _norm(track):
            return {"source": None, "error": f"Mixer strip {_m!r} is not an exact match for {track!r}"}
        return {"source": "mixer_ax_sends", "sends": _get_strip_sends(strip)}
    except Exception as exc:
        return {"source": None, "error": f"{type(exc).__name__}: {exc}"}


def read_mixer_strip_names() -> list[str] | None:
    """Mixer channel-strip names, only if the Mixer is already in the AX tree (never opens it).

    Aux channel strips exist only in the Mixer, not in the arrange track headers.
    """
    try:
        from .plugins import _attr, _children, _get_logic_app, _get_main_window, _find_layout_area
        from .locale_strings import ui as _L
        _, app = _get_logic_app(activate=False)
        win = _get_main_window(app)
        mixer = next((c for c in _children(win) if _attr(c, "AXRole") == "AXGroup"
                      and _attr(c, "AXDescription") == _L("Mixer")), None)
        if mixer is None:
            return None
        la = _find_layout_area(mixer)
        if la is None:
            return None
        out = []
        for s in _children(la):
            desc = str(_attr(s, "AXDescription") or "").strip()
            for k in _children(s):
                if _attr(k, "AXRole") == "AXTextField" and _attr(k, "AXDescription") == _L("name"):
                    nv = str(_attr(k, "AXValue") or "").strip()
                    if nv:
                        desc = nv
                    break
            out.append(desc)
        return out
    except Exception:
        return None


def read_headers() -> list[str] | None:
    try:
        from .appearance import _header_names
        from .plugins import _get_logic_app
        _, app = _get_logic_app(activate=False)
        return list(_header_names(app))
    except Exception:
        return None


def read_disclosure(stack: str) -> bool | None:
    try:
        from .appearance import _attr, _children, _find_header
        from .plugins import _get_logic_app
        _, app = _get_logic_app(activate=False)
        h, _ = _find_header(app, stack)
        tri = next((c for c in _children(h) if _attr(c, "AXRole") == "AXDisclosureTriangle"), None)
        if tri is None:
            return None
        v = _attr(tri, "AXValue")
        return None if v is None else bool(v)
    except Exception:
        return None


def read_undo_title() -> str | None:
    try:
        from .history import get_undo_status
        t = get_undo_status().get("undo_title")
        return None if t is None else str(t)
    except Exception:
        return None



def _read_eq_band_fresh(track: str | None, band: Any, parameter: Any, before_seq: int | None) -> dict[str, Any] | None:
    """Confirm a Channel EQ write from TouchOSC page 4 ONLY when the echo arrived AFTER before_seq.

    A stale cached value (sequence <= before_seq) is never accepted as confirmation.
    """
    if not track or before_seq is None:
        return None
    try:
        from .plugins import _osc_controller_or_none
        from .osc_surface import canonical_eq_band, eq_addresses
        ctrl = _osc_controller_or_none()
        if ctrl is None or not ctrl.link.is_connected():
            return None
        canonical = canonical_eq_band(band)
        pair = eq_addresses(canonical, str(parameter or ""))
        if pair is None:
            return None
        c_addr, d_addr = pair
        p4 = ctrl._latest_text("/4/trackname")
        p3 = ctrl._latest_text("/3/trackname")
        shown = p4 or p3
        if not shown or _norm(shown) != _norm(track) or (p3 and _norm(p3) != _norm(track)):
            return None
        e_disp = ctrl.link.latest(d_addr)
        e_ctrl = ctrl.link.latest(c_addr)
        disp_seq = getattr(e_disp, "sequence", -1) if e_disp is not None else -1
        ctrl_seq = getattr(e_ctrl, "sequence", -1) if e_ctrl is not None else -1
        if disp_seq <= before_seq and ctrl_seq <= before_seq:
            # Stale cache: no echo received since the write started.
            return None
        return {
            "route": "osc_post_write_echo",
            "track": shown,
            "band": canonical,
            "parameters": {
                _norm(parameter): {
                    "control": ctrl._latest_num(c_addr),
                    "display": ctrl._latest_text(d_addr),
                    "disp_seq": disp_seq,
                    "ctrl_seq": ctrl_seq,
                    "before_seq": before_seq,
                }
            },
        }
    except Exception:
        return None

# ----------------------------------------------------------------- checks
def _result(name: str, expected: Any, actual: Any, source: Any, status: str, t0: float, **extra: Any) -> dict[str, Any]:
    d = {"status": status, "verified": True if status == "confirmed" else (False if status == "mismatch" else None),
         "name": name, "source": source, "expected": expected, "actual": actual,
         "elapsed_ms": int(round((time.perf_counter() - t0) * 1000)), "fresh_read": True}
    d.update(extra)
    return d


def _verdict(name: str, expected: Any, actual: Any, source: Any, observed: bool, match: bool, t0: float, **extra: Any) -> dict[str, Any]:
    status = "unverified" if not observed else ("confirmed" if match else "mismatch")
    return _result(name, expected, actual, source, status, t0, **extra)


def _generic_slot(slot: dict[str, Any]) -> bool:
    return _plugin_key(slot.get("name")) in ("audio plug-in", "audio plugin", "")


def _slot_names_match(want: Any, got: Any, *, inspector: bool = False) -> bool:
    w, g = _plugin_key(want), _plugin_key(got)
    if not w or not g or g in ("audio plug-in", "audio plugin"):
        return False
    if w == g:
        return True
    # Logic abbreviates long names in Inspector slots, for example to ten characters.
    return bool(inspector and len(g) >= 9 and w.startswith(g.rstrip("….")))


def _fresh_verification_slots(track: str) -> dict[str, Any]:
    from . import plugins as P
    try:
        ins = P.read_inspector_slots_selecting(track)
        if ins is not None:
            return {"source": "inspector_ax_slots", "slots": ins}
    except Exception:
        pass
    try:
        _, app = P._get_logic_app(activate=False)
        strip, matched = P._find_channel_strip(app, track, strict=True)
        if _norm(matched) != _norm(track):
            return {"source": None, "slots": None}
        slots = [{"slot": s.get("slot"), "name": s.get("name"),
                  "bypassed": None if _plugin_key(s.get("name")) in ("audio plug-in", "audio plugin", "") else s.get("bypassed")}
                 for s in P._get_strip_plugins(strip)]
        return {"source": "mixer_ax_slots", "slots": slots}
    except Exception as exc:
        return {"source": None, "slots": None, "error": f"{type(exc).__name__}: {exc}"}


def _numeric_slot(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _resolve_verification_slot(track: str, obs: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    from . import plugins as P
    if obs.get("source") == "inspector_ax_slots" and not _generic_slot(entry):
        return entry
    if not _generic_slot(entry):
        return entry
    details = P.read_mixer_slot_details(track, int(entry["slot"]))
    entry.update(name=details.get("name") or "", bypassed=details.get("bypassed"))
    obs["source"] = "mixer_slot_plugin_details"
    return entry


def _check_insert_or_bypass(name: str, kw: dict[str, Any], result: dict[str, Any],
                            before: dict[str, Any] | None, t0: float) -> dict[str, Any]:
    track = kw.get("track_name") or kw.get("track")
    last: dict[str, Any] | None = None
    # Logic can update the slot list shortly after the write returns.
    for attempt in range(3):
        obs = _fresh_verification_slots(track) if track else {"source": None, "slots": None}
        slots = obs.get("slots")
        inspector = obs.get("source") == "inspector_ax_slots"

        if name == "insert_plugin":
            want = _plugin_key(kw.get("plugin_name"))
            before_n = (before or {}).get("count")
            observed = isinstance(slots, list) and before_n is not None
            match = False
            if observed and want:
                added = len(slots) > before_n
                if added:
                    # Appended inserts normally occupy the last slot. Read only as needed.
                    for entry in reversed(slots):
                        if _generic_slot(entry):
                            _resolve_verification_slot(track, obs, entry)
                        if _slot_names_match(want, entry.get("name"), inspector=inspector):
                            match = True
                            break
                previous = (before or {}).get("names") or []
                if match and inspector and before and before.get("inspector_names") is not None:
                    previous = before["inspector_names"]
                    current = [_plugin_key(s.get("name")) for s in slots]
                    old_count = sum(1 for n in previous if _slot_names_match(want, n, inspector=True))
                    new_count = sum(1 for n in current if _slot_names_match(want, n, inspector=True))
                    match = new_count > old_count
                if not match and added and any(_generic_slot(s) for s in slots):
                    observed = False
            names = [_plugin_key(s.get("name")) for s in slots] if isinstance(slots, list) else None
            expected = f"{want} present (slot count > {before_n})" if before_n is not None else f"{want} present"
            last = _verdict(name, expected, names, obs.get("source"), bool(observed), bool(match), t0)
        else:
            want = kw.get("bypassed")
            requested = kw.get("slot_or_name")
            number = _numeric_slot(requested)
            hit = None
            got = None
            if isinstance(slots, list):
                if number is None and isinstance(requested, str) and requested.strip():
                    req_base, req_occ = _parse_name_occurrence(requested)
                    candidates = []
                    for entry in slots:
                        if _generic_slot(entry):
                            _resolve_verification_slot(track, obs, entry)
                        if _slot_names_match(req_base, entry.get("name"), inspector=inspector):
                            candidates.append(entry)
                    if req_occ is not None and req_occ <= len(candidates):
                        hit = candidates[req_occ - 1]
                    elif len(candidates) == 1:
                        hit = candidates[0]
                if hit is None:
                    number = number if number is not None else _numeric_slot(result.get("slot"))
                    if number is not None:
                        hit = next((s for s in slots if s.get("slot") == number), None)
                if hit is not None:
                    if _generic_slot(hit):
                        _resolve_verification_slot(track, obs, hit)
                    if hit.get("bypassed") is not None:
                        got = bool(hit["bypassed"])
            if want is None:
                b0 = (before or {}).get("bypassed")
                match = got is not None and b0 is not None and got is not bool(b0)
                expected = f"toggled from {b0}"
            else:
                match = got is not None and got is bool(want)
                expected = bool(want)
            last = _verdict(name, expected, got, obs.get("source"), got is not None, bool(match), t0)
        if last["status"] == "confirmed":
            return last
        # A failed write that did not insert anything should not repeatedly open windows.
        if name == "insert_plugin" and isinstance(slots, list) and (before or {}).get("count") is not None:
            if len(slots) > before["count"]:
                return last
        if name == "toggle_plugin_bypass" and obs.get("source") == "mixer_slot_plugin_details":
            return last
        if attempt < 2:
            time.sleep(0.25)
    assert last is not None
    return last


def _parse_name_occurrence(raw: Any) -> tuple[str, int | None]:
    if not isinstance(raw, str):
        return "", None
    s = raw.strip()
    if "#" in s:
        base, _, occ = s.rpartition("#")
        if base.strip() and occ.strip().isdigit() and int(occ.strip()) >= 1:
            return base.strip(), int(occ.strip())
    return s, None


def _removal_chain(track: str) -> dict[str, Any]:
    obs = _fresh_verification_slots(track)
    slots = obs.get("slots")
    if not isinstance(slots, list):
        return {"source": obs.get("source"), "names": None}
    names = []
    for entry in slots:
        if _generic_slot(entry):
            try:
                _resolve_verification_slot(track, obs, entry)
            except Exception:
                entry["name"] = ""
        names.append(_plugin_key(entry.get("name")))
    return {"source": obs.get("source"), "names": names}


def _check_remove_plugin(kw: dict[str, Any], before: dict[str, Any] | None, t0: float) -> dict[str, Any]:
    track = kw.get("track_name") or kw.get("track")
    before = before or {}
    previous = before.get("removal_names", before.get("names"))
    count = before.get("count")
    expected: Any = f"{count - 1} slots" if isinstance(count, int) else "one fewer slot"
    target = kw.get("slot_or_name")
    idx: int | None = None
    generic = ("audio plug-in", "audio plugin", "")

    if isinstance(previous, list):
        number = _numeric_slot(target)
        if number is not None:
            if 1 <= number <= len(previous):
                idx = number - 1
        elif isinstance(target, str):
            tgt_base, tgt_occ = _parse_name_occurrence(target)
            key = _plugin_key(tgt_base)
            matches = [i for i, n in enumerate(previous) if n == key]
            inspector = before.get("removal_source") == "inspector_ax_slots"
            if not matches:
                matches = [i for i, n in enumerate(previous)
                           if n not in generic and _slot_names_match(key, n, inspector=inspector)]
            if not matches and key:
                matches = [i for i, n in enumerate(previous) if n not in generic and key in n]
            if matches:
                if tgt_occ is not None:
                    idx = matches[tgt_occ - 1] if tgt_occ <= len(matches) else None
                else:
                    idx = matches[0]

    if isinstance(previous, list) and idx is not None:
        expected = previous[:idx] + previous[idx + 1:]

    last = None
    for attempt in range(3):
        obs = _removal_chain(track) if track else {"source": None, "names": None}
        current = obs.get("names")
        observed = (isinstance(previous, list) and isinstance(current, list)
                    and idx is not None and not any(n in generic for n in previous)
                    and not any(n in generic for n in current))
        match = False
        if observed:
            wanted = expected
            if len(current) == len(wanted):
                mixed = before.get("removal_source") != obs.get("source")
                match = all(
                    a == b or (mixed and (
                        (obs.get("source") == "inspector_ax_slots" and _slot_names_match(a, b, inspector=True))
                        or (before.get("removal_source") == "inspector_ax_slots" and _slot_names_match(b, a, inspector=True))
                    ))
                    for a, b in zip(wanted, current)
                )
        last = _verdict("remove_plugin", expected, current, obs.get("source"), bool(observed), bool(match), t0)
        if match or not track or not isinstance(previous, list):
            break
        if attempt < 2:
            time.sleep(0.25)
    assert last is not None
    return last


def check(name: str, kw: dict[str, Any], result: Any, before: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if name not in CORE_MIXING_WRITES or not isinstance(result, dict):
        return None
    if result.get("dry_run") is True or result.get("refused") is True or kw.get("confirm") is False:
        return None
    if result.get("ok") is False and result.get("error") and name not in ("set_fader_db",):
        # The tool itself reported failure; still record a fresh observation for diagnosis.
        pass
    t0 = time.perf_counter()
    track = kw.get("track_name") or kw.get("track")

    if name in ("set_fader_db", "set_pan", "set_mute", "set_solo"):
        key = {"set_fader_db": "fader_db", "set_pan": "pan", "set_mute": "mute", "set_solo": "solo"}[name]
        want = kw.get({"fader_db": "db"}.get(key, key))
        obs = read_strip_controls(track, kw.get("channel"))
        got = obs.get(key, _MISSING)
        observed = got is not _MISSING and (got is not None or key == "fader_db" and False)
        if key == "fader_db":
            observed = got is not _MISSING and got is not None
            tgt = max(-96.0, min(6.0, float(want))) if want is not None else None
            g = _num(got) if observed else None
            match = tgt is not None and g is not None and (g == tgt or (tgt <= -96 and g == float("-inf")))
        elif key == "pan":
            observed = got is not _MISSING and got is not None
            match = observed and want is not None and abs(float(got) - float(want)) <= 1
        else:
            observed = got is not _MISSING and isinstance(got, bool)
            match = observed and want is not None and got is bool(want)
        return _verdict(name, want, None if got is _MISSING else got, obs.get("source"), bool(observed), bool(match), t0,
                        observed_track=obs.get("track"))

    if name == "set_channel_eq_band":
        try:
            band = kw.get("band")
            param = kw.get("parameter")
            before_seq = (before or {}).get("osc_seq")
            r = _read_eq_band_fresh(track, band, param, before_seq)
            if r is None:
                # No fresh post-write OSC echo (for example the value was already exact, so Logic
                # did not echo). Take an independent Controls-view read instead of the stale cache.
                try:
                    from . import plugins as P
                    ax = P.read_channel_eq_band_ax(track, band, param)
                    p = {"display": ax.get("display"), "control": ax.get("raw")}
                    src = "ax_controls_eq_read"
                    try:
                        P.close_plugin_windows()
                    except Exception:
                        pass
                except Exception as exc:
                    p, src = None, f"osc_stale_cache_rejected; ax_read_error: {exc}"
            else:
                params = r.get("parameters") if isinstance(r, dict) else None
                p = params.get(_norm(param)) if isinstance(params, dict) else None
                src = f"{r.get('route', 'eq')}_band_read"
        except Exception as exc:
            p, src = None, f"eq_read_error: {exc}"
        if kw.get("value_display") is not None:
            want = kw.get("value_display")
            got = p.get("display") if isinstance(p, dict) else None
            wn, gn = _num(want), _num(got)
            from .osc_surface import parse_display_number
            wn2, _ = parse_display_number(None if want is None else str(want))
            gn2, _ = parse_display_number(None if got is None else str(got))
            if wn2 is not None and gn2 is not None:
                match = wn2 == gn2
            else:
                match = got is not None and _norm(got) == _norm(want)
        else:
            want = kw.get("value")
            got = p.get("control") if isinstance(p, dict) else None
            from .exact_values import raw_equal
            match = raw_equal(want, got, float32="osc" in str(src))
        return _verdict(name, want, got, src, got is not None, bool(match), t0)

    if name == "set_plugin_param":
        slot = kw.get("slot_or_name")
        want_disp = kw.get("value_display")
        got = None
        src = None
        try:
            from . import plugins as P
            _, app = P._get_logic_app(activate=False)
            wins = P._get_plugin_windows(app)
            if wins and track:
                w = wins[0]
                meta = P._plugin_window_meta(w)
                if _norm(meta.get("window_title")) == _norm(track):
                    rows = P._parse_controls_rows(w)
                    hit = next((r for r in rows if _norm(r.get("name")) == _norm(kw.get("param_name"))), None)
                    if hit is not None:
                        got = hit.get("value_description") if want_disp is not None else hit.get("value")
                        if want_disp is not None and got is None and hit.get("role") in ("AXPopUpButton", "AXCheckBox"):
                            got = hit.get("value")
                        src = "plugin_window_controls_ax"
        except Exception as exc:
            src = f"ax_error: {exc}"
        if got is None and track and slot is not None:
            try:
                from .plugins import get_plugin_params
                r = get_plugin_params(track, slot)
                rows = r.get("params") or []
                hit = next((x for x in rows if _norm(x.get("name")) == _norm(kw.get("param_name"))), None)
                if hit is not None:
                    got = hit.get("value_description") if want_disp is not None else hit.get("value")
                    if want_disp is not None and got is None and hit.get("role") in ("AXPopUpButton", "AXCheckBox"):
                        got = hit.get("value")
                    src = f"{r.get('route', 'params')}_params_read"
            except Exception as exc:
                src = f"params_error: {exc}"
        from .exact_values import display_equal, raw_equal
        want = want_disp if want_disp is not None else kw.get("value")
        if want_disp is not None:
            match = display_equal(want, got)
        else:
            match = raw_equal(want, got, float32=str(src).startswith("osc"))
        return _verdict(name, want, got, src, got is not None, bool(match), t0)

    if name in ("insert_plugin", "toggle_plugin_bypass"):
        return _check_insert_or_bypass(name, kw, result, before, t0)
    if name == "remove_plugin":
        return _check_remove_plugin(kw, before, t0)

    if name in ("insert_plugin", "remove_plugin", "toggle_plugin_bypass"):
        obs = read_plugins(track) if track else {"source": None}
        slots = obs.get("slots")
        if isinstance(slots, list) and track and any(_plugin_key(s.get("name")) in ("audio plug-in", "audio plugin", "") for s in slots):
            try:
                from . import plugins as P
                _, app = P._get_logic_app(activate=False)
                strip, matched = P._find_channel_strip(app, track, strict=True)
                resolved = P._get_strip_plugins(strip)
                P.resolve_generic_strip_plugin_names(matched, strip, resolved)
                slots = [{"slot": s.get("slot"), "name": s.get("name"), "bypassed": s.get("bypassed")} for s in resolved]
                obs = dict(obs, slots=slots, source="plugin_window_names")
            except Exception:
                pass
        names = [_plugin_key(s.get("name")) for s in slots] if isinstance(slots, list) else None
        if name == "insert_plugin":
            want = _plugin_key(kw.get("plugin_name"))
            before_n = (before or {}).get("count")
            observed = names is not None
            observed = observed and before_n is not None
            match = observed and bool(want) and want in names and len(names) > before_n
            return _verdict(name, f"{want} present (slot count > {before_n})" if before_n is not None else f"{want} present",
                            names, obs.get("source"), observed, bool(match), t0)
        if name == "remove_plugin":
            before_n = (before or {}).get("count")
            observed = names is not None and before_n is not None
            match = observed and len(names) == before_n - 1
            tgt = kw.get("slot_or_name")
            if match and (isinstance(tgt, int) or (isinstance(tgt, str) and tgt.strip().isdigit())):
                b_names = (before or {}).get("names")
                idx = int(tgt)
                if not isinstance(b_names, list) or not (1 <= idx <= len(b_names)):
                    observed, match = False, False
                else:
                    expect_after = b_names[: idx - 1] + b_names[idx:]
                    match = names == expect_after
            elif match and isinstance(tgt, str) and not tgt.strip().isdigit():
                # the removed plugin must no longer occupy that slot count; name check by exact key
                b_names = (before or {}).get("names") or []
                k = _plugin_key(tgt)
                if k in b_names and names.count(k) >= b_names.count(k):
                    match = False
            return _verdict(name, f"{before_n - 1} slots" if before_n is not None else "one fewer slot", names,
                            obs.get("source"), observed, bool(match), t0)
        # bypass
        want = kw.get("bypassed")
        slot = result.get("slot")
        pname = result.get("plugin_name")
        got = None
        if isinstance(slots, list):
            hit = None
            if isinstance(slot, int):
                hit = next((s for s in slots if s.get("slot") == slot), None)
            if hit is None and pname:
                hit = next((s for s in slots if _plugin_key(s.get("name")) == _plugin_key(pname)), None)
            if hit is not None and hit.get("bypassed") is not None:
                got = bool(hit.get("bypassed"))
            if isinstance(slots, list) and any(_plugin_key(s.get("name")) in ("audio plug-in", "audio plugin", "") for s in slots):
                slot_no = slot if isinstance(slot, int) else (hit.get("slot") if hit is not None else None)
                if isinstance(slot_no, int):
                    try:
                        from . import plugins as P
                        wb = P.read_slot_bypass_window(track, slot_no)
                        if wb is not None:
                            got = wb
                            src_override = "plugin_window_bypass"
                    except Exception:
                        pass
        if want is None:
            b0 = (before or {}).get("bypassed")
            if b0 is None and isinstance(slot, int):
                prev = next((s for s in ((before or {}).get("slots") or []) if s.get("slot") == slot), None)
                if prev is not None and prev.get("bypassed") is not None:
                    b0 = bool(prev.get("bypassed"))
            match = got is not None and b0 is not None and got is not b0
            exp: Any = f"toggled from {b0}"
        else:
            match = got is not None and got is bool(want)
            exp = bool(want)
        return _verdict(name, exp, got, obs.get("source"), got is not None, bool(match), t0,
                        note="Mixer/Inspector slot bypass can lag; unverified/mismatch here means the slot read did not agree")

    if name in ("add_track_send", "set_send_level"):
        obs = read_sends(track) if track else {"source": None}
        sends = obs.get("sends")
        if name == "add_track_send":
            want = _bus_num(kw.get("bus"))
            buses = [_bus_num(s.get("bus")) for s in sends] if isinstance(sends, list) else None
            observed = buses is not None and want is not None
            match = observed and want in buses
            if match and kw.get("db") is not None:
                s = next(s for s in sends if _bus_num(s.get("bus")) == want)
                lv = s.get("level_db")
                if lv is None:
                    lv = _num(s.get("level_display"))
                match = lv is not None and abs(float(lv) - float(kw["db"])) <= 1.0
            return _verdict(name, {"bus": want, "db": kw.get("db")}, buses, obs.get("source"), bool(observed), bool(match), t0)
        want = kw.get("db")
        sel = kw.get("send_index_or_bus")
        hit = None
        if isinstance(sends, list):
            sends = [dict(s, index=s.get("index", s.get("slot", i))) for i, s in enumerate(sends, 1) if isinstance(s, dict)]
            if isinstance(sel, int) or (isinstance(sel, str) and sel.strip().isdigit()):
                hit = next((s for s in sends if int(s.get("index", s.get("slot", -1))) == int(sel)), None)
            else:
                hit = next((s for s in sends if _bus_num(s.get("bus")) == _bus_num(sel)), None)
        got = None
        if hit is not None:
            got = hit.get("level_db")
            if got is None:
                disp = hit.get("level_display")
                got = _num(disp) if disp is not None else None
        observed = got is not None
        wn = _num(want)
        match = observed and wn is not None and (abs(float(got) - wn) <= 1.0 or (wn <= -90 and float(got) <= -90))
        return _verdict(name, want, got, obs.get("source"), observed, bool(match), t0, tolerance_db=1.0)

    if name == "set_send_position":
        try:
            from .routing import get_send_position
            r = get_send_position(track, int(kw.get("slot", 1)))
            got = _norm(r.get("position")) or None
            src = "inspector_send_menu_marks_read"
        except Exception as exc:
            got, src = None, f"position_read_error: {exc}"
        want = _norm(kw.get("position"))
        return _verdict(name, want, got, src, got is not None, bool(want) and got == want, t0)

    if name in ("create_aux_track", "create_track_stack", "create_stack", "flatten_stack", "flatten_track_stack"):
        headers = read_headers()
        observed = headers is not None
        b_headers = (before or {}).get("headers")
        if name == "create_aux_track":
            # Aux strips live in the Mixer only; arrange headers do not list them.
            want_name = kw.get("name")
            mixer = read_mixer_strip_names()
            b_mixer = (before or {}).get("mixer")
            if mixer is None:
                return _verdict(name, f"aux strip {want_name or '(new Aux)'} present in Mixer",
                                {"mixer": None, "headers": headers}, "mixer_ax_strips", False, False, t0,
                                note="Mixer not readable without opening it")
            new = [m for m in mixer if m not in b_mixer] if isinstance(b_mixer, list) else None
            if want_name:
                present = any(_norm(m) == _norm(want_name) for m in mixer)
                was_present = isinstance(b_mixer, list) and any(_norm(m) == _norm(want_name) for m in b_mixer)
                if isinstance(b_mixer, list):
                    match = present and (not was_present or len(mixer) > len(b_mixer))
                    observed = True
                else:
                    # Without the pre-write strip list, a strip of that name cannot prove this call created it.
                    observed = False
                    match = False
            else:
                observed = new is not None
                match = observed and len(mixer) > len(b_mixer) and any(_norm(m).startswith("aux") for m in new)
            return _verdict(name, f"aux strip {want_name or '(new Aux)'} present in Mixer",
                            {"mixer_strips": mixer, "new_strips": new}, "mixer_ax_strips", bool(observed), bool(match), t0)
        if name in ("create_track_stack", "create_stack"):
            stack = kw.get("name")
            if headers is not None and b_headers is not None:
                new = [h for h in headers if h not in b_headers]
                match = (stack in headers) if stack else any(_norm(h).startswith(("sum", "folder")) for h in new)
                if stack and stack in b_headers:
                    match = len(headers) > len(b_headers)
            else:
                new, match, observed = None, False, False
            return _verdict(name, f"stack {stack!r} present" if stack else "new stack header", {"new_headers": new, "headers": headers},
                            "track_headers_ax", observed, bool(match), t0)
        stack = kw.get("stack_track")
        if headers is not None and stack:
            match = stack not in headers
        else:
            match, observed = False, False
        return _verdict(name, f"stack {stack!r} absent", headers, "track_headers_ax", observed, bool(match), t0)

    if name == "set_stack_collapsed":
        got = read_disclosure(kw.get("stack_track"))
        want = bool(kw.get("collapsed", True))
        return _verdict(name, {"collapsed": want}, None if got is None else {"expanded": got}, "disclosure_triangle_ax",
                        got is not None, got is not None and got is (not want), t0)

    if name == "write_fader_ride":
        # Read the written volume automation points in [start_bar, end_bar] via the Automation Event List
        # and verify actual levels match the nearest achievable step of Logic's 7-bit AEL volume table (<= 1 step).
        sb, eb = kw.get("start_bar"), kw.get("end_bar")
        req_pts = kw.get("points") or []
        try:
            from .automation_ext import read_automation_points, _db_to_fader, _fader_to_db

            def _one_step_tol(target_db: float) -> float:
                s = _db_to_fader(target_db)
                lo = _fader_to_db(max(0, s - 1))
                hi = _fader_to_db(min(127, s + 1))
                cur = _fader_to_db(s)
                return round(max(abs(target_db - lo), abs(hi - target_db), abs(hi - cur), abs(cur - lo)) + 0.05, 2)
            r = read_automation_points(
                track_name=str(track),
                parameter="volume",
                start_bar=int(sb) if sb is not None else None,
                end_bar=int(eb) if eb is not None else None,
            )
            if isinstance(r, dict) and r.get("ok") is True:
                pts = r.get("points") or []
                # Filter to the exact ride bar window [sb - 0.05, eb + 0.15] so pre-existing points
                # later in bar eb (e.g. 2 4 4 180 for a ride ending at bar 2.0) don't pollute the check.
                sb_f = float(sb) if sb is not None else None
                eb_f = float(eb) if eb is not None else None
                win_pts: list[dict[str, Any]] = []
                parsed_dbs: list[float] = []
                for pt in pts:
                    try:
                        b_num = float(pt.get("bar", 0))
                        beat = float(pt.get("beat", 1))
                        div = float(pt.get("div", 1))
                        tick = float(pt.get("tick", 1))
                        frac_bar = b_num + (beat - 1.0) / 4.0 + (div - 1.0) / 16.0 + (tick - 1.0) / 3840.0
                        if sb_f is not None and frac_bar < sb_f - 0.05:
                            continue
                        if eb_f is not None and frac_bar > eb_f + 0.08:
                            continue
                        val_f = float(pt["value"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    win_pts.append(pt)
                    parsed_dbs.append(val_f)
                pts = win_pts
                sorted_req = sorted(
                    [(float(p["bar"]), float(p["db"])) for p in req_pts if "bar" in p and "db" in p],
                    key=lambda x: x[0],
                )
                if not parsed_dbs:
                    return _verdict(
                        name,
                        f">= 1 volume automation point in bars {sb}..{eb}",
                        {"count": len(pts), "parsed_count": 0},
                        "automation_event_list_ax",
                        True,
                        False,
                        t0,
                        note="No readable volume points in ride range",
                    )
                if not sorted_req:
                    return _verdict(
                        name,
                        f">= 1 volume automation point in bars {sb}..{eb}",
                        {"count": len(pts), "sample": pts[:4]},
                        "automation_event_list_ax",
                        True,
                        True,
                        t0,
                    )
                req_start = sorted_req[0][1]
                req_end = sorted_req[-1][1]
                req_min = min(d for _, d in sorted_req)
                req_max = max(d for _, d in sorted_req)
                start_tol = _one_step_tol(req_start)
                end_tol = _one_step_tol(req_end)
                min_tol = _one_step_tol(req_min)
                max_tol = _one_step_tol(req_max)
                # Touch mode may write a pre-ride baseline anchor at start_bar before fader touch registers (~25-80ms).
                # Trim leading baseline points when a subsequent point hits req_start within 1 AEL step.
                ride_dbs = list(parsed_dbs)
                trimmed = 0
                while (
                    trimmed < 3
                    and len(ride_dbs) >= 2
                    and abs(ride_dbs[0] - req_start) > start_tol
                    and any(abs(x - req_start) <= start_tol for x in ride_dbs[1:4])
                ):
                    ride_dbs.pop(0)
                    trimmed += 1
                act_start = ride_dbs[0]
                act_end = ride_dbs[-1]
                act_min = min(ride_dbs)
                act_max = max(ride_dbs)
                start_err = round(abs(act_start - req_start), 2)
                end_err = round(abs(act_end - req_end), 2)
                min_err = round(abs(act_min - req_min), 2)
                max_err = round(abs(act_max - req_max), 2)
                level_ok = (
                    start_err <= start_tol
                    and end_err <= end_tol
                    and min_err <= min_tol
                    and max_err <= max_tol
                )
                return _verdict(
                    name,
                    {
                        "start_db": req_start,
                        "end_db": req_end,
                        "min_db": req_min,
                        "max_db": req_max,
                        "tol_db": {"start": start_tol, "end": end_tol, "min": min_tol, "max": max_tol},
                    },
                    {
                        "count": len(pts),
                        "actual_start_db": act_start,
                        "actual_end_db": act_end,
                        "actual_min_db": act_min,
                        "actual_max_db": act_max,
                        "start_err_db": start_err,
                        "end_err_db": end_err,
                        "min_err_db": min_err,
                        "max_err_db": max_err,
                        "sample": pts[:3] + (pts[-2:] if len(pts) > 3 else []),
                    },
                    "automation_event_list_ax",
                    True,
                    level_ok,
                    t0,
                    note=None if level_ok else (
                        f"Ride levels outside 1-step AEL tolerance "
                        f"(start_err={start_err}/{start_tol}, end_err={end_err}/{end_tol}, "
                        f"min_err={min_err}/{min_tol}, max_err={max_err}/{max_tol})"
                    ),
                )
            return _verdict(name, f"volume automation points in bars {sb}..{eb}", None,
                            "automation_event_list_ax", False, False, t0,
                            note="Automation Event List could not be read")
        except Exception as exc:
            return _verdict(name, f"volume automation points in bars {sb}..{eb}", None,
                            f"automation_read_error: {type(exc).__name__}", False, False, t0)

    if name in ("write_send_ride", "write_plugin_param_ride"):
        if not track:
            return _verdict(name, "written automation points in lane", None, "automation_points_not_read", False, False, t0)
        sb = int(kw.get("start_bar") or result.get("start_bar") or 1)
        eb = int(kw.get("end_bar") or result.get("end_bar") or sb)
        is_send = (name == "write_send_ride")
        param_name = f"send {kw.get('send_index_or_bus') or kw.get('slot') or kw.get('send_slot', 1)}" if is_send else (kw.get("param") or result.get("param") or "volume")
        read_param = "volume" if is_send else str(param_name)
        read_plugin = None if is_send else (kw.get("slot_or_name") or kw.get("plugin") or result.get("plugin"))
        try:
            from .automation_ext import read_automation_points
            r = read_automation_points(
                track_name=str(track),
                parameter=read_param,
                plugin=read_plugin,
                start_bar=sb,
                end_bar=eb,
            )
            if isinstance(r, dict) and r.get("ok") is True:
                pts = [] if is_send else (r.get("points") or [])
                if not pts:
                    other = r.get("other_parameter_points") or []
                    pts = [p for p in other if (sb - 1) <= int(p.get("bar", -999)) <= (eb + 1)]
                if pts:
                    return _verdict(name, f"automation points for {param_name} in bars {sb}..{eb}", len(pts),
                                    "automation_event_list_ax", True, True, t0)
        except Exception as exc:
            return _verdict(name, f"automation points for {param_name} in bars {sb}..{eb}", None,
                            f"automation_read_error: {type(exc).__name__}", False, False, t0)
        return _verdict(name, f"automation points for {param_name} in bars {sb}..{eb}", None,
                        "automation_points_not_read", False, False, t0,
                        note="No automation points found in Automation Event List for ridden range")

    if name == "bounce_section":
        path = kw.get("output_path") or result.get("path")
        if not path:
            return _verdict(name, "non-silent bounce file (> 1 KB)", {"path": None}, "audio_inspect", False, False, t0)
        exists = os.path.isfile(str(path))
        size = os.path.getsize(str(path)) if exists else 0
        if not (exists and size > 1024):
            return _verdict(name, "non-silent bounce file (> 1 KB)", {"path": path, "size_bytes": size}, "filesystem_stat",
                            True, False, t0, note="Bounce file missing or empty")
        try:
            import math as _math
            from pathlib import Path as _Path
            from .audio_verify import inspect_audio
            info = inspect_audio(_Path(str(path)))
            peak = float(info.get("peak") or 0.0)
            dur = float(info.get("duration_s") or 0.0)
            peak_dbfs = round(20.0 * _math.log10(peak), 2) if peak > 0.0 else None
            non_silent = peak > 1e-6 and dur > 0.0
            return _verdict(
                name,
                "non-silent bounce file (> 1 KB, peak > -120 dBFS)",
                {"path": path, "size_bytes": size, "duration_s": round(dur, 3), "peak": round(peak, 6), "peak_dbfs": peak_dbfs, "silent": not non_silent},
                "audio_inspect",
                True,
                non_silent,
                t0,
                note=None if non_silent else "Bounced audio file is silent (peak=0.0); check mute/solo/fader/Master levels",
            )
        except Exception as exc:
            return _verdict(name, "non-silent bounce file (> 1 KB)", {"path": path, "size_bytes": size, "error": str(exc)},
                            "audio_inspect_error", False, False, t0)
    return None


def snapshot_before(name: str, kw: dict[str, Any]) -> dict[str, Any] | None:
    """Cheap pre-write observation used only for count/toggle comparisons."""
    if name not in CORE_MIXING_WRITES or kw.get("confirm") is False:
        return None
    track = kw.get("track_name") or kw.get("track")
    try:
        if name in ("insert_plugin", "remove_plugin", "toggle_plugin_bypass") and track:
            obs = read_plugins(track)
            slots = obs.get("slots")
            if not isinstance(slots, list):
                return None
            snap: dict[str, Any] = {"count": len(slots), "names": [_plugin_key(s.get("name")) for s in slots]}
            if name == "remove_plugin":
                fresh = _removal_chain(track)
                if isinstance(fresh.get("names"), list):
                    snap["count"] = len(fresh["names"])
                    snap["removal_names"] = fresh["names"]
                    snap["removal_source"] = fresh.get("source")
                else:
                    snap["removal_names"] = None
                return snap
            if name in ("insert_plugin", "toggle_plugin_bypass"):
                needs_toggle_state = name == "toggle_plugin_bypass" and kw.get("bypassed") is None
                if not needs_toggle_state:
                    if name == "insert_plugin" and obs.get("source") == "inspector_ax_slots":
                        snap["inspector_names"] = list(snap["names"])
                    return snap
                fresh = _fresh_verification_slots(track)
                fs = fresh.get("slots")
                if isinstance(fs, list):
                    tgt = kw.get("slot_or_name")
                    number = _numeric_slot(tgt)
                    inspector = fresh.get("source") == "inspector_ax_slots"
                    hits = []
                    for entry in fs:
                        if number is not None:
                            if entry.get("slot") == number:
                                hits.append(entry)
                                break
                        else:
                            if _generic_slot(entry):
                                _resolve_verification_slot(track, fresh, entry)
                            if _slot_names_match(tgt, entry.get("name"), inspector=inspector):
                                hits.append(entry)
                    if len(hits) == 1:
                        entry = hits[0]
                        if _generic_slot(entry):
                            _resolve_verification_slot(track, fresh, entry)
                        snap["bypassed"] = entry.get("bypassed")
                        snap["slots"] = [dict(entry)]
                    else:
                        snap["bypassed"] = None
                    return snap
            if name == "toggle_plugin_bypass":
                tgt = kw.get("slot_or_name")
                hit = None
                snap["slots"] = [
                    {"slot": s.get("slot"), "name": s.get("name"), "bypassed": s.get("bypassed")}
                    for s in slots
                ]
                if isinstance(tgt, int) or (isinstance(tgt, str) and tgt.strip().isdigit()):
                    hit = next((s for s in slots if s.get("slot") == int(tgt)), None)
                elif isinstance(tgt, str):
                    hit = next((s for s in slots if _plugin_key(s.get("name")) == _plugin_key(tgt)), None)
                snap["bypassed"] = None if hit is None or hit.get("bypassed") is None else bool(hit.get("bypassed"))
                generic = any(_plugin_key(s.get("name")) in ("audio plug-in", "audio plugin", "") for s in slots)
                if generic:
                    try:
                        from . import plugins as P
                        slot_no = None
                        if hit is not None:
                            slot_no = hit.get("slot")
                        elif isinstance(tgt, str) and not str(tgt).strip().isdigit():
                            strip_slots = slots
                            # Resolve generic labels only when the caller named a plugin.
                            from .plugins import _find_channel_strip, _get_logic_app, _strip_slots_for_lookup
                            _, app = _get_logic_app(activate=False)
                            strip, matched = _find_channel_strip(app, track, strict=True)
                            resolved = _strip_slots_for_lookup(strip, matched, tgt)
                            named = next((s for s in resolved if _plugin_key(s.get("name")) == _plugin_key(tgt)), None)
                            if named is not None:
                                slot_no = named.get("slot")
                                snap["slots"] = [{"slot": s.get("slot"), "name": s.get("name"), "bypassed": s.get("bypassed")} for s in resolved]
                        if slot_no is not None:
                            wb = P.read_slot_bypass_window(track, int(slot_no))
                            if wb is not None:
                                snap["bypassed"] = wb
                                snap["bypass_source"] = "plugin_window"
                    except Exception:
                        pass
            return snap
        if name == "create_aux_track":
            return {"headers": read_headers(), "mixer": read_mixer_strip_names()}
        if name in ("create_track_stack", "create_stack", "flatten_stack", "flatten_track_stack"):
            return {"headers": read_headers()}
        if name == "set_channel_eq_band":
            from .plugins import _osc_controller_or_none
            ctrl = _osc_controller_or_none()
            if ctrl is not None and ctrl.link.is_connected():
                return {"osc_seq": ctrl.link.sequence()}
            return None
    except Exception:
        return None
    return None


def apply(name: str, kw: dict[str, Any], result: Any, before: dict[str, Any] | None) -> Any:
    if not isinstance(result, dict):
        return result
    try:
        pc = check(name, kw, result, before)
    except Exception as exc:
        pc = {"status": "unverified", "verified": None, "name": name, "source": "contract_error",
              "expected": None, "actual": f"{type(exc).__name__}: {exc}", "fresh_read": True}
    if name == "insert_plugin":
        try:
            from .uad_state import is_uad_name, lookup
            pname = kw.get("plugin_name")
            if is_uad_name(pname) and isinstance(result, dict):
                hit = lookup(pname)
                result = dict(result)
                if hit is None:
                    result["uad_state"] = {"known": False}
                elif "ambiguous" in hit:
                    result["uad_state"] = {"known": False, "candidates": hit["ambiguous"]}
                else:
                    result["uad_state"] = {"known": True, "catalog_name": hit.get("name"),
                                           "authorized": hit.get("authorized"), "status": hit.get("status")}
                    if hit.get("authorized") is False:
                        result["uad_warning"] = (f"{hit.get('name')} is not authorized ({hit.get('status')}); "
                                                 "a demo UAD plug-in can pass audio through unprocessed.")
        except Exception:
            pass
    if pc is None:
        return result
    out = dict(result)
    out["postcondition"] = pc
    if pc["status"] == "mismatch":
        out["verified"] = False
        out["ok"] = False
        out["error"] = f"Postcondition mismatch ({pc.get('source')}): expected {pc.get('expected')!r}, got {pc.get('actual')!r}"
    elif pc["status"] == "unverified":
        if out.get("verified") is True:
            out["verified"] = None
        out["postcondition_unverified"] = True
    elif pc["status"] == "confirmed":
        if out.get("verified") is not False:
            out["verified"] = True
    return out
