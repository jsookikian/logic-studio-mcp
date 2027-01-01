"""TouchOSC control-surface route for silent mixing in Logic Pro 11.

Talks to Logic Pro's built-in TouchOSC control-surface plugin over UDP using
the OSC 1.0 wire protocol (pure Python, zero external dependencies).

How Logic discovers and binds a TouchOSC surface:
- Logic browses Bonjour _osc._udp and binds a service whose name ends in
  '[iPad] (TouchOSC)'.
- The Bonjour record must be a proxy record (dns-sd -P) with a hostname
  that is not this Mac's own hostname, pointing at the Mac's LAN IPv4 address
  (Logic refuses loopback 127.0.0.1).
- Logic listens on UDP port 7000 and sends updates to our advertised UDP port
  (default 9000).
- On the first press (float 1.0) from a newly advertised surface, Logic raises
  a one-time alert: "OSC app ... wants to connect". Once accepted, Logic
  persists the device and re-binds silently.
- Withdrawing the Bonjour record while Logic has the surface bound can crash
  Logic, so the dns-sd process runs under a tiny supervisor shell that
  stays alive while either this server or Logic Pro is running.

Proof and rollback rules:
- Before writing any value, prove from Logic's own echoes that the selected
  track, insert slot, and parameter slot match what was requested.
- If target identity cannot be proved, restore any track/focus/page moves and
  return RouteResult(route="osc", status="not_applicable", sent=False) so
  the route layer can safely fall back to Accessibility.
- A write counts as confirmed ONLY when Logic echoes the sent control value
  back within CONTROL_ECHO_TOLERANCE (accounting for stepped controls).
- After every action, wait for the action's echo and then a quiet window so
  multi-datagram split bundles (>~3040 bytes) arrive completely before reading.

All tools in this module are not yet live-verified against a running Logic Pro.
"""
from __future__ import annotations
from .preconditions import Preconditions, ensure_preconditions

from . import log as _log

import math
import os
import re
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from . import _runtime
from .routes import RouteResult, _read_config_file

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_SERVICE_NAME = "LogicStudioMCP [iPad] (TouchOSC)"
DEFAULT_SERVICE_TYPE = "_osc._udp"
DEFAULT_PROXY_HOST = "logicstudiomcp-osc.local"
DEFAULT_LOCAL_PORT = 9000
LOGIC_RECEIVE_PORT = 7000

LIVE_WINDOW_S = 90.0
DEFAULT_ECHO_TIMEOUT_S = 0.65
DEFAULT_QUIET_WINDOW_S = 0.08
DEFAULT_QUIET_MAX_S = 0.55
DEFAULT_PAGE_WAIT_S = 0.35

INSERT_SLOT_COUNT = 12
SEND_SLOT_COUNT = 8
PARAMETER_SLOT_COUNT = 16
PARAMETER_PAGE_LIMIT = 8
CONTROL_ECHO_TOLERANCE = 0.005

CONFIG_DIR = Path("~/.config/logic-studio-mcp")
ENABLE_MARKER_NAME = "osc_enabled"

# Controls that Logic quantizes to a fixed grid on echo.
STEPPED_CONTROLS: dict[str, float] = {
    "/4/loslvq": 52.0,
    "/4/hislvq": 52.0,
}

EQ_BAND_PREFIXES: dict[str, str] = {
    "Low Cut": "hpf",
    "Low Shelf": "loslv",
    "Peak 1": "lo",
    "Peak 2": "lomid",
    "Peak 3": "himid",
    "Peak 4": "hi",
    "High Shelf": "hislv",
    "High Cut": "lpf",
}

EQ_BAND_ORDINALS: dict[str, int] = {
    "Low Cut": 1,
    "Low Shelf": 2,
    "Peak 1": 3,
    "Peak 2": 4,
    "Peak 3": 5,
    "Peak 4": 6,
    "High Shelf": 7,
    "High Cut": 8,
}

EQ_BAND_ALIASES: dict[str, str] = {
    "low cut": "Low Cut",
    "hpf": "Low Cut",
    "high pass": "Low Cut",
    "lowcut": "Low Cut",
    "low shelf": "Low Shelf",
    "loslv": "Low Shelf",
    "lowshelf": "Low Shelf",
    "peak 1": "Peak 1",
    "band 1": "Peak 1",
    "lo": "Peak 1",
    "peak 2": "Peak 2",
    "band 2": "Peak 2",
    "lomid": "Peak 2",
    "low mid": "Peak 2",
    "peak 3": "Peak 3",
    "band 3": "Peak 3",
    "himid": "Peak 3",
    "high mid": "Peak 3",
    "peak 4": "Peak 4",
    "band 4": "Peak 4",
    "hi": "Peak 4",
    "high shelf": "High Shelf",
    "hislv": "High Shelf",
    "highshelf": "High Shelf",
    "high cut": "High Cut",
    "lpf": "High Cut",
    "low pass": "High Cut",
    "highcut": "High Cut",
}


def _eq_name_key(name: str) -> str:
    return "".join(ch for ch in name.strip().lower() if not ch.isspace() and ch not in "_-")


def canonical_eq_band(band: str) -> str:
    """Resolve a Channel EQ band name, ignoring case and spaces, underscores or hyphens.

    Existing aliases such as 'hpf' and 'band 1' are preserved. Unknown or ambiguous
    names raise ValueError before any control is read or changed.
    """
    if not isinstance(band, str):
        raise ValueError(f"Unknown Channel EQ band {band!r}. Valid: {list(EQ_BAND_PREFIXES)}")
    exact = EQ_BAND_ALIASES.get(band.strip().lower())
    if exact is not None:
        return exact
    key = _eq_name_key(band)
    matches = {canonical for canonical in EQ_BAND_PREFIXES if _eq_name_key(canonical) == key}
    matches.update(canonical for alias, canonical in EQ_BAND_ALIASES.items() if _eq_name_key(alias) == key)
    if key and len(matches) == 1:
        return next(iter(matches))
    if len(matches) > 1:
        raise ValueError(f"Ambiguous Channel EQ band {band!r}. Valid: {list(EQ_BAND_PREFIXES)}")
    raise ValueError(f"Unknown Channel EQ band {band!r}. Valid: {list(EQ_BAND_PREFIXES)}")


# ---------------------------------------------------------------------------
# Pure-Python OSC 1.0 Codec
# ---------------------------------------------------------------------------

class OSCCodecError(ValueError):
    """Raised when an OSC packet is malformed or truncated."""


@dataclass(frozen=True)
class OSCMessage:
    address: str
    arguments: tuple[Any, ...] = ()

    @property
    def state_arguments(self) -> tuple[Any, ...]:
        """Normalize Logic's empty-slot placeholders ('--' / '-') to ''."""
        if not self.arguments or not isinstance(self.arguments[0], str):
            return self.arguments
        placeholder = _empty_placeholder(self.address)
        if placeholder is not None and self.arguments[0].strip() == placeholder:
            return ("",) + self.arguments[1:]
        return self.arguments


def _empty_placeholder(address: str) -> str | None:
    parts = [p for p in address.split("/") if p]
    if not parts:
        return None
    stem = parts[-1].rstrip("0123456789")
    if stem in ("insertname", "pluginname", "sendname"):
        return "--"
    if stem == "parname":
        return "-"
    return None


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + (b"\x00" * (4 - rem))


def _encode_osc_string(text: str) -> bytes:
    raw = text.encode("utf-8") + b"\x00"
    return _pad4(raw)


def _decode_osc_string(buf: bytes, offset: int) -> tuple[str, int]:
    nul = buf.find(b"\x00", offset)
    if nul < 0:
        raise OSCCodecError("Unterminated OSC string")
    text = buf[offset:nul].decode("utf-8", errors="replace")
    next_off = nul + 1
    rem = next_off % 4
    if rem:
        next_off += 4 - rem
    if next_off > len(buf):
        raise OSCCodecError("Truncated OSC string padding")
    return text, next_off


def encode_osc_message(address: str, arguments: list[Any] | tuple[Any, ...] = ()) -> bytes:
    """Encode a single OSC 1.0 message."""
    if not address.startswith("/"):
        raise OSCCodecError(f"OSC address must start with '/': {address!r}")
    tags = [","]
    payload = bytearray()
    for arg in arguments:
        if isinstance(arg, bool):
            tags.append("T" if arg else "F")
        elif arg is None:
            tags.append("N")
        elif isinstance(arg, int):
            tags.append("i")
            payload.extend(struct.pack(">i", arg))
        elif isinstance(arg, float):
            tags.append("f")
            payload.extend(struct.pack(">f", arg))
        elif isinstance(arg, str):
            tags.append("s")
            payload.extend(_encode_osc_string(arg))
        elif isinstance(arg, (bytes, bytearray)):
            b = bytes(arg)
            tags.append("b")
            payload.extend(struct.pack(">I", len(b)))
            payload.extend(_pad4(b))
        else:
            raise OSCCodecError(f"Unsupported OSC argument type: {type(arg).__name__}")
    return _encode_osc_string(address) + _encode_osc_string("".join(tags)) + bytes(payload)


def encode_osc_bundle(messages: list[OSCMessage], timetag: int = 1) -> bytes:
    """Encode an OSC 1.0 bundle containing one or more messages."""
    out = bytearray(b"#bundle\x00")
    out.extend(struct.pack(">Q", timetag))
    for msg in messages:
        encoded = encode_osc_message(msg.address, msg.arguments)
        out.extend(struct.pack(">I", len(encoded)))
        out.extend(encoded)
    return bytes(out)


