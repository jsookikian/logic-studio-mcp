"""Zero-keystroke Logic Pro 11.2.2 Track Automation Mode & Timed Fader Ride Engine."""
from __future__ import annotations
from .preconditions import Preconditions, with_preconditions

from .locale_strings import ui as _L, read_ax as _locale_ax

import plistlib
import time
from typing import Any

import AppKit
import ApplicationServices as AS
import Quartz

from .mcu import LogicMcu, Note
from .plugins import _find_channel_strip, _find_layout_area, _get_logic_app, _get_main_window
from .regions import set_playhead
from .sessions import resolve_active_project_path

VALID_MODES = {
    "off": "Off",
    "read": "Read",
    "touch": "Touch",
    "latch": "Latch",
    "write": "Write",
    "trim": "Trim",
    "relative": "Relative",
}


def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    return int(AS.AXUIElementPerformAction(el, "AXPress"))


def _get_rect(el: Any) -> tuple[float, float, float, float] | None:
    pos_v = _attr(el, "AXPosition")
    sz_v = _attr(el, "AXSize")
    if pos_v is None or sz_v is None:
        return None
    ok1, pt = AS.AXValueGetValue(pos_v, AS.kAXValueCGPointType, None)
    ok2, sz = AS.AXValueGetValue(sz_v, AS.kAXValueCGSizeType, None)
    if ok1 and ok2:
        return float(pt.x), float(pt.y), float(sz.width), float(sz.height)
    return None


def _find_auto_group(strip: Any) -> Any:
    for ch in _children(strip):
        desc = str(_attr(ch, "AXDescription") or "")
        if _L("automation") in desc.lower():
            return ch
    raise RuntimeError(f"Automation group not found on strip {_attr(strip, 'AXDescription')!r}")


def _parse_auto_desc(desc: str) -> tuple[str, bool]:
    """Parse Logic's 'Read, automation enabled' / 'Touch, automation enabled' / 'Read, automation disabled'."""
    parts = [p.strip() for p in desc.split(",")]
    mode = parts[0] if parts else desc
    enabled = _L("disabled") not in desc.lower() and _L("off") not in desc.lower()
    if not enabled:
        return "Off", False
    return mode, True


def _get_inspector_strip(app_el: Any, track_name: str) -> Any | None:
    main_win = _get_main_window(app_el)
    insp_grps = [
        c for c in _children(main_win)
        if _attr(c, "AXRole") == "AXGroup" and _attr(c, "AXDescription") == _L("Inspector")
    ]
    if not insp_grps:
        return None
    la = _find_layout_area(insp_grps[0])
    if la is None:
        return None
    q = track_name.strip().lower()
    for s in _children(la):
        d = str(_attr(s, "AXDescription") or "").strip().lower()
        if d == q or q in d:
            return s
    return None


def _select_strip_for_inspector(app_el: Any, strip: Any, matched_name: str) -> Any:
    """Ensure the target track is visible in the Inspector (or on-screen in Mixer) and return its visible strip."""
    insp_s = _get_inspector_strip(app_el, matched_name)
    if insp_s is not None:
        return insp_s

    # Check if Mixer strip's automation list button is directly hit-testable on screen
    auto_grp = _find_auto_group(strip)
    list_btn = next((k for k in _children(auto_grp) if _attr(k, "AXRole") == "AXButton" and _attr(k, "AXDescription") == _L("list")), None)
    if list_btn is not None:
        rect = _get_rect(list_btn)
        if rect is not None:
            cx, cy = rect[0] + rect[2] / 2.0, rect[1] + rect[3] / 2.0
            err, hit = AS.AXUIElementCopyElementAtPosition(app_el, cx, cy, None)
            if err == 0 and hit is not None and (_attr(hit, "AXDescription") or "") in (_L("list"), _L("automation")):
                return strip

    # Try clicking the Mixer strip's name field via CGEvent to select it into the Inspector
    name_el = next((k for k in _children(strip) if _attr(k, "AXDescription") == _L("name")), None)
    if name_el is not None:
        rect = _get_rect(name_el)
        if rect is not None:
            cx, cy = rect[0] + rect[2] / 2.0, rect[1] + rect[3] / 2.0
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, (cx, cy), Quartz.kCGMouseButtonLeft))
            time.sleep(0.04)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, (cx, cy), Quartz.kCGMouseButtonLeft))
            time.sleep(0.25)
            insp_s = _get_inspector_strip(app_el, matched_name)
            if insp_s is not None:
                return insp_s

    return strip



