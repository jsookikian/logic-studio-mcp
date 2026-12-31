"""Clean Mackie Control Universal (MCU) MIDI engine for Logic Pro 11.2.2."""
from __future__ import annotations

from . import log as _log

import json
import os
import math
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import rtmidi

DEVICE_ID = 0x14
SYSEX_HEADER = bytes([0xF0, 0x00, 0x00, 0x66])
SERIAL = b"LGCMCP1"
CHALLENGE = bytes([0x01, 0x02, 0x03, 0x04])
VERSION = b"V1.00"
LCD_WIDTH = 56
MAX_FADER_RAW = 14845  # +6.0 dB in Logic Pro
MAX_DB = 6.0


class Note:
    REC = 0x00
    SOLO = 0x08
    MUTE = 0x10
    SELECT = 0x18
    VPOT_PUSH = 0x20
    SEND = 0x29
    PAN = 0x2A
    BANK_LEFT = 0x2E
    BANK_RIGHT = 0x2F
    CHANNEL_LEFT = 0x30
    CHANNEL_RIGHT = 0x31
    FLIP = 0x32
    CYCLE = 0x56
    STOP = 0x5D
    PLAY = 0x5E
    RECORD = 0x5F
    FADER_TOUCH = 0x68  # + 0..7 (8 = Master, NEVER written)
    MASTER_FADER_TOUCH = 0x70  # NEVER written


_MCU_NOTE_NAMES: dict[int, str] = {
    0x28: "assign_track",
    0x29: "assign_send",
    0x2A: "assign_pan",
    0x2B: "assign_plugin",
    0x2C: "assign_eq",
    0x2D: "assign_instrument",
    0x2E: "bank_left",
    0x2F: "bank_right",
    0x30: "channel_left",
    0x31: "channel_right",
    0x32: "flip",
    0x4A: "auto_read",
    0x4B: "auto_write",
    0x4C: "auto_trim",
    0x4D: "auto_touch",
    0x4E: "auto_latch",
    0x4F: "auto_group",
    0x56: "cycle",
    0x5B: "rewind",
    0x5C: "fast_forward",
    0x5D: "stop",
    0x5E: "play",
    0x5F: "record",
}


def decode_mcu_message(data: bytes, channel_names: list[str] | None = None) -> dict[str, Any]:
    """Decode an outgoing MCU MIDI packet into a human-readable target dict for logging."""
    raw = bytes(data)
    out: dict[str, Any] = {"hex": raw.hex(), "action": "unknown", "channel": None, "channel_name": None}
    if not raw:
        return out
    b0 = raw[0]
    kind = b0 & 0xF0
    if b0 == 0xF0:
        out["action"] = "sysex"
        out["length"] = len(raw)
        return out
    if kind == 0xE0 and len(raw) >= 3:
        ch = (b0 & 0x0F) + 1
        val = raw[1] | (raw[2] << 7)
        out["action"] = "fader"
        out["channel"] = ch
        out["raw"] = val
        if channel_names and 1 <= ch <= len(channel_names):
            out["channel_name"] = channel_names[ch - 1]
        return out
    if kind == 0xB0 and len(raw) >= 3:
        cc, val = raw[1], raw[2]
        if 0x10 <= cc <= 0x17:
            ch = (cc - 0x10) + 1
            delta = -(val & 0x3F) if (val & 0x40) else (val & 0x3F)
            out["action"] = "vpot_turn"
            out["channel"] = ch
            out["delta"] = delta
            if channel_names and 1 <= ch <= len(channel_names):
                out["channel_name"] = channel_names[ch - 1]
        else:
            out["action"] = f"cc_0x{cc:02x}"
            out["value"] = val
        return out
    if kind in (0x80, 0x90) and len(raw) >= 3:
        note, vel = raw[1], raw[2]
        pressed = (kind == 0x90 and vel > 0)
        out["pressed"] = pressed
        out["note"] = note
        if 0x00 <= note <= 0x07:
            out["action"], out["channel"] = "rec_arm", note + 1
        elif 0x08 <= note <= 0x0F:
            out["action"], out["channel"] = "solo", (note - 0x08) + 1
        elif 0x10 <= note <= 0x17:
            out["action"], out["channel"] = "mute", (note - 0x10) + 1
        elif 0x18 <= note <= 0x1F:
            out["action"], out["channel"] = "select", (note - 0x18) + 1
        elif 0x20 <= note <= 0x27:
            out["action"], out["channel"] = "vpot_press", (note - 0x20) + 1
        elif 0x68 <= note <= 0x70:
            out["action"], out["channel"] = "fader_touch", (note - 0x68) + 1
        else:
            out["action"] = _MCU_NOTE_NAMES.get(note, f"note_0x{note:02x}")
        ch = out.get("channel")
        if ch is not None and channel_names and 1 <= ch <= len(channel_names):
            out["channel_name"] = channel_names[ch - 1]
        return out
    return out


class MasterWriteRefusedError(ValueError):
    """Raised whenever any layer attempts to target the read-only Master fader/channel."""


class MasterFaderMovedError(RuntimeError):
    """Raised when the Master fader changes unexpectedly during a write (never silently reverted)."""


def assert_not_master_midi(data: bytes) -> None:
    """Lowest-layer hard guard: refuse any MIDI message that touches or moves the MCU Master fader."""
    if not data:
        return
    b0 = data[0]
    kind = b0 & 0xF0
    # Pitchwheel on channel 8 (0xE8 = MCU Master fader) or any channel outside 0..7
    if kind == 0xE0 and (b0 & 0x0F) >= 8:
        raise MasterWriteRefusedError(
            f"Refusing to send MCU pitchwheel on channel {(b0 & 0x0F) + 1} (0x{b0:02X}): "
            "Master fader is strictly read-only"
        )
    # Note On/Off for Master fader touch (0x70 = FADER_TOUCH + 8)
    if kind in (0x80, 0x90) and len(data) >= 2 and data[1] == Note.MASTER_FADER_TOUCH:
        raise MasterWriteRefusedError(
            f"Refusing to send MCU Master fader touch (0x{b0:02X} 0x{data[1]:02X}): "
            "Master fader is strictly read-only"
        )


