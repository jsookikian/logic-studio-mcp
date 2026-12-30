"""Strictly READ-ONLY client for Universal Audio's local UA Mixer Engine (Apollo x8p).

The engine listens on TCP 127.0.0.1:4710 and speaks UTF-8 JSON frames terminated by a single
NUL byte in both directions. Requests look like "<verb> <path>[ <json-value>]". Replies carry a
"path" key and NO correlation id, and subscription pushes / other clients' changes interleave
freely with replies, so every reply is matched strictly by "path".

SAFETY
------
This module can only READ. The single wire write is _encode_get(), which hard-codes the "get"
verb, and UaMixerReadOnlyClient.get() refuses any path that is not a plain /slash/separated path
(so no second verb, value or NUL can be smuggled in). There is deliberately no set/subscribe
method anywhere in this module. This matters because the engine does NOT enforce its own
"readonly" property flags (verified on real hardware by the fomoPhil project), so the client
itself has to be the write barrier.

It never talks to Logic Pro, never uses Accessibility and writes no files.

Attribution
-----------
Protocol knowledge and the dynamic monitor-discovery rule (the control-room monitor output is the
output strip that exposes a CRMonitorLevel property, never a hardcoded index) follow the
MIT-licensed fomoPhil/uad-console-mcp project (https://github.com/fomoPhil/uad-console-mcp,
commit bf4f0c0): docs/PROTOCOL.md, src/uad_console_mcp/client.py and discovery.py.

    MIT License. Copyright (c) 2026 Phil Woolley

    Permission is hereby granted, free of charge, to any person obtaining a copy of this software
    and associated documentation files (the "Software"), to deal in the Software without
    restriction, including without limitation the rights to use, copy, modify, merge, publish,
    distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
    Software is furnished to do so, subject to the following conditions: The above copyright
    notice and this permission notice shall be included in all copies or substantial portions of
    the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.

This is an independent, stdlib-only re-implementation; no code was copied verbatim.
UAD, Apollo and Console are trademarks of Universal Audio, Inc.; this module is not affiliated
with or endorsed by Universal Audio.
"""

from __future__ import annotations

import json
import math
import re
import socket
import time
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 4710
DEFAULT_TIMEOUT = 3.0

#: Largest unterminated frame we buffer before declaring the stream broken.
MAX_FRAME_BYTES = 8 * 1024 * 1024
_READ_CHUNK = 65536

MONITOR_LEVEL_PROPERTY = "CRMonitorLevel"
"""Presence of this property marks the control-room monitor output (never an index)."""

_DSP_LOAD_PROPERTIES = ("TotalDSPLoad", "TotalPGMLoad", "TotalMEMLoad")
_PATH_RE = re.compile(r"^/[A-Za-z0-9_\-./]*$")


class UaMixerError(Exception):
    """Base class for read-only UA Mixer Engine client errors."""


class UaMixerConnectError(UaMixerError):
    """Engine unreachable, or the connection was lost."""


class UaMixerTimeoutError(UaMixerError):
    """No reply matching the requested path arrived in time."""


class UaMixerPathError(UaMixerError):
    """The engine replied with an error for the requested path."""


def _normalize(path: str) -> str:
    if not isinstance(path, str):
        raise ValueError(f"path must be a string, got {type(path).__name__}")
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    if not _PATH_RE.match(path) or "//" in path or ".." in path:
        raise ValueError(f"invalid UA Mixer Engine path: {path!r}")
    return path


def _encode_get(path: str) -> bytes:
    """The ONLY bytes this module ever writes to the engine: b"get <path>\\0"."""
    path = _normalize(path)
    frame = "get " + path
    if not frame.startswith("get /") or "\0" in frame or frame.count(" ") != 1:
        raise ValueError(f"refusing to send non-get frame for {path!r}")
    return frame.encode("utf-8") + b"\0"