_MCU_MODE_NOTES = {
    "Read": 0x4A,
    "Off": 0x4A,
    "Write": 0x4B,
    "Trim": 0x4C,
    "Touch": 0x4D,
    "Latch": 0x4E,
}
_BOUND_MCU: Any = None


def bind_mcu(mcu: Any) -> None:
    global _BOUND_MCU
    _BOUND_MCU = mcu


def _inspector_automation() -> list[tuple[str, str]]:
    """Return (strip name, automation description) for channel strips visible in the Inspector."""
    _, app_el = _get_logic_app(activate=False)
    win = _get_main_window(app_el)
    insp = next((c for c in _children(win) if _attr(c, "AXDescription") == _L("Inspector")), None)
    rows: list[tuple[str, str]] = []
    if insp is None:
        return rows
    stack = [insp]
    while stack:
        el = stack.pop()
        if _attr(el, "AXRole") == "AXLayoutItem":
            name = str(_attr(el, "AXDescription") or "").strip()
            for ch in _children(el):
                d = str(_attr(ch, "AXDescription") or "")
                if _L("automation") in d.lower() and "," in d:
                    rows.append((name, d))
                    break
        for k in _children(el):
            stack.append(k)
    return rows


def _inspector_mode_for(track_name: str) -> str | None:
    q = track_name.strip().lower()
    for name, desc in _inspector_automation():
        if name.strip().lower() == q:
            mode, _enabled = _parse_auto_desc(desc)
            return desc
    return None


def _mixer_mode_raw(track_name: str) -> tuple[str, str]:
    _, app_el = _get_logic_app(activate=False)
    strip, matched = _find_channel_strip(app_el, track_name)
    try:
        raw = str(_attr(_find_auto_group(strip), "AXDescription") or "")
    except Exception:
        raw = ""
    return matched, raw


def get_automation_mode(track_name: str) -> dict[str, Any]:
    """Read live automation mode. Prefer Inspector AX, which stays current when the Mixer pane is offscreen."""
    matched, mixer_raw = _mixer_mode_raw(track_name)
    insp = _inspector_mode_for(matched)
    raw = insp if insp else mixer_raw
    source = "inspector" if insp else "mixer"
    mode, enabled = _parse_auto_desc(raw) if raw else ("unknown", False)
    return {
        "track": matched,
        "mode": mode,
        "enabled": enabled,
        "raw_description": raw,
        "source": source,
        "mixer_raw_description": mixer_raw,
    }


def _select_mcu_track(mcu: LogicMcu, track_name: str) -> int:
    from .routing import _locate_mcu_channel
    ch, _moved = _locate_mcu_channel(mcu, track_name)
    mcu._send_button(0x18 + (ch - 1))
    time.sleep(0.35)
    return ch


