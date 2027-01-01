"""Persistent CoreMIDI MCU port daemon with pinned kMIDIPropertyUniqueID and Unix-socket IPC.

Owns the single 'LogicMCP' virtual CoreMIDI endpoint pair so no client process ever creates
ephemeral endpoints with fresh unique IDs (which caused Logic Pro to auto-install duplicate
'Mackie Control #2' control surfaces).

Design principle: "fail neatly and start cautiously."
- Fail neatly: on SIGTERM, SIGINT, atexit, or error, dispose CoreMIDI endpoints/client cleanly
  and remove the Unix socket & PID file.
- Start cautiously: read-only preflight first, back up prefs before any repair, auto-fix only
  safe/reversible issues, verify after each fix, and never send MCU writes before handshake.
"""
from __future__ import annotations

import atexit
import ctypes
import ctypes.util
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import log as _log

PORT_NAME = "LogicMCP"
DEVICE_ID = 0x14
SYSEX_HEADER = bytes([0xF0, 0x00, 0x00, 0x66])
SERIAL = b"LGCMCP1"
CHALLENGE = bytes([0x01, 0x02, 0x03, 0x04])
VERSION = b"V1.00"
LCD_WIDTH = 56

DEFAULT_DEST_UID = 0x4C534D01  # 'LSM\x01' (1280527617)
DEFAULT_SRC_UID = 0x4C534D02   # 'LSM\x02' (1280527618)

CONFIG_DIR = Path("~/.config/logic-studio-mcp").expanduser()
CACHE_DIR = Path("~/.cache/logic-studio-mcp").expanduser()
UID_FILE = CONFIG_DIR / "mcu_port_uid.json"
SOCK_PATH = CACHE_DIR / "mcu-daemon.sock"
PID_PATH = CACHE_DIR / "mcu-daemon.pid"
LOG_PATH = CACHE_DIR / "mcu-daemon.log"
BACKUP_DIR = CACHE_DIR / "backups"
CS_PREFS_PATH = Path("~/Library/Preferences/com.apple.logic.pro.cs").expanduser()


def load_or_create_pinned_uids(path: Path = UID_FILE) -> tuple[int, int]:
    """Load persisted pinned CoreMIDI unique IDs, creating defaults atomically if missing."""
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            d = int(data["dest_uid"])
            s = int(data["src_uid"])
            if d != 0 and s != 0 and d != s:
                return d, s
    except Exception:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"port_name": PORT_NAME, "dest_uid": DEFAULT_DEST_UID, "src_uid": DEFAULT_SRC_UID}, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    return DEFAULT_DEST_UID, DEFAULT_SRC_UID


def _seg_char(v: int) -> tuple[str, bool]:
    c = v & 0x3F
    ch = chr(c + 0x40) if c < 0x20 else chr(c)
    return ch, bool(v & 0x40)


@dataclass
class DaemonMcuState:
    lcd: bytearray = field(default_factory=lambda: bytearray(b" " * (LCD_WIDTH * 2)))
    faders: list[int] = field(default_factory=lambda: [0] * 9)
    vpot_pos: list[int] = field(default_factory=lambda: [6] * 8)
    leds: dict[int, bool] = field(default_factory=dict)
    time_digits: list[str] = field(default_factory=lambda: [" "] * 10)
    time_dots: list[bool] = field(default_factory=lambda: [False] * 10)
    rx_count: int = 0
    last_rx_time: float = 0.0
    handshake_seen: bool = False

    def lcd_rows(self) -> tuple[str, str]:
        return (
            self.lcd[:LCD_WIDTH].decode("ascii", errors="replace"),
            self.lcd[LCD_WIDTH:].decode("ascii", errors="replace"),
        )

    def channel_names(self) -> list[str]:
        r1, _ = self.lcd_rows()
        return [r1[i * 7 : (i + 1) * 7].strip() for i in range(8)]

    def to_dict(self) -> dict[str, Any]:
        r1, r2 = self.lcd_rows()
        return {
            "lcd_row1": r1,
            "lcd_row2": r2,
            "faders": list(self.faders),
            "vpot_pos": list(self.vpot_pos),
            "leds": {str(k): bool(v) for k, v in self.leds.items()},
            "time_digits": list(self.time_digits),
            "time_dots": list(self.time_dots),
            "rx_count": int(self.rx_count),
            "last_rx_time": float(self.last_rx_time),
            "handshake_seen": bool(self.handshake_seen),
        }

    def apply_midi(self, raw: bytes) -> bytes | None:
        if not raw:
            return None
        self.rx_count += 1
        self.last_rx_time = time.time()
        st = raw[0]
        reply: bytes | None = None
        if st == 0xF0 and len(raw) >= 7 and raw[:4] == SYSEX_HEADER and raw[-1] == 0xF7:
            dev, cmd, payload = raw[4], raw[5], raw[6:-1]
            if cmd == 0x00 and dev == DEVICE_ID:
                self.handshake_seen = True
                reply = SYSEX_HEADER + bytes([DEVICE_ID, 0x01]) + SERIAL + CHALLENGE + b"\xF7"
            elif cmd == 0x13 and dev == DEVICE_ID:
                self.handshake_seen = True
                reply = SYSEX_HEADER + bytes([DEVICE_ID, 0x14]) + VERSION + b"\xF7"
            elif cmd == 0x12 and len(payload) >= 1:
                offset = payload[0]
                text = payload[1:]
                end = min(offset + len(text), LCD_WIDTH * 2)
                if offset < LCD_WIDTH * 2:
                    self.lcd[offset:end] = text[: end - offset]
        else:
            kind = st & 0xF0
            if kind == 0x90 and len(raw) == 3:
                self.leds[raw[1]] = raw[2] != 0
            elif kind == 0xE0 and len(raw) == 3:
                ch = st & 0x0F
                if 0 <= ch <= 8:
                    self.faders[ch] = raw[1] | (raw[2] << 7)
            elif kind == 0xB0 and len(raw) == 3:
                cc, v = raw[1], raw[2]
                if 0x40 <= cc <= 0x49:
                    ch_c, dot = _seg_char(v)
                    idx = 0x49 - cc
                    self.time_digits[idx] = ch_c
                    self.time_dots[idx] = dot
                elif 0x30 <= cc <= 0x37:
                    self.vpot_pos[cc - 0x30] = v & 0x0F
        return reply


