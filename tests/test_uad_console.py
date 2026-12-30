"""Offline unit tests for the read-only Apollo client (local mock UA Mixer Engine only)."""

from __future__ import annotations

import ast
import inspect
import json
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from logic_studio_mcp import uad_console as uc  # noqa: E402


def _p(value, **meta):
    d = {"value": value}
    d.update(meta)
    return d


def build_x8p_tree(monitor_index=22, mono=False, dim=False, mute=False, devices=("Apollo x8p",),
                   per_device_loads=False, alt=0):
    """A small Apollo x8p-like tree: root, /devices, device nodes, inputs/auxs/outputs."""
    nodes = {}

    def node(path, props, children):
        nodes[path] = {"properties": props, "children": {c: {} for c in children}}

    node("/", {
        "Version": _p("11.7.1"), "ProtocolVersion": _p("1.0.0"),
        "SampleRate": _p(48000), "ClockSource": _p("Internal"), "ClockLocked": _p(True),
        "TotalDSPLoad": _p(23.4567), "TotalPGMLoad": _p(12.5), "TotalMEMLoad": _p(0.0194),
    }, ["devices"])
    node("/devices", {}, [str(i) for i in range(len(devices))])
    for di, name in enumerate(devices):
        dpath = f"/devices/{di}"
        dprops = {
            "DeviceName": _p(name), "DeviceTypeID": _p(name), "DeviceOnline": _p(True),
            "MultiUnitOrder": _p(di), "CueBusCount": _p(2),
            "AltMonSelection": _p(alt), "DimAttenuation": _p(17),
        }
        if per_device_loads:
            dprops.update({"TotalDSPLoad": _p(10.0 + di), "TotalPGMLoad": _p(5.0),
                           "TotalMEMLoad": _p(0.5)})
        node(dpath, dprops, ["inputs", "auxs", "outputs", "asioinputs"])
        node(f"{dpath}/inputs", {}, [str(i) for i in range(28)])
        node(f"{dpath}/auxs", {}, ["0", "1"])
        outs = list(range(26))
        node(f"{dpath}/outputs", {}, [str(i) for i in outs])
        for o in outs:
            if o == monitor_index:
                props = {
                    "Name": _p("MONITOR"), "IOType": _p("Monitor"),
                    "CRMonitorLevel": _p(-18.25), "CRMonitorLevelTapered": _p(0.4),
                    "MixToMono": _p(mono), "DimOn": _p(dim), "Mute": _p(mute),
                }
            else:
                props = {"Name": _p(f"OUT {o}"), "IOType": _p("Line"), "AltMonEnabled": _p(False)}
            node(f"{dpath}/outputs/{o}", props, ["meters"])
    return nodes


class MockEngine:
    """TCP mock of the UA Mixer Engine. Records every frame; flags any non-get verb."""

    def __init__(self, nodes, fragment=False, broadcast_first=False, silent=False,
                 close_after_accept=False):
        self.nodes = nodes
        self.fragment = fragment
        self.broadcast_first = broadcast_first
        self.silent = silent
        self.close_after_accept = close_after_accept
        self.received: list[str] = []
        self.non_get: list[str] = []
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(8)
        self.port = self._srv.getsockname()[1]
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._t = threading.Thread(target=self._accept_loop, daemon=True)
        self._t.start()

    def _accept_loop(self):
        self._srv.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._serve, args=(conn,), daemon=True)
            t.start()
            self._threads.append(t)

    def _send(self, conn, obj):
        data = json.dumps(obj).encode("utf-8") + b"\0"
        if self.fragment:  # split frames, including inside the JSON, to test reassembly
            for i in range(0, len(data), 3):
                conn.sendall(data[i:i + 3])
        else:
            conn.sendall(data)

    def _serve(self, conn):
        if self.close_after_accept:
            conn.close()
            return
        buf = b""
        conn.settimeout(0.2)
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf += chunk
                while b"\0" in buf:
                    raw, buf = buf.split(b"\0", 1)
                    frame = raw.decode("utf-8")
                    self.received.append(frame)
                    verb, _, rest = frame.partition(" ")
                    if verb != "get":
                        self.non_get.append(frame)
                        continue  # engine silently drops unknown verbs
                    if self.silent:
                        continue
                    path = rest.split(" ")[0]
                    if self.broadcast_first:
                        self._send(conn, {"path": "/devices/0/inputs/0/meters/0/MeterLevel/value",
                                          "data": -12.3})
                        self._send(conn, {"path": path + "/something-else", "data": {}})
                    if path in self.nodes:
                        self._send(conn, {"path": path, "data": self.nodes[path]})
                    else:
                        self._send(conn, {"path": path, "error": "Unable to resolve path for get."})
        except OSError:
            pass
        finally:
            conn.close()

    def close(self):
        self._stop.set()
        self._srv.close()
        self._t.join(timeout=2)


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Base(unittest.TestCase):
    engines: list

    def setUp(self):
        self.engines = []

    def tearDown(self):
        for e in self.engines:
            e.close()
        for e in self.engines:
            self.assertEqual(e.non_get, [], "client sent a non-get frame")
            for f in e.received:
                self.assertTrue(f.startswith("get /"), f"unexpected frame {f!r}")

    def engine(self, *a, **kw):
        e = MockEngine(*a, **kw)
        self.engines.append(e)
        return e