def set_automation_mode(track_name: str, mode: str) -> dict[str, Any]:
    """Set automation mode via Mackie Control automation buttons, verified by Inspector AX.

    Logic 11.2.2 applies Read/Touch/Latch as soon as the automation button is pressed on the selected track.
    The Mixer pane AX description can stay stale, so verification uses the Inspector.
    Master is blocked. Write opens a Logic warning and is not forced.
    """
    if track_name.strip().lower() == "master":
        raise ValueError("Master track automation/fader is strictly read-only")
    key = mode.strip().lower()
    if key not in VALID_MODES:
        raise ValueError(f"Invalid automation mode {mode!r}. Valid: {list(VALID_MODES.values())}")
    target_mode = VALID_MODES[key]

    matched, _ = _mixer_mode_raw(track_name)
    if matched.strip().lower() == "master":
        raise ValueError("Master track automation/fader is strictly read-only")

    own = False
    mcu = _BOUND_MCU
    if mcu is None:
        mcu = LogicMcu("LogicMCP")
        own = True
    before = None
    after_raw = None
    note = None
    error = None
    did_select = False
    try:
        mcu.connect()
        insp = _inspector_mode_for(matched)
        if insp is None:
            _select_mcu_track(mcu, matched)
            did_select = True
            insp = _inspector_mode_for(matched)
        before_desc = insp or _mixer_mode_raw(matched)[1]
        before, _ = _parse_auto_desc(before_desc) if before_desc else ("unknown", False)
        if before.lower() == target_mode.lower():
            after_raw = before_desc
        elif target_mode == "Write":
            error = "Write opens a Logic warning dialog on MCU 0x4B and was not applied"
            after_raw = before_desc
        elif target_mode not in _MCU_MODE_NOTES:
            error = f"No verified MCU automation button for {target_mode}"
            after_raw = before_desc
        else:
            note = _MCU_MODE_NOTES[target_mode]
            mcu._send_button(note)
            deadline = time.monotonic() + 0.6
            after_raw = before_desc
            while time.monotonic() < deadline:
                after_raw = _inspector_mode_for(matched) or _mixer_mode_raw(matched)[1]
                cur_m, _ = _parse_auto_desc(after_raw or "")
                if cur_m.lower() == target_mode.lower():
                    break
                time.sleep(0.05)
            # Off: READ/OFF toggles Read and Off only when no automation mode is active.
            if target_mode == "Off":
                after_mode, _ = _parse_auto_desc(after_raw or "")
                if after_mode.lower() != "off":
                    mcu._send_button(0x4A)
                    deadline2 = time.monotonic() + 0.5
                    while time.monotonic() < deadline2:
                        after_raw = _inspector_mode_for(matched) or after_raw
                        if _parse_auto_desc(after_raw or "")[0].lower() == "off":
                            break
                        time.sleep(0.05)
    except Exception as exc:
        error = str(exc)
    finally:
        if did_select:
            try:
                from .routing import _is_mcu_mixer_names, _ensure_mcu_mixer_names
                st_cur = mcu.get_mixer_state(wait_s=0.15)
                if not _is_mcu_mixer_names(st_cur):
                    _ensure_mcu_mixer_names(mcu, wait_s=0.3)
            except Exception:
                pass
        if own:
            try:
                mcu.close()
            except Exception:
                pass

    after_mode, _ = _parse_auto_desc(after_raw or "")
    out = {
        "track": matched,
        "before": before,
        "after": after_mode,
        "raw_after": after_raw,
        "requested": target_mode,
        "mcu_note": None if note is None else hex(note),
        "method": "mcu_automation_button",
        "verified": after_mode.lower() == target_mode.lower(),
    }
    if error:
        out["error"] = error
        out["verified"] = False
    return out


def _find_mcu_channel(mcu: LogicMcu, track_name: str, max_banks: int = 8) -> int:
    """Locate track_name across ALL Mackie Control banks, refusing cross-bank ambiguity. Returns 1..8."""
    from .mcu import find_mcu_channel_for_track
    ch, _moved = find_mcu_channel_for_track(mcu, track_name, max_banks=max_banks)
    return ch


