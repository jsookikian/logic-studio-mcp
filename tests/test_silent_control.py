"""Offline unit tests for silent control routes (OSC, MIDI key commands, route layer) and bug fixes."""
from __future__ import annotations

import json
import math
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from logic_studio_mcp import midi_keycmds, osc_surface, plugins, routes, routing


# ---------------------------------------------------------------------------
# Fake TouchOSC Link for offline echo-proof testing
# ---------------------------------------------------------------------------

class FakeOSCLink:
    """In-memory scripted Logic Pro TouchOSC responder."""

    def __init__(self, tracks: list[dict] | None = None, connected: bool = True) -> None:
        self._connected = connected
        self._seq = 0
        self._cache: dict[str, osc_surface.OSCEcho] = {}
        self.sent: list[tuple[str, tuple]] = []
        self.tracks = tracks or [
            {
                "name": "Kick",
                "inserts": {1: ("Channel EQ", False), 2: ("Compressor", False)},
                "sends": {1: ("Bus 1", 0.5, "-10.0 dB")},
                "plugins": {
                    "Channel EQ": [
                        {1: ("Low Cut Freq", 0.25, "80 Hz"), 2: ("Peak 1 Gain", 0.5, "0.0 dB")},
                    ],
                    "Compressor": [
                        {1: ("Threshold", 0.5, "-15.0 dB"), 2: ("Ratio", 0.3, "4.0:1")},
                        {1: ("Makeup", 0.4, "2.0 dB")},
                    ],
                },
                "eq": {
                    "/4/lofrq": (0.5, "500 Hz"),
                    "/4/lowq": (0.4, "1.00"),
                    "/4/gain/2": (0.5, "0.0 dB"),
                    "/4/loslvq": (0.5, "0.71"),
                },
            },
            {
                "name": "Guitar 1",
                "inserts": {1: ("Channel EQ", False), 2: ("LA-2A", True)},
                "sends": {1: ("Bus 1", 0.5, "-12.0 dB"), 2: ("Bus 2", 0.25, "-24.0 dB")},
                "plugins": {
                    "LA-2A": [
                        {1: ("Peak Reduction", 0.5, "50.0"), 2: ("Gain", 0.4, "40.0")},
                    ],
                },
                "eq": {
                    "/4/lofrq": (0.5, "400 Hz"),
                    "/4/lowq": (0.5, "1.20"),
                    "/4/gain/2": (0.5, "0.0 dB"),
                    "/4/loslvq": (0.5, "0.71"),
                },
            },
        ]
        self.track_idx = 0
        self.focused_plugin: str | None = None
        self.page_num = 1
        self.conflict_value: dict[str, float] = {}
        self.drop_echo_for: set[str] = set()
        if connected:
            self._push_page3()

    def _emit(self, address: str, *args) -> None:
        msg = osc_surface.OSCMessage(address, tuple(args))
        self._seq += 1
        self._cache[address] = osc_surface.OSCEcho(
            sequence=self._seq,
            arguments=msg.state_arguments,
            received_at=time.monotonic(),
        )

    def _cur_track(self) -> dict:
        return self.tracks[self.track_idx]

    def _push_page3(self) -> None:
        t = self._cur_track()
        self._emit("/3/trackname", t["name"])
        self._emit("/3/track#", float(self.track_idx + 1))
        for slot in range(1, 13):
            if slot in t["inserts"]:
                nm, byp = t["inserts"][slot]
                self._emit(f"/3/insertname{slot}", ("*" if byp else "") + nm)
            else:
                self._emit(f"/3/insertname{slot}", "--")
        for idx in range(1, 9):
            if idx in t["sends"]:
                bus, val, disp = t["sends"][idx]
                self._emit(f"/3/sendname{idx}", bus)
                self._emit(f"/3/sendlevel{idx}", val)
                self._emit(f"/3/sendval{idx}", disp)
            else:
                self._emit(f"/3/sendname{idx}", "--")
        self._push_plugin_page()

    def _push_plugin_page(self) -> None:
        t = self._cur_track()
        if not self.focused_plugin or self.focused_plugin not in t["plugins"]:
            self._emit("/3/pluginname", "--")
            self._emit("/3/page#", 1.0)
            for s in range(1, 17):
                self._emit(f"/3/parname{s}", "-")
            return
        pages = t["plugins"][self.focused_plugin]
        self.page_num = max(1, min(len(pages), self.page_num))
        self._emit("/3/pluginname", self.focused_plugin)
        self._emit("/3/page#", float(self.page_num))
        page_map = pages[self.page_num - 1]
        for s in range(1, 17):
            if s in page_map:
                nm, val, disp = page_map[s]
                self._emit(f"/3/parname{s}", nm)
                self._emit(f"/3/par{s}", val)
                self._emit(f"/3/value{s}", disp)
            else:
                self._emit(f"/3/parname{s}", "-")

    def _push_page4(self) -> None:
        t = self._cur_track()
        self._emit("/4/trackname", t["name"])
        self._emit("/4/track#", float(self.track_idx + 1))
        for ctrl, (val, disp) in t["eq"].items():
            self._emit(ctrl, val)
            if ctrl == "/4/lofrq":
                self._emit("/4/lofrqval", disp)
            elif ctrl == "/4/lowq":
                self._emit("/4/loqval", disp)
            elif ctrl == "/4/gain/2":
                self._emit("/4/logainval", disp)
            elif ctrl == "/4/loslvq":
                self._emit("/4/loslvqval", disp)

    def start(self) -> None:
        self._connected = True

    def stop(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def sequence(self) -> int:
        return self._seq

    def latest(self, address: str) -> osc_surface.OSCEcho | None:
        return self._cache.get(address)

    def wait_for_echo(self, address: str, after_seq: int, timeout_s: float = 0.1):
        e = self._cache.get(address)
        return e if (e is not None and e.sequence > after_seq) else None

    def wait_quiet(self, after_seq: int, quiet_s: float = 0.01, max_wait_s: float = 0.05) -> int:
        return self._seq

    def snapshot_cache(self) -> dict[str, osc_surface.OSCEcho]:
        return dict(self._cache)

    def send(self, address: str, arguments=()) -> bool:
        self.sent.append((address, tuple(arguments)))
        if not self._connected:
            return False
        t = self._cur_track()
        if address == "/3":
            self._push_page3()
        elif address == "/4":
            self._push_page4()
        elif address == "/3/track+":
            if self.track_idx + 1 < len(self.tracks):
                self.track_idx += 1
                self.focused_plugin = None
                self.page_num = 1
                self._push_page3()
        elif address == "/3/track-":
            if self.track_idx > 0:
                self.track_idx -= 1
                self.focused_plugin = None
                self.page_num = 1
                self._push_page3()
        elif address.startswith("/3/insertbypass/"):
            rev = int(address.split("/")[3])
            slot = 13 - rev
            if slot in t["inserts"]:
                nm, byp = t["inserts"][slot]
                t["inserts"][slot] = (nm, not byp)
                self._emit(f"/3/insertname{slot}", ("*" if not byp else "") + nm)
        elif address.startswith("/3/mInsertEdit/"):
            rev = int(address.split("/")[3])
            slot = 13 - rev
            if slot in t["inserts"]:
                self.focused_plugin = t["inserts"][slot][0]
                self.page_num = 1
                self._push_plugin_page()
        elif address == "/3/page+":
            if self.focused_plugin and self.focused_plugin in t["plugins"]:
                if self.page_num < len(t["plugins"][self.focused_plugin]):
                    self.page_num += 1
                    self._push_plugin_page()
        elif address == "/3/page-":
            if self.page_num > 1:
                self.page_num -= 1
                self._push_plugin_page()
        elif address.startswith("/3/par"):
            slot = int(address[len("/3/par"):])
            val = float(arguments[0])
            if address in self.drop_echo_for:
                return True
            echo_val = self.conflict_value.get(address, val)
            db = -30.0 + echo_val * 30.0
            disp = f"{db:.1f} dB"
            self._emit(address, echo_val)
            self._emit(f"/3/value{slot}", disp)
        elif address.startswith("/3/sendlevel"):
            idx = int(address[len("/3/sendlevel"):])
            val = float(arguments[0])
            if address in self.drop_echo_for:
                return True
            echo_val = self.conflict_value.get(address, val)
            disp = "-∞ dB" if echo_val <= 0.001 else f"{-48.0 + echo_val * 54.0:.1f} dB"
            if idx in t["sends"]:
                bus = t["sends"][idx][0]
                t["sends"][idx] = (bus, echo_val, disp)
            self._emit(address, echo_val)
            self._emit(f"/3/sendval{idx}", disp)
        elif address.startswith("/4/"):
            val = float(arguments[0])
            if address in self.drop_echo_for:
                return True
            landed = osc_surface.expected_landing(address, val)
            echo_val = self.conflict_value.get(address, landed)
            self._emit(address, echo_val)
            if address == "/4/gain/2":
                self._emit("/4/logainval", f"{-24.0 + echo_val * 48.0:.1f} dB")
            elif address == "/4/loslvq":
                self._emit("/4/loslvqval", f"{0.1 + echo_val * 9.9:.2f}")
        return True


class FakeKeyCmdTransport:
    def __init__(self, port_name: str = "LogicMCP Keys") -> None:
        self.port_name = port_name
        self.sent: list[tuple[int, int, bool]] = []
        self.opened = False

    def ensure_open(self) -> None:
        self.opened = True

    def send_cc(self, cc: int, value: int = 127, release: bool = True) -> list[list[int]]:
        self.ensure_open()
        self.sent.append((cc, value, release))
        out = [[midi_keycmds.CC_STATUS_CH16, cc, value]]
        if release:
            out.append([midi_keycmds.CC_STATUS_CH16, cc, 0])
        return out

    def close(self) -> None:
        self.opened = False


# ---------------------------------------------------------------------------
# 1. OSC Codec Tests
# ---------------------------------------------------------------------------

class TestOSCCodec(unittest.TestCase):
    def test_roundtrip_all_types(self) -> None:
        pkt = osc_surface.encode_osc_message(
            "/3/test", [42, 0.75, "hello", b"\x01\x02\x03", True, False, None]
        )
        msgs = osc_surface.decode_osc_packet(pkt)
        self.assertEqual(len(msgs), 1)
        m = msgs[0]
        self.assertEqual(m.address, "/3/test")
        self.assertEqual(m.arguments[0], 42)
        self.assertAlmostEqual(m.arguments[1], 0.75, places=5)
        self.assertEqual(m.arguments[2], "hello")
        self.assertEqual(m.arguments[3], b"\x01\x02\x03")
        self.assertIs(m.arguments[4], True)
        self.assertIs(m.arguments[5], False)
        self.assertIsNone(m.arguments[6])

    def test_nested_bundle_decode(self) -> None:
        b = osc_surface.encode_osc_bundle(
            [
                osc_surface.OSCMessage("/3/trackname", ("Guitar 1",)),
                osc_surface.OSCMessage("/3/par1", (0.5,)),
            ]
        )
        msgs = osc_surface.decode_osc_packet(b)
        self.assertEqual([m.address for m in msgs], ["/3/trackname", "/3/par1"])
        self.assertEqual(msgs[0].arguments, ("Guitar 1",))
        self.assertAlmostEqual(msgs[1].arguments[0], 0.5, places=5)

    def test_empty_placeholders_normalized_only_on_slot_addresses(self) -> None:
        self.assertEqual(osc_surface.OSCMessage("/3/insertname3", ("--",)).state_arguments, ("",))
        self.assertEqual(osc_surface.OSCMessage("/3/pluginname", ("--",)).state_arguments, ("",))
        self.assertEqual(osc_surface.OSCMessage("/3/sendname1", ("--",)).state_arguments, ("",))
        self.assertEqual(osc_surface.OSCMessage("/3/parname4", ("-",)).state_arguments, ("",))
        # A real track literally named "--" must keep its name!
        self.assertEqual(osc_surface.OSCMessage("/3/trackname", ("--",)).state_arguments, ("--",))

    def test_malformed_packet_raises(self) -> None:
        with self.assertRaises(osc_surface.OSCCodecError):
            osc_surface.decode_osc_packet(b"")
        with self.assertRaises(osc_surface.OSCCodecError):
            osc_surface.encode_osc_message("no-leading-slash", [1.0])


# ---------------------------------------------------------------------------
# 2. Echo-Proof TouchOSC Controller Tests
# ---------------------------------------------------------------------------

class TestTouchOSCController(unittest.TestCase):
    def _ctrl(self, connected: bool = True) -> tuple[FakeOSCLink, osc_surface.TouchOSCController]:
        link = FakeOSCLink(connected=connected)
        ctrl = osc_surface.TouchOSCController(link, echo_timeout_s=0.05, quiet_window_s=0.005, quiet_max_s=0.02, page_wait_s=0.05)
        return link, ctrl

    def test_disconnected_returns_not_applicable(self) -> None:
        _, ctrl = self._ctrl(connected=False)
        res = ctrl.set_plugin_param("Kick", "Compressor", "Threshold", value=0.5)
        self.assertEqual(res.status, "not_applicable")
        self.assertFalse(res.sent)

    def test_track_walk_and_rollback(self) -> None:
        link, ctrl = self._ctrl()
        self.assertEqual(link.track_idx, 0)  # Kick
        res = ctrl.list_inserts("Guitar 1")
        self.assertEqual(res.status, "confirmed")
        self.assertEqual(res.data["track"], "Guitar 1")
        self.assertEqual(len(res.data["plugins"]), 2)
        self.assertTrue(res.data["plugins"][1]["bypassed"])
        # Selection must be walked back to Kick!
        self.assertEqual(link.track_idx, 0)

    def test_toggle_bypass_echo_confirmed_and_master_refused(self) -> None:
        link, ctrl = self._ctrl()
        with self.assertRaises(ValueError):
            ctrl.toggle_plugin_bypass("Master", 1, bypassed=True)

        res = ctrl.toggle_plugin_bypass("Guitar 1", "LA-2A", bypassed=False)
        self.assertEqual(res.status, "confirmed")
        self.assertTrue(res.sent)
        self.assertTrue(res.data["verified"])
        self.assertTrue(res.data["before_bypassed"])
        self.assertFalse(res.data["after_bypassed"])
        self.assertEqual(link.track_idx, 0)  # walked back

    def test_get_plugin_params_walks_pages_and_restores(self) -> None:
        link, ctrl = self._ctrl()
        res = ctrl.get_plugin_params("Kick", "Compressor")
        self.assertEqual(res.status, "confirmed")
        names = [p["name"] for p in res.data["params"]]
        self.assertEqual(names, ["Threshold", "Ratio", "Makeup"])
        self.assertEqual(link.page_num, 1)  # restored to page 1

    def test_set_plugin_param_echo_confirmed_and_conflict_rejected(self) -> None:
        link, ctrl = self._ctrl()
        ok = ctrl.set_plugin_param("Kick", "Compressor", "Makeup", value=0.6)
        self.assertEqual(ok.status, "confirmed")
        self.assertTrue(ok.sent)
        self.assertTrue(ok.data["verified"])

        # Conflict: Logic echoes 0.9 when we sent 0.25 -> must NEVER be confirmed!
        link.conflict_value["/3/par1"] = 0.9
        bad = ctrl.set_plugin_param("Kick", "Compressor", "Threshold", value=0.25)
        self.assertEqual(bad.status, "unverified")
        self.assertTrue(bad.sent)
        self.assertFalse(bad.data["verified"])

        # Out-of-range raw value -> not_applicable (sent=False) for AX fallback
        oob = ctrl.set_plugin_param("Kick", "Compressor", "Threshold", value=5000)
        self.assertEqual(oob.status, "not_applicable")
        self.assertFalse(oob.sent)

    def test_set_plugin_param_display_solver(self) -> None:
        _, ctrl = self._ctrl()
        res = ctrl.set_plugin_param("Kick", "Compressor", "Threshold", value_display="-15.0 dB")
        self.assertEqual(res.status, "confirmed")
        self.assertTrue(res.data["verified"])
        self.assertAlmostEqual(res.data["after"]["value"], 0.5, delta=0.02)

    def test_eq_addresses_and_stepped_control(self) -> None:
        self.assertEqual(osc_surface.eq_addresses("Peak 1", "Q"), ("/4/lowq", "/4/loqval"))
        self.assertEqual(osc_surface.eq_addresses("Peak 1", "Gain"), ("/4/gain/2", "/4/logainval"))
        self.assertIsNone(osc_surface.eq_addresses("Low Cut", "Gain"))
        self.assertIsNone(osc_surface.eq_addresses("High Cut", "Gain"))

        _, ctrl = self._ctrl()
        res = ctrl.set_channel_eq_band("Kick", "Low Shelf", "Q", value=0.333)
        self.assertEqual(res.status, "confirmed")
        self.assertTrue(res.data["verified"])
        expected_grid = round(0.333 * 52.0) / 52.0
        self.assertAlmostEqual(res.data["after"]["control"], expected_grid, places=4)

    def test_send_level_via_osc_and_minus_inf(self) -> None:
        _, ctrl = self._ctrl()
        res = ctrl.set_send_level("Guitar 1", "Bus 1", -12.0)
        self.assertEqual(res.status, "confirmed")
        self.assertTrue(res.data["verified"])
        self.assertAlmostEqual(res.data["after_db"], -12.0, delta=0.4)

        inf_res = ctrl.set_send_level("Guitar 1", 1, float("-inf"))
        self.assertEqual(inf_res.status, "confirmed")
        self.assertEqual(inf_res.data["after_display"], "-∞ dB")

    def test_setup_and_teardown_dry_run_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            plan = osc_surface.setup_osc_surface(confirm=False, config_dir=d)
            self.assertTrue(plan["dry_run"])
            self.assertFalse((d / osc_surface.ENABLE_MARKER_NAME).exists())

            td_plan = osc_surface.teardown_osc_surface(confirm=False, config_dir=d)
            self.assertTrue(td_plan["dry_run"])


# ---------------------------------------------------------------------------
# 3. Route Layer & No-Double-Action Invariant Tests
# ---------------------------------------------------------------------------

class TestRoutes(unittest.TestCase):
    def test_fallback_on_not_applicable_only(self) -> None:
        calls: list[str] = []

        def r_osc():
            calls.append("osc")
            return routes.RouteResult(route="osc", status="not_applicable", sent=False, detail="disconnected")

        def r_ax():
            calls.append("ax")
            return routes.RouteResult(route="ax_window", status="confirmed", sent=True, data={"ok": True})

        res = routes.dispatch_route("plugin.set_param", {"osc": r_osc, "ax_window": r_ax}, env={})
        self.assertEqual(calls, ["osc", "ax"])
        self.assertEqual(res.route, "ax_window")
        self.assertEqual(res.data["route"], "ax_window")
        self.assertEqual(len(res.data["attempted_routes"]), 2)

    def test_no_fallback_after_sent_true(self) -> None:
        calls: list[str] = []

        def r_osc():
            calls.append("osc")
            return routes.RouteResult(route="osc", status="unverified", sent=True, detail="echo timeout")

        def r_ax():
            calls.append("ax")
            return routes.RouteResult(route="ax_window", status="confirmed", sent=True)

        res = routes.dispatch_route("plugin.set_param", {"osc": r_osc, "ax_window": r_ax}, env={})
        self.assertEqual(calls, ["osc"])
        self.assertEqual(res.route, "osc")
        self.assertEqual(res.status, "unverified")

    def test_config_and_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "config.toml").write_text('[routes]\nplugin_set_param = ["ax_window", "osc"]\n', encoding="utf-8")
            self.assertEqual(routes.get_route_order("plugin.set_param", config_dir=d, env={}), ["ax_window", "osc"])

            env_override = {
                "LOGIC_MCP_ROUTES": json.dumps({"plugin.set_param": ["osc", "ax_window"]}),
                "LOGIC_MCP_DISABLE_OSC": "1",
            }
            self.assertEqual(routes.get_route_order("plugin.set_param", config_dir=d, env=env_override), ["ax_window"])