class FaderTable:
    """Calibrated 14-bit MCU fader raw value <-> Logic Pro dB."""

    def __init__(self, points: list[tuple[int, float]]) -> None:
        self.points = sorted(points, key=lambda x: x[0])
        self._finite = [(r, d) for r, d in self.points if not math.isinf(d)]

    @classmethod
    def load(cls, path: Path | None = None) -> "FaderTable":
        p = path or Path(__file__).with_name("fader_db.json")
        data = json.loads(p.read_text())
        pts = [(int(r), -math.inf if d is None else float(d)) for r, d in data["points"]]
        return cls(pts)

    def raw_to_db(self, raw: int) -> float | None:
        if raw <= 0:
            return None  # -inf
        pts = self._finite
        if raw <= pts[0][0]:
            return round(pts[0][1], 1)
        if raw >= pts[-1][0]:
            return round(pts[-1][1], 1)
        for (r0, d0), (r1, d1) in zip(pts, pts[1:]):
            if r0 <= raw <= r1:
                if r1 == r0:
                    return round(d0, 1)
                return round(d0 + (d1 - d0) * (raw - r0) / (r1 - r0), 1)
        return round(pts[-1][1], 1)

    def db_to_raw(self, db: float) -> int:
        if math.isnan(db):
            raise ValueError("db cannot be NaN")
        if math.isinf(db) and db < 0:
            return 0
        if db >= MAX_DB:
            return MAX_FADER_RAW
        pts = self._finite
        if db <= pts[0][1]:
            return pts[0][0]
        for (r0, d0), (r1, d1) in zip(pts, pts[1:]):
            if d0 <= db <= d1:
                if d1 == d0:
                    return r0
                return round(r0 + (r1 - r0) * (db - d0) / (d1 - d0))
        return pts[-1][0]


def _seg_char(v: int) -> tuple[str, bool]:
    c = v & 0x3F
    ch = chr(c + 0x40) if c < 0x20 else chr(c)
    return ch, bool(v & 0x40)


@dataclass
class McuState:
    lcd: bytearray = field(default_factory=lambda: bytearray(b" " * (LCD_WIDTH * 2)))
    faders: list[int] = field(default_factory=lambda: [0] * 9)  # 0..7 channels, 8 master
    vpot_pos: list[int] = field(default_factory=lambda: [6] * 8)
    leds: dict[int, bool] = field(default_factory=dict)
    time_digits: list[str] = field(default_factory=lambda: [" "] * 10)
    time_dots: list[bool] = field(default_factory=lambda: [False] * 10)
    rx_count: int = 0
    last_rx_time: float = 0.0
    handshake_seen: bool = False

    def lcd_rows(self) -> tuple[str, str]:
        row1 = self.lcd[:LCD_WIDTH].decode("ascii", errors="replace")
        row2 = self.lcd[LCD_WIDTH:].decode("ascii", errors="replace")
        return row1, row2

    def channel_names(self) -> list[str]:
        r1, _ = self.lcd_rows()
        return [r1[i * 7 : (i + 1) * 7].strip() for i in range(8)]

    def time_display(self) -> str:
        out: list[str] = []
        for ch, dot in zip(self.time_digits, self.time_dots):
            out.append(ch)
            if dot:
                out.append(".")
        return "".join(out).strip()


def _count_logic_tracks(timeout_s: float = 1.5) -> int | None:
    """Fast read-only count of Logic Pro Mixer channel strips via AX (returns None if unavailable)."""
    try:
        import AppKit
        import ApplicationServices as AS
        from .plugins import _get_mixer_layout_area

        from .logic_app import find_running_logic_app
        _a = find_running_logic_app()
        apps = [_a] if _a is not None else []
        if not apps:
            return None
        app_el = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
        try:
            AS.AXUIElementSetMessagingTimeout(app_el, float(timeout_s))
        except Exception:
            pass
        la = _get_mixer_layout_area(app_el)
        err, kids = AS.AXUIElementCopyAttributeValue(la, "AXChildren", None)
        if err != 0 or kids is None:
            return None
        return len(list(kids))
    except Exception:
        return None