class UaMixerReadOnlyClient:
    """Synchronous, read-only TCP client for the UA Mixer Engine. Use as a context manager."""

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 timeout: float = DEFAULT_TIMEOUT) -> None:
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self._sock: socket.socket | None = None
        self._buf = bytearray()
        self._pending: list[dict[str, Any]] = []
        self.requests_sent = 0

    # -- lifecycle -----------------------------------------------------------

    def connect(self) -> "UaMixerReadOnlyClient":
        if self._sock is not None:
            return self
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as exc:
            raise UaMixerConnectError(
                f"cannot connect to UA Mixer Engine at {self.host}:{self.port}: {exc}"
            ) from exc
        sock.settimeout(self.timeout)
        self._sock = sock
        self._buf.clear()
        self._pending.clear()
        return self

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def __enter__(self) -> "UaMixerReadOnlyClient":
        return self.connect()

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- framing -------------------------------------------------------------

    def _feed(self, chunk: bytes) -> list[dict[str, Any]]:
        """Split on NUL and decode per frame (frames may span reads or share one read)."""
        self._buf.extend(chunk)
        out: list[dict[str, Any]] = []
        while True:
            end = self._buf.find(0)
            if end < 0:
                break
            raw = bytes(self._buf[:end])
            del self._buf[: end + 1]
            if not raw.strip():
                continue
            try:
                msg = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue  # NUL framing resynchronises itself; drop the bad frame
            if isinstance(msg, dict) and "path" in msg:
                out.append(msg)
        if len(self._buf) > MAX_FRAME_BYTES:
            raise UaMixerError(f"frame exceeds {MAX_FRAME_BYTES} bytes without a NUL terminator")
        return out

    def _recv_until(self, path: str, deadline: float) -> dict[str, Any]:
        assert self._sock is not None
        while True:
            for i, msg in enumerate(self._pending):
                if msg.get("path") == path:  # dispatch strictly by path
                    return self._pending.pop(i)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise UaMixerTimeoutError(
                    f"no reply for 'get {path}' from {self.host}:{self.port} within {self.timeout:g}s"
                )
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(_READ_CHUNK)
            except socket.timeout as exc:
                raise UaMixerTimeoutError(
                    f"no reply for 'get {path}' from {self.host}:{self.port} within {self.timeout:g}s"
                ) from exc
            except OSError as exc:
                self.close()
                raise UaMixerConnectError(f"connection to UA Mixer Engine lost: {exc}") from exc
            if not chunk:
                self.close()
                raise UaMixerConnectError("UA Mixer Engine closed the connection")
            self._pending.extend(self._feed(chunk))
            # Bound stale broadcasts so a chatty engine cannot grow memory unbounded.
            if len(self._pending) > 10000:
                del self._pending[:-1000]

    # -- reads ---------------------------------------------------------------

    def get(self, path: str) -> dict[str, Any]:
        """Send "get <path>\\0" and return the reply's "data" object.

        Raises UaMixerPathError if the engine reports an error for the path.
        """
        frame = _encode_get(path)  # validates before any I/O
        norm = _normalize(path)
        self.connect()
        assert self._sock is not None
        try:
            self._sock.sendall(frame)
        except OSError as exc:
            self.close()
            raise UaMixerConnectError(
                f"connection to UA Mixer Engine lost while sending: {exc}"
            ) from exc
        self.requests_sent += 1
        msg = self._recv_until(norm, time.monotonic() + self.timeout)
        if "error" in msg:
            raise UaMixerPathError(f"{norm}: {msg['error']}")
        data = msg.get("data")
        if not isinstance(data, dict):
            raise UaMixerError(f"unexpected reply for get {norm}: {msg!r}")
        return data

    def get_node(self, path: str) -> tuple[dict[str, Any], list[str]]:
        """Return (properties, [child names]) for a container node."""
        data = self.get(path)
        props = data.get("properties")
        children = data.get("children")
        return (props if isinstance(props, dict) else {},
                list(children) if isinstance(children, (dict, list)) else [])

    def get_node_optional(self, path: str) -> tuple[dict[str, Any], list[str]] | None:
        """Like get_node(), but None when the engine cannot resolve the path."""
        try:
            return self.get_node(path)
        except UaMixerPathError:
            return None