# ---------------------------------------------------------------------------
# CoreMIDI ctypes wrapper with pinned kMIDIPropertyUniqueID
# ---------------------------------------------------------------------------

def _split_midi_messages(buf: bytes) -> list[bytes]:
    """Split a CoreMIDI packet buffer into individual MIDI / SysEx messages."""
    out: list[bytes] = []
    i = 0
    n = len(buf)
    while i < n:
        b = buf[i]
        if b == 0xF0:
            end = buf.find(b"\xF7", i + 1)
            if end == -1:
                out.append(buf[i:])
                break
            out.append(buf[i : end + 1])
            i = end + 1
        elif b >= 0xF8:
            i += 1  # realtime
        elif (b & 0xF0) in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
            if i + 3 <= n:
                out.append(buf[i : i + 3])
            i += 3
        elif (b & 0xF0) in (0xC0, 0xD0):
            if i + 2 <= n:
                out.append(buf[i : i + 2])
            i += 2
        else:
            i += 1
    return out


class CoreMidiVirtualPort:
    """Owns a single CoreMIDI virtual destination + source pair with pinned kMIDIPropertyUniqueID."""

    def __init__(self, port_name: str, dest_uid: int, src_uid: int, on_message: Any) -> None:
        self.port_name = port_name
        self.dest_uid = int(dest_uid)
        self.src_uid = int(src_uid)
        self._on_message = on_message
        self._sysex_buf = bytearray()
        self._closed = False
        self._lock = threading.Lock()

        cm_lib = ctypes.util.find_library("CoreMIDI")
        cf_lib = ctypes.util.find_library("CoreFoundation")
        if not cm_lib or not cf_lib:
            raise RuntimeError("CoreMIDI or CoreFoundation framework not available")
        self._cm = ctypes.CDLL(cm_lib)
        self._cf = ctypes.CDLL(cf_lib)

        self._cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        self._cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        self._cf.CFRelease.argtypes = [ctypes.c_void_p]

        self._MIDIReadProc = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        self._MIDINotifyProc = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)

        self._cm.MIDIClientCreate.argtypes = [ctypes.c_void_p, self._MIDINotifyProc, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self._cm.MIDIClientCreate.restype = ctypes.c_int32
        self._cm.MIDIDestinationCreate.argtypes = [ctypes.c_uint32, ctypes.c_void_p, self._MIDIReadProc, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self._cm.MIDIDestinationCreate.restype = ctypes.c_int32
        self._cm.MIDISourceCreate.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self._cm.MIDISourceCreate.restype = ctypes.c_int32
        self._cm.MIDIObjectSetIntegerProperty.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int32]
        self._cm.MIDIObjectSetIntegerProperty.restype = ctypes.c_int32
        self._cm.MIDIObjectGetIntegerProperty.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32)]
        self._cm.MIDIObjectGetIntegerProperty.restype = ctypes.c_int32
        self._cm.MIDIReceived.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        self._cm.MIDIReceived.restype = ctypes.c_int32
        self._cm.MIDIEndpointDispose.argtypes = [ctypes.c_uint32]
        self._cm.MIDIEndpointDispose.restype = ctypes.c_int32
        self._cm.MIDIClientDispose.argtypes = [ctypes.c_uint32]
        self._cm.MIDIClientDispose.restype = ctypes.c_int32

        self._client = ctypes.c_uint32(0)
        self._dest = ctypes.c_uint32(0)
        self._src = ctypes.c_uint32(0)

        # Keep strong refs to C callbacks
        self._cb_read = self._MIDIReadProc(self._handle_read)
        self._cb_notify = self._MIDINotifyProc(lambda _m, _r: None)

        c_name = self._cfstr("LogicStudioMCP-MCUDaemon")
        p_name = self._cfstr(port_name)
        k_uid = self._cfstr("uniqueID")
        try:
            st = self._cm.MIDIClientCreate(c_name, self._cb_notify, None, ctypes.byref(self._client))
            if st != 0:
                raise RuntimeError(f"MIDIClientCreate failed: {st}")
            st = self._cm.MIDIDestinationCreate(self._client, p_name, self._cb_read, None, ctypes.byref(self._dest))
            if st != 0:
                raise RuntimeError(f"MIDIDestinationCreate failed: {st}")
            st = self._cm.MIDISourceCreate(self._client, p_name, ctypes.byref(self._src))
            if st != 0:
                raise RuntimeError(f"MIDISourceCreate failed: {st}")
            # Pin uniqueID on both endpoints so Logic Pro recognizes the exact same device across restarts
            self._cm.MIDIObjectSetIntegerProperty(self._dest, k_uid, ctypes.c_int32(self.dest_uid))
            self._cm.MIDIObjectSetIntegerProperty(self._src, k_uid, ctypes.c_int32(self.src_uid))

            got_d = ctypes.c_int32(0)
            got_s = ctypes.c_int32(0)
            self._cm.MIDIObjectGetIntegerProperty(self._dest, k_uid, ctypes.byref(got_d))
            self._cm.MIDIObjectGetIntegerProperty(self._src, k_uid, ctypes.byref(got_s))
            self.actual_dest_uid = int(got_d.value)
            self.actual_src_uid = int(got_s.value)
        finally:
            self._cf.CFRelease(c_name)
            self._cf.CFRelease(p_name)
            self._cf.CFRelease(k_uid)

    def _cfstr(self, s: str) -> Any:
        return self._cf.CFStringCreateWithCString(None, s.encode("utf-8"), 0x08000100)

    def _handle_read(self, pktlist_ptr: int, _refcon: Any, _src_refcon: Any) -> None:
        if not pktlist_ptr or self._closed:
            return
        try:
            num_packets = ctypes.c_uint32.from_address(pktlist_ptr).value
            # On macOS arm64, MIDIPacketList has 4-byte numPackets followed immediately by MIDIPacket
            # (MIDITimeStamp UInt64 @ +4, UInt16 length @ +12, Byte data[] @ +14; next packet 4-byte aligned on arm64!)
            offset = 4
            for _ in range(num_packets):
                pkt_addr = pktlist_ptr + offset
                length = ctypes.c_uint16.from_address(pkt_addr + 8).value
                data = ctypes.string_at(pkt_addr + 10, length)
                # Advance to next packet (MIDIPacketNext aligns to 4 bytes on arm64)
                nxt = offset + 10 + length
                if sys.platform == "darwin":
                    nxt = (nxt + 3) & ~3
                offset = nxt
                self._dispatch_packet(data)
        except Exception:
            pass

    def _dispatch_packet(self, data: bytes) -> None:
        if not data:
            return
        # Handle multi-packet SysEx reassembly cleanly
        if self._sysex_buf:
            end = data.find(b"\xF7")
            if end == -1:
                self._sysex_buf.extend(data)
                return
            self._sysex_buf.extend(data[: end + 1])
            msg = bytes(self._sysex_buf)
            self._sysex_buf.clear()
            self._on_message(msg)
            rest = data[end + 1 :]
            if rest:
                self._dispatch_packet(rest)
            return

        if data[0] == 0xF0 and b"\xF7" not in data:
            self._sysex_buf.extend(data)
            return

        for msg in _split_midi_messages(data):
            self._on_message(msg)

    def send(self, data: bytes) -> None:
        if self._closed or not data:
            return
        # Lowest-layer hard guard: never transmit MCU Master fader (0xE8) or Master touch (0x70).
        b0 = data[0]
        if ((b0 & 0xF0) == 0xE0 and (b0 & 0x0F) >= 8) or (
            (b0 & 0xF0) in (0x80, 0x90) and len(data) >= 2 and data[1] == 0x70
        ):
            raise ValueError(f"Refusing to transmit MCU Master fader/touch MIDI: {bytes(data).hex()}")
        with self._lock:
            if self._closed:
                return
            # Build packed MIDIPacketList: UInt32 numPackets=1, UInt64 timeStamp=0, UInt16 length, Byte data[]
            header = struct.pack("<IQH", 1, 0, len(data))
            buf = ctypes.create_string_buffer(header + data)
            self._cm.MIDIReceived(self._src, ctypes.byref(buf))

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for fn, handle in (
                (self._cm.MIDIEndpointDispose, self._dest),
                (self._cm.MIDIEndpointDispose, self._src),
                (self._cm.MIDIClientDispose, self._client),
            ):
                if handle.value:
                    try:
                        fn(handle)
                    except Exception:
                        pass
                    handle.value = 0


