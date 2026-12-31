"""Zero-keystroke Logic Pro 11.2.2 Sends & Bus Routing (I/O, Send Levels in dB, Send Bypass) via PyObjC AX."""
from __future__ import annotations
import threading

from .locale_strings import ui as _L, read_ax as _locale_ax

import math
import time
from typing import Any

import ApplicationServices as AS

from .plugins import _find_channel_strip, _get_logic_app, _get_main_window, _pos_y


def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    return int(AS.AXUIElementPerformAction(el, "AXPress"))


def _set_attr(el: Any, name: str, value: Any) -> int:
    from .master_guard import safe_ax_set_attr
    return safe_ax_set_attr(el, name, value)


def _parse_db(vdesc: Any) -> float | None:
    if vdesc is None:
        return None
    s = str(vdesc).strip().replace("dB", "").strip()
    if s in ("-oo", "-∞", "-inf", ""):
        return -math.inf
    try:
        return float(s)
    except ValueError:
        return None


def _extract_send_bus_label(group_desc: str, sub_elements: list[Any]) -> str:
    """Resolve the real bus label for a Mixer send group, avoiding generic 'send button' labels."""
    generic = {"", "send", "send button", "sends", "button"}
    if group_desc.strip().lower() not in generic:
        return group_desc.strip()
    for el in sub_elements:
        role = str(_attr(el, "AXRole") or "")
        for attr_name in ("AXTitle", "AXValue", "AXDescription", "AXHelp"):
            val = _attr(el, attr_name)
            if not isinstance(val, str):
                continue
            cand = val.strip()
            if cand and cand.lower() not in generic and cand.lower() not in ("bypass", "list", "open", "send knob"):
                if role in ("AXStaticText", "AXButton", "AXPopUpButton") or "bus" in cand.lower():
                    return cand
    return group_desc.strip()


def _get_strip_sends(strip: Any) -> list[dict[str, Any]]:
    """Pair each active Send AXGroup (with bypass checkbox + list button, NOT a plugin with 'open') with its adjacent send knob AXSlider."""
    kids = _children(strip)
    send_groups: list[tuple[float, Any, Any, str]] = []
    send_knobs: list[tuple[float, Any]] = []

    for ch in kids:
        r = _attr(ch, "AXRole")
        d = str(_attr(ch, "AXDescription") or "").strip()
        if r == "AXGroup":
            sub = _children(ch)
            bypass_cb = next((k for k in sub if _attr(k, "AXRole") == "AXCheckBox" and _attr(k, "AXDescription") == _L("bypass")), None)
            list_btn = next((k for k in sub if _attr(k, "AXRole") == "AXButton" and _attr(k, "AXDescription") == _L("list")), None)
            open_btn = next((k for k in sub if _attr(k, "AXRole") == "AXButton" and _attr(k, "AXDescription") == _L("open")), None)
            if bypass_cb is not None and list_btn is not None and open_btn is None:
                bus_label = _extract_send_bus_label(d, sub)
                send_groups.append((_pos_y(ch), ch, bypass_cb, bus_label))
        elif r == "AXSlider" and d == _L("send knob"):
            send_knobs.append((_pos_y(ch), ch))

    send_groups.sort(key=lambda x: x[0])
    send_knobs.sort(key=lambda x: x[0])

    sends: list[dict[str, Any]] = []
    for idx, (gy, grp, bypass_cb, bus_name) in enumerate(send_groups, 1):
        # Match nearest send knob by vertical Y coordinate
        knob = None
        if send_knobs:
            knob = min(send_knobs, key=lambda pair: abs(pair[0] - gy))[1]
        vdesc = _attr(knob, "AXValueDescription") if knob is not None else None
        raw_val = _attr(knob, "AXValue") if knob is not None else None
        db_val = _parse_db(vdesc)
        sends.append(
            {
                "index": idx,
                "bus": bus_name,
                "level_db": None if (db_val is None or math.isinf(db_val)) else round(db_val, 1),
                "level_display": str(vdesc) if vdesc is not None else None,
                "raw_value": float(raw_val) if raw_val is not None else None,
                "bypassed": bool(_attr(bypass_cb, "AXValue")),
                "_bypass_cb": bypass_cb,
                "_knob": knob,
            }
        )
    return sends


def _match_send(sends: list[dict[str, Any]], send_index_or_bus: int | str) -> dict[str, Any]:
    if not sends:
        raise ValueError("Track has no active sends")
    if isinstance(send_index_or_bus, int) or (isinstance(send_index_or_bus, str) and send_index_or_bus.strip().isdigit()):
        idx = int(send_index_or_bus)
        for s in sends:
            if s["index"] == idx:
                return s
        raise ValueError(f"Send slot {idx} not found (track has {len(sends)} active send(s))")
    q = str(send_index_or_bus).strip().lower()
    for s in sends:
        if s["bus"].lower() == q or q in s["bus"].lower():
            return s
    raise ValueError(f"Send {send_index_or_bus!r} not found. Active sends: {[s['bus'] for s in sends]}")


def _osc_controller_or_none():
    try:
        from .osc_surface import get_live_controller
        return get_live_controller(auto_start=False)
    except Exception:
        return None


def list_track_sends(track_name: str) -> dict[str, Any]:
    """List all active send slots on a Logic Pro channel strip (TouchOSC when connected, else Mixer AX)."""
    from .routes import RouteResult, dispatch_route

    def _via_osc() -> RouteResult:
        ctrl = _osc_controller_or_none()
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        res = ctrl.list_sends(track_name)
        sends = (res.data or {}).get("sends") if isinstance(res.data, dict) else None
        if sends and any(s.get("bypassed") is None for s in sends if isinstance(s, dict)):
            try:
                _, app_el = _get_logic_app(activate=False)
                strip, _ = _find_channel_strip(app_el, track_name)
                ax_sends = _get_strip_sends(strip)
                by_idx = {int(s["index"]): bool(s["bypassed"]) for s in ax_sends if "index" in s}
                for s in sends:
                    if isinstance(s, dict) and s.get("bypassed") is None:
                        idx = s.get("index") or s.get("slot")
                        if idx is not None and int(idx) in by_idx:
                            s["bypassed"] = by_idx[int(idx)]
            except Exception:
                pass
        return res

    def _via_ax() -> RouteResult:
        _, app_el = _get_logic_app(activate=False)
        strip, matched = _find_channel_strip(app_el, track_name)
        sends = _get_strip_sends(strip)
        return RouteResult(
            route="ax_mixer",
            status="confirmed",
            sent=False,
            data={
                "track": matched,
                "send_count": len(sends),
                "sends": [
                    {
                        "index": s["index"],
                        "bus": s["bus"],
                        "level_db": s["level_db"],
                        "level_display": s["level_display"],
                        "raw_value": s["raw_value"],
                        "bypassed": s["bypassed"],
                    }
                    for s in sends
                ],
            },
        )

    return dispatch_route("send.list", {"osc": _via_osc, "ax_mixer": _via_ax}).data



_BOUND_MCU: Any = None


def bind_mcu(mcu: Any) -> None:
    """Use the server's existing LogicMCP connection instead of opening a second virtual port."""
    global _BOUND_MCU
    _BOUND_MCU = mcu


def _norm(s: str) -> str:
    return "".join(c for c in s.lower() if c.isalnum())



def _subseq(short: str, full: str) -> bool:
    it = iter(full)
    return all(c in it for c in short)


def _name_match(lcd: str, track: str) -> bool:
    if lcd == track or track.startswith(lcd) or lcd.startswith(track):
        return True
    # Logic abbreviates LCD names, e.g. a long vocal track name -> a shortened form, Guitar 2 -> Gtr2
    return len(lcd) >= 4 and lcd[0] == track[0] and _subseq(lcd, track)