class LogicMcu:
    """Thread-safe Mackie Control client talking to the persistent CoreMIDI MCU port daemon."""

    def __init__(self, port_name: str = "LogicMCP") -> None:
        self.port_name = port_name
        self.fader_table = FaderTable.load()
        self.state = McuState()
        self._lock = threading.Lock()
        self._midi_in: rtmidi.MidiIn | None = None
        self._midi_out: rtmidi.MidiOut | None = None
        self._connected = False
        self._use_daemon = os.environ.get("LOGIC_MCP_MCU_DIRECT", "").strip().lower() not in ("1", "true", "yes")

    def _apply_daemon_state(self, st: dict[str, Any]) -> None:
        if not st:
            return
        with self._lock:
            r1 = str(st.get("lcd_row1") or "").encode("ascii", errors="replace").ljust(LCD_WIDTH, b" ")[:LCD_WIDTH]
            r2 = str(st.get("lcd_row2") or "").encode("ascii", errors="replace").ljust(LCD_WIDTH, b" ")[:LCD_WIDTH]
            self.state.lcd[:LCD_WIDTH] = r1
            self.state.lcd[LCD_WIDTH:] = r2
            faders = st.get("faders")
            if isinstance(faders, list) and len(faders) == 9:
                self.state.faders = [int(x) for x in faders]
            vpot = st.get("vpot_pos")
            if isinstance(vpot, list) and len(vpot) == 8:
                self.state.vpot_pos = [int(x) for x in vpot]
            leds = st.get("leds")
            if isinstance(leds, dict):
                self.state.leds = {int(k): bool(v) for k, v in leds.items()}
            td = st.get("time_digits")
            if isinstance(td, list) and len(td) == 10:
                self.state.time_digits = [str(x) for x in td]
            tdots = st.get("time_dots")
            if isinstance(tdots, list) and len(tdots) == 10:
                self.state.time_dots = [bool(x) for x in tdots]
            self.state.rx_count = int(st.get("rx_count", self.state.rx_count))
            self.state.last_rx_time = float(st.get("last_rx_time", self.state.last_rx_time))
            self.state.handshake_seen = bool(st.get("handshake_seen", self.state.handshake_seen))

    def _pull_daemon_state(self) -> None:
        if not self._use_daemon:
            return
        from .mcu_daemon import daemon_rpc
        resp = daemon_rpc({"cmd": "state"})
        if resp.get("ok") and isinstance(resp.get("state"), dict):
            self._apply_daemon_state(resp["state"])

    def connect(self) -> None:
        if self._use_daemon:
            from .mcu_daemon import ensure_daemon_running
            ensure_daemon_running()
            self._connected = True
            self._pull_daemon_state()
            return
        with self._lock:
            if self._connected:
                return
            midi_in = rtmidi.MidiIn()
            midi_in.ignore_types(sysex=False, timing=True, active_sense=True)
            midi_in.open_virtual_port(self.port_name)
            midi_out = rtmidi.MidiOut()
            midi_out.open_virtual_port(self.port_name)
            midi_in.set_callback(lambda event, data=None: self._on_midi(event, data))
            self._midi_in = midi_in
            self._midi_out = midi_out
            self._connected = True

    def close(self) -> None:
        if self._use_daemon:
            self._connected = False
            return
        with self._lock:
            if self._midi_in is not None:
                try:
                    self._midi_in.cancel_callback()
                    self._midi_in.close_port()
                except Exception:
                    pass
                self._midi_in = None
            if self._midi_out is not None:
                try:
                    self._midi_out.close_port()
                except Exception:
                    pass
                self._midi_out = None
            self._connected = False

    def _assert_handshake_ready(self) -> None:
        """Start-cautiously guard: refuse MCU writes until handshake/feedback is confirmed."""
        if self._use_daemon:
            self._pull_daemon_state()
        if self.state.rx_count <= 0:
            self.ensure_synced(timeout_s=1.2)
        if self.state.rx_count <= 0:
            raise RuntimeError(
                "MCU handshake/feedback not ready (rx_count=0); refusing to send blind MCU write. "
                "Run recover_connections() or check Logic Pro Control Surface Setup."
            )

    @_log.traced("mcu", "mcu.send", args=(0,), method=True)
    def _send(self, data: bytes) -> None:
        import logging
        raw = bytes(data)
        assert_not_master_midi(raw)
        decoded = decode_mcu_message(raw, self.state.channel_names())
        call_obj = _log.current_call()
        caller = call_obj.tool if call_obj is not None else "direct"
        logging.getLogger("logic_studio_mcp.mcu_tx").info(
            "mcu_tx caller=%s action=%s ch=%s track=%r hex=%s",
            caller, decoded.get("action"), decoded.get("channel"), decoded.get("channel_name"), decoded.get("hex"),
        )
        if self._use_daemon:
            from .mcu_daemon import daemon_rpc
            daemon_rpc({"cmd": "send", "hex": raw.hex(), "caller": caller, "target": decoded})
            return
        if self._midi_out is not None:
            self._midi_out.send_message(list(raw))

    def _send_button(self, note: int, hold_s: float = 0.03) -> None:
        self._send(bytes([0x90, note, 0x7F]))
        time.sleep(hold_s)
        self._send(bytes([0x90, note, 0x00]))

    @_log.traced("mcu", "mcu.feedback", args=(0,), method=True, feedback=True)
    def _on_midi(self, event: tuple[list[int], float], _data: Any = None) -> None:
        msg, _delta = event
        if not msg:
            return
        raw = bytes(msg)
        st = raw[0]
        reply: bytes | None = None

        with self._lock:
            self.state.rx_count += 1
            self.state.last_rx_time = time.time()

            if st == 0xF0 and len(raw) >= 7 and raw[:4] == SYSEX_HEADER and raw[-1] == 0xF7:
                dev, cmd, payload = raw[4], raw[5], raw[6:-1]
                if cmd == 0x00 and dev == DEVICE_ID:
                    self.state.handshake_seen = True
                    reply = SYSEX_HEADER + bytes([DEVICE_ID, 0x01]) + SERIAL + CHALLENGE + b"\xF7"
                elif cmd == 0x13 and dev == DEVICE_ID:
                    self.state.handshake_seen = True
                    reply = SYSEX_HEADER + bytes([DEVICE_ID, 0x14]) + VERSION + b"\xF7"
                elif cmd == 0x12 and len(payload) >= 1:
                    offset = payload[0]
                    text = payload[1:]
                    end = min(offset + len(text), LCD_WIDTH * 2)
                    if offset < LCD_WIDTH * 2:
                        self.state.lcd[offset:end] = text[: end - offset]
            else:
                kind = st & 0xF0
                if kind == 0x90 and len(raw) == 3:
                    self.state.leds[raw[1]] = raw[2] != 0
                elif kind == 0xE0 and len(raw) == 3:
                    ch = st & 0x0F
                    if 0 <= ch <= 8:
                        self.state.faders[ch] = raw[1] | (raw[2] << 7)
                elif kind == 0xB0 and len(raw) == 3:
                    cc, v = raw[1], raw[2]
                    if 0x40 <= cc <= 0x49:
                        ch, dot = _seg_char(v)
                        idx = 0x49 - cc
                        self.state.time_digits[idx] = ch
                        self.state.time_dots[idx] = dot
                    elif 0x30 <= cc <= 0x37:
                        self.state.vpot_pos[cc - 0x30] = v & 0x0F

        if reply is not None:
            self._send(reply)

    def ensure_synced(self, timeout_s: float = 2.0) -> None:
        self.connect()
        if self._use_daemon:
            from .mcu_daemon import daemon_rpc
            resp = daemon_rpc({"cmd": "ensure_synced", "timeout_s": timeout_s}, timeout_s=max(4.0, timeout_s + 2.0))
            if resp.get("ok") and isinstance(resp.get("state"), dict):
                self._apply_daemon_state(resp["state"])
            return
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            with self._lock:
                r1, _ = self.state.lcd_rows()
                if r1.strip() and (time.time() - self.state.last_rx_time) > 0.12:
                    return
            time.sleep(0.05)

    def get_mixer_state(self, wait_s: float = 1.8) -> dict[str, Any]:
        self.ensure_synced(timeout_s=wait_s)
        if self._use_daemon:
            self._pull_daemon_state()
        with self._lock:
            row1, row2 = self.state.lcd_rows()
            strips = []
            for i in range(8):
                name = row1[i * 7 : (i + 1) * 7].strip()
                val_text = row2[i * 7 : (i + 1) * 7].strip()
                fader_raw = self.state.faders[i]
                fader_db = self.fader_table.raw_to_db(fader_raw)
                pan_val: int | None = None
                try:
                    pan_val = int(val_text)
                except ValueError:
                    pan_val = None
                strips.append(
                    {
                        "channel": i + 1,
                        "name": name,
                        "row2": val_text,
                        "fader_db": fader_db,
                        "fader_raw": fader_raw,
                        "pan": pan_val,
                        "vpot_ring": self.state.vpot_pos[i],
                        "mute": bool(self.state.leds.get(Note.MUTE + i, False)),
                        "solo": bool(self.state.leds.get(Note.SOLO + i, False)),
                        "rec": bool(self.state.leds.get(Note.REC + i, False)),
                        "selected": bool(self.state.leds.get(Note.SELECT + i, False)),
                    }
                )
            master_raw = self.state.faders[8]
            return {
                "connected": self._connected,
                "port": self.port_name,
                "rx_messages": self.state.rx_count,
                "lcd_row1": row1,
                "lcd_row2": row2,
                "time_display": self.state.time_display(),
                "transport": {
                    "playing": bool(self.state.leds.get(Note.PLAY, False)),
                    "stopped": bool(self.state.leds.get(Note.STOP, False)),
                    "recording": bool(self.state.leds.get(Note.RECORD, False)),
                    "cycle": bool(self.state.leds.get(Note.CYCLE, False)),
                },
                "master_readonly": {
                    "fader_db": self.fader_table.raw_to_db(master_raw),
                    "fader_raw": master_raw,
                },
                "channels": strips,
            }

    def _validate_channel(self, channel: int) -> int:
        if not 1 <= channel <= 8:
            raise MasterWriteRefusedError("channel must be 1..8 (Master fader is strictly read-only)")
        return channel - 1

    def _assert_assigned_channel(self, idx: int, st: dict[str, Any]) -> str:
        name = str(st["channels"][idx].get("name") or "").strip()
        if not name:
            raise ValueError(
                f"MCU channel {idx + 1} is empty/unassigned on the current bank; refusing to write "
                f"(writing to an empty MCU slot can create an unwanted Empty track in Logic)."
            )
        nl = name.lower()
        if nl == "master" or nl == "mst":
            raise MasterWriteRefusedError("Master fader is strictly read-only")
        return name

    def _is_verified_mixer_state(self, st: dict[str, Any], *, allow_flip: bool = False) -> tuple[bool, str]:
        """Return (ok, reason) verifying MCU is synced and showing real mixer track names (not alert/plugin/surround/flip)."""
        if int(st.get("rx_messages", 0)) <= 0:
            return False, "MCU has received 0 feedback messages"
        row1 = str(st.get("lcd_row1") or "")
        row2 = str(st.get("lcd_row2") or "")
        if not row1.strip():
            return False, "MCU LCD row1 is blank"
        bad_r1 = ("Destination", "Plug", "Ins1", "parameter:", "Pan/Sur", "not found", "Standby", "WARNING")
        if any(tok.lower() in row1.lower() for tok in bad_r1):
            return False, f"MCU LCD row1 is not in mixer track-name view: {row1!r}"
        bad_r2 = ("Angle", "Divers", "Spread", "CStrip", "Ang/Dv")
        if any(tok.lower() in row2.lower() for tok in bad_r2):
            return False, f"MCU LCD row2 is not in mixer track-name view: {row2!r}"
        names = [str(ch.get("name") or "").strip() for ch in st.get("channels", [])]
        if len(names) >= 2 and names[0] == "Pan" and names[1] in ("-", ""):
            return False, f"MCU LCD is in single-channel Pan view: {row1!r}"
        if not allow_flip:
            with self._lock:
                flip_on = bool(self.state.leds.get(Note.FLIP, False))
            if flip_on:
                return False, "MCU Flip mode LED is engaged; refusing unverified fader write"
        return True, "ok"

    def verify_channel_for_fader_write(
        self,
        channel: int,
        expected_track: str | None = None,
        *,
        allow_flip: bool = False,
    ) -> dict[str, Any]:
        """Freshly verify MCU state and channel mapping before any fader write. Returns fresh mixer state."""
        idx = self._validate_channel(channel)
        if expected_track and str(expected_track).strip().lower() == "master":
            raise MasterWriteRefusedError("Master fader is strictly read-only")
        self.ensure_synced()
        self._assert_handshake_ready()
        pre_st = self.get_mixer_state(wait_s=0.3)
        if not allow_flip:
            # Logic briefly flashes "Volume <dB>" on LCD slots 1-2 for ~1.5s after a fader touch.
            # Wait for that transient overlay to clear before validating the channel mapping.
            if any(str(c.get("name") or "").strip() == "Volume" for c in pre_st.get("channels", [])):
                dl = time.monotonic() + 2.2
                while time.monotonic() < dl:
                    time.sleep(0.1)
                    pre_st = self.get_mixer_state(wait_s=0.05)
                    if not any(str(c.get("name") or "").strip() == "Volume" for c in pre_st.get("channels", [])):
                        break
            ok, reason = self._is_verified_mixer_state(pre_st, allow_flip=False)
            if not ok:
                raise RuntimeError(f"Unverified MCU channel mapping: {reason}")
            slot_name = self._assert_assigned_channel(idx, pre_st)
            if expected_track is not None and mcu_name_match_score(slot_name, expected_track) <= 0:
                raise ValueError(
                    f"MCU channel {channel} mapping mismatch: LCD shows {slot_name!r}, "
                    f"expected {expected_track!r}; refusing unverified fader write"
                )
        return pre_st

    def send_fader_touch(self, channel: int, touched: bool, *, allow_flip: bool = False) -> None:
        """Guarded lowest-layer fader touch write for channels 1..8 only."""
        idx = self._validate_channel(channel)
        if self.state.rx_count <= 0:
            raise RuntimeError("MCU feedback not ready (rx_count=0); refusing fader touch write")
        if not allow_flip:
            with self._lock:
                if bool(self.state.leds.get(Note.FLIP, False)):
                    raise RuntimeError("MCU Flip mode is engaged; refusing fader touch write")
        touch = Note.FADER_TOUCH + idx
        self._send(bytes([0x90, touch, 0x7F if touched else 0x00]))

    def send_fader_raw(self, channel: int, raw: int, *, allow_flip: bool = False) -> None:
        """Guarded lowest-layer 14-bit fader write for channels 1..8 only."""
        idx = self._validate_channel(channel)
        if self.state.rx_count <= 0:
            raise RuntimeError("MCU feedback not ready (rx_count=0); refusing fader raw write")
        if not allow_flip:
            with self._lock:
                if bool(self.state.leds.get(Note.FLIP, False)):
                    raise RuntimeError("MCU Flip mode is engaged; refusing fader raw write")
        val = max(0, min(16383, int(raw)))
        self._send(bytes([0xE0 | idx, val & 0x7F, (val >> 7) & 0x7F]))

    def assert_master_unchanged(self, master_raw_before: int | None, context: str = "fader write") -> dict[str, Any]:
        """Freshly read Master fader from Logic/daemon and fail loudly if it moved (never silently revert)."""
        st = self.get_mixer_state(wait_s=0.15)
        after_raw = int((st.get("master_readonly") or {}).get("fader_raw", 0))
        if master_raw_before is not None and after_raw != int(master_raw_before):
            db_before = self.fader_table.raw_to_db(int(master_raw_before))
            db_after = self.fader_table.raw_to_db(after_raw)
            raise MasterFaderMovedError(
                f"Master fader changed during {context}: raw {master_raw_before} ({db_before} dB) "
                f"-> {after_raw} ({db_after} dB). Failing loudly without silently moving Master back."
            )
        return {
            "master_raw_before": master_raw_before,
            "master_raw_after": after_raw,
            "master_unchanged": True,
        }

    def set_fader_db(self, channel: int, db: float, expected_track: str | None = None) -> dict[str, Any]:
        idx = self._validate_channel(channel)
        pre_st = self.verify_channel_for_fader_write(channel, expected_track=expected_track)
        master_before = int((pre_st.get("master_readonly") or {}).get("fader_raw", 0))
        count_before = _count_logic_tracks()
        raw = self.fader_table.db_to_raw(db)
        self.send_fader_touch(channel, True)
        time.sleep(0.02)
        self.send_fader_raw(channel, raw)
        time.sleep(0.03)
        self.send_fader_touch(channel, False)
        time.sleep(0.12)
        self.assert_master_unchanged(master_before, context=f"set_fader_db(channel={channel}, db={db})")
        st = self.get_mixer_state(wait_s=0.3)
        count_after = _count_logic_tracks()
        unexpected = (
            count_before is not None
            and count_after is not None
            and count_after != count_before
        )
        out: dict[str, Any] = {
            "channel": channel,
            "requested_db": db,
            "sent_raw": raw,
            "strip": st["channels"][idx],
            "master_unchanged": True,
            "track_count_before": count_before,
            "track_count_after": count_after,
            "track_count_unchanged": not unexpected,
            "verified": not unexpected,
        }
        if unexpected:
            out["unexpected_track_created"] = count_after > count_before
            out["warning"] = f"Mixer strip count changed during set_fader_db: {count_before} -> {count_after}"
        return out

    def set_pan(self, channel: int, pan: int) -> dict[str, Any]:
        """Set pan (-64..+63) for visible channel 1..8 via V-Pot ticks."""
        idx = self._validate_channel(channel)
        if not -64 <= pan <= 63:
            raise ValueError("pan must be in -64..63")
        self.ensure_synced()
        pre_st = self.get_mixer_state(wait_s=0.25)
        self._assert_assigned_channel(idx, pre_st)
        self._assert_handshake_ready()
        # Ensure 8-channel Pan mode with numeric row-2 values WITHOUT toggling into single-track Pan/Surround!
        if pre_st["channels"][idx].get("pan") is None:
            row2_txt = str(pre_st["channels"][idx].get("row2") or "").strip().lower()
            if row2_txt == "pan":
                self._send_button(0x34)  # NAME/VALUE -> numeric pan values
                time.sleep(0.15)
            else:
                self._send_button(Note.PAN)
                time.sleep(0.15)
                chk = self.get_mixer_state(wait_s=0.1)
                if chk["channels"][idx].get("pan") is None and "pan/surround" in chk.get("lcd_row1", "").lower():
                    self._send_button(Note.PAN)
                    time.sleep(0.15)
                chk2 = self.get_mixer_state(wait_s=0.1)
                if chk2["channels"][idx].get("pan") is None and str(chk2["channels"][idx].get("row2") or "").strip().lower() == "pan":
                    self._send_button(0x34)
                    time.sleep(0.15)
        for _ in range(10):
            st = self.get_mixer_state(wait_s=0.2)
            cur = st["channels"][idx]["pan"]
            if cur is None:
                break
            diff = pan - cur
            if diff == 0:
                break
            step = max(-32, min(32, diff))
            val = abs(step) if step > 0 else (0x40 | abs(step))
            self._send(bytes([0xB0, 0x10 + idx, val]))
            time.sleep(0.08)
        st = self.get_mixer_state(wait_s=0.25)
        return {"channel": channel, "requested_pan": pan, "strip": st["channels"][idx]}

    def set_mute(self, channel: int, mute: bool) -> dict[str, Any]:
        idx = self._validate_channel(channel)
        self.ensure_synced()
        self._assert_handshake_ready()
        with self._lock:
            cur = bool(self.state.leds.get(Note.MUTE + idx, False))
        if cur != mute:
            self._send_button(Note.MUTE + idx)
            time.sleep(0.12)
        st = self.get_mixer_state(wait_s=0.2)
        return {"channel": channel, "mute": st["channels"][idx]["mute"], "strip": st["channels"][idx]}

    def set_solo(self, channel: int, solo: bool) -> dict[str, Any]:
        idx = self._validate_channel(channel)
        self.ensure_synced()
        self._assert_handshake_ready()
        with self._lock:
            cur = bool(self.state.leds.get(Note.SOLO + idx, False))
        if cur != solo:
            self._send_button(Note.SOLO + idx)
            time.sleep(0.12)
        st = self.get_mixer_state(wait_s=0.2)
        return {"channel": channel, "solo": st["channels"][idx]["solo"], "strip": st["channels"][idx]}

    def _ensure_nonempty_view(self) -> dict[str, Any]:
        """Ensure MCU LCD shows 8-channel track names (exits blank view or single-track Pan/Surround mode)."""
        st = self.get_mixer_state(wait_s=0.35)
        r1 = str(st.get("lcd_row1") or "")
        if "pan/surround" in r1.lower() and r1.lower().startswith("track "):
            self._send_button(Note.PAN)
            time.sleep(0.15)
            st = self.get_mixer_state(wait_s=0.15)
        if any(c.get("name") for c in st.get("channels", [])):
            return st
        self._send_button(0x33)  # Global View
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            time.sleep(0.06)
            st = self.get_mixer_state(wait_s=0.05)
            if any(c.get("name") for c in st.get("channels", [])):
                return st
        return st

    def bank_channels(self, direction: str, step: int = 8) -> dict[str, Any]:
        self.ensure_synced()
        self._assert_handshake_ready()
        d = direction.lower()
        if d not in ("left", "right"):
            raise ValueError("direction must be 'left' or 'right'")
        if step not in (1, 8):
            raise ValueError("step must be 1 or 8")
        before_st = self._ensure_nonempty_view()
        before_names = [c.get("name") for c in before_st.get("channels", [])]
        count_before = _count_logic_tracks()
        if step == 8:
            note = Note.BANK_LEFT if d == "left" else Note.BANK_RIGHT
        else:
            note = Note.CHANNEL_LEFT if d == "left" else Note.CHANNEL_RIGHT
        self._send_button(note)
        # Poll for LCD scribble-strip update instead of a fixed sleep
        st = before_st
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            time.sleep(0.05)
            st = self.get_mixer_state(wait_s=0.05)
            cur_names = [c.get("name") for c in st.get("channels", [])]
            if cur_names != before_names and "Volume" not in cur_names:
                break
        _log.decision(
            "mcu.bank_channels",
            f"bank {d} step={step}: {before_names} -> {[c.get('name') for c in st.get('channels', [])]}",
            route="mcu",
            action=f"note 0x{note:02x}",
            expected="channels changed",
            observed=[c.get("name") for c in st.get("channels", [])],
        )
        count_after = _count_logic_tracks()
        unexpected = (
            count_before is not None
            and count_after is not None
            and count_after != count_before
        )
        st["track_count_before"] = count_before
        st["track_count_after"] = count_after
        st["track_count_unchanged"] = not unexpected
        if unexpected:
            st["unexpected_track_created"] = count_after > count_before
        return st

    def transport(self, action: str) -> dict[str, Any]:
        key = action.lower().strip()
        if key in ("pause", "resume"):
            from .midi_keycmds import try_run_key_command_route
            from .routes import RouteResult, dispatch_route

            def _via_keycmd() -> RouteResult:
                return try_run_key_command_route("pause")

            def _via_mcu() -> RouteResult:
                self.ensure_synced()
                note = Note.PLAY if key == "resume" else Note.STOP
                self._send_button(note)
                time.sleep(0.15)
                st = self.get_mixer_state(wait_s=0.25)
                return RouteResult(
                    route="mcu",
                    status="confirmed",
                    sent=True,
                    data={"action": key, "transport": st["transport"], "time_display": st["time_display"]},
                )

            return dispatch_route(f"transport.{key}", {"keycmd": _via_keycmd, "mcu": _via_mcu}).data

        self.ensure_synced()
        mapping = {
            "play": Note.PLAY,
            "stop": Note.STOP,
            "cycle": Note.CYCLE,
            "record": Note.RECORD,
        }
        if key not in mapping:
            raise ValueError(f"action must be one of {list(mapping) + ['pause', 'resume']}")
        self._send_button(mapping[key])
        time.sleep(0.15)
        st = self.get_mixer_state(wait_s=0.25)
        return {"action": key, "transport": st["transport"], "time_display": st["time_display"], "route": "mcu"}