def decode_osc_packet(data: bytes) -> list[OSCMessage]:
    """Decode an OSC 1.0 message or (possibly nested) bundle into messages."""
    if not data:
        raise OSCCodecError("Empty OSC packet")
    if data.startswith(b"#bundle\x00"):
        if len(data) < 16:
            raise OSCCodecError("Truncated OSC bundle header")
        offset = 16
        msgs: list[OSCMessage] = []
        while offset < len(data):
            if offset + 4 > len(data):
                raise OSCCodecError("Truncated OSC bundle element size")
            (size,) = struct.unpack(">I", data[offset : offset + 4])
            offset += 4
            if size == 0 or offset + size > len(data):
                raise OSCCodecError("Truncated OSC bundle element payload")
            msgs.extend(decode_osc_packet(data[offset : offset + size]))
            offset += size
        return msgs

    address, offset = _decode_osc_string(data, 0)
    if not address.startswith("/"):
        raise OSCCodecError(f"Invalid OSC address: {address!r}")
    if offset >= len(data):
        return [OSCMessage(address, ())]
    tags, offset = _decode_osc_string(data, offset)
    if not tags.startswith(","):
        raise OSCCodecError(f"Invalid OSC type tag string: {tags!r}")
    args: list[Any] = []
    for tag in tags[1:]:
        if tag == "i":
            if offset + 4 > len(data):
                raise OSCCodecError("Truncated int32 argument")
            (val,) = struct.unpack(">i", data[offset : offset + 4])
            offset += 4
            args.append(val)
        elif tag == "f":
            if offset + 4 > len(data):
                raise OSCCodecError("Truncated float32 argument")
            (val,) = struct.unpack(">f", data[offset : offset + 4])
            offset += 4
            args.append(val)
        elif tag == "s":
            val, offset = _decode_osc_string(data, offset)
            args.append(val)
        elif tag == "b":
            if offset + 4 > len(data):
                raise OSCCodecError("Truncated blob length")
            (blen,) = struct.unpack(">I", data[offset : offset + 4])
            offset += 4
            if offset + blen > len(data):
                raise OSCCodecError("Truncated blob payload")
            args.append(data[offset : offset + blen])
            offset += blen
            rem = blen % 4
            if rem:
                offset += 4 - rem
        elif tag == "T":
            args.append(True)
        elif tag == "F":
            args.append(False)
        elif tag == "N":
            args.append(None)
        elif tag == "I":
            args.append(1.0)
        else:
            raise OSCCodecError(f"Unsupported OSC type tag: {tag!r}")
    return [OSCMessage(address, tuple(args))]


# ---------------------------------------------------------------------------
# Echo Cache & Link Protocol
# ---------------------------------------------------------------------------

@dataclass
class OSCEcho:
    sequence: int
    arguments: tuple[Any, ...]
    received_at: float = field(default_factory=time.monotonic)

    @property
    def number(self) -> float | None:
        if not self.arguments:
            return None
        v = self.arguments[0]
        if isinstance(v, bool):
            return 1.0 if v else 0.0
        if isinstance(v, (int, float)):
            return float(v)
        return None

    @property
    def text(self) -> str | None:
        if not self.arguments:
            return None
        v = self.arguments[0]
        return v if isinstance(v, str) else None


class OSCLink(Protocol):
    def start(self) -> Any: ...
    def stop(self) -> None: ...
    def is_connected(self) -> bool: ...
    def send(self, address: str, arguments: list[Any] | tuple[Any, ...] = ()) -> bool: ...
    def sequence(self) -> int: ...
    def latest(self, address: str) -> OSCEcho | None: ...
    def wait_for_echo(self, address: str, after_seq: int, timeout_s: float = DEFAULT_ECHO_TIMEOUT_S) -> OSCEcho | None: ...
    def wait_quiet(self, after_seq: int, quiet_s: float = DEFAULT_QUIET_WINDOW_S, max_wait_s: float = DEFAULT_QUIET_MAX_S) -> int: ...
    def snapshot_cache(self) -> dict[str, OSCEcho]: ...


# ---------------------------------------------------------------------------
# Network & Bonjour helpers
# ---------------------------------------------------------------------------

def detect_lan_ipv4() -> str | None:
    """Return this Mac's non-loopback LAN IPv4 address, or None if unavailable."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return None


def _is_logic_running() -> bool:
    try:
        res = _log.subprocess_run(
            ["pgrep", "-f", "Logic Pro.app/Contents/MacOS/Logic Pro"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        return res.returncode == 0 and bool(res.stdout.strip())
    except Exception:
        return False


def _find_existing_advert_pids(service_name: str) -> list[tuple[int, str]]:
    try:
        res = _log.subprocess_run(["ps", "-ax", "-o", "pid=,command="], capture_output=True, text=True, timeout=2.0)
        if res.returncode != 0:
            return []
        hits: list[tuple[int, str]] = []
        needle = f"dns-sd -P {service_name}"
        for line in res.stdout.splitlines():
            if needle in line:
                parts = line.strip().split(None, 1)
                if parts and parts[0].isdigit():
                    hits.append((int(parts[0]), parts[1] if len(parts) > 1 else ""))
        return hits
    except Exception:
        return []


ADVERT_SUPERVISOR_SH = r"""
server=$PPID
/usr/bin/dns-sd "$@" &
advert=$!
trap 'kill $advert 2>/dev/null; exit 0' TERM INT HUP
while kill -0 "$advert" 2>/dev/null; do
  if ! kill -0 "$server" 2>/dev/null && ! pgrep -f "Logic Pro.app/Contents/MacOS/Logic Pro" >/dev/null 2>&1; then
    kill "$advert" 2>/dev/null
    exit 0
  fi
  sleep 2