# ----------------------------------------------------------------------------- helpers


def _value(props: dict[str, Any], name: str) -> Any:
    """Property value, tolerating properties that carry metadata but no "value" key."""
    meta = props.get(name)
    if isinstance(meta, dict):
        return meta.get("value")
    return None


def _round(v: Any, digits: int = 2) -> Any:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return v
    return round(float(v), digits)


def _child_indices(children: list[str]) -> list[int]:
    idx = []
    for c in children:
        try:
            idx.append(int(c))
        except (TypeError, ValueError):
            continue
    return sorted(idx)


def _offline(host: str, port: int, exc: Exception) -> dict[str, Any]:
    return {
        "connected": False,
        "engine": f"{host}:{port}",
        "read_only": True,
        "error": f"{type(exc).__name__}: {exc}",
    }


# ----------------------------------------------------------------------------- public API


def get_apollo_status(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                      timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Read-only snapshot of the UA Mixer Engine and every connected Apollo.

    Dynamically enumerates /devices (no hardcoded device count or channel indices) and reports
    the UAD software/protocol version, sample rate, clock source and lock, aggregate and
    per-device SHARC DSP / program / memory loads, device name/model, online state and
    input/aux/output strip counts.

    Returns {"connected": False, "error": ...} if the engine is offline or unreachable.
    """
    try:
        with UaMixerReadOnlyClient(host, port, timeout) as ua:
            root_props, _ = ua.get_node("/")
            _, dev_children = ua.get_node("/devices")
            devices: list[dict[str, Any]] = []
            for d in _child_indices(dev_children):
                dpath = f"/devices/{d}"
                node = ua.get_node_optional(dpath)
                if node is None:
                    continue
                props, containers = node
                counts: dict[str, int | None] = {}
                for kind in ("inputs", "auxs", "outputs"):
                    if kind in containers:
                        sub = ua.get_node_optional(f"{dpath}/{kind}")
                        counts[kind] = len(_child_indices(sub[1])) if sub is not None else None
                    else:
                        counts[kind] = 0
                dev: dict[str, Any] = {
                    "index": d,
                    "path": dpath,
                    "name": _value(props, "DeviceName"),
                    "model": _value(props, "DeviceTypeID"),
                    "online": _value(props, "DeviceOnline"),
                    "multi_unit_order": _value(props, "MultiUnitOrder"),
                    "cue_bus_count": _value(props, "CueBusCount"),
                    "input_count": counts["inputs"],
                    "aux_count": counts["auxs"],
                    "output_count": counts["outputs"],
                }
                per_dev = {k: _round(_value(props, k)) for k in _DSP_LOAD_PROPERTIES if k in props}
                dev["dsp_loads_percent"] = per_dev or None
                devices.append(dev)
            aggregate = {k: _round(_value(root_props, k)) for k in _DSP_LOAD_PROPERTIES}
            result: dict[str, Any] = {
                "connected": True,
                "engine": f"{host}:{port}",
                "read_only": True,
                "uad_version": _value(root_props, "Version"),
                "protocol_version": _value(root_props, "ProtocolVersion"),
                "sample_rate": _value(root_props, "SampleRate"),
                "clock_source": _value(root_props, "ClockSource"),
                "clock_locked": _value(root_props, "ClockLocked"),
                "dsp_loads_percent": aggregate,
                "device_count": len(devices),
                "devices": devices,
                "requests_sent": ua.requests_sent,
            }
            if not any(dev["dsp_loads_percent"] for dev in devices):
                result["dsp_loads_note"] = (
                    "TotalDSPLoad/TotalPGMLoad/TotalMEMLoad are reported by the engine root; "
                    "no per-device load properties were found on /devices/<n>."
                )
            return result
    except (UaMixerError, OSError, ValueError) as exc:
        return _offline(host, port, exc)


def _find_monitor_output(
    ua: UaMixerReadOnlyClient, device: int
) -> tuple[str | None, dict[str, Any], list[str]]:
    """Return (path, properties, candidates) of the output strip exposing CRMonitorLevel."""
    outputs_path = f"/devices/{device}/outputs"
    node = ua.get_node_optional(outputs_path)
    if node is None:
        return None, {}, []
    found: list[tuple[str, dict[str, Any]]] = []
    for o in _child_indices(node[1]):
        opath = f"{outputs_path}/{o}"
        strip = ua.get_node_optional(opath)
        if strip is None:
            continue
        if MONITOR_LEVEL_PROPERTY in strip[0]:
            found.append((opath, strip[0]))
    if not found:
        return None, {}, []
    return found[0][0], found[0][1], [p for p, _ in found]


def get_apollo_monitor_state(device: int = 0, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                             timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Read-only control-room monitor state for one Apollo.

    Finds the monitor output on /devices/<device>/outputs by the presence of CRMonitorLevel
    (never a hardcoded index) and reports level, mono fold, dim, mute, alt-speaker selection
    (device AltMonSelection) and dim attenuation (device DimAttenuation) when present.

    Returns {"connected": False, "error": ...} if the engine is offline, and
    {"connected": True, "error": ...} if the device or monitor strip is not found.
    """
    try:
        device = int(device)
    except (TypeError, ValueError):
        return {"connected": False, "read_only": True, "error": f"invalid device index {device!r}"}
    try:
        with UaMixerReadOnlyClient(host, port, timeout) as ua:
            dpath = f"/devices/{device}"
            dnode = ua.get_node_optional(dpath)
            if dnode is None:
                _, dev_children = ua.get_node("/devices")
                return {
                    "connected": True, "engine": f"{host}:{port}", "read_only": True,
                    "device": device,
                    "error": f"{dpath} not found; available devices: {_child_indices(dev_children)}",
                }
            dev_props = dnode[0]
            mpath, mprops, candidates = _find_monitor_output(ua, device)
            base: dict[str, Any] = {
                "connected": True,
                "engine": f"{host}:{port}",
                "read_only": True,
                "device": device,
                "device_name": _value(dev_props, "DeviceName"),
            }
            if mpath is None:
                base["error"] = (
                    f"no control-room monitor output found on {dpath}/outputs "
                    f"(no output strip exposes {MONITOR_LEVEL_PROPERTY})"
                )
                return base
            base.update({
                "monitor_output_path": mpath,
                "monitor_output_name": _value(mprops, "Name"),
                "monitor_level_db": _round(_value(mprops, MONITOR_LEVEL_PROPERTY), 2),
                "mono": _value(mprops, "MixToMono"),
                "dim": _value(mprops, "DimOn"),
                "mute": _value(mprops, "Mute"),
            })
            if "AltMonSelection" in dev_props:
                sel = _value(dev_props, "AltMonSelection")
                base["alt_speaker"] = sel
                base["alt_speaker_active"] = bool(sel) if isinstance(sel, (int, bool)) else None
            if "DimAttenuation" in dev_props:
                base["dim_attenuation_db"] = _value(dev_props, "DimAttenuation")
            if len(candidates) > 1:
                base["monitor_candidates"] = candidates
            base["requests_sent"] = ua.requests_sent
            return base
    except (UaMixerError, OSError, ValueError) as exc:
        return _offline(host, port, exc)


if __name__ == "__main__":  # pragma: no cover - manual read-only probe
    print(json.dumps({"status": get_apollo_status(),
                      "monitor": get_apollo_monitor_state()}, indent=2))