def _is_subsequence(needle: str, haystack: str) -> bool:
    it = iter(haystack)
    return all(c in it for c in needle)


def _multiword_abbrev_matches(lcd_alnum: str, words: list[str]) -> bool:
    """True if lcd_alnum is an ordered subsequence spanning >= 2 words of track_name, starting at words[0][0]."""
    if not lcd_alnum or len(words) < 2 or lcd_alnum[0] != words[0][0]:
        return False
    # DP over (lcd_index, word_index, used_words_count): can we partition lcd_alnum into
    # non-empty or empty ordered subsequences of each word such that >= 2 words contribute?
    n = len(lcd_alnum)
    w_count = len(words)
    # Precompute for each word w and start i all end j > i where lcd_alnum[i:j] is a subsequence of words[w]
    reach: list[list[list[int]]] = []
    for w in words:
        w_reach: list[list[int]] = [[] for _ in range(n + 1)]
        for i in range(n):
            wi = 0
            for j in range(i, n):
                ch = lcd_alnum[j]
                pos = w.find(ch, wi)
                if pos == -1:
                    break
                wi = pos + 1
                w_reach[i].append(j + 1)
        reach.append(w_reach)
    # dp[i] = max number of distinct words used to cover lcd_alnum[:i] (or -1 if unreachable)
    # First word must contribute at least lcd_alnum[0] (start at words[0][0])
    dp = [-1] * (n + 1)
    for j in reach[0][0]:
        dp[j] = 1
    for wi in range(1, w_count):
        nxt = list(dp)
        w_reach = reach[wi]
        for i in range(1, n):
            if dp[i] < 0:
                continue
            for j in w_reach[i]:
                if dp[i] + 1 > nxt[j]:
                    nxt[j] = dp[i] + 1
        dp = nxt
    return dp[n] >= 2