done
"""


def _osc_config(config_dir: Path | None = None) -> dict[str, Any]:
    cfg = _read_config_file(config_dir)
    sc = cfg.get("silent_control") if isinstance(cfg.get("silent_control"), dict) else {}
    osc = cfg.get("osc") if isinstance(cfg.get("osc"), dict) else {}
    merged = {**sc, **osc}
    port = int(os.environ.get("LOGIC_MCP_OSC_PORT") or merged.get("osc_port") or merged.get("port") or DEFAULT_LOCAL_PORT)
    logic_port = int(os.environ.get("LOGIC_MCP_OSC_LOGIC_PORT") or merged.get("logic_port") or LOGIC_RECEIVE_PORT)
    service_name = str(os.environ.get("LOGIC_MCP_OSC_SERVICE_NAME") or merged.get("service_name") or DEFAULT_SERVICE_NAME)
    proxy_host = str(merged.get("proxy_host") or DEFAULT_PROXY_HOST)
    marker = (config_dir or CONFIG_DIR).expanduser() / ENABLE_MARKER_NAME
    enabled = bool(merged.get("osc_enabled", merged.get("enabled", False))) or marker.is_file()
    if os.environ.get("LOGIC_MCP_OSC_ENABLED", "").strip().lower() in ("1", "true", "yes"):
        enabled = True
    if os.environ.get("LOGIC_MCP_DISABLE_OSC", "").strip().lower() in ("1", "true", "yes"):
        enabled = False
    return {
        "enabled": enabled,
        "port": port,
        "logic_port": logic_port,
        "service_name": service_name,
        "proxy_host": proxy_host,
        "marker_path": str(marker),
    }


# ---------------------------------------------------------------------------
# Live UDP OSC Surface
# ---------------------------------------------------------------------------

class UDPOSCSurface:
    """Live UDP + Bonjour TouchOSC client for Logic Pro."""

    def __init__(
        self,
        *,
        port: int = DEFAULT_LOCAL_PORT,
        logic_port: int = LOGIC_RECEIVE_PORT,
        service_name: str = DEFAULT_SERVICE_NAME,
        proxy_host: str = DEFAULT_PROXY_HOST,
    ) -> None:
        self.port = int(port)
        self.logic_port = int(logic_port)
        self.service_name = service_name
        self.proxy_host = proxy_host
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._advert: subprocess.Popen[Any] | None = None
        self._host_ip: str | None = None
        self._cache: dict[str, OSCEcho] = {}
        self._seq = 0
        self._last_receive: float | None = None
        self._logic_addr: tuple[str, int] | None = None

    def start(self, *, advertise: bool = True) -> dict[str, Any]:
        with self._lock:
            if self._running:
                return {"started": True, "already_running": True, "port": self.port, "host_ip": self._host_ip}
            ip = detect_lan_ipv4()
            if not ip:
                raise RuntimeError("No non-loopback LAN IPv4 address available for TouchOSC Bonjour proxy")
            self._host_ip = ip
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("0.0.0.0", self.port))
                sock.settimeout(0.25)
            except OSError:
                sock.close()
                raise
            self._sock = sock
            self._logic_addr = (ip, self.logic_port)
            self._running = True
            self._thread = threading.Thread(target=self._recv_loop, name="logic-mcp-osc-recv", daemon=True)
            self._thread.start()

        advert_note = "not_started"
        if advertise:
            advert_note = self._ensure_bonjour_advert(ip)
        return {"started": True, "port": self.port, "host_ip": ip, "advert": advert_note}

    def _ensure_bonjour_advert(self, ip: str) -> str:
        existing = _find_existing_advert_pids(self.service_name)
        wanted_tail = f"{self.port} {self.proxy_host} {ip}"
        logic_running = _is_logic_running()
        if existing:
            if any(cmd.endswith(wanted_tail) for _, cmd in existing):
                return "adopted_existing"
            if logic_running:
                return "conflict_existing_advert_while_logic_running"
            for pid, _ in existing:
                try:
                    os.kill(pid, 15)
                except OSError:
                    pass
        proc = subprocess.Popen(
            [
                "/bin/sh",
                "-c",
                ADVERT_SUPERVISOR_SH,
                "lsm-osc-advert",
                "-P",
                self.service_name,
                DEFAULT_SERVICE_TYPE,
                "local",
                str(self.port),
                self.proxy_host,
                ip,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with self._lock:
            self._advert = proc
        return "started_supervised"

    def stop(self, *, stop_advert_if_logic_closed: bool = True) -> None:
        with self._lock:
            self._running = False
            sock = self._sock
            self._sock = None
            advert = self._advert
            self._advert = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if advert is not None and stop_advert_if_logic_closed and not _is_logic_running():
            try:
                advert.terminate()
            except OSError:
                pass

    def _recv_loop(self) -> None:
        while True:
            with self._lock:
                if not self._running or self._sock is None:
                    return
                sock = self._sock
            try:
                data, _addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                msgs = decode_osc_packet(data)
            except OSCCodecError:
                continue
            now = time.monotonic()
            with self._cond:
                for msg in msgs:
                    self._seq += 1
                    self._cache[msg.address] = OSCEcho(
                        sequence=self._seq,
                        arguments=msg.state_arguments,
                        received_at=now,
                    )
                if msgs:
                    self._last_receive = now
                    if _log.S.debug:
                        _log.debug_feedback("osc.receive", "osc", [[m.address, list(m.arguments)] for m in msgs[:10]])
                    self._cond.notify_all()

    def is_connected(self) -> bool:
        with self._lock:
            if not self._running or self._last_receive is None:
                return False
            return (time.monotonic() - self._last_receive) <= LIVE_WINDOW_S

    @_log.traced("osc", "osc.send", args=(0, 1), method=True)
    def send(self, address: str, arguments: list[Any] | tuple[Any, ...] = ()) -> bool:
        with self._lock:
            if not self._running or self._sock is None or self._logic_addr is None:
                return False
            sock = self._sock
            target = self._logic_addr
        try:
            pkt = encode_osc_message(address, arguments)
            sock.sendto(pkt, target)
            return True
        except (OSError, OSCCodecError):
            return False

    def sequence(self) -> int:
        with self._lock:
            return self._seq

    def latest(self, address: str) -> OSCEcho | None:
        with self._lock:
            return self._cache.get(address)

    @_log.traced("osc", "osc.wait_for_echo", args=(0,), method=True, none_timeout=True)
    def wait_for_echo(
        self,
        address: str,
        after_seq: int,
        timeout_s: float = DEFAULT_ECHO_TIMEOUT_S,
    ) -> OSCEcho | None:
        deadline = time.monotonic() + timeout_s
        with self._cond:
            while True:
                echo = self._cache.get(address)
                if echo is not None and echo.sequence > after_seq:
                    return echo
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return None
                self._cond.wait(timeout=min(rem, 0.05))

    def wait_quiet(
        self,
        after_seq: int,
        quiet_s: float = DEFAULT_QUIET_WINDOW_S,
        max_wait_s: float = DEFAULT_QUIET_MAX_S,
    ) -> int:
        """Wait until no new OSC messages arrive for quiet_s (handling split datagrams)."""
        start = time.monotonic()
        deadline = start + max_wait_s
        with self._cond:
            last_seq = max(after_seq, self._seq)
            last_change = time.monotonic()
            while True:
                now = time.monotonic()
                if self._seq != last_seq:
                    last_seq = self._seq
                    last_change = now
                if now >= deadline or (now - last_change) >= quiet_s:
                    return self._seq
                wait_for = min(quiet_s - (now - last_change), deadline - now, 0.05)
                if wait_for > 0:
                    self._cond.wait(timeout=wait_for)

    def snapshot_cache(self) -> dict[str, OSCEcho]:
        with self._lock:
            return dict(self._cache)

    def status_dict(self) -> dict[str, Any]:
        with self._lock:
            age = None if self._last_receive is None else round(time.monotonic() - self._last_receive, 2)
            healthy = bool(
                self._running
                and self._sock is not None
                and self._sock.fileno() >= 0
                and self._thread is not None
                and self._thread.is_alive()
            )
            return {
                "running": self._running,
                "healthy": healthy,
                "connected": self.is_connected(),
                "port": self.port,
                "logic_port": self.logic_port,
                "host_ip": self._host_ip,
                "service_name": self.service_name,
                "proxy_host": self.proxy_host,
                "received_messages": self._seq,
                "cached_addresses": len(self._cache),
                "last_receive_age_s": age,
            }


# ---------------------------------------------------------------------------
# Pure helpers: EQ addressing, display parsing, stepped grid
# ---------------------------------------------------------------------------

def eq_addresses(band: str, parameter: str) -> tuple[str, str] | None:
    """Return (control_addr, display_addr) on TouchOSC page 4 for a Channel EQ band."""
    try:
        canonical = canonical_eq_band(band)
    except ValueError:
        return None
    prefix = EQ_BAND_PREFIXES.get(canonical)
    ordinal = EQ_BAND_ORDINALS.get(canonical)
    if prefix is None or ordinal is None:
        return None
    p = parameter.strip().lower()
    if p in ("frequency", "freq", "frq", "hz"):
        return (f"/4/{prefix}frq", f"/4/{prefix}frqval")
    if p == "q":
        if prefix == "lo":
            return ("/4/lowq", "/4/loqval")
        return (f"/4/{prefix}q", f"/4/{prefix}qval")
    if p in ("gain", "db"):
        if not (2 <= ordinal <= 7):
            return None
        return (f"/4/gain/{ordinal - 1}", f"/4/{prefix}gainval")
    return None


def expected_landing(control_address: str, value: float) -> float:
    """Return the 0..1 value Logic is expected to echo back (accounting for stepped controls)."""
    clamped = max(0.0, min(1.0, float(value)))
    steps = STEPPED_CONTROLS.get(control_address)
    if steps:
        return round(clamped * steps) / steps
    return clamped


def insert_bypass_address(slot: int) -> str:
    """TouchOSC page 3 insert bypass address for 1-based slot 1..12."""
    if not (1 <= slot <= INSERT_SLOT_COUNT):
        raise ValueError(f"Insert slot must be 1..{INSERT_SLOT_COUNT}, got {slot}")
    return f"/3/insertbypass/{13 - slot}/1"


def insert_edit_address(slot: int) -> str:
    """TouchOSC page 3 insert focus address for 1-based slot 1..12."""
    if not (1 <= slot <= INSERT_SLOT_COUNT):
        raise ValueError(f"Insert slot must be 1..{INSERT_SLOT_COUNT}, got {slot}")
    return f"/3/mInsertEdit/{13 - slot}/1"


def parse_display_number(text: str | None) -> tuple[float | None, str]:
    """Parse a Logic display string like '-12.5 dB', '1.20 kHz', '-∞ dB', '350 Hz' -> (number, unit)."""
    if not text:
        return None, ""
    s = text.strip()
    if "-∞" in s or "-inf" in s.lower() or s.lower() == "off":
        return float("-inf"), "dB" if "db" in s.lower() else ""
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*(kHz|Hz|dB|ms|s|%|Q|:1)?", s, re.IGNORECASE)
    if not m:
        return None, ""
    val = float(m.group(1))
    unit = (m.group(2) or "").strip()
    if unit.lower() == "khz":
        val *= 1000.0
        unit = "Hz"
    elif unit.lower() == "hz":
        unit = "Hz"
    elif unit.lower() == "db":
        unit = "dB"
    return val, unit


def _norm_name(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lstrip("*")).lower()


# ---------------------------------------------------------------------------
# High-Level Echo-Proof TouchOSC Controller
# ---------------------------------------------------------------------------

class TouchOSCController:
    """High-level silent mixing operations over an OSCLink.

    Every operation verifies target identity from Logic's echoes before writing,
    restores any selection/focus/page moves it made, and returns a RouteResult.
    """

    def __init__(
        self,
        link: OSCLink,
        *,
        echo_timeout_s: float = DEFAULT_ECHO_TIMEOUT_S,
        quiet_window_s: float = DEFAULT_QUIET_WINDOW_S,
        quiet_max_s: float = DEFAULT_QUIET_MAX_S,
        page_wait_s: float = DEFAULT_PAGE_WAIT_S,
    ) -> None:
        self.link = link
        self.echo_timeout_s = echo_timeout_s
        self.quiet_window_s = quiet_window_s
        self.quiet_max_s = quiet_max_s
        self.page_wait_s = page_wait_s

    def _not_connected(self) -> RouteResult:
        return RouteResult(
            route="osc",
            status="not_applicable",
            sent=False,
            detail="TouchOSC surface is not connected",
        )

    def _press(self, address: str, wait_address: str) -> OSCEcho | None:
        seq = self.link.sequence()
        if not self.link.send(address, [1.0]):
            return None
        echo = self.link.wait_for_echo(wait_address, after_seq=seq, timeout_s=self.echo_timeout_s)
        self.link.wait_quiet(after_seq=seq, quiet_s=self.quiet_window_s, max_wait_s=self.quiet_max_s)
        return echo

    def _show_page(self, page: int, wait_address: str) -> OSCEcho | None:
        seq = self.link.sequence()
        if not self.link.send(f"/{page}", [1.0]):
            return None
        echo = self.link.wait_for_echo(wait_address, after_seq=seq, timeout_s=self.page_wait_s)
        if echo is not None:
            self.link.wait_quiet(after_seq=seq, quiet_s=self.quiet_window_s, max_wait_s=self.quiet_max_s)
        return echo

    def _latest_text(self, address: str) -> str | None:
        e = self.link.latest(address)
        if e is None or e.text is None:
            return None
        t = e.text.strip()
        return t if t else None

    def _latest_num(self, address: str) -> float | None:
        e = self.link.latest(address)
        return None if e is None else e.number

    def _walk_back(self, undo: list[tuple[str, str]]) -> None:
        for addr, wait_addr in reversed(undo):
            self._press(addr, wait_addr)

    def _ensure_selected_track(
        self,
        track_name: str,
        undo: list[tuple[str, str]],
        *,
        max_steps: int = 48,
    ) -> tuple[bool, str | None, str]:
        """Prove track_name is selected on page 3, stepping track+/track- if needed."""
        self._show_page(3, "/3/trackname")
        want = _norm_name(track_name)
        cur = self._latest_text("/3/trackname")
        if cur and _norm_name(cur) == want:
            return True, cur, "already_selected"

        for step_addr, inv_addr in (("/3/track+", "/3/track-"), ("/3/track-", "/3/track+")):
            local_steps: list[tuple[str, str]] = []
            seen_names: set[tuple[str | None, float | None]] = {(cur, self._latest_num("/3/track#"))}
            for _ in range(max_steps):
                prev_num = self._latest_num("/3/track#")
                prev_name = self._latest_text("/3/trackname")
                echo = self._press(step_addr, "/3/trackname")
                if echo is None:
                    break
                now_name = self._latest_text("/3/trackname")
                now_num = self._latest_num("/3/track#")
                if now_name == prev_name and now_num == prev_num:
                    break
                local_steps.append((inv_addr, "/3/trackname"))
                if now_name and _norm_name(now_name) == want:
                    undo.extend(local_steps)
                    return True, now_name, "stepped_to_track"
                key = (now_name, now_num)
                if key in seen_names:
                    break
                seen_names.add(key)
            self._walk_back(local_steps)
        return False, self._latest_text("/3/trackname"), f"Could not prove track {track_name!r} on TouchOSC surface"

    def _read_inserts_current_strip(self) -> list[dict[str, Any]]:
        inserts: list[dict[str, Any]] = []
        for slot in range(1, INSERT_SLOT_COUNT + 1):
            raw = self._latest_text(f"/3/insertname{slot}")
            if not raw:
                continue
            bypassed = raw.startswith("*")
            name = raw.lstrip("*").strip()
            if not name:
                continue
            inserts.append({"slot": slot, "name": name, "bypassed": bypassed})
        return inserts

    def _resolve_insert(self, slot_or_name: int | str) -> dict[str, Any] | None:
        inserts = self._read_inserts_current_strip()
        if isinstance(slot_or_name, int) or (isinstance(slot_or_name, str) and slot_or_name.strip().isdigit()):
            want_slot = int(slot_or_name)
            return next((ins for ins in inserts if ins["slot"] == want_slot), None)
        q = _norm_name(str(slot_or_name))
        exact = [ins for ins in inserts if _norm_name(ins["name"]) == q]
        if len(exact) == 1:
            return exact[0]
        partial = [ins for ins in inserts if q in _norm_name(ins["name"])]
        if len(partial) == 1:
            return partial[0]
        return None

    def _focus_insert(self, slot: int, expected_name: str, undo: list[tuple[str, str]]) -> bool:
        prev_plugin = self._latest_text("/3/pluginname")
        addr = insert_edit_address(slot)
        self._press(addr, "/3/pluginname")
        focused = self._latest_text("/3/pluginname")
        if focused is None:
            return False
        want = _norm_name(expected_name)
        got = _norm_name(focused)
        if not (got == want or want in got or got in want):
            return False
        if prev_plugin and _norm_name(prev_plugin) != got:
            for ins in self._read_inserts_current_strip():
                if _norm_name(ins["name"]) == _norm_name(prev_plugin):
                    undo.append((insert_edit_address(ins["slot"]), "/3/pluginname"))
                    break
        return True

    def _goto_page_one(self, undo: list[tuple[str, str]]) -> None:
        for _ in range(PARAMETER_PAGE_LIMIT):
            cur = self._latest_num("/3/page#")
            if cur is None or cur <= 1.0:
                break
            if self._press("/3/page-", "/3/page#") is None:
                break
            undo.append(("/3/page+", "/3/page#"))

    def _write_control_with_echo(
        self,
        control_addr: str,
        value: float,
        display_addr: str | None = None,
        *,
        exact: bool = False,
    ) -> tuple[bool, float | None, str | None, str]:
        """Send a 0..1 float to control_addr and prove Logic echoed it back.

        Logic does not echo when a control is sent its current (quantized) value;
        if the cached value already matches target within tolerance, accept it.
        """
        from .exact_values import raw_equal
        target = expected_landing(control_addr, value)
        cur = self._latest_num(control_addr)
        if cur is not None and (raw_equal(cur, target, float32=True) if exact else abs(cur - target) <= CONTROL_ECHO_TOLERANCE):
            disp = self._latest_text(display_addr) if display_addr else None
            if display_addr is None or disp is not None:
                return True, cur, disp, "already_at_target"
        seq = self.link.sequence()
        if not self.link.send(control_addr, [float(target)]):
            return False, None, None, "UDP send failed"
        echo = self.link.wait_for_echo(control_addr, after_seq=seq, timeout_s=self.echo_timeout_s)
        self.link.wait_quiet(after_seq=seq, quiet_s=self.quiet_window_s, max_wait_s=self.quiet_max_s)
        disp = self._latest_text(display_addr) if display_addr else None
        if echo is None or echo.number is None:
            cur_after = self._latest_num(control_addr)
            if cur_after is not None and (raw_equal(cur_after, target, float32=True) if exact else abs(cur_after - target) <= CONTROL_ECHO_TOLERANCE):
                return True, cur_after, disp, "no_change_echo_matches"
            return False, None, disp, f"No echo received on {control_addr}"
        echoed = echo.number
        if ((not raw_equal(echoed, target, float32=True)) if exact else abs(echoed - target) > CONTROL_ECHO_TOLERANCE):
            return False, echoed, disp, f"Echo conflict on {control_addr}: sent {target:.4f}, echoed {echoed:.4f}"
        return True, echoed, disp, "echo_confirmed"

    def _solve_display_value(
        self,
        control_addr: str,
        display_addr: str,
        target_display: str | float,
        *,
        tolerance_ratio: float = 0.02,
        max_iters: int = 12,
        exact: bool = False,
    ) -> tuple[bool, float | None, str | None, str]:
        """Solve 0..1 on control_addr until display_addr matches target_display."""
        target_str = str(target_display).strip()
        target_num, target_unit = parse_display_number(target_str)
        if target_num is not None and math.isinf(target_num) and target_num < 0:
            return self._write_control_with_echo(control_addr, 0.0, display_addr)
        if target_num is None:
            return False, None, self._latest_text(display_addr), f"Non-numeric display target {target_str!r}"

        from .exact_values import display_equal, parse as parse_exact

        def number(d):
            return parse_exact(d)[0] if exact else parse_display_number(d)[0]

        def same(d):
            if exact:
                return display_equal(target_str, d)
            n, _ = parse_display_number(d)
            return n is not None and abs(n - target_num) <= tol

        if exact:
            target_num, target_unit = parse_exact(target_str)
            max_iters = max(max_iters, 32)
        tol = 0.0 if exact else max(0.15 if target_unit == "dB" else 0.05, abs(target_num) * tolerance_ratio)
        cur_disp = self._latest_text(display_addr)
        cur_num_init = number(cur_disp)
        if same(cur_disp):
            return True, self._latest_num(control_addr), cur_disp, "already_at_display"

        def _check_transport_stopped(stop_if_playing: bool = False) -> None:
            try:
                from .plugins import _get_logic_app
                from .preconditions import assert_transport_not_playing, ensure_transport_stopped_or_raise
                _, _app = _get_logic_app(activate=False)
            except Exception:
                return
            if stop_if_playing:
                ensure_transport_stopped_or_raise(_app)
            else:
                assert_transport_not_playing(_app)

        _check_transport_stopped(stop_if_playing=True)
        lo, hi = 0.0, 1.0
        # Probe hi=1.0 first: Logic's TouchOSC surface drops 0.0 as the first write on an untouched EQ gain control.
        ok_hi, _, disp_hi, detail_hi = self._write_control_with_echo(control_addr, hi, display_addr)
        if not ok_hi:
            return False, None, disp_hi, detail_hi
        num_hi = number(disp_hi)
        if exact and same(disp_hi):
            return True, self._latest_num(control_addr), disp_hi, "display_confirmed"

        ok_lo, _, disp_lo, detail_lo = self._write_control_with_echo(control_addr, lo, display_addr)
        if not ok_lo:
            lo = 0.01
            ok_lo, _, disp_lo, detail_lo = self._write_control_with_echo(control_addr, lo, display_addr)
            if not ok_lo:
                return False, None, disp_lo, detail_lo
        num_lo = number(disp_lo)
        if exact and same(disp_lo):
            return True, self._latest_num(control_addr), disp_lo, "display_confirmed"

        if num_lo is None or num_hi is None:
            return False, None, disp_hi, "Could not parse echoed display numbers"

        increasing = num_hi >= num_lo
        best_val: float | None = None
        best_disp: str | None = None
        best_err = float("inf")

        for it in range(max_iters):
            _check_transport_stopped(stop_if_playing=False)
            if it % 2 == 0 and num_hi != num_lo:
                frac = (target_num - num_lo) / (num_hi - num_lo)
                frac = max(0.05, min(0.95, frac))
                mid = lo + frac * (hi - lo)
            else:
                mid = (lo + hi) * 0.5
            ok, echoed, disp, detail = self._write_control_with_echo(control_addr, mid, display_addr)
            if not ok:
                return False, echoed, disp, detail
            cur_num = number(disp)
            if cur_num is None:
                return False, echoed, disp, f"Unparseable display {disp!r}"
            err = abs(cur_num - target_num)
            if err < best_err:
                best_err = err
                best_val = echoed
                best_disp = disp
            if same(disp):
                return True, echoed, disp, "display_confirmed"
            if (cur_num < target_num) == increasing:
                lo = mid
                num_lo = cur_num
            else:
                hi = mid
                num_hi = cur_num

        final_ok = (display_equal(target_str, best_disp) if exact else best_err <= tol * 2.0)
        return final_ok, best_val, best_disp, (
            "display_converged" if final_ok else f"Did not converge to {target_str!r} (got {best_disp!r})"
        )

    def _solve_display_value_exact(
        self,
        control_addr: str,
        display_addr: str,
        target_display: str | float,
        *,
        steps: int = 1050,
        max_iters: int = 16,
    ) -> tuple[bool, float | None, str | None, str]:
        """Land display_addr exactly on target_display over Logic's stepped 0..1 control.

        Channel EQ controls are quantized by Logic to 1/steps (1050). Each step has its own
        displayed value, so the solver searches integer steps and succeeds only when the
        displayed number equals the requested number exactly. No tolerance is applied.
        If the requested value is not one of Logic's steps, returns False with the two
        neighbouring reachable displays.
        """
        target_str = str(target_display).strip()
        target_num, target_unit = parse_display_number(target_str)
        if target_num is None:
            return False, None, self._latest_text(display_addr), f"Non-numeric display target {target_str!r}"

        def read() -> tuple[float | None, str | None, int | None]:
            disp = self._latest_text(display_addr)
            num, _ = parse_display_number(disp)
            ctrl = self._latest_num(control_addr)
            raw = int(round(ctrl * steps)) if ctrl is not None else None
            return num, disp, raw

        def _check_exact_transport() -> None:
            try:
                from .plugins import _get_logic_app
                from .preconditions import assert_transport_not_playing
                _, _app = _get_logic_app(activate=False)
            except Exception:
                return
            assert_transport_not_playing(_app)

        try:
            from .plugins import _get_logic_app
            from .preconditions import ensure_transport_stopped_or_raise
            _, _app0 = _get_logic_app(activate=False)
            ensure_transport_stopped_or_raise(_app0)
        except RuntimeError:
            raise
        except Exception:
            pass

        def send_step(raw: int) -> tuple[float | None, str | None, int | None]:
            _check_exact_transport()
            raw = max(0, min(steps, int(raw)))
            seq = self.link.sequence()
            self.link.send(control_addr, [raw / float(steps)])
            self.link.wait_for_echo(control_addr, after_seq=seq, timeout_s=self.echo_timeout_s)
            self.link.wait_quiet(after_seq=seq, quiet_s=self.quiet_window_s, max_wait_s=self.quiet_max_s)
            num, disp, got = read()
            return num, disp, (got if got is not None else raw)

        def same(num: float | None) -> bool:
            if num is None:
                return False
            if math.isinf(target_num) or math.isinf(num):
                return num == target_num
            return abs(num - target_num) < 1e-6

        cur_num, cur_disp, cur_raw = read()
        if same(cur_num):
            return True, self._latest_num(control_addr), cur_disp, "already_at_display_exact"
        if cur_raw is None:
            return False, None, cur_disp, "Current control value unknown; cannot search exactly"

        seen: dict[int, float | None] = {cur_raw: cur_num}
        # Probe direction and local slope with one neighbouring step.
        probe = cur_raw + 1 if cur_raw < steps else cur_raw - 1
        p_num, p_disp, p_raw = send_step(probe)
        seen[p_raw] = p_num
        if same(p_num):
            return True, self._latest_num(control_addr), p_disp, "display_exact"
        if p_num is None or cur_num is None:
            return False, self._latest_num(control_addr), p_disp, f"Unparseable display {p_disp!r}"
        increasing = (p_num - cur_num) * (p_raw - cur_raw) > 0
        slope = abs(p_num - cur_num) / max(1, abs(p_raw - cur_raw))

        last_raw, last_num, last_disp = p_raw, p_num, p_disp
        for _ in range(max_iters):
            if slope <= 0:
                break
            delta = (target_num - last_num) / slope
            if not increasing:
                delta = -delta
            step_move = int(round(delta))
            if step_move == 0:
                step_move = 1 if ((target_num > last_num) == increasing) else -1
            nxt = max(0, min(steps, last_raw + step_move))
            if nxt in seen:
                # Already probed; move one step toward target if possible.
                direction = 1 if ((target_num > last_num) == increasing) else -1
                nxt = last_raw + direction
                if nxt in seen or nxt < 0 or nxt > steps:
                    break
            n_num, n_disp, n_raw = send_step(nxt)
            seen[n_raw] = n_num
            if same(n_num):
                return True, self._latest_num(control_addr), n_disp, "display_exact"
            if n_num is None:
                return False, self._latest_num(control_addr), n_disp, f"Unparseable display {n_disp!r}"
            if n_raw != last_raw and n_num != last_num:
                slope = abs(n_num - last_num) / abs(n_raw - last_raw)
            last_raw, last_num, last_disp = n_raw, n_num, n_disp
            if n_raw in (0, steps) and ((target_num > n_num) == increasing):
                break

        # Check neighbours of the closest probed step for an exact hit before declaring unreachable.
        numeric = {r: n for r, n in seen.items() if n is not None}
        if numeric:
            closest = min(numeric, key=lambda r: abs(numeric[r] - target_num))
            for cand in (closest - 1, closest + 1):
                if 0 <= cand <= steps and cand not in seen:
                    c_num, c_disp, c_raw = send_step(cand)
                    seen[c_raw] = c_num
                    if same(c_num):
                        return True, self._latest_num(control_addr), c_disp, "display_exact"
        numeric = {r: n for r, n in seen.items() if n is not None}
        below = [(r, n) for r, n in numeric.items() if n < target_num]
        above = [(r, n) for r, n in numeric.items() if n > target_num]
        lo_n = max(below, key=lambda t: t[1])[1] if below else None
        hi_n = min(above, key=lambda t: t[1])[1] if above else None
        # Unreachable: restore the value that was there before this search.
        if cur_raw is not None:
            _, end_disp, _ = send_step(cur_raw)
        else:
            end_disp = self._latest_text(display_addr)
        return False, self._latest_num(control_addr), end_disp, (
            f"Requested {target_str!r} is not an exact Logic step; neighbouring reachable values: {lo_n} and {hi_n} (restored {end_disp!r})"
        )

    # -- Public silent operations --

    def select_track(self, track_name: str) -> RouteResult:
        if not self.link.is_connected():
            return self._not_connected()
        undo: list[tuple[str, str]] = []
        ok, matched, detail = self._ensure_selected_track(track_name, undo)
        if not ok:
            self._walk_back(undo)
            return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
        return RouteResult(
            route="osc",
            status="confirmed",
            sent=bool(undo),
            data={
                "track": matched,
                "track_number": self._latest_num("/3/track#"),
                "verified": True,
            },
            detail=detail,
        )

    def list_inserts(self, track_name: str) -> RouteResult:
        if not self.link.is_connected():
            return self._not_connected()
        undo: list[tuple[str, str]] = []
        try:
            ok, matched, detail = self._ensure_selected_track(track_name, undo)
            if not ok:
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
            inserts = self._read_inserts_current_strip()
            return RouteResult(
                route="osc",
                status="confirmed",
                sent=False,
                data={"track": matched, "plugin_count": len(inserts), "plugins": inserts},
            )
        finally:
            self._walk_back(undo)

    def toggle_plugin_bypass(
        self,
        track_name: str,
        slot_or_name: int | str,
        bypassed: bool | None = None,
    ) -> RouteResult:
        if track_name.strip().lower() == "master":
            raise ValueError("Master is strictly read-only")
        if not self.link.is_connected():
            return self._not_connected()
        undo: list[tuple[str, str]] = []
        try:
            ok, matched, detail = self._ensure_selected_track(track_name, undo)
            if not ok:
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
            ins = self._resolve_insert(slot_or_name)
            if ins is None:
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Insert {slot_or_name!r} not proved on {matched!r}",
                )
            slot = ins["slot"]
            before = bool(ins["bypassed"])
            want = (not before) if bypassed is None else bool(bypassed)
            if before == want:
                return RouteResult(
                    route="osc",
                    status="confirmed",
                    sent=False,
                    data={
                        "track": matched,
                        "slot": slot,
                        "plugin_name": ins["name"],
                        "before_bypassed": before,
                        "after_bypassed": before,
                        "other_slots_changed": [],
                        "verified": True,
                    },
                    detail="already_in_requested_state",
                )

            before_chain = {s["slot"]: s["bypassed"] for s in self._read_inserts_current_strip()}
            addr = insert_bypass_address(slot)
            seq = self.link.sequence()
            if not self.link.send(addr, [1.0]):
                return RouteResult(route="osc", status="failed", sent=False, detail="UDP send failed")
            self.link.wait_for_echo(f"/3/insertname{slot}", after_seq=seq, timeout_s=self.echo_timeout_s)
            self.link.wait_quiet(after_seq=seq, quiet_s=self.quiet_window_s, max_wait_s=self.quiet_max_s)

            after_inserts = self._read_inserts_current_strip()
            after_chain = {s["slot"]: s["bypassed"] for s in after_inserts}
            after = after_chain.get(slot)
            other_changed = [
                {"slot": sl, "before": before_chain[sl], "after": after_chain.get(sl)}
                for sl in before_chain
                if sl != slot and after_chain.get(sl) != before_chain[sl]
            ]
            verified = (after == want) and (len(other_changed) == 0)
            return RouteResult(
                route="osc",
                status="confirmed" if verified else "unverified",
                sent=True,
                data={
                    "track": matched,
                    "slot": slot,
                    "plugin_name": ins["name"],
                    "before_bypassed": before,
                    "after_bypassed": after,
                    "other_slots_changed": other_changed,
                    "verified": verified,
                },
                detail="echo_confirmed" if verified else "bypass_echo_mismatch",
            )
        finally:
            self._walk_back(undo)

    def get_plugin_params(self, track_name: str, slot_or_name: int | str) -> RouteResult:
        if not self.link.is_connected():
            return self._not_connected()
        undo: list[tuple[str, str]] = []
        try:
            ok, matched, detail = self._ensure_selected_track(track_name, undo)
            if not ok:
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
            ins = self._resolve_insert(slot_or_name)
            if ins is None:
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Insert {slot_or_name!r} not proved on {matched!r}",
                )
            if not self._focus_insert(ins["slot"], ins["name"], undo):
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Could not prove plugin focus for {ins['name']!r}",
                )
            self._goto_page_one(undo)
            params: list[dict[str, Any]] = []
            seen_pages: set[int] = set()
            for page_idx in range(1, PARAMETER_PAGE_LIMIT + 1):
                cur_page = int(self._latest_num("/3/page#") or page_idx)
                if cur_page in seen_pages:
                    break
                seen_pages.add(cur_page)
                page_had_param = False
                for slot in range(1, PARAMETER_SLOT_COUNT + 1):
                    pname = self._latest_text(f"/3/parname{slot}")
                    if not pname:
                        continue
                    page_had_param = True
                    params.append(
                        {
                            "name": pname,
                            "page": cur_page,
                            "slot": slot,
                            "role": "OSCControl",
                            "value": self._latest_num(f"/3/par{slot}"),
                            "value_description": self._latest_text(f"/3/value{slot}"),
                            "min": 0.0,
                            "max": 1.0,
                        }
                    )
                if not page_had_param:
                    break
                prev_page = self._latest_num("/3/page#")
                if self._press("/3/page+", "/3/page#") is None:
                    break
                new_page = self._latest_num("/3/page#")
                if new_page == prev_page:
                    break
                undo.append(("/3/page-", "/3/page#"))

            if not params:
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail="No parameters echoed on TouchOSC surface",
                )
            return RouteResult(
                route="osc",
                status="confirmed",
                sent=False,
                data={
                    "track": matched,
                    "slot": ins["slot"],
                    "plugin_name": self._latest_text("/3/pluginname") or ins["name"],
                    "view": "TouchOSC",
                    "bypassed": ins["bypassed"],
                    "param_count": len(params),
                    "params": params,
                },
            )
        finally:
            self._walk_back(undo)

    def set_plugin_param(
        self,
        track_name: str,
        slot_or_name: int | str,
        param_name: str,
        value: float | str | bool | None = None,
        value_display: str | float | None = None,
    ) -> RouteResult:
        if track_name.strip().lower() == "master":
            raise ValueError("Master is strictly read-only")
        if not self.link.is_connected():
            return self._not_connected()
        undo: list[tuple[str, str]] = []
        try:
            ok, matched, detail = self._ensure_selected_track(track_name, undo)
            if not ok:
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
            ins = self._resolve_insert(slot_or_name)
            if ins is None:
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Insert {slot_or_name!r} not proved on {matched!r}",
                )
            if not self._focus_insert(ins["slot"], ins["name"], undo):
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Could not prove plugin focus for {ins['name']!r}",
                )
            self._goto_page_one(undo)

            q = _norm_name(param_name)
            found: tuple[int, str] | None = None
            seen_pages: set[int] = set()
            for page_idx in range(1, PARAMETER_PAGE_LIMIT + 1):
                cur_page = int(self._latest_num("/3/page#") or page_idx)
                if cur_page in seen_pages:
                    break
                seen_pages.add(cur_page)
                partial: tuple[int, str] | None = None
                for slot in range(1, PARAMETER_SLOT_COUNT + 1):
                    pname = self._latest_text(f"/3/parname{slot}")
                    if not pname:
                        continue
                    pn = _norm_name(pname)
                    if pn == q:
                        found = (slot, pname)
                        break
                    if partial is None and q in pn:
                        partial = (slot, pname)
                if found is None and partial is not None:
                    found = partial
                if found is not None:
                    break
                prev_page = self._latest_num("/3/page#")
                if self._press("/3/page+", "/3/page#") is None:
                    break
                if self._latest_num("/3/page#") == prev_page:
                    break
                undo.append(("/3/page-", "/3/page#"))

            if found is None:
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Parameter {param_name!r} not found across TouchOSC pages",
                )

            slot, matched_pname = found
            ctrl_addr = f"/3/par{slot}"
            disp_addr = f"/3/value{slot}"
            before = {
                "value": self._latest_num(ctrl_addr),
                "value_description": self._latest_text(disp_addr),
            }

            if value_display is not None:
                confirmed, echoed, disp, write_detail = self._solve_display_value(
                    ctrl_addr, disp_addr, value_display, exact=True
                )
            else:
                if isinstance(value, bool):
                    num = 1.0 if value else 0.0
                else:
                    try:
                        num = float(value)  # type: ignore[arg-type]
                    except (TypeError, ValueError):
                        return RouteResult(
                            route="osc",
                            status="not_applicable",
                            sent=False,
                            detail=f"OSC control requires numeric 0..1 or value_display, got {value!r}",
                        )
                if not (0.0 <= num <= 1.0):
                    return RouteResult(
                        route="osc",
                        status="not_applicable",
                        sent=False,
                        detail=f"OSC control value must be in 0..1 (got {num}); falling back to AX",
                    )
                confirmed, echoed, disp, write_detail = self._write_control_with_echo(
                    ctrl_addr, num, disp_addr, exact=True
                )

            return RouteResult(
                route="osc",
                status="confirmed" if confirmed else "unverified",
                sent=True,
                data={
                    "track": matched,
                    "slot": ins["slot"],
                    "plugin_name": self._latest_text("/3/pluginname") or ins["name"],
                    "param": matched_pname,
                    "before": before,
                    "after": {"value": echoed, "value_description": disp},
                    "verified": confirmed,
                },
                detail=write_detail,
            )
        finally:
            self._walk_back(undo)

    def get_channel_eq_band(self, track_name: str, band: str) -> RouteResult:
        with ensure_preconditions(Preconditions(transport_stopped=True, dismiss_blocking_ui=True, preserve_windows=False)):
            return self._get_channel_eq_band_impl(track_name, band)

    def _get_channel_eq_band_impl(self, track_name: str, band: str) -> RouteResult:
        if not self.link.is_connected():
            return self._not_connected()
        canonical = canonical_eq_band(band)
        undo: list[tuple[str, str]] = []
        try:
            ok, matched, detail = self._ensure_selected_track(track_name, undo)
            if not ok:
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
            self._show_page(4, "/4/trackname")
            p4_track = self._latest_text("/4/trackname")
            if p4_track and _norm_name(p4_track) != _norm_name(matched):
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Page 4 track mismatch: {p4_track!r} != {matched!r}",
                )
            readings: dict[str, Any] = {}
            for param in ("Frequency", "Q", "Gain"):
                pair = eq_addresses(canonical, param)
                if pair is None:
                    continue
                ctrl, disp = pair
                readings[param.lower()] = {
                    "control": self._latest_num(ctrl),
                    "display": self._latest_text(disp),
                }
            return RouteResult(
                route="osc",
                status="confirmed",
                sent=False,
                data={"track": matched, "band": canonical, "parameters": readings},
            )
        finally:
            self._walk_back(undo)

    def set_channel_eq_band(
        self,
        track_name: str,
        band: str,
        parameter: str,
        value: float | None = None,
        value_display: str | float | None = None,
    ) -> RouteResult:
        with ensure_preconditions(Preconditions(transport_stopped=True, dismiss_blocking_ui=True, preserve_windows=False)):
            return self._set_channel_eq_band_impl(track_name, band, parameter, value=value, value_display=value_display)

    def _set_channel_eq_band_impl(
        self,
        track_name: str,
        band: str,
        parameter: str,
        value: float | None = None,
        value_display: str | float | None = None,
    ) -> RouteResult:
        if track_name.strip().lower() == "master":
            raise ValueError("Master is strictly read-only")
        if not self.link.is_connected():
            return self._not_connected()
        pair = eq_addresses(band, parameter)
        if pair is None:
            raise ValueError(f"Unsupported Channel EQ band/parameter: {band!r} / {parameter!r}")
        ctrl_addr, disp_addr = pair
        undo: list[tuple[str, str]] = []
        try:
            ok, matched, detail = self._ensure_selected_track(track_name, undo)
            if not ok:
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
            self._show_page(4, "/4/trackname")
            p4_track = self._latest_text("/4/trackname")
            if p4_track and _norm_name(p4_track) != _norm_name(matched):
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Page 4 track mismatch: {p4_track!r} != {matched!r}",
                )
            before = {
                "control": self._latest_num(ctrl_addr),
                "display": self._latest_text(disp_addr),
            }
            if value_display is not None:
                pkey = str(parameter or "").strip().lower()
                band_c = canonical_eq_band(band)
                if pkey in ("gain", "db"):
                    eq_steps = 480
                elif pkey == "q":
                    eq_steps = 52 if band_c in ("Low Shelf", "High Shelf") else 127
                else:
                    eq_steps = 1050
                confirmed, echoed, disp, write_detail = self._solve_display_value_exact(
                    ctrl_addr, disp_addr, value_display, steps=eq_steps
                )
            elif value is not None:
                confirmed, echoed, disp, write_detail = self._write_control_with_echo(
                    ctrl_addr, float(value), disp_addr
                )
            else:
                raise ValueError("Pass either value (0..1) or value_display")

            return RouteResult(
                route="osc",
                status="confirmed" if confirmed else "unverified",
                sent=True,
                data={
                    "track": matched,
                    "band": canonical_eq_band(band),
                    "parameter": parameter,
                    "control_address": ctrl_addr,
                    "before": before,
                    "after": {"control": echoed, "display": disp},
                    "verified": confirmed,
                },
                detail=write_detail,
            )
        finally:
            self._walk_back(undo)

    def list_sends(self, track_name: str) -> RouteResult:
        if not self.link.is_connected():
            return self._not_connected()
        undo: list[tuple[str, str]] = []
        try:
            ok, matched, detail = self._ensure_selected_track(track_name, undo)
            if not ok:
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
            sends: list[dict[str, Any]] = []
            for idx in range(1, SEND_SLOT_COUNT + 1):
                name = self._latest_text(f"/3/sendname{idx}")
                if not name:
                    continue
                disp = self._latest_text(f"/3/sendval{idx}")
                db_val, _ = parse_display_number(disp)
                sends.append(
                    {
                        "index": idx,
                        "bus": name,
                        "level_db": None if (db_val is None or math.isinf(db_val)) else round(db_val, 1),
                        "level_display": disp,
                        "raw_value": self._latest_num(f"/3/sendlevel{idx}"),
                    }
                )
            return RouteResult(
                route="osc",
                status="confirmed",
                sent=False,
                data={"track": matched, "send_count": len(sends), "sends": sends},
            )
        finally:
            self._walk_back(undo)

    def set_send_level(self, track_name: str, send_index_or_bus: int | str, db: float) -> RouteResult:
        if track_name.strip().lower() == "master":
            raise ValueError("Master is strictly read-only")
        if not self.link.is_connected():
            return self._not_connected()
        undo: list[tuple[str, str]] = []
        try:
            ok, matched, detail = self._ensure_selected_track(track_name, undo)
            if not ok:
                return RouteResult(route="osc", status="not_applicable", sent=False, detail=detail)
            sends = []
            for idx in range(1, SEND_SLOT_COUNT + 1):
                name = self._latest_text(f"/3/sendname{idx}")
                if name:
                    sends.append((idx, name))
            target_idx: int | None = None
            target_bus: str | None = None
            if isinstance(send_index_or_bus, int) or (
                isinstance(send_index_or_bus, str) and send_index_or_bus.strip().isdigit()
            ):
                want_idx = int(send_index_or_bus)
                for idx, name in sends:
                    if idx == want_idx:
                        target_idx, target_bus = idx, name
                        break
            else:
                q = _norm_name(str(send_index_or_bus))
                for idx, name in sends:
                    if _norm_name(name) == q or q in _norm_name(name):
                        target_idx, target_bus = idx, name
                        break
            if target_idx is None:
                return RouteResult(
                    route="osc",
                    status="not_applicable",
                    sent=False,
                    detail=f"Send {send_index_or_bus!r} not proved on TouchOSC strip {matched!r}",
                )

            ctrl_addr = f"/3/sendlevel{target_idx}"
            disp_addr = f"/3/sendval{target_idx}"
            before_disp = self._latest_text(disp_addr)
            before_db, _ = parse_display_number(before_disp)
            target_disp = "-∞ dB" if (math.isinf(db) and db < 0) else f"{db:.1f} dB"
            confirmed, echoed, after_disp, write_detail = self._solve_display_value(
                ctrl_addr, disp_addr, target_disp
            )
            after_db, _ = parse_display_number(after_disp)
            return RouteResult(
                route="osc",
                status="confirmed" if confirmed else "unverified",
                sent=True,
                data={
                    "track": matched,
                    "bus": target_bus,
                    "send_index": target_idx,
                    "requested_db": db,
                    "before_db": None if (before_db is None or math.isinf(before_db)) else round(before_db, 1),
                    "before_display": before_disp,
                    "after_db": None if (after_db is None or math.isinf(after_db)) else round(after_db, 1),
                    "after_display": after_disp,
                    "after_control": echoed,
                    "verified": confirmed,
                    "method": "osc_sendlevel",
                },
                detail=write_detail,
            )
        finally:
            self._walk_back(undo)

    def echo_snapshot(self, *, max_age_s: float = LIVE_WINDOW_S) -> dict[str, Any]:
        now = time.monotonic()
        cache = self.link.snapshot_cache()
        keys = [
            "/1/bar", "/1/time", "/1/play", "/1/record", "/1/cycle", "/1/click",
            "/3/trackname", "/3/track#", "/3/trkvolval", "/3/trkpanval",
            "/3/pluginname", "/3/page#",
        ]
        snap: dict[str, Any] = {}
        for k in keys:
            e = cache.get(k)
            if e is None:
                continue
            age = round(now - e.received_at, 2)
            val = e.text if e.text is not None else e.number
            snap[k] = {"value": val, "age_s": age, "stale": age > max_age_s}
        return snap


# ---------------------------------------------------------------------------
# Runtime singleton & Setup / Status / Teardown MCP tools
# ---------------------------------------------------------------------------



class DaemonOSCSurfaceProxy:
    """IPC client proxy talking to the persistent UDPOSCSurface hosted in mcu_daemon."""

    @staticmethod
    def _deser_echo(d: dict[str, Any] | None) -> OSCEcho | None:
        if not d:
            return None
        return OSCEcho(
            sequence=int(d.get("sequence", 0)),
            arguments=tuple(d.get("arguments") or ()),
            received_at=float(d.get("received_at", 0.0)),
        )

    def start(self, *, advertise: bool = True) -> dict[str, Any]:
        from .mcu_daemon import daemon_rpc, ensure_daemon_running
        ensure_daemon_running()
        resp = daemon_rpc({"cmd": "osc_start", "advertise": advertise})
        return dict(resp.get("status") or {})

    def stop(self, *, stop_advert_if_logic_closed: bool = True) -> None:
        # Client disconnect is a clean no-op: never drop Logic's side or withdraw Bonjour advert.
        return None

    def status_dict(self) -> dict[str, Any]:
        from .mcu_daemon import daemon_rpc, daemon_status
        if not daemon_status().get("running"):
            return {"running": False, "connected": False, "hosted_in_daemon": True}
        resp = daemon_rpc({"cmd": "osc_status"})
        return dict(resp.get("status") or {"running": False, "connected": False})

    def is_connected(self) -> bool:
        st = self.status_dict()
        return bool(st.get("connected") or st.get("running"))

    def send(self, address: str, arguments: list[Any] | tuple[Any, ...] = ()) -> bool:
        from .mcu_daemon import daemon_rpc
        resp = daemon_rpc({"cmd": "osc_send", "address": address, "arguments": list(arguments)})
        return bool(resp.get("sent"))

    def sequence(self) -> int:
        from .mcu_daemon import daemon_rpc
        return int(daemon_rpc({"cmd": "osc_sequence"}).get("sequence", 0))

    def latest(self, address: str) -> OSCEcho | None:
        from .mcu_daemon import daemon_rpc
        return self._deser_echo(daemon_rpc({"cmd": "osc_latest", "address": address}).get("echo"))

    def wait_for_echo(self, address: str, after_seq: int, timeout_s: float = DEFAULT_ECHO_TIMEOUT_S) -> OSCEcho | None:
        from .mcu_daemon import daemon_rpc
        resp = daemon_rpc(
            {"cmd": "osc_wait_for_echo", "address": address, "after_seq": int(after_seq), "timeout_s": float(timeout_s)},
            timeout_s=max(4.0, float(timeout_s) + 2.5),
        )
        return self._deser_echo(resp.get("echo"))

    def wait_quiet(self, after_seq: int, quiet_s: float = DEFAULT_QUIET_WINDOW_S, max_wait_s: float = DEFAULT_QUIET_MAX_S) -> int:
        from .mcu_daemon import daemon_rpc
        resp = daemon_rpc(
            {"cmd": "osc_wait_quiet", "after_seq": int(after_seq), "quiet_s": float(quiet_s), "max_wait_s": float(max_wait_s)},
            timeout_s=max(4.0, float(max_wait_s) + 2.5),
        )
        return int(resp.get("sequence", after_seq))

    def snapshot_cache(self) -> dict[str, OSCEcho]:
        from .mcu_daemon import daemon_rpc
        raw = daemon_rpc({"cmd": "osc_snapshot_cache"}).get("cache") or {}
        out: dict[str, OSCEcho] = {}
        for k, v in raw.items():
            e = self._deser_echo(v)
            if e is not None:
                out[k] = e
        return out


def get_live_controller(*, auto_start: bool = True) -> TouchOSCController | None:
    """Return a TouchOSCController backed by the persistent daemon-hosted UDP OSC surface."""
    cfg = _osc_config()
    if not cfg["enabled"]:
        return None
    if os.environ.get("LOGIC_MCP_OSC_DIRECT", "").strip().lower() in ("1", "true", "yes"):
        surf: UDPOSCSurface = _runtime.get_osc_surface(
            lambda: UDPOSCSurface(
                port=cfg["port"],
                logic_port=cfg["logic_port"],
                service_name=cfg["service_name"],
                proxy_host=cfg["proxy_host"],
            )
        )
        if auto_start and not surf.status_dict()["running"]:
            surf.start(advertise=True)
        if not surf.status_dict()["running"]:
            return None
        return TouchOSCController(surf)
    proxy = DaemonOSCSurfaceProxy()
    st = proxy.status_dict()
    if auto_start and not st.get("running"):
        st = proxy.start(advertise=True)
    if not st.get("running"):
        return None
    return TouchOSCController(proxy)


def _osc_direct() -> bool:
    return os.environ.get("LOGIC_MCP_OSC_DIRECT", "").strip().lower() in ("1", "true", "yes")


def _read_daemon_osc() -> dict[str, Any] | None:
    """Read the existing daemon's OSC state without starting or restarting the daemon."""
    from . import mcu_daemon as md

    ds = md.daemon_status()
    if not ds.get("running"):
        if ds.get("socket_exists") and not ds.get("stale_pid"):
            pid_file = md.PID_PATH
            try:
                alive = pid_file.is_file() and md._pid_alive(int(pid_file.read_text().strip()))
            except (OSError, ValueError):
                alive = False
            if alive:
                raise RuntimeError("The persistent MCU daemon did not answer; its OSC surface was left unchanged")
        return None
    resp = md.daemon_rpc({"cmd": "osc_status"}, retry_on_dead=False)
    if not resp.get("ok") or not isinstance(resp.get("status"), dict):
        raise RuntimeError(f"Could not read the persistent OSC surface status: {resp.get('error') or resp}")
    st = dict(resp["status"])
    st["hosted_in_daemon"] = True
    return st