# ---------------------------------------------------------------------------
# Daemon server (Unix domain socket)
# ---------------------------------------------------------------------------

class McuDaemonServer:
    """Single-instance persistent daemon owning the pinned 'LogicMCP' CoreMIDI port pair."""

    def __init__(self, sock_path: Path = SOCK_PATH, pid_path: Path = PID_PATH, port_name: str = PORT_NAME) -> None:
        self.sock_path = Path(sock_path)
        self.pid_path = Path(pid_path)
        self.port_name = port_name
        self.dest_uid, self.src_uid = load_or_create_pinned_uids()
        self.state = DaemonMcuState()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._started_at = time.monotonic()
        self._port: CoreMidiVirtualPort | None = None
        self._sock: socket.socket | None = None
        self._osc: Any = None

    def _on_midi(self, raw: bytes) -> None:
        with self._lock:
            reply = self.state.apply_midi(raw)
        if reply is not None and self._port is not None:
            self._port.send(reply)

    def _cleanup(self) -> None:
        if self._osc is not None:
            try:
                self._osc.stop(stop_advert_if_logic_closed=True)
            except Exception:
                pass
            self._osc = None
        if self._port is not None:
            try:
                self._port.close()
            except Exception:
                pass
            self._port = None
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        try:
            if self.sock_path.exists():
                self.sock_path.unlink()
        except OSError:
            pass
        try:
            if self.pid_path.exists() and self.pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                self.pid_path.unlink()
        except OSError:
            pass

    def _ensure_osc(self, *, advertise: bool = True, overrides: dict[str, Any] | None = None) -> Any:
        with _OSC_LOCK:
            if overrides and self._osc is not None and not self._osc.status_dict().get("running"):
                self._osc = None
            if self._osc is None:
                from .osc_surface import UDPOSCSurface, _osc_config
                cfg = _osc_config()
                if overrides:
                    cfg.update(overrides)
                self._osc = UDPOSCSurface(
                    port=cfg["port"],
                    logic_port=cfg["logic_port"],
                    service_name=cfg["service_name"],
                    proxy_host=cfg["proxy_host"],
                )
            elif overrides:
                if (self._osc.port != overrides.get("port", self._osc.port)
                        or self._osc.service_name != overrides.get("service_name", self._osc.service_name)):
                    raise RuntimeError("The persistent TouchOSC surface is already running with different settings")
            if not self._osc.status_dict().get("running"):
                self._osc_last_start = self._osc.start(advertise=advertise)
            else:
                self._osc_last_start = {"advert": None}
            return self._osc

    @staticmethod
    def _ser_echo(e: Any) -> dict[str, Any] | None:
        if e is None:
            return None
        return {
            "arguments": list(e.arguments),
            "received_at": float(e.received_at),
            "sequence": int(e.sequence),
        }

    def _handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        cmd = str(req.get("cmd") or "")
        if cmd == "ping":
            with self._lock:
                return {
                    "ok": True,
                    "pid": os.getpid(),
                    "port_name": self.port_name,
                    "dest_uid": self.dest_uid,
                    "src_uid": self.src_uid,
                    "uptime_s": round(time.monotonic() - self._started_at, 2),
                    "rx_count": self.state.rx_count,
                    "handshake_seen": self.state.handshake_seen,
                }
        if cmd == "state":
            with self._lock:
                return {"ok": True, "state": self.state.to_dict()}
        if cmd == "send":
            raw = bytes.fromhex(str(req.get("hex") or ""))
            if raw:
                b0 = raw[0]
                if ((b0 & 0xF0) == 0xE0 and (b0 & 0x0F) >= 8) or (
                    (b0 & 0xF0) in (0x80, 0x90) and len(raw) >= 2 and raw[1] == 0x70
                ):
                    return {"ok": False, "error": f"Refusing to send MCU Master fader/touch MIDI: {raw.hex()}"}
            if self._port is not None and raw:
                try:
                    from .mcu import decode_mcu_message
                    with self._lock:
                        ch_names = self.state.channel_names()
                    dec = decode_mcu_message(raw, ch_names)
                    caller = str(req.get("caller") or "unknown")
                    log_path = Path.home() / "Library" / "Logs" / "logic-studio-mcp" / "mcu_tx.log"
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    with log_path.open("a", encoding="utf-8") as lf:
                        lf.write(
                            json.dumps({
                                "ts": round(time.time(), 3),
                                "caller": caller,
                                "action": dec.get("action"),
                                "channel": dec.get("channel"),
                                "channel_name": dec.get("channel_name"),
                                "pressed": dec.get("pressed"),
                                "delta": dec.get("delta"),
                                "raw": dec.get("raw"),
                                "hex": dec.get("hex"),
                            }) + "\n"
                        )
                except Exception:
                    pass
                self._port.send(raw)
            return {"ok": True, "sent": len(raw)}
        if cmd == "ensure_synced":
            timeout_s = float(req.get("timeout_s", 2.0))
            deadline = time.monotonic() + max(0.05, timeout_s)
            while time.monotonic() < deadline and not self._stop.is_set():
                with self._lock:
                    r1, _ = self.state.lcd_rows()
                    if r1.strip():
                        return {"ok": True, "synced": True, "state": self.state.to_dict()}
                time.sleep(0.04)
            with self._lock:
                return {"ok": True, "synced": bool(self.state.lcd_rows()[0].strip()), "state": self.state.to_dict()}
        if cmd == "osc_start":
            overrides: dict[str, Any] = {}
            if req.get("port") is not None:
                overrides["port"] = int(req["port"])
            if req.get("service_name"):
                overrides["service_name"] = str(req["service_name"])
            if overrides:
                surf = self._ensure_osc(advertise=bool(req.get("advertise", True)), overrides=overrides)
            else:
                surf = self._ensure_osc(advertise=bool(req.get("advertise", True)))
            return {"ok": True, "status": surf.status_dict(),
                    "advert": getattr(self, "_osc_last_start", {}).get("advert")}
        if cmd == "osc_stop":
            # Stop only the OSC listener. Keep the MCU daemon and any Bonjour advertisement.
            with _OSC_LOCK:
                if self._osc is not None:
                    self._osc.stop(stop_advert_if_logic_closed=False)
                    self._osc = None
            return {"ok": True, "status": {"running": False, "connected": False, "hosted_in_daemon": True}}
        if cmd == "osc_status":
            if self._osc is None:
                return {"ok": True, "status": {"running": False, "connected": False, "hosted_in_daemon": True}}
            st_o = self._osc.status_dict()
            st_o["hosted_in_daemon"] = True
            return {"ok": True, "status": st_o}
        if cmd == "osc_send":
            surf = self._ensure_osc(advertise=True)
            sent = surf.send(str(req.get("address") or ""), list(req.get("arguments") or []))
            return {"ok": True, "sent": bool(sent)}
        if cmd == "osc_sequence":
            if self._osc is None:
                return {"ok": True, "sequence": 0}
            return {"ok": True, "sequence": int(self._osc.sequence())}
        if cmd == "osc_latest":
            if self._osc is None:
                return {"ok": True, "echo": None}
            return {"ok": True, "echo": self._ser_echo(self._osc.latest(str(req.get("address") or "")))}
        if cmd == "osc_wait_for_echo":
            surf = self._ensure_osc(advertise=True)
            e = surf.wait_for_echo(
                str(req.get("address") or ""),
                int(req.get("after_seq", 0)),
                timeout_s=float(req.get("timeout_s", 1.5)),
            )
            return {"ok": True, "echo": self._ser_echo(e)}
        if cmd == "osc_wait_quiet":
            surf = self._ensure_osc(advertise=True)
            seq = surf.wait_quiet(
                int(req.get("after_seq", 0)),
                quiet_s=float(req.get("quiet_s", 0.15)),
                max_wait_s=float(req.get("max_wait_s", 1.0)),
            )
            return {"ok": True, "sequence": int(seq)}
        if cmd == "osc_snapshot_cache":
            if self._osc is None:
                return {"ok": True, "cache": {}}
            snap = self._osc.snapshot_cache()
            return {"ok": True, "cache": {k: self._ser_echo(v) for k, v in snap.items()}}
        if cmd == "shutdown":
            self._stop.set()
            return {"ok": True, "stopping": True}
        return {"ok": False, "error": f"Unknown command: {cmd!r}"}

    def _serve_client(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(10.0)
            f = conn.makefile("rwb", buffering=0)
            while not self._stop.is_set():
                line = f.readline()
                if not line:
                    break
                try:
                    req = json.loads(line.decode("utf-8"))
                    resp = self._handle_request(req)
                except Exception as exc:
                    resp = {"ok": False, "error": str(exc)}
                conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def serve_forever(self) -> None:
        self.sock_path.parent.mkdir(parents=True, exist_ok=True)
        # Clean stale socket from any crashed prior instance
        if self.sock_path.exists():
            try:
                self.sock_path.unlink()
            except OSError:
                pass

        atexit.register(self._cleanup)

        def _sig_handler(_signum: int, _frame: Any) -> None:
            self._stop.set()

        signal.signal(signal.SIGTERM, _sig_handler)
        signal.signal(signal.SIGINT, _sig_handler)

        try:
            self._port = CoreMidiVirtualPort(self.port_name, self.dest_uid, self.src_uid, self._on_midi)
            self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._sock.bind(str(self.sock_path))
            self._sock.listen(16)
            self._sock.settimeout(0.25)
            self.pid_path.write_text(str(os.getpid()), encoding="utf-8")
            try:
                from .osc_surface import _osc_config
                if _osc_config().get("enabled"):
                    self._ensure_osc(advertise=True)
            except Exception:
                pass

            while not self._stop.is_set():
                try:
                    conn, _ = self._sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                t = threading.Thread(target=self._serve_client, args=(conn,), daemon=True)
                t.start()
        finally:
            self._cleanup()


# ---------------------------------------------------------------------------
# Client + Watchdog + Cautious Recovery
# ---------------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _rpc_once(req: dict[str, Any], sock_path: Path = SOCK_PATH, timeout_s: float = 4.0) -> dict[str, Any]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout_s)
    try:
        s.connect(str(sock_path))
        s.sendall((json.dumps(req) + "\n").encode("utf-8"))
        chunks: list[bytes] = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            chunks.append(b)
            if b"\n" in b:
                break
        raw = b"".join(chunks).split(b"\n", 1)[0]
        return json.loads(raw.decode("utf-8"))
    finally:
        try:
            s.close()
        except Exception:
            pass


def daemon_status(sock_path: Path = SOCK_PATH, pid_path: Path = PID_PATH) -> dict[str, Any]:
    """Read-only status check of the MCU port daemon."""
    pid_val: int | None = None
    stale_pid = False
    if pid_path.is_file():
        try:
            pid_val = int(pid_path.read_text(encoding="utf-8").strip())
            stale_pid = not _pid_alive(pid_val)
        except Exception:
            stale_pid = True
    try:
        info = _rpc_once({"cmd": "ping"}, sock_path=sock_path, timeout_s=1.0)
        if info.get("ok"):
            info["running"] = True
            info["stale_pid"] = False
            return info
    except Exception:
        pass
    return {
        "ok": False,
        "running": False,
        "pid": pid_val,
        "stale_pid": stale_pid,
        "socket_exists": sock_path.exists(),
    }


def stop_daemon(sock_path: Path = SOCK_PATH, pid_path: Path = PID_PATH, timeout_s: float = 4.0) -> dict[str, Any]:
    """Cleanly stop the MCU port daemon (triggers CoreMIDI dispose + socket unlink)."""
    st = daemon_status(sock_path, pid_path)
    pid = st.get("pid")
    if st.get("running"):
        try:
            _rpc_once({"cmd": "shutdown"}, sock_path=sock_path, timeout_s=1.5)
        except Exception:
            pass
    if pid and _pid_alive(int(pid)):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and _pid_alive(int(pid)):
            time.sleep(0.05)
        if _pid_alive(int(pid)):
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass
            deadline2 = time.monotonic() + 2.0
            while time.monotonic() < deadline2 and _pid_alive(int(pid)):
                time.sleep(0.05)
    # Clean any stale files if process is dead
    if not (pid and _pid_alive(int(pid))):
        for p in (sock_path, pid_path):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
    return {"ok": True, "stopped_pid": pid}


_START_LOCK = threading.Lock()
_OSC_LOCK = threading.RLock()


def ensure_daemon_running(
    sock_path: Path = SOCK_PATH,
    pid_path: Path = PID_PATH,
    timeout_s: float = 6.0,
) -> dict[str, Any]:
    """Ensure the persistent MCU port daemon is running (watchdog auto-restart if dead)."""
    st = daemon_status(sock_path, pid_path)
    if st.get("running"):
        return st

    with _START_LOCK:
        st = daemon_status(sock_path, pid_path)
        if st.get("running"):
            return st
        # Clean stale socket/pid from crashed daemon
        if st.get("stale_pid") or st.get("socket_exists"):
            for p in (sock_path, pid_path):
                try:
                    if p.exists():
                        p.unlink()
                except OSError:
                    pass
            _log.decision("mcu_daemon.cleanup_stale", "Removed stale MCU daemon socket/pid before restart", route="mcu")

        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        # Ensure src root is on PYTHONPATH for the detached daemon
        src_root = str(Path(__file__).resolve().parent.parent)
        existing_pp = env.get("PYTHONPATH", "")
        if src_root not in existing_pp.split(os.pathsep):
            env["PYTHONPATH"] = f"{src_root}{os.pathsep}{existing_pp}" if existing_pp else src_root

        log_f = open(LOG_PATH, "a", encoding="utf-8")
        try:
            subprocess.Popen(
                [sys.executable, "-m", "logic_studio_mcp.mcu_daemon"],
                stdin=subprocess.DEVNULL,
                stdout=log_f,
                stderr=log_f,
                start_new_session=True,
                close_fds=True,
                env=env,
            )
        finally:
            log_f.close()

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            st = daemon_status(sock_path, pid_path)
            if st.get("running"):
                _log.decision(
                    "mcu_daemon.started",
                    f"MCU port daemon started pid={st.get('pid')} uids=({hex(st.get('dest_uid',0))},{hex(st.get('src_uid',0))})",
                    route="mcu",
                )
                return st
            time.sleep(0.08)
        raise RuntimeError(f"MCU port daemon failed to start within {timeout_s}s (see {LOG_PATH})")


def daemon_rpc(req: dict[str, Any], *, timeout_s: float = 4.0, retry_on_dead: bool = True) -> dict[str, Any]:
    """Send an RPC to the persistent MCU daemon; watchdog auto-restarts if the daemon died."""
    try:
        return _rpc_once(req, timeout_s=timeout_s)
    except (FileNotFoundError, ConnectionRefusedError, BrokenPipeError, ConnectionResetError, OSError):
        if not retry_on_dead:
            raise
        _log.decision("mcu_daemon.watchdog", "MCU daemon unreachable; restarting via watchdog", route="mcu")
        ensure_daemon_running()
        return _rpc_once(req, timeout_s=timeout_s)


def _backup_cs_prefs() -> str | None:
    if not CS_PREFS_PATH.is_file():
        return None
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    dst = BACKUP_DIR / f"com.apple.logic.pro.cs.{ts}.bak"
    shutil.copy2(CS_PREFS_PATH, dst)
    return str(dst)


def inspect_cs_prefs() -> dict[str, Any]:
    """Read-only inspection of ~/Library/Preferences/com.apple.logic.pro.cs."""
    if not CS_PREFS_PATH.is_file():
        return {"exists": False, "mackie_duplicates": 0, "has_mackie": False, "has_logicmcp": False, "has_touchosc": False}
    data = CS_PREFS_PATH.read_bytes()
    return {
        "exists": True,
        "bytes": len(data),
        "mackie_duplicates": data.count(b"Mackie Control #2"),
        "has_mackie": b"Mackie Control" in data,
        "has_logicmcp": b"LogicMCP" in data,
        "has_touchosc": (b"TouchOSC" in data) or (b"LogicStudioMCP" in data),
    }


def recover_connections(auto_fix: bool = True) -> dict[str, Any]:
    """Start-cautiously preflight + safe auto-recovery for MCU daemon, control surfaces, and OSC advert.

    1) Observe first (read-only): Logic running, cs prefs duplicates & TouchOSC, MCU daemon & handshake/LCD,
       open Logic dialogs, OSC surface status.
    2) Auto-fix only safe, reversible items (backing up com.apple.logic.pro.cs before touching prefs):
       - Start/restart dead MCU daemon & clean stale socket/pid
       - Remove duplicate 'Mackie Control #2' surfaces if >0 and re-verify == 0
       - Recover blank or single-track Pan/Surround MCU LCD via 0x33 / 0x2A and re-verify non-blank
    3) Report every check and action semantically.
    """
    checks: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []

    # 1. Logic Pro running?
    from .logic_app import known_process_names
    logic_running = any(subprocess.run(["pgrep", "-x", n], capture_output=True).returncode == 0 for n in known_process_names())
    checks.append({"check": "logic_running", "ok": logic_running})
    _log.decision("recover.preflight.logic", f"Logic Pro running={logic_running}", route="ax", observed=logic_running)

    # 2. Control surfaces prefs (read-only)
    cs = inspect_cs_prefs()
    dups = int(cs.get("mackie_duplicates", 0))
    checks.append({
        "check": "control_surfaces",
        "ok": dups == 0 and bool(cs.get("has_mackie")) and bool(cs.get("has_touchosc")),
        "details": cs,
    })
    _log.decision(
        "recover.preflight.surfaces",
        f"cs prefs: mackie={cs.get('has_mackie')} dups={dups} touchosc={cs.get('has_touchosc')}",
        route="ax",
        expected=0,
        observed=dups,
    )

    # Safe auto-fix: back up prefs and repair duplicate Mackie Control #2 surfaces
    if auto_fix and logic_running and dups > 0:
        bak = _backup_cs_prefs()
        from .doctor import repair_control_surfaces
        rep = repair_control_surfaces(dry_run=False)
        cs_after = inspect_cs_prefs()
        actions.append({"action": "repair_control_surfaces", "backup": bak, "result": rep, "dups_after": cs_after.get("mackie_duplicates")})
        _log.decision(
            "recover.fix.surfaces",
            f"Repaired control surfaces: deleted={rep.get('duplicates_deleted')} dups_after={cs_after.get('mackie_duplicates')}",
            route="ax",
            expected=0,
            observed=cs_after.get("mackie_duplicates"),
        )
        cs = cs_after

    # 3. MCU daemon status (auto-start if dead)
    dst = daemon_status()
    checks.append({"check": "mcu_daemon", "ok": bool(dst.get("running")), "details": dst})
    if auto_fix and not dst.get("running"):
        dst = ensure_daemon_running()
        actions.append({"action": "start_mcu_daemon", "pid": dst.get("pid"), "dest_uid": dst.get("dest_uid"), "src_uid": dst.get("src_uid")})

    # 4. MCU handshake & non-blank LCD check
    lcd_ok = False
    handshake_ok = False
    rx_count = 0
    if dst.get("running"):
        sync_resp = daemon_rpc({"cmd": "ensure_synced", "timeout_s": 2.0})
        st_dict = sync_resp.get("state") or {}
        r1 = str(st_dict.get("lcd_row1") or "")
        rx_count = int(st_dict.get("rx_count") or 0)
        handshake_ok = bool(st_dict.get("handshake_seen")) or rx_count > 0
        lcd_ok = bool(r1.strip()) and not ("pan/surround" in r1.lower() and r1.lower().startswith("track "))
        if auto_fix and logic_running and not lcd_ok and rx_count > 0:
            # Try exiting single-track Pan/Surround (0x2A) or toggling Global View (0x33)
            note = 0x2A if ("pan/surround" in r1.lower() and r1.lower().startswith("track ")) else 0x33
            daemon_rpc({"cmd": "send", "hex": bytes([0x90, note, 0x7F]).hex()})
            time.sleep(0.03)
            daemon_rpc({"cmd": "send", "hex": bytes([0x90, note, 0x00]).hex()})
            time.sleep(0.35)
            st2 = (daemon_rpc({"cmd": "state"}).get("state") or {})
            r1_after = str(st2.get("lcd_row1") or "")
            lcd_ok = bool(r1_after.strip()) and not ("pan/surround" in r1_after.lower() and r1_after.lower().startswith("track "))
            actions.append({"action": "mcu_view_recover", "note": hex(note), "lcd_ok_after": lcd_ok})
            _log.decision("recover.fix.mcu_lcd", f"Sent {hex(note)} -> lcd_ok={lcd_ok}", route="mcu", expected=True, observed=lcd_ok)
    checks.append({
        "check": "mcu_handshake_and_lcd",
        "ok": handshake_ok and lcd_ok,
        "rx_count": rx_count,
        "handshake_seen": handshake_ok,
        "lcd_non_blank": lcd_ok,
    })

    # 5. OSC surface status + cautious idempotent start when OSC is enabled
    osc_info: dict[str, Any] = {}
    osc_running = False
    try:
        from . import osc_surface
        osc_info = osc_surface.osc_surface_status()
        surf_info = osc_info.get("surface") if isinstance(osc_info.get("surface"), dict) else {}
        osc_running = bool(surf_info.get("running") or osc_info.get("running") or osc_info.get("active"))
        if auto_fix and logic_running and not osc_running and osc_info.get("enabled"):
            daemon_rpc({"cmd": "osc_start", "advertise": True})
            ctrl = osc_surface.get_live_controller(auto_start=True)
            osc_info = osc_surface.osc_surface_status()
            surf_info = osc_info.get("surface") if isinstance(osc_info.get("surface"), dict) else {}
            osc_running = bool(ctrl is not None and (surf_info.get("running") or osc_info.get("running")))
            actions.append({"action": "start_osc_surface", "running_after": osc_running})
            _log.decision("recover.fix.osc", f"Started OSC surface -> running={osc_running}", route="osc", expected=True, observed=osc_running)
    except Exception as exc:
        osc_info = {"error": str(exc)}
    checks.append({"check": "osc_surface", "ok": osc_running, "details": osc_info})

    overall_ok = bool(logic_running and int(cs.get("mackie_duplicates", 0)) == 0 and dst.get("running") and handshake_ok and lcd_ok)
    return {
        "ok": overall_ok,
        "auto_fix": auto_fix,
        "checks": checks,
        "actions": actions,
        "daemon": dst,
        "control_surfaces": cs,
    }


def main() -> None:
    McuDaemonServer().serve_forever()


if __name__ == "__main__":
    main()