def mcu_name_match_score(lcd: Any, track: Any) -> int:
    """Score how well a 6-7 char Mackie Control LCD label matches a full Logic track name.

    Returns:
      4: exact alphanumeric match
      3: direct prefix truncation (len(lcd) >= 4)
      2: Logic Pro 6-char LCD abbreviation (e.g. "Natural Strum" -> "NatStr",
         "Tracking Vocal" -> "TrcVoc", "Studio Grand" -> "StdGrn", "Hi-Fi DI" -> "Hi-FiI")
      0: no match
    """
    import re
    lcd_s = str(lcd or "").strip()
    track_s = str(track or "").strip()
    n = "".join(c for c in lcd_s.lower() if c.isalnum())
    q = "".join(c for c in track_s.lower() if c.isalnum())
    if not n or not q:
        return 0
    if n == q:
        return 4
    if len(n) >= 4 and len(q) > len(n) and q.startswith(n):
        # Never match "Aux 1" -> "Aux 10" or "Track 1" -> "Track 12" when a trailing number continues.
        if n[-1].isdigit() and q[len(n)].isdigit():
            return 0
        return 3
    if 4 <= len(n) <= 7 and len(q) > len(n) and n[0] == q[0] and _is_subsequence(n, q):
        words = re.findall(r"[a-z0-9]+", track_s.lower())
        if len(words) >= 2:
            if _multiword_abbrev_matches(n, words):
                return 2
        elif len(n) >= 5:
            return 2
    return 0