def _check_existing_osc(st: dict[str, Any], cfg: dict[str, Any], use_port: int, use_name: str) -> None:
    mismatches = []
    for key, wanted in (
        ("port", use_port),
        ("service_name", use_name),
        ("logic_port", cfg["logic_port"]),
        ("proxy_host", cfg["proxy_host"]),
    ):
        if st.get(key) is not None and st.get(key) != wanted:
            mismatches.append(f"{key}: existing {st.get(key)!r}, requested {wanted!r}")
    if mismatches:
        raise RuntimeError(
            "An existing TouchOSC surface uses different settings ("
            + "; ".join(mismatches)
            + "). The existing surface and its Bonjour advertisement were left unchanged."
        )
    healthy = st.get("healthy", st.get("running"))
    if not st.get("running") or not healthy:
        raise RuntimeError(
            "The existing TouchOSC surface is not healthy: its UDP listener or receiver thread is stopped. "
            "No second surface was created and the Bonjour advertisement was left unchanged."
        )


def _keep_existing_advert(st: dict[str, Any], cfg: dict[str, Any]) -> str:
    """Adopt the current Bonjour advertisement, creating one only if none exists. Never withdraw one."""
    name = str(st.get("service_name") or cfg["service_name"])
    port = int(st.get("port") or cfg["port"])
    host = str(st.get("proxy_host") or cfg["proxy_host"])
    existing = _find_existing_advert_pids(name)
    if existing:
        ip = st.get("host_ip")
        tail = f"{port} {host} {ip}"
        if any(cmd.endswith(tail) for _, cmd in existing):
            return "adopted_existing"
        return "conflict_existing_advert_left_unchanged"
    ip = st.get("host_ip") or detect_lan_ipv4()
    if not ip:
        raise RuntimeError("No non-loopback LAN IPv4 address available for TouchOSC Bonjour proxy")
    advert = UDPOSCSurface(port=port, logic_port=int(st.get("logic_port") or cfg["logic_port"]),
                           service_name=name, proxy_host=host)
    return advert._ensure_bonjour_advert(ip)