class TestClient(Base):
    def test_get_node(self):
        e = self.engine(build_x8p_tree())
        with uc.UaMixerReadOnlyClient(port=e.port) as ua:
            props, kids = ua.get_node("/devices")
            self.assertEqual(kids, ["0"])
            self.assertEqual(ua.get("/"), ua.get("/"))
        self.assertEqual(e.received[0], "get /devices")

    def test_fragmented_frames(self):
        e = self.engine(build_x8p_tree(), fragment=True)
        with uc.UaMixerReadOnlyClient(port=e.port) as ua:
            props, _ = ua.get_node("/")
            self.assertEqual(props["Version"]["value"], "11.7.1")

    def test_dispatch_by_path_ignores_broadcasts(self):
        e = self.engine(build_x8p_tree(), broadcast_first=True)
        with uc.UaMixerReadOnlyClient(port=e.port) as ua:
            props, _ = ua.get_node("/devices/0/outputs/22")
            self.assertIn("CRMonitorLevel", props)
            props, _ = ua.get_node("/")
            self.assertEqual(props["SampleRate"]["value"], 48000)

    def test_path_error(self):
        e = self.engine(build_x8p_tree())
        with uc.UaMixerReadOnlyClient(port=e.port) as ua:
            with self.assertRaises(uc.UaMixerPathError):
                ua.get("/bogus")
            self.assertIsNone(ua.get_node_optional("/bogus"))

    def test_timeout(self):
        e = self.engine(build_x8p_tree(), silent=True)
        with uc.UaMixerReadOnlyClient(port=e.port, timeout=0.3) as ua:
            t0 = time.monotonic()
            with self.assertRaises(uc.UaMixerTimeoutError):
                ua.get("/")
            self.assertLess(time.monotonic() - t0, 2.0)

    def test_engine_closes_connection(self):
        e = self.engine(build_x8p_tree(), close_after_accept=True)
        with uc.UaMixerReadOnlyClient(port=e.port, timeout=1.0) as ua:
            with self.assertRaises(uc.UaMixerConnectError):
                ua.get("/")

    def test_connection_refused(self):
        port = _free_port()
        with self.assertRaises(uc.UaMixerConnectError):
            uc.UaMixerReadOnlyClient(port=port, timeout=1.0).connect()

    def test_rejects_non_path_injection(self):
        e = self.engine(build_x8p_tree())
        bad = ['/ \0set /x', "/x\0set /y", "set /devices/0/Mute/value", "/a b",
               "/x\nset /y", "/", ""]
        with uc.UaMixerReadOnlyClient(port=e.port) as ua:
            for p in bad[1:4] + bad[4:5]:
                with self.assertRaises(ValueError, msg=repr(p)):
                    ua.get(p)
        time.sleep(0.1)
        self.assertEqual([f for f in e.received if not f.startswith("get /")], [])


class TestReadOnlyGuarantee(unittest.TestCase):
    def test_no_set_method_anywhere(self):
        names = [n for n in dir(uc.UaMixerReadOnlyClient) if not n.startswith("__") and ("set" in n.lower() or "write" in n.lower()
                 or "subscribe" in n.lower() or "post" in n.lower())]
        self.assertEqual(names, [])
        for n in dir(uc):
            self.assertFalse(n.lower().startswith("set"), n)

    def test_source_has_no_write_verbs(self):
        src = Path(inspect.getsourcefile(uc)).read_text()
        tree = ast.parse(src)
        # Every string literal that is a protocol verb frame must be a get.
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                for verb in ("set ", "subscribe ", "unsubscribe ", "post "):
                    self.assertFalse(n.value.startswith(verb), f"{verb!r} literal in module")
        # Only one sendall call, and it sends the frame built by _encode_get.
        sends = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and n.func.attr in ("sendall", "send")]
        self.assertEqual(len(sends), 1)
        self.assertIsInstance(sends[0].args[0], ast.Name)
        self.assertEqual(sends[0].args[0].id, "frame")