def resolve_mcu_channel_in_bank(channels: list[dict[str, Any]], track_name: str) -> int | None:
    """Return 1-based MCU channel (1..8) matching track_name in a bank, or None.

    Refuses ambiguity: if multiple channels tie for the best match tier, raises ValueError.
    """
    best = 0
    winners: list[dict[str, Any]] = []
    for ch in channels:
        sc = mcu_name_match_score(ch.get("name"), track_name)
        if sc > best:
            best = sc
            winners = [ch]
        elif sc == best and sc > 0:
            winners.append(ch)
    if best == 0:
        return None
    if len(winners) > 1:
        cands = [(int(c["channel"]), str(c.get("name", ""))) for c in winners]
        raise ValueError(f"Ambiguous MCU channel match for {track_name!r}: candidates={cands}")
    return int(winners[0]["channel"])


def _bank_overlap(prev_names: list[str], cur_names: list[str]) -> int:
    """Return overlap count k (0..7) where prev_names[8-k:] == cur_names[:k] after banking right."""
    n = min(len(prev_names), len(cur_names))
    for k in range(n - 1, 0, -1):
        if prev_names[n - k :] == cur_names[:k]:
            return k
    return 0


def resolve_mcu_channel_across_banks(
    bank_snapshots: list[tuple[int, list[dict[str, Any]]]],
    track_name: str,
) -> tuple[int, int]:
    """Resolve track_name across ordered (bank_offset, channels) snapshots from leftmost to rightmost bank.

    Deduplicates overlapping channels at the rightmost bank boundary using exact global strip index,
    picks the single highest-scoring strip across ALL banks, and raises ValueError if multiple distinct
    strips tie for the best score (even if they are in different banks).
    Returns (bank_offset, channel_1_to_8).
    """
    if str(track_name).strip().lower() == "master":
        raise MasterWriteRefusedError("Master fader is strictly read-only")
    global_strips: dict[int, tuple[int, int, str, int]] = {}
    prev_names: list[str] | None = None
    bank_start = 0
    for bank_offset, channels in bank_snapshots:
        cur_names = [str(c.get("name") or "").strip() for c in channels]
        if prev_names is not None:
            overlap = _bank_overlap(prev_names, cur_names)
            bank_start += len(cur_names) - overlap
        for idx, ch in enumerate(channels):
            gidx = bank_start + idx
            nm = str(ch.get("name") or "").strip()
            if not nm:
                continue
            sc = mcu_name_match_score(nm, track_name)
            if gidx not in global_strips:
                global_strips[gidx] = (bank_offset, int(ch["channel"]), nm, sc)
        prev_names = cur_names

    best = 0
    winners: list[tuple[int, int, int, str]] = []
    for gidx, (boff, ch_num, nm, sc) in global_strips.items():
        if sc > best:
            best = sc
            winners = [(gidx, boff, ch_num, nm)]
        elif sc == best and sc > 0:
            winners.append((gidx, boff, ch_num, nm))
    if best == 0:
        raise ValueError(f"Track {track_name!r} not found across Mackie Control banks")
    if len(winners) > 1:
        cands = [{"strip_index": g + 1, "bank_offset": b, "channel": c, "lcd": nm} for g, b, c, nm in winners]
        raise ValueError(f"Ambiguous MCU channel match for {track_name!r} across banks: candidates={cands}")
    _, win_bank, win_ch, _ = winners[0]
    return win_bank, win_ch