def osc_surface_status(*, config_dir: Path | None = None) -> dict[str, Any]:
    """Report TouchOSC control-surface configuration, Bonjour advert state, and recent echoes.

    Read-only. Not yet live-verified.
    """
    cfg = _osc_config(config_dir)
    surf: Any = _runtime.osc_surface
    surface = surf.status_dict() if surf is not None else {"running": False, "connected": False}
    error = None
    if not surface.get("running") and not _osc_direct():
        try:
            daemon_surface = _read_daemon_osc()
            if daemon_surface is not None and daemon_surface.get("running"):
                surf = DaemonOSCSurfaceProxy()
                surface = daemon_surface
        except (OSError, RuntimeError) as exc:
            error = str(exc)
    existing_adverts = _find_existing_advert_pids(cfg["service_name"])
    out = {
        "enabled": cfg["enabled"],
        "config": cfg,
        "lan_ip": detect_lan_ipv4(),
        "logic_running": _is_logic_running(),
        "bonjour_adverts": [{"pid": pid, "command": cmd} for pid, cmd in existing_adverts],
        "surface": surface,
        "echoes": TouchOSCController(surf).echo_snapshot() if surf is not None else {},
    }
    if error:
        out["daemon_error"] = error
    return out


def _try_accept_osc_connect_alert(service_name: str) -> dict[str, Any]:
    """Attempt to press 'Connect' on Logic's one-time 'OSC app ... wants to connect' alert via AX."""
    try:
        from .plugins import _attr, _children, _get_logic_app, _press

        _, app_el = _get_logic_app(activate=True)
        for win in _children(app_el):
            role = str(_attr(win, "AXRole") or "")
            subrole = str(_attr(win, "AXSubrole") or "")
            if role not in ("AXWindow", "AXSheet") and subrole != "AXDialog":
                continue
            texts: list[str] = []
            buttons: list[Any] = []
            stack = [win]
            while stack:
                el = stack.pop()
                r = str(_attr(el, "AXRole") or "")
                if r == "AXStaticText":
                    texts.append(str(_attr(el, "AXValue") or ""))
                elif r == "AXButton":
                    buttons.append(el)
                stack.extend(_children(el))
            joined = " ".join(texts)
            if "OSC" in joined or service_name.split()[0] in joined:
                connect_btn = next(
                    (b for b in buttons if str(_attr(b, "AXTitle") or "").strip().lower() == "connect"),
                    None,
                )
                if connect_btn is not None:
                    _press(connect_btn)
                    return {"alert_found": True, "pressed_connect": True}
        return {"alert_found": False, "pressed_connect": False}
    except Exception as exc:
        return {"alert_found": False, "pressed_connect": False, "error": str(exc)}