class TestStatus(Base):
    def test_status(self):
        e = self.engine(build_x8p_tree())
        s = uc.get_apollo_status(port=e.port)
        self.assertTrue(s["connected"])
        self.assertTrue(s["read_only"])
        self.assertEqual(s["uad_version"], "11.7.1")
        self.assertEqual(s["sample_rate"], 48000)
        self.assertEqual(s["clock_source"], "Internal")
        self.assertTrue(s["clock_locked"])
        self.assertEqual(s["dsp_loads_percent"],
                         {"TotalDSPLoad": 23.46, "TotalPGMLoad": 12.5, "TotalMEMLoad": 0.02})
        self.assertEqual(s["device_count"], 1)
        d = s["devices"][0]
        self.assertEqual(d["name"], "Apollo x8p")
        self.assertEqual(d["model"], "Apollo x8p")
        self.assertTrue(d["online"])
        self.assertEqual((d["input_count"], d["aux_count"], d["output_count"]), (28, 2, 26))
        self.assertIsNone(d["dsp_loads_percent"])
        self.assertIn("dsp_loads_note", s)

    def test_status_two_devices_with_per_device_loads(self):
        e = self.engine(build_x8p_tree(devices=("Apollo x8p", "Apollo Twin X"),
                                       per_device_loads=True))
        s = uc.get_apollo_status(port=e.port)
        self.assertEqual(s["device_count"], 2)
        self.assertEqual([d["name"] for d in s["devices"]], ["Apollo x8p", "Apollo Twin X"])
        self.assertEqual(s["devices"][1]["dsp_loads_percent"]["TotalDSPLoad"], 11.0)
        self.assertNotIn("dsp_loads_note", s)

    def test_status_offline(self):
        s = uc.get_apollo_status(port=_free_port(), timeout=1.0)
        self.assertFalse(s["connected"])
        self.assertIn("error", s)


class TestMonitor(Base):
    def test_monitor_at_22(self):
        e = self.engine(build_x8p_tree(monitor_index=22, mono=True, dim=True, mute=False, alt=1))
        m = uc.get_apollo_monitor_state(port=e.port)
        self.assertTrue(m["connected"])
        self.assertEqual(m["monitor_output_path"], "/devices/0/outputs/22")
        self.assertEqual(m["monitor_level_db"], -18.25)
        self.assertTrue(m["mono"])
        self.assertTrue(m["dim"])
        self.assertFalse(m["mute"])
        self.assertEqual(m["alt_speaker"], 1)
        self.assertTrue(m["alt_speaker_active"])
        self.assertEqual(m["dim_attenuation_db"], 17)

    def test_monitor_discovered_at_other_index(self):
        # Twin-like layout: monitor at output 4. Discovery must not assume 22.
        e = self.engine(build_x8p_tree(monitor_index=4, mute=True))
        m = uc.get_apollo_monitor_state(port=e.port)
        self.assertEqual(m["monitor_output_path"], "/devices/0/outputs/4")
        self.assertTrue(m["mute"])
        self.assertFalse(m["mono"])
        self.assertEqual(m["alt_speaker"], 0)

    def test_monitor_second_device(self):
        e = self.engine(build_x8p_tree(devices=("Apollo x8p", "Apollo x8p")))
        m = uc.get_apollo_monitor_state(device=1, port=e.port)
        self.assertEqual(m["monitor_output_path"], "/devices/1/outputs/22")

    def test_missing_device(self):
        e = self.engine(build_x8p_tree())
        m = uc.get_apollo_monitor_state(device=3, port=e.port)
        self.assertTrue(m["connected"])
        self.assertIn("not found", m["error"])

    def test_monitor_offline(self):
        m = uc.get_apollo_monitor_state(port=_free_port(), timeout=1.0)
        self.assertFalse(m["connected"])
        self.assertIn("error", m)


if __name__ == "__main__":
    unittest.main()