@with_preconditions(Preconditions(transport_stopped=True, restore_transport=False, focus_main_window=True, preserve_windows=True, mcu_mixer_view=True))
def write_fader_ride(
    mcu: LogicMcu,
    track_name: str,
    start_bar: int,
    end_bar: int,
    points: list[dict[str, float]],
    mode: str = "Touch",
    restore_mode: str = "Read",
) -> dict[str, Any]:
    """Write a smooth timed fader automation ride via MCU during playback, always restoring track to restore_mode."""
    if track_name.strip().lower() == "master":
        raise ValueError("Master fader is strictly read-only; cannot write automation on Master")
    if end_bar <= start_bar:
        raise ValueError("end_bar must be strictly greater than start_bar")
    if not points:
        raise ValueError("points must contain at least one {bar, db} dict")
    if mode.strip().lower() not in (_L("touch"), _L("latch"), _L("write")):
        raise ValueError("mode must be 'Touch', 'Latch', or 'Write'")

    sorted_pts = sorted([(float(p["bar"]), float(p["db"])) for p in points], key=lambda x: x[0])
    for b, db in sorted_pts:
        if db > 6.0:
            raise ValueError(f"Point db={db} exceeds Logic Pro +6.0 dB ceiling")
        if b < start_bar - 0.01 or b > end_bar + 0.01:
            raise ValueError(f"Point bar={b} outside [{start_bar}, {end_bar}]")

    # Read BPM & time signature from MetaData.plist
    bpm = 120.0
    sig_num = 4
    try:
        proj = resolve_active_project_path(None)
        mp = proj / "Alternatives" / "000" / "MetaData.plist"
        if mp.is_file():
            meta = plistlib.loads(mp.read_bytes())
            if meta.get("BeatsPerMinute"):
                bpm = float(meta["BeatsPerMinute"])
            if meta.get("SongSignatureNumerator"):
                sig_num = int(meta["SongSignatureNumerator"])
    except Exception:
        pass

    sec_per_bar = (60.0 / bpm) * sig_num
    total_dur = (end_bar - start_bar) * sec_per_bar

    # Locate channel on MCU before arming automation
    ch_num = _find_mcu_channel(mcu, track_name)

    # Position playhead and arm automation mode
    set_playhead(start_bar, 1)
    set_automation_mode(track_name, mode)

    # Freshly verify channel mapping & snapshot Master right before touching fader
    pre_st = mcu.verify_channel_for_fader_write(ch_num, expected_track=track_name)
    master_before = int((pre_st.get("master_readonly") or {}).get("fader_raw", 0))

    updates_sent = 0
    try:
        # Touch & pre-position fader to start level BEFORE starting transport so bar start_bar
        # captures the exact start endpoint immediately without a pre-touch baseline lag.
        raw0 = mcu.fader_table.db_to_raw(sorted_pts[0][1])
        mcu.send_fader_touch(ch_num, True)
        mcu.send_fader_raw(ch_num, raw0)
        updates_sent += 1
        time.sleep(0.025)
        # Start playback directly without the 0.4s get_mixer_state stall in mcu.transport("play")
        mcu._send_button(Note.PLAY)
        t0 = time.monotonic()
        # Re-assert start endpoint right after play engages so Touch writes an event at start_bar
        time.sleep(0.02)
        mcu.send_fader_raw(ch_num, raw0)
        updates_sent += 1
        next_vertex = 1
        while True:
            elapsed = time.monotonic() - t0
            if elapsed >= total_dur:
                break
            cur_bar = start_bar + elapsed / sec_per_bar
            # Explicitly hit any interior vertex/extreme we reached or crossed so peaks/troughs are never skipped
            while next_vertex < len(sorted_pts) - 1 and cur_bar >= sorted_pts[next_vertex][0]:
                v_raw = mcu.fader_table.db_to_raw(sorted_pts[next_vertex][1])
                mcu.send_fader_raw(ch_num, v_raw)
                updates_sent += 1
                next_vertex += 1
            # Linear interpolation across sorted_pts
            if cur_bar <= sorted_pts[0][0]:
                db = sorted_pts[0][1]
            elif cur_bar >= sorted_pts[-1][0]:
                db = sorted_pts[-1][1]
            else:
                db = sorted_pts[-1][1]
                for (b0, d0), (b1, d1) in zip(sorted_pts, sorted_pts[1:]):
                    if b0 <= cur_bar <= b1:
                        frac = (cur_bar - b0) / (b1 - b0) if b1 > b0 else 0.0
                        db = d0 + (d1 - d0) * frac
                        break
            raw = mcu.fader_table.db_to_raw(db)
            mcu.send_fader_raw(ch_num, raw)
            updates_sent += 1
            time.sleep(0.025)
        # Flush any remaining interior vertices and hold final endpoint before stopping transport
        while next_vertex < len(sorted_pts) - 1:
            v_raw = mcu.fader_table.db_to_raw(sorted_pts[next_vertex][1])
            mcu.send_fader_raw(ch_num, v_raw)
            updates_sent += 1
            next_vertex += 1
        raw_end = mcu.fader_table.db_to_raw(sorted_pts[-1][1])
        mcu.send_fader_raw(ch_num, raw_end)
        updates_sent += 1
        time.sleep(0.06)
        # Stop transport BEFORE releasing fader touch so Touch mode does not write a trailing return-to-baseline jump.
        mcu.transport("stop")
    finally:
        try:
            mcu.transport("stop")
        except Exception:
            pass
        try:
            mcu.send_fader_touch(ch_num, False)
        except Exception:
            pass
        restored = set_automation_mode(track_name, restore_mode)

    # Freshly verify Master did not move during the ride (fails loudly if it did)
    mcu.assert_master_unchanged(master_before, context=f"write_fader_ride({track_name!r})")

    readback_verified = False
    readback_points: list[dict[str, Any]] = []
    readback_warning: str | None = None
    try:
        from .automation_ext import read_automation_points
        rb = read_automation_points(track_name, parameter="volume")
        pts = rb.get("points") or []
        in_range = [
            p for p in pts
            if isinstance(p, dict) and (start_bar - 1) <= int(p.get("bar", -999)) <= (end_bar + 1)
        ]
        readback_points = in_range[:20]
        readback_verified = len(in_range) > 0
        if not readback_verified:
            readback_warning = f"No volume automation points read back in bars {start_bar}..{end_bar}"
    except Exception as exc:
        readback_warning = f"Automation read-back unavailable: {exc}"

    out: dict[str, Any] = {
        "track": track_name,
        "mcu_channel": ch_num,
        "start_bar": start_bar,
        "end_bar": end_bar,
        "bpm": bpm,
        "duration_s": round(total_dur, 2),
        "points_count": len(sorted_pts),
        "updates_sent": updates_sent,
        "write_mode": mode,
        "restored_mode": restored["after"],
        "restore_verified": restored["verified"],
        "master_unchanged": True,
        "readback_verified": readback_verified,
        "readback_point_count": len(readback_points),
        "readback_points": readback_points,
        "readback_source": "automation_event_list",
    }
    if readback_warning:
        out["readback_warning"] = readback_warning
    return out