def setup_osc_surface(
    confirm: bool = False,
    port: int | None = None,
    service_name: str | None = None,
    auto_accept_connect_alert: bool = False,
    config_dir: Path | None = None,
) -> dict[str, Any]:
    """Set up and enable Logic Pro's TouchOSC silent control surface.

    Defaults to dry run (confirm=False). When confirm=True, writes the local
    enable marker, starts the supervised Bonjour (_osc._udp) proxy advert and
    UDP listener, and sends an initial page-3 press to Logic on UDP 7000.

    Note: The very first time Logic discovers the surface, Logic shows a
    one-time "OSC app ... wants to connect" alert. Pass
    auto_accept_connect_alert=True to press Connect via AX, or click Connect
    once in Logic; after that Logic persists the device and re-binds silently.

    Not yet live-verified.
    """
    cfg = _osc_config(config_dir)
    use_port = int(port if port is not None else cfg["port"])
    use_name = service_name or cfg["service_name"]
    lan_ip = detect_lan_ipv4()
    plan = {
        "dry_run": not confirm,
        "service_name": use_name,
        "service_type": DEFAULT_SERVICE_TYPE,
        "proxy_host": cfg["proxy_host"],
        "local_udp_port": use_port,
        "logic_udp_port": cfg["logic_port"],
        "lan_ip": lan_ip,
        "marker_path": cfg["marker_path"],
        "steps": [
            f"Write enable marker at {cfg['marker_path']}",
            f"Advertise Bonjour proxy: dns-sd -P {use_name!r} {DEFAULT_SERVICE_TYPE} local {use_port} {cfg['proxy_host']} {lan_ip}",
            f"Bind UDP listener on 0.0.0.0:{use_port} and send initial /3 press to {lan_ip}:{cfg['logic_port']}",
            "If Logic shows 'OSC app ... wants to connect', press Connect once (manual or auto_accept_connect_alert=True)",
        ],
    }
    if not confirm:
        return plan

    marker = Path(cfg["marker_path"])
    direct = _osc_direct()
    local = _runtime.osc_surface
    local_st = local.status_dict() if local is not None else {}
    daemon_st = None if direct else _read_daemon_osc()
    daemon_running_osc = bool(daemon_st and daemon_st.get("running"))

    reused = False
    surf: Any
    if daemon_running_osc:
        assert daemon_st is not None
        _check_existing_osc(daemon_st, cfg, use_port, use_name)
        surf = DaemonOSCSurfaceProxy()
        reused = True
    elif local is not None and local_st.get("running"):
        _check_existing_osc(local_st, cfg, use_port, use_name)
        surf = local
        reused = True

    # The daemon reads the default configuration. Custom per-call settings are sent explicitly.
    custom = use_port != cfg["port"] or use_name != cfg["service_name"]
    if not reused and not direct:
        from . import mcu_daemon as md

        if custom and daemon_st is None:
            # Start the daemon before enabling the marker so it does not auto-start the default port.
            md.ensure_daemon_running()
        elif not custom and daemon_st is None:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(f"port={use_port}\nservice_name={use_name}\n", encoding="utf-8")
            md.ensure_daemon_running()

    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"port={use_port}\nservice_name={use_name}\n", encoding="utf-8")

    if reused:
        current = surf.status_dict()
        _check_existing_osc(current, cfg, use_port, use_name)
        advert_note = _keep_existing_advert(current, cfg)
        start_info = {
            "started": True,
            "already_running": True,
            "reused": True,
            "port": current.get("port"),
            "host_ip": current.get("host_ip"),
            "advert": advert_note,
            "hosted_in_daemon": isinstance(surf, DaemonOSCSurfaceProxy),
        }
    elif direct:
        surf = _runtime.get_osc_surface(
            lambda: UDPOSCSurface(
                port=use_port,
                logic_port=cfg["logic_port"],
                service_name=use_name,
                proxy_host=cfg["proxy_host"],
            )
        )
        if surf.port != use_port or surf.service_name != use_name:
            raise RuntimeError("The stopped local TouchOSC surface has different settings; no new surface was created")
        start_info = surf.start(advertise=True)
    else:
        from . import mcu_daemon as md

        req: dict[str, Any] = {"cmd": "osc_start", "advertise": True}
        if custom:
            req.update({"port": use_port, "service_name": use_name})
        resp = md.daemon_rpc(req, retry_on_dead=False)
        if not resp.get("ok"):
            raise RuntimeError(f"Could not start the persistent TouchOSC surface: {resp.get('error') or resp}")
        surf = DaemonOSCSurfaceProxy()
        current = surf.status_dict()
        _check_existing_osc(current, cfg, use_port, use_name)
        advert_note = resp.get("advert") or _keep_existing_advert(current, cfg)
        start_info = {
            "started": True,
            "already_running": False,
            "reused": False,
            "port": current.get("port"),
            "host_ip": current.get("host_ip"),
            "advert": advert_note,
            "hosted_in_daemon": True,
        }

    sent_initial = False
    if not reused or not surf.status_dict().get("connected"):
        if not reused:
            time.sleep(0.35)
        surf.send("/3", [1.0])
        sent_initial = True
    alert_info = _try_accept_osc_connect_alert(use_name) if auto_accept_connect_alert else {"skipped": True}
    if sent_initial:
        time.sleep(0.35)
    return {
        **plan,
        "dry_run": False,
        "start": start_info,
        "connect_alert": alert_info,
        "status": surf.status_dict(),
    }