def _ax_track_names_best_effort() -> list[str] | None:
    """Read full Logic Mixer strip names via AX (fast, read-only) for cross-track collision checks."""
    try:
        from .routing import _get_logic_app, _list_mixer_strip_names
        _, app_el = _get_logic_app(activate=False)
        names = _list_mixer_strip_names(app_el)
        return [str(n) for n in names if str(n).strip()] if names else None
    except Exception:
        return None


def find_mcu_channel_for_track(mcu: LogicMcu, track_name: str, max_banks: int = 8) -> tuple[int, int]:
    """Locate track_name across ALL Mackie Control banks, refusing cross-bank ambiguity.

    Returns (1-based channel 1..8, net banks moved right from starting bank).
    Fast path: if the current bank has a unique exact (score 4) match AND AX Mixer confirms no other
    track in the project collides with it, returns immediately without banking.
    Otherwise scans all banks from leftmost to rightmost, checks ambiguity globally, and banks to the winner.
    """
    if str(track_name).strip().lower() == "master":
        raise MasterWriteRefusedError("Master fader is strictly read-only")
    from .routing import _ensure_mcu_mixer_names

    st0 = _ensure_mcu_mixer_names(mcu, wait_s=0.5)
    if any(str(c.get("name") or "").strip() == "Volume" for c in st0.get("channels", [])):
        dl = time.monotonic() + 2.2
        while time.monotonic() < dl:
            time.sleep(0.1)
            st0 = mcu.get_mixer_state(wait_s=0.05)
            if not any(str(c.get("name") or "").strip() == "Volume" for c in st0.get("channels", [])):
                break
    # Fast path only when current bank has a unique EXACT (score 4) match AND full track list has no duplicate/collision.
    cur_exact = [c for c in st0["channels"] if mcu_name_match_score(c.get("name"), track_name) == 4]
    if len(cur_exact) == 1:
        ax_names = _ax_track_names_best_effort()
        if ax_names is not None:
            q_norm = "".join(c for c in str(track_name).lower() if c.isalnum())
            exact_ax = [n for n in ax_names if "".join(c for c in n.lower() if c.isalnum()) == q_norm]
            if len(exact_ax) <= 1:
                return int(cur_exact[0]["channel"]), 0

    # Full cross-bank scan: bank to leftmost, then sweep right across every bank.
    cur_offset = 0
    st = st0
    prev_names = [str(c.get("name") or "").strip() for c in st["channels"]]
    for _ in range(max_banks):
        st_l = mcu.bank_channels("left", step=8)
        l_names = [str(c.get("name") or "").strip() for c in st_l["channels"]]
        if l_names == prev_names:
            break
        cur_offset -= 1
        st = st_l
        prev_names = l_names

    snapshots: list[tuple[int, list[dict[str, Any]]]] = [(cur_offset, list(st["channels"]))]
    for _ in range(max_banks * 2):
        st_r = mcu.bank_channels("right", step=8)
        r_names = [str(c.get("name") or "").strip() for c in st_r["channels"]]
        if r_names == prev_names:
            break
        cur_offset += 1
        st = st_r
        prev_names = r_names
        snapshots.append((cur_offset, list(st["channels"])))

    win_bank, win_ch = resolve_mcu_channel_across_banks(snapshots, track_name)

    # Bank back from cur_offset to win_bank
    while cur_offset > win_bank:
        st = mcu.bank_channels("left", step=8)
        cur_offset -= 1
    while cur_offset < win_bank:
        st = mcu.bank_channels("right", step=8)
        cur_offset += 1

    # Verify the landed channel still matches track_name
    landed_name = str(st["channels"][win_ch - 1].get("name") or "").strip()
    if mcu_name_match_score(landed_name, track_name) <= 0:
        raise RuntimeError(
            f"MCU bank positioning verification failed for {track_name!r}: "
            f"channel {win_ch} shows {landed_name!r}"
        )
    return win_ch, cur_offset