def write_send_ride(
    track_name: str,
    slot: int,
    points: list[dict[str, float]],
    start_bar: int | None = None,
    restore_read: bool = True,
) -> dict[str, Any]:
    """Write a timed send-level automation ride via MCU Send view + Flip + fader touch during playback.

    points: [{"bar": float, "db": float}, ...]; the ride runs from start_bar (default: first point)
    to the last point's bar, linearly interpolating. slot must be 1 for now unless the MCU send
    slot page is already on that slot (slots 2-8 paging is not relied on). Always releases touch,
    stops playback, restores Read (when restore_read) and returns MCU to Pan view.
    """
    from . import routing as R
    from .history import get_undo_status

    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    slot = int(slot)
    if not 1 <= slot <= 8:
        raise ValueError("slot must be 1..8")
    if not points:
        raise ValueError("points must contain at least one {bar, db} dict")
    pts = sorted([(float(p["bar"]), float(p["db"])) for p in points], key=lambda x: x[0])
    for b, db in pts:
        if db > 6.0:
            raise ValueError(f"Point db={db} exceeds +6.0 dB ceiling")
    start = float(start_bar) if start_bar is not None else pts[0][0]
    end = max(pts[-1][0], start + 0.25)
    if pts[0][0] < start - 0.01:
        raise ValueError("points must not start before start_bar")

    nm, sends = R._assigned_sends(track_name)
    if slot > len(sends):
        raise ValueError(f"{nm} has no send in slot {slot} (sends: {sends})")

    bpm, sig_num = 120.0, 4
    try:
        proj = resolve_active_project_path(None)
        mp = proj / "Alternatives" / "000" / "MetaData.plist"
        if mp.is_file():
            meta = plistlib.loads(mp.read_bytes())
            bpm = float(meta.get("BeatsPerMinute") or bpm)
            sig_num = int(meta.get("SongSignatureNumerator") or sig_num)
    except Exception:
        pass
    sec_per_bar = (60.0 / bpm) * sig_num

    def interp(bar: float) -> float:
        if bar <= pts[0][0]:
            return pts[0][1]
        if bar >= pts[-1][0]:
            return pts[-1][1]
        for (b0, d0), (b1, d1) in zip(pts, pts[1:]):
            if b0 <= bar <= b1:
                f = (bar - b0) / (b1 - b0) if b1 > b0 else 0.0
                return d0 + (d1 - d0) * f
        return pts[-1][1]

    own = False
    mcu = _BOUND_MCU
    if mcu is None:
        mcu = LogicMcu("LogicMCP")
        own = True
    undo_before = get_undo_status()
    before_level = None
    try:
        before_level = R._read_send(nm, slot)[1]["level_display"]
    except Exception:
        pass
    error = None
    updates = 0
    ch_num = None
    mode_set = None
    restore = None
    restored_mode = None
    idx = None
    try:
        mcu.connect()
        ch, _ = R._locate_mcu_channel(mcu, nm)
        ch_num = ch
        idx = ch - 1
        mcu._send_button(0x18 + idx)
        time.sleep(0.25)
        R._goto_send_level_page(mcu)
        if slot != 1:
            raise RuntimeError("write_send_ride is verified for send slot 1 only")
        flip_ok = False
        for _attempt in range(2):
            mcu._send_button(0x32)  # FLIP
            time.sleep(0.25)
            mcu.get_mixer_state(wait_s=0.25)
            with mcu._lock:
                if bool(mcu.state.leds.get(0x32, False)):
                    flip_ok = True
                    break
        if not flip_ok:
            raise RuntimeError("MCU Flip did not engage in Send view")
        set_playhead(int(start), 1)
        mode_set = set_automation_mode(nm, "Touch")
        pre_master_st = mcu.get_mixer_state(wait_s=0.15)
        master_before_send = int((pre_master_st.get("master_readonly") or {}).get("fader_raw", 0))
        mcu.transport("play")
        t0 = time.monotonic()
        mcu.send_fader_touch(ch_num, True, allow_flip=True)
        total = (end - start) * sec_per_bar
        try:
            while True:
                el = time.monotonic() - t0
                if el >= total:
                    break
                db = interp(start + el / sec_per_bar)
                raw = 0 if db <= -60 else int(mcu.fader_table.db_to_raw(db))
                mcu.send_fader_raw(ch_num, raw, allow_flip=True)
                updates += 1
                time.sleep(0.033)
        finally:
            mcu.send_fader_touch(ch_num, False, allow_flip=True)
            time.sleep(0.08)
            mcu.transport("stop")
            time.sleep(0.1)
        mcu.assert_master_unchanged(master_before_send, context=f"write_send_ride({track_name!r}, slot={slot})")
    except Exception as exc:
        from .mcu import MasterFaderMovedError, MasterWriteRefusedError
        if isinstance(exc, (MasterFaderMovedError, MasterWriteRefusedError)):
            raise
        error = str(exc)
    finally:
        try:
            if ch_num is not None:
                mcu.send_fader_touch(ch_num, False, allow_flip=True)
            mcu.transport("stop")
        except Exception:
            pass
        if restore_read:
            try:
                restored_mode = set_automation_mode(nm, "Read")
            except Exception as exc:
                restored_mode = {"error": str(exc)}
        try:
            mcu._send_button(0x28)
            time.sleep(0.2)
            restore = R._restore_mcu_view(mcu, 0)
        except Exception as exc:
            restore = {"restore_error": str(exc)}
        if own:
            try:
                mcu.close()
            except Exception:
                pass
    after_level = None
    try:
        after_level = R._read_send(nm, slot)[1]["level_display"]
    except Exception:
        pass
    out = {
        "track": nm,
        "slot": slot,
        "start_bar": start,
        "end_bar": end,
        "bpm": bpm,
        "points": [{"bar": b, "db": d} for b, d in pts],
        "updates_sent": updates,
        "send_level_before": before_level,
        "send_level_after": after_level,
        "touch_mode": None if mode_set is None else mode_set.get("after"),
        "restored_mode": None if restored_mode is None else restored_mode.get("after"),
        "mcu_restore": restore,
        "undo_before": undo_before,
        "undo_after": get_undo_status(),
        "method": "mcu_send_flip_fader_touch_during_playback",
        "verified": error is None and updates > 0,
    }
    if error:
        out["error"] = error
    return out