def teardown_osc_surface(
    confirm: bool = False,
    force_stop_advert: bool = False,
    config_dir: Path | None = None,
) -> dict[str, Any]:
    """Disable and stop the local TouchOSC silent control surface.

    Defaults to dry run (confirm=False). Because withdrawing a bound Bonjour
    record while Logic Pro is running can crash Logic, the Bonjour supervisor
    is left running until Logic exits unless Logic is closed.

    Not yet live-verified.
    """
    cfg = _osc_config(config_dir)
    logic_running = _is_logic_running()
    plan = {
        "dry_run": not confirm,
        "marker_path": cfg["marker_path"],
        "logic_running": logic_running,
        "will_stop_bonjour_advert": not logic_running,
        "safety_note": (
            "Logic Pro is running: Bonjour advert will stay supervised until Logic quits to prevent a Logic crash."
            if logic_running
            else "Logic Pro is not running: Bonjour advert will be stopped immediately."
        ),
    }
    if not confirm:
        return plan

    daemon_stopped = False
    if not _osc_direct():
        from . import mcu_daemon as md

        daemon_st = _read_daemon_osc()
        if daemon_st and daemon_st.get("running"):
            resp = md.daemon_rpc({"cmd": "osc_stop"}, retry_on_dead=False)
            if not resp.get("ok"):
                raise RuntimeError(
                    "Could not stop the persistent TouchOSC surface: "
                    f"{resp.get('error') or resp}. The daemon and its Bonjour advertisement were left running."
                )
            daemon_stopped = True

    marker = Path(cfg["marker_path"])
    removed_marker = False
    if marker.is_file():
        marker.unlink()
        removed_marker = True

    _runtime.close_osc_surface()
    stopped_pids: list[int] = []
    if not logic_running:
        for pid, _ in _find_existing_advert_pids(cfg["service_name"]):
            try:
                os.kill(pid, 15)
                stopped_pids.append(pid)
            except OSError:
                pass

    return {
        **plan,
        "dry_run": False,
        "removed_marker": removed_marker,
        "stopped_advert_pids": stopped_pids,
        "daemon_surface_stopped": daemon_stopped,
    }