# ---------------------------------------------------------------------------
# 4. MIDI Key Commands Tests
# ---------------------------------------------------------------------------

class TestMIDIKeyCommands(unittest.TestCase):
    def test_port_collision_guard(self) -> None:
        with self.assertRaises(ValueError):
            midi_keycmds.RtMidiKeyCmdTransport(port_name="LogicMCP")
        with mock.patch.dict(os.environ, {"LOGIC_MCP_KEYCMD_PORT": "LogicMCP"}):
            with self.assertRaises(ValueError):
                midi_keycmds.resolve_port_name()

    def test_catalog_bind_run_unbind_and_route_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cat_path = Path(td) / "keycmd_bindings.json"
            tr = FakeKeyCmdTransport()

            # Unbound -> route returns not_applicable, sent=False
            r0 = midi_keycmds.try_run_key_command_route("open_automation_event_list", catalog_path=cat_path, transport=tr)
            self.assertEqual(r0.status, "not_applicable")
            self.assertFalse(r0.sent)

            # Dry run bind writes nothing
            dry = midi_keycmds.bind_key_command("open_automation_event_list", confirm=False, catalog_path=cat_path)
            self.assertTrue(dry["dry_run"])
            self.assertFalse(cat_path.exists())

            # Confirmed bind with mocked AX learner
            def fake_learn(logic_name, cc, transport):
                sent = transport.send_cc(cc)
                return {"command": logic_name, "cc": cc, "sent_bytes": sent, "after_assignment": f"Ch16 CC{cc}", "verified": True}

            bound = midi_keycmds.bind_key_command(
                "open_automation_event_list",
                confirm=True,
                catalog_path=cat_path,
                transport=tr,
                learn_fn=fake_learn,
            )
            self.assertTrue(bound["verified"])
            self.assertEqual(bound["cc"], 20)
            self.assertTrue(cat_path.is_file())

            # Run dry-run vs confirm=True with verifier
            run_dry = midi_keycmds.run_key_command("open_automation_event_list", confirm=False, catalog_path=cat_path, transport=tr)
            self.assertTrue(run_dry["dry_run"])
            self.assertEqual(len(tr.sent), 1)  # only the learn CC so far

            run_live = midi_keycmds.run_key_command(
                "open_automation_event_list",
                confirm=True,
                catalog_path=cat_path,
                transport=tr,
                verifier=lambda: {"verified": True, "window_title": "Automation Event List"},
            )
            self.assertTrue(run_live["sent"])
            self.assertTrue(run_live["verified"])
            self.assertEqual(run_live["sent_bytes"][0], [0xBF, 20, 127])

            # Route now succeeds!
            r1 = midi_keycmds.try_run_key_command_route(
                "open_automation_event_list",
                verifier=lambda: {"verified": True},
                catalog_path=cat_path,
                transport=tr,
            )
            self.assertEqual(r1.status, "confirmed")
            self.assertTrue(r1.sent)

            # Unbind removes from catalog
            unb = midi_keycmds.unbind_key_command("open_automation_event_list", confirm=True, catalog_path=cat_path)
            self.assertIsNotNone(unb["removed"])
            self.assertEqual(midi_keycmds.list_key_command_bindings(catalog_path=cat_path)["bound_count"], 0)