def _send_open_ael_keystroke() -> None:
    """Shortcut (Ctrl+Cmd+E) for Logic's Track Automation Event List."""
    import AppKit
    import Quartz as _Q
    ws = AppKit.NSWorkspace.sharedWorkspace()
    front = ws.frontmostApplication()
    from .logic_app import is_logic_bundle_id
    already_front = front is not None and is_logic_bundle_id(front.bundleIdentifier())
    if not already_front:
        for app in ws.runningApplications():
            if is_logic_bundle_id(app.bundleIdentifier()):
                app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
                break
        time.sleep(0.08)
    from .master_guard import safe_send_keystroke
    flags = _Q.kCGEventFlagMaskControl | _Q.kCGEventFlagMaskCommand
    safe_send_keystroke(14, flags)  # 'e' with Master focus guard


def _find_automation_event_list_window() -> dict[str, Any]:
    """Check via AX whether Logic's Automation Event List window is open."""
    try:
        from .plugins import _attr, _children, _get_logic_app
        _, app_el = _get_logic_app(activate=False)
        for win in _children(app_el):
            title = str(_attr(win, "AXTitle") or "")
            tl = title.lower()
            if ("automation event list" in tl or ("automation" in tl and "event list" in tl)) and " - tracks" not in tl:
                return {"verified": True, "window_title": title}
        return {"verified": False, "window_title": None}
    except Exception as exc:
        return {"verified": False, "error": str(exc)}