def _is_mcu_mixer_names(st: dict[str, Any]) -> bool:
    """Return True when MCU LCD is in normal 8-channel mixer track-name view (not Pan/Surround/Plug/Send)."""
    row1 = str(st.get("lcd_row1") or "")
    row2 = str(st.get("lcd_row2") or "")
    names = [str(ch.get("name") or "").strip() for ch in st.get("channels", [])]
    if any(tok in row1 for tok in ("Destination", "Plug", "Ins1", "parameter:", "Pan/Sur")):
        return False
    if any(tok in row2 for tok in ("Angle", "Divers", "Spread", "CStrip", "Ang/Dv")):
        return False
    if len(names) >= 2 and names[0] == "Pan" and names[1] in ("-", ""):
        return False
    real = [n for n in names if n and n not in ("-", "--")]
    return len(real) >= 2


def _ensure_mcu_mixer_names(mcu: Any, wait_s: float = 0.5) -> dict[str, Any]:
    """Return MCU to normal multi-channel mixer track-name view using ordinary Pan/Track buttons."""
    st = mcu.get_mixer_state(wait_s=wait_s)
    if _is_mcu_mixer_names(st):
        return st
    # Cycle ordinary MCU Track (0x28) / Pan (0x2A) buttons through the existing daemon until
    # multi-channel track names return (recovers from single-channel Pan, Surround, or Plug-in view).
    for btn in (0x2A, 0x2A, 0x28, 0x2A, 0x28, 0x2A):
        mcu._send_button(btn)
        time.sleep(0.32)
        st = mcu.get_mixer_state(wait_s=0.5)
        if _is_mcu_mixer_names(st):
            return st
    return st


def _locate_mcu_channel(mcu: Any, track_name: str) -> tuple[int, int]:
    """Return (1-based visible channel, net banks moved right) for track_name across ALL banks."""
    from .mcu import find_mcu_channel_for_track
    return find_mcu_channel_for_track(mcu, track_name, max_banks=8)


def _goto_send_level_page(mcu: Any) -> str:
    """Enter Send mixer view and land on the Send level parameter. Returns LCD row1."""
    mcu._send_button(0x29)  # SEND
    time.sleep(0.35)
    for _ in range(6):
        st = mcu.get_mixer_state(wait_s=0.35)
        if "Destination" in st["lcd_row1"]:
            break
        mcu._send_button(0x62)  # cursor left
        time.sleep(0.22)
    mcu._send_button(0x63)  # cursor right: Destination -> Send level
    time.sleep(0.35)
    st = mcu.get_mixer_state(wait_s=0.45)
    row = st["lcd_row1"]
    if _L("Destination") in row or _L("Mute") in row or _L("Position") in row or _L("Pan") in row:
        raise RuntimeError(f"MCU Send level page not reached: {row!r}")
    if _L("Send") not in row:
        raise RuntimeError(f"MCU Send level page not reached: {row!r}")
    return row


def _restore_mcu_view(mcu: Any, banks_moved: int) -> dict[str, Any]:
    with mcu._lock:
        flip_on = bool(mcu.state.leds.get(0x32, False))
    if flip_on:
        mcu._send_button(0x32)
        time.sleep(0.3)
    # Return banks if we moved
    for _ in range(max(0, banks_moved)):
        mcu.bank_channels("left", step=8)
    for _ in range(max(0, -banks_moved)):
        mcu.bank_channels("right", step=8)
    mcu._send_button(0x2A)  # PAN / normal mixer assignment
    time.sleep(0.35)
    st = mcu.get_mixer_state(wait_s=0.45)
    # If row2 is parameter labels rather than pan numbers, toggle NAME/VALUE
    row2 = st["lcd_row2"] or ""
    if not any(tok in row2 for tok in ("+", "-")) and "Pan" in row2:
        mcu._send_button(0x34)
        time.sleep(0.3)
        st = mcu.get_mixer_state(wait_s=0.4)
    with mcu._lock:
        flip_on = bool(mcu.state.leds.get(0x32, False))
        send_on = bool(mcu.state.leds.get(0x29, False))
    return {
        "flip_engaged": flip_on,
        "send_mode": send_on,
        "lcd_row1": st["lcd_row1"],
        "lcd_row2": st["lcd_row2"],
    }


def _move_flipped_fader(mcu: Any, idx: int, raw: int) -> None:
    if not (0 <= idx <= 7):
        raise ValueError("channel index must be 0..7 (Master fader is strictly read-only)")
    ch = idx + 1
    pre_st = mcu.get_mixer_state(wait_s=0.15)
    master_before = int((pre_st.get("master_readonly") or {}).get("fader_raw", 0))
    mcu.send_fader_touch(ch, True, allow_flip=True)
    time.sleep(0.03)
    mcu.send_fader_raw(ch, raw, allow_flip=True)
    time.sleep(0.05)
    mcu.send_fader_touch(ch, False, allow_flip=True)
    time.sleep(0.22)
    mcu.assert_master_unchanged(master_before, context=f"_move_flipped_fader(ch={ch})")


def _read_send(track_name: str, send_index_or_bus: int | str) -> tuple[str, dict[str, Any]]:
    _, app_el = _get_logic_app(activate=False)
    strip, matched = _find_channel_strip(app_el, track_name)
    sends = _get_strip_sends(strip)
    return matched, _match_send(sends, send_index_or_bus)