# ---------------------------------------------------------------------------
# 5. Existing Tool Bug Fix Tests
# ---------------------------------------------------------------------------

class TestBugFixes(unittest.TestCase):
    def test_open_plugin_is_idempotent_when_already_open(self) -> None:
        fake_open_btn = object()
        fake_win = object()
        press_calls: list = []

        with mock.patch.object(plugins, "_get_logic_app", return_value=(None, object())), \
             mock.patch.object(plugins, "_find_channel_strip", return_value=(object(), "Guitar 2")), \
             mock.patch.object(plugins, "_get_strip_plugins", return_value=[{"slot": 1, "name": "LA-2A", "bypassed": False, "_open_btn": fake_open_btn}]), \
             mock.patch.object(plugins, "_get_plugin_windows", return_value=[fake_win]), \
             mock.patch.object(plugins, "_plugin_window_meta", return_value={"window_title": "Guitar 2", "plugin_name": "LA-2A", "view": "Controls", "bypassed": False}), \
             mock.patch.object(plugins, "_switch_to_controls_view"), \
             mock.patch.object(plugins, "_parse_controls_rows", return_value=[{"name": "Gain"}]), \
             mock.patch.object(plugins, "_press", side_effect=lambda x: press_calls.append(x)), \
             mock.patch.object(plugins.AS, "AXUIElementPerformAction", return_value=0):
            res = plugins.open_plugin("Guitar 2", "LA-2A", controls_view=True)

        self.assertTrue(res["already_open"])
        self.assertEqual(res["track"], "Guitar 2")
        self.assertEqual(res["plugin_name"], "LA-2A")
        self.assertEqual(press_calls, [], "open_plugin must NOT press _open_btn when window is already open")

    def test_send_bus_label_skips_generic_send_button(self) -> None:
        fake_text = {"AXRole": "AXStaticText", "AXValue": "Bus 3"}
        fake_list = {"AXRole": "AXButton", "AXDescription": "list"}

        def fake_attr(el, name):
            return el.get(name) if isinstance(el, dict) else None

        with mock.patch.object(routing, "_attr", side_effect=fake_attr):
            lbl = routing._extract_send_bus_label("send button", [fake_list, fake_text])
            self.assertEqual(lbl, "Bus 3")
            lbl2 = routing._extract_send_bus_label("Bus 1", [fake_list])
            self.assertEqual(lbl2, "Bus 1")

    def test_inspector_strip_selects_track_first_when_missing(self) -> None:
        selected: list[str] = []
        insp_state = {"current": "Bass"}

        def fake_select(name: str):
            selected.append(name)
            insp_state["current"] = name
            return {"track": name, "verified": True}

        def fake_scan(_insp, track_name: str):
            if insp_state["current"].lower() == track_name.lower():
                return (object(), track_name)
            return None

        with mock.patch.object(routing, "_get_logic_app", return_value=(None, object())), \
             mock.patch.object(routing, "_get_main_window", return_value=object()), \
             mock.patch.object(routing, "_children", return_value=["INSPECTOR"]), \
             mock.patch.object(routing, "_attr", side_effect=lambda el, name: "Inspector" if el == "INSPECTOR" and name == "AXDescription" else None), \
             mock.patch.object(routing, "_scan_inspector_for_track", side_effect=fake_scan), \
             mock.patch.object(routing.time, "sleep"):
            _app, _strip, nm = routing._inspector_strip("Guitar 1", _select_fn=fake_select)

        self.assertEqual(selected, ["Guitar 1"])
        self.assertEqual(nm, "Guitar 1")


if __name__ == "__main__":
    unittest.main()