def open_automation_event_list() -> dict[str, Any]:
    """Open Logic Pro's Track Automation Event List (Ctrl+Cmd+E shortcut, or MIDI key command if configured).

    Logic Pro 11.2.2 exposes no menu item or List Editors button for the Track Automation Event List.
    """
    from .midi_keycmds import try_run_key_command_route
    from .routes import RouteResult, dispatch_route

    def _verify_after() -> dict[str, Any]:
        for _ in range(40):
            st = _find_automation_event_list_window()
            if st.get("verified"):
                return st
            time.sleep(0.02)
        return _find_automation_event_list_window()

    def _via_keycmd() -> RouteResult:
        from . import midi_keycmds as _kc
        b = _kc.KeyCommandCatalog().get_binding("open_automation_event_list")
        if b is None or (b.get("ax_assignment") is not None and not _kc._is_midi_assignment(b.get("ax_assignment"))):
            return RouteResult(route="keycmd", status="not_applicable", sent=False, detail="non-MIDI or missing binding")
        res = try_run_key_command_route("open_automation_event_list", verifier=_verify_after)
        if res.status != "confirmed":
            return RouteResult(route="keycmd", status="not_applicable", sent=False, detail=res.detail or "keycmd did not open AEL")
        return res

    def _via_keystroke() -> RouteResult:
        try:
            _send_open_ael_keystroke()
        except Exception as exc:
            return RouteResult(route="keystroke", status="failed", sent=False, detail=str(exc))
        ver = _verify_after()
        return RouteResult(
            route="keystroke",
            status="confirmed" if ver.get("verified") else "unverified",
            sent=True,
            data={"opened": bool(ver.get("verified")), **ver},
        )

    return dispatch_route(
        "automation.open_event_list",
        {"keystroke": _via_keystroke, "keycmd": _via_keycmd},
    ).data
