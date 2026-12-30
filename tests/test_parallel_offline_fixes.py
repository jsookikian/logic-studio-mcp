"""Offline regression tests for menu calls, EQ band aliases, automation resolution and OSC setup."""
import os
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from logic_studio_mcp import (
    _runtime, automation, automation_ext as au, file_ops, mcu_daemon,
    midi_keycmds, osc_surface, plugins, popup_menu, project_ui, routes,
)


class FakeMenuBackend:
    def __init__(self, tree, enabled=True):
        self.app = {"children": []}
        self.tree = tree
        self.bar = self._build(tree)
        self.enabled = enabled
        self.pressed = []

    def _build(self, tree):
        return {"children": [
            {"title": title, "sub": self._build(sub) if sub is not None else None}
            for title, sub in tree.items()
        ]}

    def attr(self, el, name):
        if name == "AXMenuBar":
            return self.bar
        if name == "AXEnabled":
            return self.enabled
        return None

    def children(self, el):
        if el is None:
            return []
        if "children" in el:
            return el["children"]
        return [el["sub"]] if el.get("sub") else []

    def title(self, el):
        return el.get("title", "")

    def perform(self, el, action):
        self.pressed.append((el.get("title"), action))
        return 0

    def sleep(self, seconds):
        pass


class KeyCommandMenuTests(unittest.TestCase):
    def setUp(self):
        self.opened = []
        self.backend = None

    def _run(self, enabled=True, call=None):
        tree = {
            "Logic Pro": {"Key Commands": {"Edit Assignments…": None}},
            "Window": {"Open Automation Event List": None},
        }
        self.backend = FakeMenuBackend(tree, enabled=enabled)
        app = "app"

        def attr(el, name):
            if el == app:
                if name == "AXWindows":
                    return ["window"] if self.backend.pressed else []
                return None
            if el == "window" and name == "AXTitle":
                return "Key Commands"
            return None

        with ExitStack() as st:
            st.enter_context(mock.patch.object(plugins, "_get_logic_app", return_value=(None, app)))
            st.enter_context(mock.patch.object(plugins, "_attr", side_effect=attr))
            st.enter_context(mock.patch.object(plugins, "_children", return_value=[]))
            st.enter_context(mock.patch.object(popup_menu, "AXBackend", side_effect=lambda a: self.backend))
            st.enter_context(mock.patch.object(file_ops, "_app", return_value=(self.backend, app)))
            from logic_studio_mcp import locale_strings
            st.enter_context(mock.patch.object(locale_strings, "exact", side_effect=lambda a, b: a == b))
            st.enter_context(mock.patch.object(midi_keycmds.time, "sleep"))
            return (call or midi_keycmds._open_key_commands_window)()

    def test_opens_key_commands_with_backend_and_path(self):
        self.assertEqual(self._run(), ("app", "window"))
        self.assertEqual(self.backend.pressed, [("Edit Assignments…", "AXPress")])

    def test_disabled_menu_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            self._run(enabled=False)
        self.assertEqual(self.backend.pressed, [])

    def test_automation_event_list_menu_route_uses_backend(self):
        def call():
            def capture(operation, handlers, **kw):
                result = handlers["menu"]()
                self.assertEqual(result.status, "confirmed", result.detail)
                return routes.RouteResult(route="menu", status="confirmed", data={"ok": True})

            with mock.patch.object(routes, "dispatch_route", side_effect=capture), \
                 mock.patch.object(automation, "_find_automation_event_list_window", return_value={"verified": True}):
                return automation.open_automation_event_list()

        self._run(call=call)
        self.assertEqual(self.backend.pressed, [("Open Automation Event List", "AXPress")])