def _set_send_level_via_ax(
    track_name: str,
    send_index_or_bus: int | str,
    db: float,
) -> tuple[bool, dict[str, Any]]:
    """Set a track send level directly via AXSlider(desc='send knob') stepping (zero mouse, all slots 1..8).

    In Logic Pro 11.2.2, setting AXValue on a send knob steps by +/-1.0 dB per call (~1.4ms/step)
    in the direction of the written value (toward AXMaxValue for +, toward AXMinValue for -).
    """
    _, app_el = _get_logic_app(activate=False)
    strip, matched = _find_channel_strip(app_el, track_name)
    sends = _get_strip_sends(strip)
    target = _match_send(sends, send_index_or_bus)
    knob = target["_knob"]
    mn = _attr(knob, "AXMinValue")
    mx = _attr(knob, "AXMaxValue")
    if mn is None or mx is None:
        return False, {"error": "Send knob missing AXMinValue/AXMaxValue"}
    mn_f, mx_f = float(mn), float(mx)

    def _cur_db() -> tuple[float | None, str | None]:
        vd = _attr(knob, "AXValueDescription")
        s = str(vd) if vd is not None else None
        return _parse_db(s), s

    want_inf = math.isinf(db) and db < 0
    steps = 0
    cur_db, cur_disp = _cur_db()

    if want_inf:
        for _ in range(120):
            if cur_db is None or (math.isinf(cur_db) and cur_db < 0):
                break
            _set_attr(knob, "AXValue", mn_f)
            steps += 1
            if steps % 8 == 0 or (cur_db is not None and cur_db < -80.0):
                cur_db, cur_disp = _cur_db()
        cur_db, cur_disp = _cur_db()
    else:
        target_db = max(-95.0, min(6.0, float(db)))
        # If starting at -inf, one step up lands at -95.0 dB
        if cur_db is None or (math.isinf(cur_db) and cur_db < 0):
            _set_attr(knob, "AXValue", mx_f)
            steps += 1
            cur_db, cur_disp = _cur_db()
        # Fast coarse AXIncrement/AXDecrement (~10-20 dB/step on Logic 13) + fine AXValue (~1 dB/step)
        coarse_ok = True
        for _round in range(28):
            if cur_db is None or math.isinf(cur_db):
                _set_attr(knob, "AXValue", mx_f)
                steps += 1
                cur_db, cur_disp = _cur_db()
                continue
            diff = target_db - cur_db
            if abs(diff) <= 0.55:
                break
            prev_db = cur_db
            if coarse_ok and abs(diff) >= 14.0:
                from .master_guard import safe_ax_perform
                action = "AXIncrement" if diff > 0 else "AXDecrement"
                safe_ax_perform(knob, action)
                steps += 1
                new_db, new_disp = _cur_db()
                if new_db is not None and not math.isinf(new_db) and abs(new_db - prev_db) >= 4.0:
                    cur_db, cur_disp = new_db, new_disp
                    continue
                coarse_ok = False
                cur_db, cur_disp = new_db, new_disp
                if cur_db is None or math.isinf(cur_db) or abs(target_db - cur_db) <= 0.55:
                    continue
                diff = target_db - cur_db
            if abs(diff) > 12.0:
                n = max(1, min(16, int(abs(diff) // 3)))
            elif abs(diff) > 3.0:
                n = max(1, min(6, int(abs(diff) // 2)))
            else:
                n = 1
            val_to_write = mx_f if diff > 0 else mn_f
            for _ in range(n):
                _set_attr(knob, "AXValue", val_to_write)
                steps += 1
            cur_db, cur_disp = _cur_db()
            if cur_db == prev_db:
                break

    time.sleep(0.05)
    _, now = _read_send(matched, send_index_or_bus)
    after_db = now["level_db"]
    after_disp = now["level_display"]
    ok = (
        (want_inf and (after_db is None or math.isinf(after_db)))
        or (
            not want_inf
            and after_db is not None
            and not math.isinf(after_db)
            and abs(after_db - db) <= 0.65
        )
    )
    return ok, {
        "after_db": after_db,
        "after_display": after_disp,
        "solver": {"method": "ax_send_knob_step", "steps": steps, "display_after": after_disp},
    }


def set_send_level(track_name: str, send_index_or_bus: int | str, db: float) -> dict[str, Any]:
    """Set a send level in dB (uses TouchOSC /3/sendlevelN silently when connected, else AX/MCU fallback)."""
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    from .routes import RouteResult, dispatch_route

    def _via_osc() -> RouteResult:
        ctrl = _osc_controller_or_none()
        if ctrl is None:
            return RouteResult(route="osc", status="not_applicable", sent=False, detail="OSC surface inactive")
        res = ctrl.set_send_level(track_name, send_index_or_bus, db)
        if res.status == "unverified" and isinstance(res.data, dict):
            if not res.data.get("verified") and res.data.get("after_display") == res.data.get("before_display"):
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=res.detail or "OSC send echo missing; falling back to ax_mcu")
        return res

    def _via_ax_mcu() -> RouteResult:
        data = _set_send_level_ax_mcu(track_name, send_index_or_bus, db)
        return RouteResult(
            route="ax_mcu",
            status="confirmed" if data.get("verified") else "unverified",
            sent=True,
            data=data,
        )

    return dispatch_route("send.set_level", {"osc": _via_osc, "ax_mcu": _via_ax_mcu}).data


def _set_send_level_ax_mcu(track_name: str, send_index_or_bus: int | str, db: float) -> dict[str, Any]:
    """Set a track send level on any send slot (1..8) with AX send-knob bisection + MCU Send+Flip fallback, verified by AX readback."""
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    if db > 6.0:
        raise ValueError("Send level cannot exceed +6.0 dB")

    matched, target = _read_send(track_name, send_index_or_bus)
    before_db = target["level_db"]
    before_display = target["level_display"]
    slot = int(target["index"])

    # 1. Primary: direct AX send-knob slider bisection (fast, zero MCU disruption, supports all send slots 1..8)
    ax_ok = False
    ax_info: dict[str, Any] = {}
    try:
        ax_ok, ax_info = _set_send_level_via_ax(matched, slot, db)
    except Exception as exc:
        ax_info = {"error": str(exc)}

    if ax_ok:
        after_db = ax_info.get("after_db")
        after_display = ax_info.get("after_display")
        return {
            "track": matched,
            "bus": target["bus"],
            "send_index": slot,
            "requested_db": db,
            "before_db": before_db,
            "before_display": before_display,
            "after_db": None if (after_db is None or math.isinf(after_db)) else round(after_db, 1),
            "after_display": str(after_display) if after_display is not None else None,
            "verified": True,
            "method": "ax_send_knob_bisect",
            "solver": ax_info.get("solver"),
        }

    # 2. Fallback: MCU Send view + Flip faders (slot 1)
    own = False
    mcu = _BOUND_MCU
    if mcu is None:
        from .mcu import LogicMcu
        mcu = LogicMcu("LogicMCP")
        own = True

    banks_moved = 0
    method = "mcu_send_flip"
    error = None
    try:
        mcu.connect()
        if slot != 1:
            raise RuntimeError(
                f"AX send knob bisection did not converge ({ax_info.get('error') or ax_info.get('after_display')}) and MCU fallback only supports slot 1 (requested slot {slot})"
            )
        ch, banks_moved = _locate_mcu_channel(mcu, matched)
        idx = ch - 1
        if idx == 8:
            raise ValueError("Master fader is strictly read-only")
        _goto_send_level_page(mcu)
        mcu._send_button(0x32)
        time.sleep(0.45)
        with mcu._lock:
            if not bool(mcu.state.leds.get(0x32, False)):
                raise RuntimeError("MCU Flip did not engage in Send level view")
            cur_raw = int(mcu.state.faders[idx])

        if math.isinf(db) and db < 0:
            want_raw = 0
        else:
            want_raw = int(mcu.fader_table.db_to_raw(db))

        _move_flipped_fader(mcu, idx, want_raw)

        for _ in range(8):
            _, now = _read_send(matched, slot)
            after = now["level_db"]
            if after is not None and not math.isinf(db) and not math.isinf(after) and abs(after - db) <= 0.15:
                break
            if math.isinf(db) and db < 0 and (after is None or math.isinf(after)):
                break
            if after is None or math.isinf(after) or math.isinf(db):
                break
            delta_db = db - after
            step = int(round(delta_db * 120))
            if step == 0:
                step = 8 if delta_db > 0 else -8
            step = max(-180, min(180, step))
            with mcu._lock:
                cur_raw = int(mcu.state.faders[idx])
            nxt = max(0, min(16383, cur_raw + step))
            _move_flipped_fader(mcu, idx, nxt)
    except Exception as exc:
        error = str(exc)
        method = "mcu_send_flip_failed"
    finally:
        restore = None
        try:
            restore = _restore_mcu_view(mcu, banks_moved)
        except Exception as exc:
            restore = {"restore_error": str(exc)}
        if own:
            try:
                mcu.close()
            except Exception:
                pass

    _, now = _read_send(matched, slot)
    after_db = now["level_db"]
    after_display = now["level_display"]
    verified = (
        (math.isinf(db) and db < 0 and (after_db is None or math.isinf(after_db)))
        or (
            after_db is not None
            and not math.isinf(after_db)
            and not math.isinf(db)
            and abs(after_db - db) <= 0.25
        )
    )
    out = {
        "track": matched,
        "bus": target["bus"],
        "send_index": slot,
        "requested_db": db,
        "before_db": before_db,
        "before_display": before_display,
        "after_db": None if (after_db is None or math.isinf(after_db)) else round(after_db, 1),
        "after_display": str(after_display) if after_display is not None else None,
        "verified": bool(verified),
        "method": method,
        "mcu_restore": restore,
        "ax_attempt": ax_info,
    }
    if error:
        out["error"] = error
    return out

def toggle_send_bypass(
    track_name: str,
    send_index_or_bus: int | str,
    bypassed: bool | None = None,
) -> dict[str, Any]:
    """Toggle or set bypass on a track's send slot via native Mixer AX (zero keystrokes).

    Re-reads the strip's send slot fresh after pressing so stale AX checkbox
    references cannot cause false verified=False results.
    """
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    _, app_el = _get_logic_app(activate=True)
    strip, matched = _find_channel_strip(app_el, track_name)
    sends = _get_strip_sends(strip)
    target = _match_send(sends, send_index_or_bus)
    slot_idx = target["index"]
    cb = target["_bypass_cb"]

    before = bool(_attr(cb, "AXValue"))
    want = (not before) if bypassed is None else bool(bypassed)
    after = before
    if before != want:
        for attempt in range(2):
            _press(cb)
            time.sleep(0.18)
            fresh_strip, _ = _find_channel_strip(app_el, matched)
            fresh_sends = _get_strip_sends(fresh_strip)
            fresh = next((s for s in fresh_sends if s["index"] == slot_idx), None)
            if fresh is not None:
                after = bool(fresh["bypassed"])
                cb = fresh["_bypass_cb"]
            else:
                after = bool(_attr(cb, "AXValue"))
            if after == want:
                break
    return {
        "track": matched,
        "send_index": slot_idx,
        "bus": target["bus"],
        "before_bypassed": before,
        "after_bypassed": after,
        "verified": after == want,
        "route": "ax_mixer",
    }


def get_track_io(track_name: str) -> dict[str, Any]:
    """Read a track's Input, Output, and channel mode (Mono/Stereo) from its Mixer channel strip via AX."""
    _, app_el = _get_logic_app(activate=False)
    strip, matched = _find_channel_strip(app_el, track_name)

    io_buttons: list[tuple[float, str]] = []
    channel_mode: str | None = None
    for ch in _children(strip):
        r = _attr(ch, "AXRole")
        d = str(_attr(ch, "AXDescription") or "").strip()
        if r == "AXButton":
            if d == _L("channel mode"):
                channel_mode = str(_attr(ch, "AXValue") or "")
            elif any(d.startswith(pfx) for pfx in ("Input ", "Bus ", "Stereo Output", "Output ", "No Input", "No Output", "Surround")):
                io_buttons.append((_pos_y(ch), d))

    # Topmost (smallest Y) is Input, bottommost (largest Y) is Output
    io_buttons.sort(key=lambda pair: pair[0])
    inp: str | None = None
    out: str | None = None
    if len(io_buttons) >= 2:
        inp = io_buttons[0][1]
        out = io_buttons[-1][1]
    elif len(io_buttons) == 1:
        lbl = io_buttons[0][1]
        if "output" in lbl.lower():
            out = lbl
        else:
            inp = lbl

    return {
        "track": matched,
        "input": inp,
        "output": out,
        "channel_mode": channel_mode,
    }



def _dest_cell(row2: str, idx: int) -> str:
    return (row2 or "")[idx * 7 : (idx + 1) * 7].strip()


def _goto_send_destination_page(mcu: Any) -> None:
    mcu._send_button(0x2A)
    time.sleep(0.25)
    mcu._send_button(0x29)
    time.sleep(0.35)
    for _ in range(6):
        st = mcu.get_mixer_state(wait_s=0.28)
        if "Destination" in (st["lcd_row1"] or ""):
            return
        mcu._send_button(0x62)
        time.sleep(0.16)
    st = mcu.get_mixer_state(wait_s=0.3)
    raise RuntimeError(f"MCU Send destination page not reached: {st['lcd_row1']!r}")


def _turn_destination_until(mcu: Any, idx: int, predicate, direction: int, limit: int = 60) -> str:
    cc = 0x10 + idx
    val = 0x01 if direction > 0 else 0x41
    cell = ""
    for _ in range(limit):
        st = mcu.get_mixer_state(wait_s=0.22)
        cell = _dest_cell(st["lcd_row2"], idx)
        if predicate(cell):
            return cell
        mcu._send(bytes([0xB0, cc, val]))
        time.sleep(0.14)
    st = mcu.get_mixer_state(wait_s=0.25)
    return _dest_cell(st["lcd_row2"], idx)


def _inspector_sends(track_name: str) -> list[dict[str, Any]] | None:
    _, app_el = _get_logic_app(activate=False)
    win = _get_main_window(app_el)
    insp = next((c for c in _children(win) if _attr(c, "AXDescription") == _L("Inspector")), None)
    if insp is None:
        return None
    q = track_name.strip().lower()
    stack = [insp]
    while stack:
        el = stack.pop()
        if _attr(el, "AXRole") == "AXLayoutItem" and str(_attr(el, "AXDescription") or "").strip().lower() == q:
            found = []
            kids = _children(el)
            knobs = [(_pos_y(k), k) for k in kids if _attr(k, "AXRole") == "AXSlider" and _attr(k, "AXDescription") == _L("send knob")]
            for ch in kids:
                if _attr(ch, "AXRole") != "AXGroup":
                    continue
                d = str(_attr(ch, "AXDescription") or "").strip()
                sub = _children(ch)
                bypass = next((k for k in sub if _attr(k, "AXDescription") == _L("bypass")), None)
                list_btn = next((k for k in sub if _attr(k, "AXDescription") == _L("list")), None)
                open_btn = next((k for k in sub if _attr(k, "AXDescription") == _L("open")), None)
                if bypass is not None and list_btn is not None and open_btn is None and d.lower().startswith(_L("bus")):
                    vdesc = None
                    gy = _pos_y(ch)
                    if knobs:
                        # Each send group has its own knob; pair by vertical position (knobs[0] read a
                        # different slider, which showed -inf while the send was at the requested level).
                        vdesc = _attr(min(knobs, key=lambda pair: abs(pair[0] - gy))[1], "AXValueDescription")
                    db = _parse_db(vdesc)
                    found.append({
                        "_y": gy,
                        "bus": d,
                        "level_db": None if db is None or math.isinf(db) else round(db, 1),
                        "level_display": str(vdesc) if vdesc is not None else None,
                        "bypassed": bool(_attr(bypass, "AXValue")),
                    })
            # AX children are not in slot order (a newer send can be listed above slot 1). Logic draws
            # slot 1 lowest, so order bottom-to-top (smaller AX y first) and number the slots.
            found.sort(key=lambda s: s.pop("_y"))
            for i, s in enumerate(found, 1):
                s["index"] = i
            return found
        for k in _children(el):
            stack.append(k)
    return None



def _open_add_send_menu(app: Any, track: str) -> Any:
    _close_send_menus(app)
    _, strip, _nm = _inspector_strip(track)
    rows = _send_slot_rows(strip)
    hdr = None
    for k in _children(strip):
        if _attr(k, "AXRole") == "AXButton" and _attr(k, "AXDescription") == _L("send button"):
            hdr = k
            break
    if hdr is None:
        nxt = next((r for r in rows if not r["assigned"]), None)
        if nxt is None:
            raise RuntimeError("No send slot control found")
        hdr = nxt["button"]
    threading.Thread(target=lambda: _press(hdr), daemon=True).start()
    menu = None
    for _ in range(60):
        time.sleep(0.025)
        menu = _find_send_menu(app)
        if menu is not None:
            break
    if menu is None:
        raise RuntimeError("Add-send menu did not open")
    return menu


def _assigned_sends(track: str) -> tuple[str, list[dict[str, Any]]]:
    _, strip, nm = _inspector_strip(track)
    return nm, _slot_summary(_send_slot_rows(strip))


def add_track_send(track_name: str, bus: str | int, db: float | None = None, slot: int | None = None) -> dict[str, Any]:
    """Add a bus send on a track through the Inspector send-slot menu (zero keystrokes).

    slot: 1..8. Defaults to the first empty slot. The slot must be empty; Logic fills
    sends top-down, so choose the next free slot (slot <= assigned_count + 1).
    """
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    bus_name = _norm_bus(bus)
    nm, before = _assigned_sends(track_name)
    if slot is None:
        slot = len(before) + 1
    slot = int(slot)
    if not 1 <= slot <= 8:
        raise ValueError("slot must be 1..8")
    error = None
    app = None
    try:
        if slot <= len(before):
            raise RuntimeError(f"Send slot {slot} on {nm} is already assigned to {before[slot-1]['bus']}")
        if slot > len(before) + 1:
            raise RuntimeError(f"Send slot {slot} is not the next free slot on {nm} ({len(before)} sends assigned)")
        app, _strip, _ = _inspector_strip(nm)
        try:
            menu, row = _open_slot_menu(app, nm, slot)
        except ValueError:
            # Empty slot rows are not always exposed; the thin "send button" header above
            # the sends opens the menu that creates the next send (appended at the bottom).
            if slot != len(before) + 1:
                raise
            menu = _open_add_send_menu(app, nm)
        items = _menu_items_flat(menu)
        hit = next((it for it in items if _bus_label_matches(str(_attr(it, "AXTitle") or ""), bus_name)), None)
        if hit is None:
            raise RuntimeError(f"Bus {bus_name!r} not found in send menu")
        _menu_press_item(hit)
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            if app is not None:
                _close_send_menus(app)
        except Exception:
            pass
    _, after = _assigned_sends(nm)
    created = len(after) > len(before) and any(_bus_label_matches(s["bus"] or "", bus_name) or (s["bus"] or "").lower() == bus_name.lower() for s in after)
    level_result = None
    if created and db is not None:
        level_result = set_send_level(nm, slot, db)
    matched_after = next((s for s in after if s.get("slot") == slot), None)
    out = {
        "track": nm,
        "slot": slot,
        "requested_bus": bus_name,
        "confirmed_bus": matched_after.get("bus") if matched_after else None,
        "confirmed_db": level_result.get("after_db") if isinstance(level_result, dict) else (matched_after.get("level_db") if matched_after else None),
        "created": bool(created),
        "verified": bool(created and (level_result is None or level_result.get("verified"))),
        "before": before,
        "after": after,
        "method": "inspector_send_slot_menu_axpress",
    }
    if level_result is not None:
        out["level"] = level_result
    if error:
        out["error"] = error
    return out


def remove_track_send(track_name: str, send_index_or_bus: int | str = 1) -> dict[str, Any]:
    """Remove a send slot by choosing 'No Send' in that slot's Inspector menu (zero keystrokes)."""
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    nm, before = _assigned_sends(track_name)
    error = None
    slot = None
    try:
        if not before:
            raise RuntimeError(f"{nm} has no sends")
        if isinstance(send_index_or_bus, int) or str(send_index_or_bus).strip().isdigit():
            req = int(send_index_or_bus)
            if any(s["slot"] == req for s in before):
                slot = req
            elif 1 <= req <= len(before):
                slot = before[req - 1]["slot"]
            else:
                raise ValueError(f"Send slot {req} on {nm} is empty (assigned slots: {[s['slot'] for s in before]})")
        else:
            q = _norm_bus(send_index_or_bus).lower()
            slot = next((s["slot"] for s in before if (s["bus"] or "").lower() == q or _bus_label_matches(s["bus"] or "", q)), None)
            if slot is None:
                raise ValueError(f"Send {send_index_or_bus!r} not found. Sends: {before}")
        app, _, _ = _inspector_strip(nm)
        menu, row = _open_slot_menu(app, nm, slot)
        item = next(it for it in _children(menu) if _attr(it, "AXTitle") == _L("No Send"))
        _menu_press_item(item)
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            app, _, _ = _inspector_strip(nm)
            _close_send_menus(app)
        except Exception:
            pass
    _, after = _assigned_sends(nm)
    out = {
        "track": nm,
        "slot": slot,
        "removed": len(after) < len(before),
        "verified": len(after) < len(before),
        "before": before,
        "after": after,
        "method": "inspector_send_slot_menu_no_send",
    }
    if error:
        out["error"] = error
    return out


def inspector_track_io(track_name: str) -> dict[str, Any] | None:
    _, app_el = _get_logic_app(activate=False)
    win = _get_main_window(app_el)
    insp = next((c for c in _children(win) if _attr(c, "AXDescription") == _L("Inspector")), None)
    if insp is None:
        return None
    q = track_name.strip().lower()
    stack = [insp]
    while stack:
        el = stack.pop()
        if _attr(el, "AXRole") == "AXLayoutItem" and str(_attr(el, "AXDescription") or "").strip().lower() == q:
            buttons = []
            mode = None
            for ch in _children(el):
                if _attr(ch, "AXRole") != "AXButton":
                    continue
                d = str(_attr(ch, "AXDescription") or "").strip()
                if d == _L("channel mode"):
                    mode = str(_attr(ch, "AXValue") or "")
                elif d == _L("Stereo Output") or d.startswith(_L("Input ")) or d.startswith(_L("Bus ")) or d.startswith(_L("Output ")) or d in (_L("No Output"), _L("No Input"), _L("output"), _L("input")):
                    buttons.append(d)
            inp = next((b for b in buttons if b.startswith("Input ") or b in ("No Input", "input")), None)
            out = next((b for b in buttons if b == "Stereo Output" or b.startswith("Bus ") or b.startswith("Output ") or b in ("No Output", "output")), None)
            return {"track": track_name, "input": inp, "output": out, "channel_mode": mode, "buttons": buttons}
        for k in _children(el):
            stack.append(k)
    return None


def _enter_io_assignment(mcu: Any, function_key: int, label: str) -> None:
    mcu._send_button(0x28)
    time.sleep(0.2)
    mcu._send_button(0x2A)
    time.sleep(0.2)
    mcu._send(bytes([0x90, 0x28, 0x7F]))  # hold TRACK for shortcut menu
    time.sleep(0.4)
    mcu._send_button(function_key)
    time.sleep(0.12)
    mcu._send(bytes([0x90, 0x28, 0x00]))
    time.sleep(0.4)
    st = mcu.get_mixer_state(wait_s=0.4)
    if label not in (st["lcd_row1"] or ""):
        raise RuntimeError(f"MCU {label} page not reached: {st['lcd_row1']!r}")


def _wide_cell(row2: str, idx: int) -> str:
    # Only this channel's cell and the spill to its right. Left neighbors can show the same bus name.
    return (row2 or "")[idx * 7: idx * 7 + 16].strip()


def _scan_assignment(mcu: Any, idx: int, target: str, limit: int = 40) -> str:
    want = "".join(c for c in target.lower() if c.isalnum())
    def norm(text: str) -> str:
        return "".join(c for c in text.lower() if c.isalnum())
    def ok(text: str) -> bool:
        t = norm(text)
        if want in (_L("stereooutput"), _L("stout"), _L("stereo")):
            return t in (_L("stout"), _L("stereo"), _L("stereooutput")) or t.startswith(_L("stout")) or t.startswith(_L("stereo"))
        if want.startswith(_L("bus")) and want[3:].isdigit():
            return t == want
        if want.startswith(_L("input")) and want[5:].isdigit():
            return t in (want, "in" + want[5:])
        if want.startswith("in") and want[2:].isdigit():
            return t in (want, _L("input") + want[2:])
        if want in (_L("nooutput"), _L("noinput")):
            return t in ("--", _L("nooutput"), _L("noinput")) or text.strip() == "--"
        return t == want or want in t
    def current() -> str:
        st = mcu.get_mixer_state(wait_s=0.16)
        row = st["lcd_row2"] or ""
        # The selected channel's assignment name spills to the right (e.g. "Output 3-4",
        # "Stereo Output", "Bus 2"). The 7-char cell alone collapses those to "Output".
        text = row[idx*7:].strip().split("  ")[0].strip()
        if text.endswith(" t"):
            text = text[:-2].strip()
        elif text.endswith("t") and len(text) > 1 and text[-2] == " ":
            text = text[:-1].strip()
        return text

    start = current()
    if ok(start):
        return start
    # Buses and numbered outputs sit clockwise of Stereo Output. Surround sits
    # counterclockwise and the list stops moving there, so search clockwise first
    # for bus/output targets and rewind to the starting label, not a blind count.
    order = (1, -1) if want.startswith(_L("bus")) or _L("output") in want or want.startswith(_L("input")) else (-1, 1)
    if want in (_L("stereooutput"), _L("stout"), _L("stereo")):
        order = (-1, 1)
    for direction in order:
        val = 0x01 if direction > 0 else 0x41
        prev = current()
        stuck = 0
        for _ in range(limit):
            mcu._send(bytes([0xB0, 0x10 + idx, val]))
            time.sleep(0.1)
            own = current()
            if ok(own):
                return own
            if own == prev:
                stuck += 1
                if stuck >= 3:
                    break
            else:
                stuck = 0
            prev = own
        back = 0x41 if direction > 0 else 0x01
        for _ in range(limit + 5):
            if current() == start:
                break
            mcu._send(bytes([0xB0, 0x10 + idx, back]))
            time.sleep(0.08)
    return current()


def _set_io(track_name: str, target: str, function_key: int, label: str, field: str) -> dict[str, Any]:
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    # Accept AX menu-path strings like "Input > Input 3-4" or "Bus > Bus 2 -> Aux" by extracting the leaf bus/input label.
    if ">" in target:
        target = target.split(">")[-1].strip()
    for _sep in ("→", "←", "->", "<-"):
        if _sep in target:
            target = target.split(_sep)[0].strip()
    before = inspector_track_io(track_name) or get_track_io(track_name)
    own = False
    mcu = _BOUND_MCU
    if mcu is None:
        from .mcu import LogicMcu
        mcu = LogicMcu("LogicMCP")
        own = True
    error = None
    restore = None
    choice = None
    try:
        mcu.connect()
        time.sleep(0.3)
        ch, _ = _locate_mcu_channel(mcu, track_name)
        idx = ch - 1
        mcu._send_button(0x18 + idx)
        time.sleep(0.25)
        _enter_io_assignment(mcu, function_key, label)
        choice = _scan_assignment(mcu, idx, target)
        norm = lambda s: "".join(c for c in str(s).lower() if c.isalnum())
        nt, nc = norm(target), norm(choice); ok = nt in nc or (nt.startswith("input") and nc == "in" + nt[5:]) or (nt in (_L("stereooutput"),) and _L("stout") in nc) or (_L("stereo") in nc and _L("stereo") in nt)
        if not ok:
            raise RuntimeError(f"Could not preselect {target!r}; LCD shows {choice!r}")
        mcu._send_button(0x20 + idx)
        time.sleep(0.6)
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            restore = _restore_mcu_view(mcu, 0)
        except Exception as exc:
            restore = {"restore_error": str(exc)}
        if own:
            try:
                mcu.close()
            except Exception:
                pass
    after = inspector_track_io(track_name) or get_track_io(track_name)
    actual = (after or {}).get(field)
    verified = actual is not None and (
        "".join(c for c in target.lower() if c.isalnum()) in "".join(c for c in str(actual).lower() if c.isalnum())
        or (target.lower().startswith("stereo") and str(actual) == "Stereo Output")
    )
    out = {
        "track": track_name,
        "requested": target,
        "before": before,
        "after": after,
        "lcd_choice": choice,
        "verified": bool(verified),
        "mcu_restore": restore,
    }
    if error:
        out["error"] = error
        out["verified"] = False
    return out


def set_track_output(track_name: str, output: str) -> dict[str, Any]:
    """Set a track output via MCU Track shortcut (hold TRACK, F5) then V-Pot + V-Pot push."""
    return _set_io(track_name, output, 0x3A, "Channel Output", "output")


def set_track_input(track_name: str, input_source: str) -> dict[str, Any]:
    """Set a track input via MCU Track shortcut (hold TRACK, F4) then V-Pot + V-Pot push."""
    return _set_io(track_name, input_source, 0x39, "Channel Input", "input")


def rename_track(track_name: str, new_name: str) -> dict[str, Any]:
    """Rename a track with zero keystrokes (Track > Rename Track, AXValue + AXConfirm)."""
    from .appearance import rename_track as _rename
    return _rename(track_name, new_name)


# ---------------- Inspector send-slot menus (slots 1..8) ----------------

_SEND_POS_TITLES = {"pre_fader": "Pre Fader", "post_fader": "Post Fader", "post_pan": "Post Pan"}


def _ax_thread(fn, timeout: float = 8.0):
    import threading
    res: list[Any] = []
    t = threading.Thread(target=lambda: res.append(fn()), daemon=True)
    t.start()
    t.join(timeout)
    return res[0] if res else None


def _scan_inspector_for_track(insp: Any, track_name: str) -> tuple[Any, str] | None:
    q = track_name.strip().lower()
    partial = None
    stack = [(insp, 0)]
    n = 0
    while stack:
        el, d = stack.pop()
        n += 1
        if n > 4000:
            break
        if _attr(el, "AXRole") == "AXLayoutItem":
            nm = str(_attr(el, "AXDescription") or "").strip()
            if nm.lower() == q:
                return el, nm
            if partial is None and q and q in nm.lower():
                partial = (el, nm)
        if d < 8:
            stack.extend((k, d + 1) for k in _children(el))
    return partial


def _inspector_strip(track_name: str, *, _select_fn=None) -> tuple[Any, Any, str]:
    appns, app = _get_logic_app(activate=True)
    win = _get_main_window(app)
    insp = next((c for c in _children(win) if _attr(c, "AXDescription") == _L("Inspector")), None)
    if insp is None:
        raise RuntimeError("Inspector is not visible in the Tracks window")
    hit = _scan_inspector_for_track(insp, track_name)
    if hit is not None:
        return app, hit[0], hit[1]

    # Inspector currently shows a different track: try fast native AX track header select first (avoids 2.5s OSC wait).
    if _select_fn is not None:
        try:
            _select_fn(track_name)
            time.sleep(0.15)
        except Exception:
            pass
    else:
        selected_ax = False
        try:
            from .architecture import _select_headers
            _select_headers(app, [track_name])
            time.sleep(0.12)
            selected_ax = True
        except Exception:
            pass
        if not selected_ax:
            try:
                from .regions import select_track
                select_track(track_name)
                time.sleep(0.2)
            except Exception:
                pass

    win = _get_main_window(app)
    insp = next((c for c in _children(win) if _attr(c, "AXDescription") == _L("Inspector")), None)
    if insp is not None:
        hit = _scan_inspector_for_track(insp, track_name)
        if hit is not None:
            return app, hit[0], hit[1]
    # Fallback: scan the Mixer pane (always contains every channel strip, including Aux strips, regardless of Inspector selection)
    mixer = next((c for c in _children(win) if _attr(c, "AXDescription") == _L("Mixer")), None)
    if mixer is None:
        try:
            from .plugins import _find_channel_strip
            strip, matched = _find_channel_strip(app, track_name)
            return app, strip, matched
        except Exception:
            pass
    if mixer is not None:
        hit = _scan_inspector_for_track(mixer, track_name)
        if hit is not None:
            return app, hit[0], hit[1]
    raise ValueError(f"Track {track_name!r} not found in Inspector")


def _send_slot_rows(strip: Any) -> list[dict[str, Any]]:
    """Return send rows in slot order (top->bottom): assigned sends and empty 'send button' slots."""
    rows = []
    for k in _children(strip):
        r = _attr(k, "AXRole")
        d = str(_attr(k, "AXDescription") or "").strip()
        rect = None
        if r == "AXGroup":
            sub = _children(k)
            if (any(_attr(s, "AXDescription") == _L("bypass") for s in sub)
                    and any(_attr(s, "AXDescription") == _L("list") for s in sub)
                    and not any(_attr(s, "AXDescription") == _L("open") for s in sub)):
                rect = _pos_y(k)
                rows.append({"y": rect, "assigned": True, "bus": d,
                             "button": next(s for s in sub if _attr(s, "AXDescription") == _L("list")), "el": k})
        elif r == "AXButton" and d == _L("send button"):
            from .automation import _get_rect
            rr = _get_rect(k)
            if rr and rr[3] >= 12:  # skip the 9px collapsed header row above the sends
                rows.append({"y": rr[1], "assigned": False, "bus": None, "button": k, "el": k})
    rows.sort(key=lambda x: x["y"])  # smaller AX y = visually higher slot (verified against screenshots)
    for i, row in enumerate(rows, 1):
        row["slot"] = i
    return rows


def _slot_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"slot": r["slot"], "bus": r["bus"]} for r in rows if r["assigned"]]


def _find_send_menu(app: Any) -> Any | None:
    found: list[Any] = []

    def walk(el: Any, d: int = 0) -> None:
        if found or d > 16:
            return
        if _attr(el, "AXRole") == "AXMenuItem" and _attr(el, "AXTitle") == _L("No Send"):
            found.append(_attr(el, "AXParent"))
            return
        for k in _children(el):
            walk(k, d + 1)

    deadline = time.monotonic() + 6.0
    budget = [20000]

    def walk2(el: Any, d: int = 0) -> None:
        if found or d > 16 or budget[0] <= 0 or time.monotonic() > deadline:
            return
        budget[0] -= 1
        role = _attr(el, "AXRole")
        if role == "AXMenuItem" and _attr(el, "AXTitle") == _L("No Send"):
            found.append(_attr(el, "AXParent"))
            return
        if role in ("AXGroup", "AXLayoutArea", "AXScrollArea", "AXSplitGroup", "AXList", "AXOutline", "AXTable") and d > 1:
            desc = str(_attr(el, "AXDescription") or "")
            if desc in (_L("Apple Loops"), _L("Library"), _L("Tracks")):
                return
        for k in _children(el):
            walk2(k, d + 1)

    for w in _attr(app, "AXWindows") or []:
        walk2(w)
        if found:
            break
    return found[0] if found else None


def _close_send_menus(app: Any) -> None:
    for _ in range(4):
        m = _find_send_menu(app)
        if m is None:
            return
        _ax_thread(lambda: AS.AXUIElementPerformAction(m, "AXCancel"), 0.25)
        time.sleep(0.08)


def _open_slot_menu(app: Any, track: str, slot: int, strip: Any = None) -> tuple[Any, dict[str, Any]]:
    _close_send_menus(app)
    if strip is None:
        _, strip, _nm = _inspector_strip(track)
    rows = _send_slot_rows(strip)
    if slot < 1 or slot > min(8, len(rows)):
        raise ValueError(f"Send slot {slot} out of range (1..{min(8, len(rows))})")
    row = rows[slot - 1]
    btn = row["button"]
    threading.Thread(target=lambda: _press(btn), daemon=True).start()
    menu = None
    for _ in range(35):
        time.sleep(0.05)
        menu = _find_send_menu(app)
        if menu is not None:
            break
    if menu is None:
        raise RuntimeError(f"Send menu for slot {slot} did not open")
    return menu, row


def _menu_items_flat(menu: Any, depth: int = 0) -> list[Any]:
    out = []
    for it in _children(menu):
        out.append(it)
        if depth < 3:
            for sub in _children(it):
                if _attr(sub, "AXRole") == "AXMenu":
                    out.extend(_menu_items_flat(sub, depth + 1))
    return out


def _menu_press_item(item: Any) -> None:
    _ax_thread(lambda: _press(item), 0.35)
    time.sleep(0.12)


def _bus_label_matches(title: str, bus_name: str) -> bool:
    t = title.strip().lower()
    b = bus_name.strip().lower()
    return t == b or t.startswith(b + " ") or t.startswith(b + "→") or t.split("→")[0].strip() == b


def _norm_bus(bus: str | int) -> str:
    s = str(bus).strip()
    if s.isdigit():
        return f"Bus {int(s)}"
    if s.lower().startswith(_L("bus")) and not s.lower().startswith(_L("bus ")):
        return "Bus " + s[3:].strip()
    return s


def _slot_position_marks(menu: Any) -> dict[str, bool]:
    marks = {}
    for it in _children(menu):
        t = _attr(it, "AXTitle")
        if t in _SEND_POS_TITLES.values():
            marks[t] = bool(_attr(it, "AXMenuItemMarkChar"))
    return marks


def get_send_position(track_name: str, slot: int = 1) -> dict[str, Any]:
    """Read a send slot's position (pre_fader / post_fader / post_pan) from its Inspector menu checkmark."""
    app, _strip, nm = _inspector_strip(track_name)
    try:
        menu, row = _open_slot_menu(app, nm, int(slot))
        if not row["assigned"]:
            raise ValueError(f"Send slot {slot} on {nm} is empty")
        marks = _slot_position_marks(menu)
    finally:
        _close_send_menus(app)
    pos = next((k for k, v in _SEND_POS_TITLES.items() if marks.get(v)), None)
    return {"track": nm, "slot": int(slot), "bus": row["bus"], "position": pos, "marks": marks}


def set_send_position(track_name: str, slot: int, position: str) -> dict[str, Any]:
    """Set send slot position via the Inspector send 'list' menu (AXPress on the menu item), verified by checkmark."""
    if track_name.strip().lower() == "master":
        raise ValueError("Master is strictly read-only")
    key = str(position).strip().lower().replace(" ", "_").replace("-", "_")
    if key not in _SEND_POS_TITLES:
        raise ValueError(f"position must be one of {list(_SEND_POS_TITLES)}")
    title = _SEND_POS_TITLES[key]
    slot = int(slot)
    app, strip, nm = _inspector_strip(track_name)
    before = None
    after = None
    error = None
    bus = None
    try:
        menu, row = _open_slot_menu(app, nm, slot, strip=strip)
        if not row["assigned"]:
            raise ValueError(f"Send slot {slot} on {nm} is empty")
        bus = row["bus"]
        before = _slot_position_marks(menu)
        if not before.get(title):
            item = next(it for it in _children(menu) if _attr(it, "AXTitle") == title)
            _menu_press_item(item)
        menu, row = _open_slot_menu(app, nm, slot)
        after = _slot_position_marks(menu)
    except Exception as exc:
        error = str(exc)
    finally:
        _close_send_menus(app)
    out = {
        "track": nm,
        "slot": slot,
        "bus": bus,
        "requested_position": key,
        "before": before,
        "after": after,
        "position": next((k for k, v in _SEND_POS_TITLES.items() if (after or {}).get(v)), None),
        "method": "inspector_send_list_menu_axpress",
        "menu_closed": _find_send_menu(app) is None,
        "verified": error is None and bool((after or {}).get(title)),
    }
    if error:
        out["error"] = error
    return out


# ---------------------------------------------------------------------------
# Inspector channel-strip AX read/write helpers (fader, pan, mute, solo)
# ---------------------------------------------------------------------------

def _parse_fader_level_db(title: str | None) -> float | None:
    if not title:
        return None
    s = str(title)
    if "-∞" in s or "-inf" in s.lower():
        return float("-inf")
    import re
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*dB", s, re.IGNORECASE)
    return float(m.group(1)) if m else None


def read_inspector_strip_controls(track_name: str) -> dict[str, Any]:
    """Read fader dB, pan, mute, and solo directly from the Inspector channel strip via AX."""
    _, insp, matched = _inspector_strip(track_name)
    out: dict[str, Any] = {"track": matched, "route": "ax_inspector"}
    for c in _children(insp):
        role = _attr(c, "AXRole")
        desc = str(_attr(c, "AXDescription") or "").strip().lower()
        if role == "AXButton" and desc == "mute":
            out["mute"] = str(_attr(c, "AXValue") or "").strip().lower() in ("on", "1", "true")
        elif role == "AXButton" and desc == "solo":
            out["solo"] = str(_attr(c, "AXValue") or "").strip().lower() in ("on", "1", "true")
        elif role == "AXSlider" and desc == "pan":
            v = _attr(c, "AXValue")
            out["pan"] = int(round(float(v))) if v is not None else None
        elif role == "AXSlider" and desc == "volume fader":
            v = _attr(c, "AXValue")
            out["fader_raw"] = float(v) if v is not None else None
        elif role == "AXTextField" and desc == "volume fader level":
            t = str(_attr(c, "AXTitle") or _attr(c, "AXValue") or "")
            out["volume_text"] = t
            out["fader_db"] = _parse_fader_level_db(t)
    return out


def set_inspector_fader_db(track_name: str, db: float) -> dict[str, Any]:
    """Set track volume fader in dB via Inspector AXSlider (AXIncrement/Decrement=10, AXValue=1)."""
    if track_name.strip().lower() == "master":
        raise ValueError("Master fader is strictly read-only")
    from .master_guard import safe_ax_perform as _ax_perform_guarded
    target = max(-96.0, min(6.0, float(db)))
    _, insp, matched = _inspector_strip(track_name)
    if matched.strip().lower() == "master":
        from .mcu import MasterWriteRefusedError
        raise MasterWriteRefusedError("Master fader is strictly read-only")
    fader = next((c for c in _children(insp) if _attr(c, "AXRole") == "AXSlider" and str(_attr(c, "AXDescription") or "").strip().lower() == "volume fader"), None)
    level = next((c for c in _children(insp) if _attr(c, "AXRole") == "AXTextField" and str(_attr(c, "AXDescription") or "").strip().lower() == "volume fader level"), None)
    if fader is None or level is None:
        raise RuntimeError(f"Inspector volume fader controls not found for {matched!r}")

    def read_db() -> float | None:
        return _parse_fader_level_db(str(_attr(level, "AXTitle") or _attr(level, "AXValue") or ""))

    if target <= -90.0:
        for _ in range(30):
            v = float(_attr(fader, "AXValue") or 0.0)
            if v <= 0.5:
                break
            _ax_perform_guarded(fader, "AXDecrement")
        time.sleep(0.05)
    else:
        # Coarse steps (+/-10 units ~= +/-1.0 dB) until within ~1.2 dB
        for _ in range(35):
            cur = read_db()
            if cur is None:
                break
            if cur == float("-inf"):
                _ax_perform_guarded(fader, "AXIncrement")
                continue
            if abs(cur - target) <= 1.1:
                break
            act = "AXIncrement" if cur < target else "AXDecrement"
            _ax_perform_guarded(fader, act)
            time.sleep(0.02)
        # Fine steps (+/-1 unit ~= +/-0.1 dB via AXValue toward direction)
        previous = None
        crossed = 0
        for _ in range(60):
            cur = read_db()
            if cur is None or cur == float("-inf") or cur == target:
                break
            if previous is not None and (previous - target) * (cur - target) < 0:
                crossed += 1
                if crossed >= 2:
                    # The display jumped across the requested value; do not keep oscillating.
                    break
            previous = cur
            raw = float(_attr(fader, "AXValue") or 0.0)
            nxt = raw + (1.0 if cur < target else -1.0)
            _set_attr(fader, "AXValue", nxt)
            # Wait for Logic to refresh the displayed level before deciding the next step.
            deadline = time.monotonic() + 0.15
            while time.monotonic() < deadline:
                time.sleep(0.015)
                if read_db() != cur:
                    break
        time.sleep(0.05)

    got = read_db()
    from . import log as _log_d
    _log_d.decision("inspector.set_fader_db", f"fader {matched!r} -> {got} dB (want {target})", route="ax", chosen="ax_inspector", expected=target, observed=got)
    exact = bool((got is not None and got == target == float(db)) or
                 (got == float("-inf") and float(db) <= -90.0))
    result = {"track": matched, "fader_db": got, "requested_db": float(db), "route": "ax_inspector",
              "ok": exact, "verified": exact}
    if not exact:
        result["error"] = f"Fader for {matched!r} reads {got} dB; requested {float(db)} dB"
    return result


def set_inspector_pan(track_name: str, pan: int) -> dict[str, Any]:
    """Set track pan (-64..+63) via Inspector AXSlider (AXIncrement/Decrement=10, AXValue=1)."""
    target = max(-64, min(63, int(pan)))
    _, insp, matched = _inspector_strip(track_name)
    sl = next((c for c in _children(insp) if _attr(c, "AXRole") == "AXSlider" and str(_attr(c, "AXDescription") or "").strip().lower() == "pan"), None)
    if sl is None:
        raise RuntimeError(f"Inspector pan slider not found for {matched!r}")
    from .master_guard import assert_not_master_ax
    assert_not_master_ax(sl, "set_inspector_pan")
    for _ in range(20):
        cur = int(round(float(_attr(sl, "AXValue") or 0.0)))
        diff = target - cur
        if abs(diff) < 10:
            break
        from .master_guard import safe_ax_perform
        safe_ax_perform(sl, "AXIncrement" if diff > 0 else "AXDecrement")
    for _ in range(15):
        cur = int(round(float(_attr(sl, "AXValue") or 0.0)))
        diff = target - cur
        if diff == 0:
            break
        _set_attr(sl, "AXValue", float(cur + (1 if diff > 0 else -1)))
    time.sleep(0.05)
    v = _attr(sl, "AXValue")
    got = int(round(float(v))) if v is not None else None
    from . import log as _log_d
    _log_d.decision("inspector.set_pan", f"pan {matched!r} -> {got} (want {target})", route="ax", chosen="ax_inspector", expected=target, observed=got)
    return {"track": matched, "pan": got, "requested_pan": target, "route": "ax_inspector", "verified": got is not None and abs(got - target) <= 2}


def set_inspector_mute(track_name: str, mute: bool) -> dict[str, Any]:
    """Set track mute state via the Inspector channel strip AXButton."""
    _, insp, matched = _inspector_strip(track_name)
    btn = next((c for c in _children(insp) if _attr(c, "AXRole") == "AXButton" and str(_attr(c, "AXDescription") or "").strip().lower() == "mute"), None)
    if btn is None:
        raise RuntimeError(f"Inspector mute button not found for {matched!r}")
    cur = str(_attr(btn, "AXValue") or "").strip().lower() in ("on", "1", "true")
    if cur != bool(mute):
        AS.AXUIElementPerformAction(btn, "AXPress")
        time.sleep(0.12)
        cur = str(_attr(btn, "AXValue") or "").strip().lower() in ("on", "1", "true")
    return {"track": matched, "mute": cur, "route": "ax_inspector", "verified": cur is bool(mute)}


def set_inspector_solo(track_name: str, solo: bool) -> dict[str, Any]:
    """Set track solo state via the Inspector channel strip AXButton."""
    _, insp, matched = _inspector_strip(track_name)
    btn = next((c for c in _children(insp) if _attr(c, "AXRole") == "AXButton" and str(_attr(c, "AXDescription") or "").strip().lower() == "solo"), None)
    if btn is None:
        raise RuntimeError(f"Inspector solo button not found for {matched!r}")
    cur = str(_attr(btn, "AXValue") or "").strip().lower() in ("on", "1", "true")
    if cur != bool(solo):
        AS.AXUIElementPerformAction(btn, "AXPress")
        time.sleep(0.12)
        cur = str(_attr(btn, "AXValue") or "").strip().lower() in ("on", "1", "true")
    return {"track": matched, "solo": cur, "route": "ax_inspector", "verified": cur is bool(solo)}