class EqualizerAliasTests(unittest.TestCase):
    def test_all_bands_accept_normalized_aliases(self):
        for canonical in osc_surface.EQ_BAND_PREFIXES:
            variants = [
                canonical, canonical.lower(), canonical.upper(),
                canonical.replace(" ", ""), canonical.replace(" ", "_"),
                canonical.replace(" ", "-"), "  " + canonical.lower() + "  ",
            ]
            for value in variants:
                with self.subTest(value=value):
                    self.assertEqual(osc_surface.canonical_eq_band(value), canonical)
                    self.assertEqual(osc_surface.eq_addresses(value, "Frequency"),
                                     osc_surface.eq_addresses(canonical, "Frequency"))

    def test_existing_and_normalized_aliases(self):
        self.assertEqual(osc_surface.canonical_eq_band("HPF"), "Low Cut")
        self.assertEqual(osc_surface.canonical_eq_band("band_2"), "Peak 2")
        self.assertEqual(osc_surface.canonical_eq_band("low-mid"), "Peak 2")

    def test_unknown_and_ambiguous_names_rejected(self):
        for value in ("", "peak", "peak5", "---", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                osc_surface.canonical_eq_band(value)
        with mock.patch.dict(osc_surface.EQ_BAND_ALIASES, {"shared-name": "Peak 1", "shared_name": "Peak 2"}):
            with self.assertRaisesRegex(ValueError, "Ambiguous"):
                osc_surface.canonical_eq_band("sharedname")

    def _ax_dispatch(self):
        original = routes.dispatch_route

        def run(operation, handlers):
            return original(operation, handlers, env={"LOGIC_MCP_DISABLE_OSC": "1"})
        return mock.patch.object(routes, "dispatch_route", side_effect=run)

    def test_ax_get_and_set_use_canonical_name(self):
        with self._ax_dispatch(), \
             mock.patch.object(plugins, "get_plugin_params", return_value={
                 "track": "Track A",
                 "params": [{"name": "Peak 1 Gain", "value": 0.5}, {"name": "Peak 2 Gain", "value": 0.5}],
             }), \
             mock.patch.object(plugins, "_set_plugin_param_ax", return_value={"verified": True}) as setter:
            got = plugins.get_channel_eq_band("Track A", "peak1")
            self.assertEqual(got["band"], "Peak 1")
            self.assertEqual([p["name"] for p in got["parameters"]], ["Peak 1 Gain"])
            plugins.set_channel_eq_band("Track A", "peak_1", "gain", value_display="+3 dB")
            self.assertEqual(setter.call_args.kwargs["param_name"], "Peak 1 gain")

    def test_invalid_band_does_not_open_ax_or_use_osc(self):
        with mock.patch.object(plugins, "get_plugin_params") as get, \
             mock.patch.object(plugins, "_set_plugin_param_ax") as setter, \
             mock.patch.object(plugins, "_osc_controller_or_none") as ctrl:
            with self.assertRaises(ValueError):
                plugins.get_channel_eq_band("Track A", "unknown")
            with self.assertRaises(ValueError):
                plugins.set_channel_eq_band("Track A", "unknown", "gain", value=0.5)
            get.assert_not_called()
            setter.assert_not_called()
            ctrl.assert_not_called()


def menu_items(paths, checked=()):
    items = []
    for p in paths:
        items.append({"path": list(p), "title": p[-1], "has_submenu": False,
                      "checked": list(p) in [list(c) for c in checked], "enabled": True})
    return items


RECORDED = [
    ["Volume"], ["Display off"], ["Cycle Through"], ["Automation"], ["Volume"],
    ["Main", "Volume", "Absolute"], ["Main", "Volume", "Relative (±)"],
    ["Main", "Pan", "Absolute"], ["Main", "Pan", "Relative (±)"],
    ["Main", "Solo"], ["Main", "Mute"],
]


class AutomationResolutionTests(unittest.TestCase):
    def test_recorded_duplicate_volume_and_pan(self):
        items = menu_items(RECORDED + [["Pan"], ["pan"]])
        self.assertEqual(au.resolve_parameter(items, au.automation_parameter("volume")), ["Volume"])
        self.assertEqual(au.resolve_parameter(items, au.automation_parameter("pan")), ["Pan"])

    def test_distinct_plugin_instances_remain_ambiguous(self):
        items = menu_items([
            ["1 Channel EQ", "Gain"], ["2 Channel EQ", "Gain"],
            ["1 Channel EQ", "Absolute"], ["2 Channel EQ", "Absolute"],
        ])
        for param in ("Gain", "Absolute"):
            with self.subTest(param=param), self.assertRaisesRegex(ValueError, "ambiguous"):
                au.resolve_parameter(items, au.automation_parameter(param, "Channel EQ"))
        self.assertEqual(au.resolve_parameter(items, au.automation_parameter("Gain", "2 Channel EQ")),
                         ["2 Channel EQ", "Gain"])

    def test_identical_plugin_paths_are_deduplicated(self):
        items = menu_items([["1 Compressor", "Threshold"], ["1 Compressor", "Threshold"]])
        self.assertEqual(au.resolve_parameter(items, au.automation_parameter("Threshold", "Compressor")),
                         ["1 Compressor", "Threshold"])

    def _select(self, checked, displayed="Volume"):
        b = mock.Mock()
        b.attr.return_value = displayed
        reads = [
            {"items": menu_items(RECORDED), "checked_paths": []},
            {"items": menu_items(RECORDED), "checked_paths": checked},
        ]
        with mock.patch.object(au, "_show_lane", return_value=("header", "Track A", "control")), \
             mock.patch.object(popup_menu, "read_popup", side_effect=reads), \
             mock.patch.object(project_ui, "press_popup_item") as press:
            result = au._set_lane(b, "Track A", au.automation_parameter("volume"))
        press.assert_called_once_with(b, "control", ["Volume"])
        return result

    def test_duplicate_checked_entries_verify(self):
        self.assertTrue(self._select([["Volume"], ["Volume"]])["verified"])

    def test_displayed_parameter_fallback(self):
        self.assertTrue(self._select([["Volume"], ["Main", "Volume", "Absolute"]], "Volume")["verified"])
        self.assertFalse(self._select([], "Pan")["verified"])
        self.assertFalse(self._select([], "Main > Volume > Relative (±)")["verified"])

    def test_different_checked_parameter_is_not_verified(self):
        self.assertFalse(self._select([["Pan"]], "Volume")["verified"])

    def test_waits_for_automation_control_to_appear(self):
        b = mock.Mock()
        with mock.patch.object(au, "_automation_visible", return_value=False), \
             mock.patch.object(project_ui, "press_menu"), \
             mock.patch.object(au, "_header", return_value=("header", "Track A")), \
             mock.patch.object(au, "_parameter_control", return_value=None), \
             mock.patch.object(project_ui, "walk", return_value=[]), \
             mock.patch.object(project_ui, "find_control", side_effect=[None, "control"]):
            self.assertEqual(au._show_lane(b, "Track A"), ("header", "Track A", "control"))


class PersistentOSCSetupTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.td = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.cfgdir = Path(self.td)
        env = {k: v for k, v in os.environ.items() if not k.startswith("LOGIC_MCP_OSC") and k != "LOGIC_MCP_DISABLE_OSC"}
        self.stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
        self.stack.enter_context(mock.patch.object(_runtime, "osc_surface", None))
        self.stack.enter_context(mock.patch.object(osc_surface, "detect_lan_ipv4", return_value="192.0.2.10"))
        self.stack.enter_context(mock.patch.object(osc_surface.time, "sleep"))
        self.daemon = object.__new__(mcu_daemon.McuDaemonServer)
        self.daemon._osc = None
        self.daemon_running = True
        self.calls = []
        self.adverts = []
        self.name = osc_surface.DEFAULT_SERVICE_NAME

        self.stack.enter_context(mock.patch.object(
            mcu_daemon, "daemon_status", side_effect=lambda *a, **k: {"running": self.daemon_running}))
        self.ensure = self.stack.enter_context(mock.patch.object(
            mcu_daemon, "ensure_daemon_running", side_effect=self._ensure))
        self.stack.enter_context(mock.patch.object(mcu_daemon, "daemon_rpc", side_effect=self._rpc))
        self.stack.enter_context(mock.patch.object(
            osc_surface, "_find_existing_advert_pids", side_effect=lambda name: list(self.adverts)))
        self.kill = self.stack.enter_context(mock.patch.object(osc_surface.os, "kill"))
        self.popen = self.stack.enter_context(mock.patch.object(osc_surface.subprocess, "Popen"))
        self.default_cfg = osc_surface._osc_config(self.cfgdir)
        self.stack.enter_context(mock.patch.object(
            osc_surface, "_osc_config", side_effect=lambda config_dir=None: dict(self.default_cfg)))

    def _ensure(self, *a, **k):
        self.daemon_running = True
        return {"running": True}

    def _rpc(self, req, **kwargs):
        self.calls.append(req["cmd"])
        try:
            return self.daemon._handle_request(req)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _existing(self, healthy=True, connected=True):
        s = osc_surface.UDPOSCSurface()
        s._sock = mock.Mock()
        s._sock.fileno.return_value = 5
        s._running = True
        s._host_ip = "192.0.2.10"
        s._logic_addr = ("192.0.2.10", s.logic_port)
        s._thread = mock.Mock(spec=threading.Thread)
        s._thread.is_alive.return_value = healthy
        if connected:
            s._last_receive = osc_surface.time.monotonic()
        self.daemon._osc = s
        self.adverts = [(123, f"/usr/bin/dns-sd -P {s.service_name} _osc._udp local {s.port} {s.proxy_host} {s._host_ip}")]
        return s

    def setup_surface(self, **kw):
        return osc_surface.setup_osc_surface(confirm=True, config_dir=self.cfgdir, **kw)

    def test_reuses_daemon_surface_repeatedly(self):
        s = self._existing()
        sock = s._sock
        for _ in range(2):
            res = self.setup_surface()
            self.assertTrue(res["start"]["reused"])
            self.assertTrue(res["start"]["hosted_in_daemon"])
            self.assertEqual(res["start"]["advert"], "adopted_existing")
            self.assertTrue(res["status"]["running"])
        self.assertIs(self.daemon._osc, s)
        sock.bind.assert_not_called()
        sock.close.assert_not_called()
        sock.sendto.assert_not_called()
        self.ensure.assert_not_called()
        self.kill.assert_not_called()
        self.popen.assert_not_called()
        self.assertIsNone(_runtime.osc_surface)
        self.assertTrue((self.cfgdir / osc_surface.ENABLE_MARKER_NAME).is_file())

    def test_reuses_older_daemon_without_health_field(self):
        s = self._existing()
        old = s.status_dict()
        old.pop("healthy")
        with mock.patch.object(s, "status_dict", side_effect=lambda: dict(old)):
            res = self.setup_surface()
        self.assertTrue(res["start"]["reused"])

    def test_idle_but_healthy_surface_is_reused_and_pinged(self):
        s = self._existing(connected=False)
        res = self.setup_surface()
        self.assertTrue(res["start"]["reused"])
        s._sock.sendto.assert_called_once()
        s._sock.close.assert_not_called()

    def test_conflicting_settings_leave_surface_unchanged(self):
        s = self._existing()
        with self.assertRaisesRegex(RuntimeError, "different settings"):
            self.setup_surface(port=9100)
        self.assertIs(self.daemon._osc, s)
        s._sock.close.assert_not_called()
        self.assertFalse((self.cfgdir / osc_surface.ENABLE_MARKER_NAME).exists())

    def test_unhealthy_surface_is_not_replaced(self):
        s = self._existing(healthy=False)
        with self.assertRaisesRegex(RuntimeError, "not healthy"):
            self.setup_surface()
        self.assertIs(self.daemon._osc, s)
        s._sock.close.assert_not_called()
        self.popen.assert_not_called()
        self.assertIsNone(_runtime.osc_surface)

    def test_conflicting_advert_is_never_withdrawn(self):
        self._existing()
        self.adverts = [(123, f"/usr/bin/dns-sd -P {self.name} _osc._udp local 9000 other.local 192.0.2.11")]
        with mock.patch.object(osc_surface, "_is_logic_running", return_value=False):
            res = self.setup_surface()
        self.assertEqual(res["start"]["advert"], "conflict_existing_advert_left_unchanged")
        self.kill.assert_not_called()
        self.popen.assert_not_called()

    def test_missing_advert_is_created_without_replacing_listener(self):
        s = self._existing()
        self.adverts = []
        res = self.setup_surface()
        self.assertEqual(res["start"]["advert"], "started_supervised")
        launched = [c for c in self.popen.call_args_list if c.args and c.args[0][0] == "/bin/sh"]
        self.assertEqual(len(launched), 1)
        self.assertIs(self.daemon._osc, s)
        s._sock.bind.assert_not_called()

    def _fake_start(self):
        def start(surface, advertise=True):
            surface._running = True
            surface._sock = mock.Mock()
            surface._sock.fileno.return_value = 5
            surface._thread = mock.Mock()
            surface._thread.is_alive.return_value = True
            surface._host_ip = "192.0.2.10"
            surface._logic_addr = ("192.0.2.10", surface.logic_port)
            return {"started": True, "advert": "started_supervised", "port": surface.port}
        return mock.patch.object(osc_surface.UDPOSCSurface, "start", autospec=True, side_effect=start)

    def test_new_setup_starts_in_daemon(self):
        self.daemon_running = False
        with self._fake_start() as start:
            res = self.setup_surface()
        self.ensure.assert_called_once()
        start.assert_called_once()
        self.assertFalse(res["start"]["reused"])
        self.assertTrue(res["status"]["hosted_in_daemon"])
        self.assertIsNotNone(self.daemon._osc)
        self.assertIsNone(_runtime.osc_surface)

    def test_new_custom_setup_passes_settings_to_daemon(self):
        with self._fake_start():
            res = self.setup_surface(port=9100, service_name="Custom [iPad] (TouchOSC)")
        self.assertEqual(res["status"]["port"], 9100)
        self.assertEqual(self.daemon._osc.service_name, "Custom [iPad] (TouchOSC)")

    def test_foreign_port_conflict_is_reported_by_daemon(self):
        with mock.patch.object(osc_surface.UDPOSCSurface, "start",
                               side_effect=OSError(48, "Address already in use")):
            with self.assertRaisesRegex(RuntimeError, "Address already in use"):
                self.setup_surface()
        self.assertIsNone(_runtime.osc_surface)
        self.popen.assert_not_called()

    def test_status_and_teardown_use_daemon_and_keep_advert(self):
        s = self._existing()
        sock = s._sock
        self.setup_surface()
        with mock.patch.object(osc_surface, "_is_logic_running", return_value=True):
            st = osc_surface.osc_surface_status(config_dir=self.cfgdir)
            self.assertTrue(st["surface"]["running"])
            self.assertTrue(st["surface"]["hosted_in_daemon"])
            out = osc_surface.teardown_osc_surface(confirm=True, config_dir=self.cfgdir)
        self.assertTrue(out["daemon_surface_stopped"])
        sock.close.assert_called_once()
        self.assertIsNone(self.daemon._osc)
        self.kill.assert_not_called()

    def test_older_daemon_teardown_reports_error_without_removing_marker(self):
        self._existing()
        self.setup_surface()
        original = self._rpc

        def rpc(req, **kw):
            if req["cmd"] == "osc_stop":
                return {"ok": False, "error": "Unknown command: 'osc_stop'"}
            return original(req, **kw)

        with mock.patch.object(mcu_daemon, "daemon_rpc", side_effect=rpc), \
             mock.patch.object(osc_surface, "_is_logic_running", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "Could not stop"):
                osc_surface.teardown_osc_surface(confirm=True, config_dir=self.cfgdir)
        self.assertTrue((self.cfgdir / osc_surface.ENABLE_MARKER_NAME).exists())

    def test_dry_run_does_not_contact_daemon(self):
        out = osc_surface.setup_osc_surface(config_dir=self.cfgdir)
        self.assertTrue(out["dry_run"])
        self.assertEqual(self.calls, [])

    def test_reuses_local_surface_in_direct_mode(self):
        s = self._existing()
        self.daemon._osc = None
        with mock.patch.dict(os.environ, {"LOGIC_MCP_OSC_DIRECT": "1"}), \
             mock.patch.object(_runtime, "osc_surface", s):
            res = self.setup_surface()
        self.assertTrue(res["start"]["reused"])
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
