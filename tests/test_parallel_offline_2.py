"""Offline regression tests for test isolation, channel strip Setting controls and hidden tracks."""
from __future__ import annotations

import ctypes
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from logic_studio_mcp import _offline_guard as guard
from logic_studio_mcp import advanced, file_ops, popup_menu as pm, tracks_mgmt as tm
from logic_studio_mcp import channel_strip_settings as css


class El:
    def __init__(self, role, desc="", children=(), y=0, w=58, h=18, title="", value=None):
        self.a = {"AXRole": role, "AXDescription": desc, "AXTitle": title, "AXValue": value, "AXEnabled": True}
        self.children = list(children)
        self.rect = (0.0, float(y), float(w), float(h))

    def attr(self, name):
        return self.children if name == "AXChildren" else self.a.get(name)


def children(el):
    return [] if el is None else list(el.children)


def strip(name, setting=None):
    if setting is None:
        setting = El("AXButton", "setting", y=100)
    return El("AXLayoutItem", name, [
        El("AXTextField", "name", y=900, value=name),
        El("AXButton", "Stereo Output", y=600),
        El("AXButton", "Input 1", y=300),
        El("AXGroup", "EQ", [El("AXButton", "open", y=200)], y=200, h=60),
        setting,
    ])


class ChannelStripTests(unittest.TestCase):
    def setUp(self):
        from logic_studio_mcp import architecture as a
        st = ExitStack()
        self.addCleanup(st.close)
        self.app = object()
        for name, fn in {
            "_attr": lambda el, k: None if el is None else el.attr(k),
            "_children": children,
            "_rect": lambda el: el.rect,
        }.items():
            st.enter_context(mock.patch.object(a, name, side_effect=fn))
        self.output = strip("Output")
        self.target = strip("Track A")
        self.list = El("AXList", children=[self.output, self.target])
        self.window = El("AXWindow", children=[El("AXGroup", "Inspector", [self.list])])
        self.mixer = El("AXLayoutArea", "Mixer")
        st.enter_context(mock.patch.object(a, "_get_main_window", return_value=self.window))
        st.enter_context(mock.patch.object(a, "_get_mixer_layout_area", return_value=self.mixer))
        self.get = st.enter_context(
            mock.patch.object(a, "_get_strip_for_track", side_effect=lambda t: (self.app, self.target, "Track A")))

    def use(self, target):
        self.target = target
        self.list.children[:] = [self.output, target]

    def test_default_setting_control_is_unchanged(self):
        self.assertEqual(css.locate("Track A"), (self.app, self.target.children[-1], "Track A", False))

    def test_named_setting_uses_control_above_eq(self):
        named = El("AXButton", "User Preset", y=100)
        self.use(strip("Track A", named))
        self.assertEqual(css.locate("Track A"), (self.app, named, "Track A", True))

    def test_alternative_roles_and_nested_labels(self):
        for control in (
            El("AXPopUpButton", "setting", y=100),
            El("AXMenuButton", "setting, User Preset", y=100),
            El("AXGroup", "setting", [El("AXButton", "", y=100)], y=100),
        ):
            with self.subTest(role=control.a["AXRole"]):
                self.use(strip("Track A", control))
                _, found, _, positional = css.locate("Track A")
                expected = control.children[0] if control.a["AXRole"] == "AXGroup" else control
                self.assertIs(found, expected)
                self.assertFalse(positional)

    def test_does_not_use_neighboring_output_strip(self):
        named = El("AXButton", "User Preset", y=100)
        self.use(strip("Track A", named))
        self.get.side_effect = lambda t: (self.app, self.output, "Track A")
        self.assertIs(css.locate("Track A")[1], named)

    def test_falls_back_to_same_track_in_mixer(self):
        self.use(El("AXLayoutItem", "Track A", [El("AXTextField", "name", value="Track A")]))
        same = strip("Track A")
        self.mixer.children = [strip("Track B"), same]
        self.assertIs(css.locate("Track A")[1], same.children[-1])

    def test_missing_control_reports_actual_controls(self):
        self.use(El("AXLayoutItem", "Track A", [El("AXButton", "mute")]))
        with self.assertRaisesRegex(RuntimeError, "mute"):
            css.locate("Track A")

    def test_positional_control_menu_is_checked(self):
        named = El("AXButton", "User Preset", y=100)

        class B(pm.AXBackend):
            def attr(self, el, name):
                return el.attr(name)

        for titles, valid in ((["Copy Channel Strip Setting", "Save Channel Strip Setting as…"], True),
                              (["Input 1", "Bus 1"], False)):
            menu = El("AXMenu", children=[El("AXMenuItem", title=t) for t in titles])
            with mock.patch.object(pm, "AXBackend", B), \
                 mock.patch.object(pm, "_open_popup", return_value=(menu, "AXPress")), \
                 mock.patch.object(pm, "close_menus") as close:
                b = css.backend(self.app, named, "Track A", True)
                if valid:
                    self.assertEqual(pm.open_popup(b, named), (menu, "AXPress"))
                    close.assert_not_called()
                else:
                    with self.assertRaisesRegex(RuntimeError, "did not open the channel strip Setting menu"):
                        pm.open_popup(b, named)
                    close.assert_called_once_with(b, [menu])

    def test_all_four_tools_use_shared_lookup(self):
        named = El("AXButton", "User Preset", y=100)
        self.use(strip("Track A", named))
        with mock.patch.object(css, "backend", return_value=mock.Mock()), \
             mock.patch.object(pm, "read_popup", return_value={"items": [], "checked_paths": [], "menu_closed": True}) as rd, \
             mock.patch.object(pm, "select_popup_path", return_value={"matched_path": ["User Preset"]}) as sel, \
             mock.patch.object(advanced, "_read_plugin_names", return_value=[]):
            file_ops.list_channel_strip_settings("Track A")
            file_ops.save_channel_strip_setting("Track A", "New", confirm=False)
            file_ops.load_channel_strip_setting("Track A", "User Preset", confirm=True)
        self.assertEqual([c.args[1] for c in rd.call_args_list], [named, named])
        self.assertIs(sel.call_args.args[1], named)

        menu = El("AXMenu", children=[El("AXMenuItem", title="Copy Channel Strip Setting")])
        with mock.patch.object(advanced, "_close_open_menus"), \
             mock.patch.object(advanced, "_ax_thread", side_effect=lambda fn, *a, **k: None), \
             mock.patch.object(advanced, "_wait_open_menu", return_value=menu), \
             mock.patch.object(advanced, "_children", side_effect=children), \
             mock.patch.object(advanced, "_attr", side_effect=lambda e, k: e.attr(k)), \
             mock.patch.object(advanced, "AS") as ax, \
             mock.patch.object(advanced.time, "sleep"):
            ax.AXUIElementPerformAction.return_value = 0
            self.assertEqual(advanced._click_setting_menu_item("Track A", "Copy Channel Strip Setting"), ("Track A", 0))
            ax.AXUIElementPerformAction.assert_called_once_with(menu.children[0], "AXPress")

    def test_save_retry_refreshes_control_without_clicking(self):
        first, fresh, b1, b2, menu = object(), object(), object(), object(), object()
        with mock.patch.object(pm, "open_popup", side_effect=[pm.PopupMenuError("failed"), (menu, "AXPress")]) as op, \
             mock.patch.object(css, "locate", return_value=(self.app, fresh, "Track A", True)), \
             mock.patch.object(css, "backend", return_value=b2):
            self.assertEqual(css.open_for_save("Track A", b1, first, "Track A"), (b2, fresh, menu))
        self.assertEqual(op.call_args, mock.call(b2, fresh, allow_click=False))

    def test_save_verifies_new_file_and_refreshes_readback(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            save_item = El("AXMenuItem", title="Save Channel Strip Setting as…")
            menu = El("AXMenu", children=[save_item])
            field = El("AXTextField")
            field.a["AXIdentifier"] = "saveAsNameTextField"
            dialog = El("AXWindow", children=[field])
            b = mock.Mock()
            b.role.side_effect = lambda e: e.attr("AXRole")
            b.attr.side_effect = lambda e, k: e.attr(k)
            b.children.side_effect = children

            def files(name):
                p = folder / (name + ".cst")
                return {str(p): (p.stat().st_mtime_ns, p.stat().st_size)} if p.exists() else {}

            def press(backend, dlg, titles):
                (folder / "New.cst").write_bytes(b"setting")
                return "Save"

            lookup = iter([(b, self.target.children[-1], "Track A"), (b, "fresh", "Track A")])
            with mock.patch.object(file_ops, "_saved_strip_files", side_effect=files), \
                 mock.patch.object(file_ops, "_setting_button", side_effect=lambda t: next(lookup)), \
                 mock.patch.object(pm, "open_popup", return_value=(menu, "AXPress")), \
                 mock.patch.object(pm, "walk_menu", return_value=[{"title": "Save Channel Strip Setting as…", "_el": save_item}]), \
                 mock.patch.object(pm, "close_menus"), \
                 mock.patch.object(file_ops, "_wait_dialog", side_effect=[dialog, None]), \
                 mock.patch.object(file_ops, "_press_button", side_effect=press), \
                 mock.patch.object(pm, "read_popup", return_value={"items": []}) as rd:
                res = file_ops.save_channel_strip_setting("Track A", "New", confirm=True)
            self.assertTrue(res["verified"])
            self.assertEqual(res["saved_file"], str(folder / "New.cst"))
            self.assertEqual(rd.call_args.args[1], "fresh")


class HideModel:
    def __init__(self, commands=(), other=(), context=False):
        self.context = context
        self.hidden = set()
        self.show_hidden = False
        self.selected = []
        self.events = []
        self.headers = {}
        self.paths = {}
        top = []
        for title in list(commands) + ["Toggle Hide View", "Hide Track Alternatives"]:
            e = El("AXMenuItem", title=title)
            top.append(e)
            self.paths[("Track", title)] = e
        if other:
            nested = []
            for title in other:
                e = El("AXMenuItem", title=title)
                nested.append(e)
                self.paths[("Track", "Other", title)] = e
            top.append(El("AXMenuItem", title="Other", children=[El("AXMenu", children=nested)]))
        self.mb = El("AXMenuBar", children=[El("AXMenuBarItem", children=[El("AXMenu", children=top)], title="Track")])
        for n in ("Track A", "Track B"):
            h = El("AXLayoutItem", n)
            h.track = n
            h.button = El("AXCheckBox", "hide", value=0)
            h.button.track = n
            self.headers[n] = h
        self.app = self
        self.sync()

    def sync(self):
        for n, h in self.headers.items():
            h.button.a["AXValue"] = int(n in self.hidden)
            h.children = [h.button] if self.show_hidden else []

    def names(self, app=None):
        return [n for n in self.headers if self.show_hidden or n not in self.hidden]

    def select(self, app, names):
        self.selected = list(names)
        return list(names)

    def find(self, app, track):
        if track not in self.names():
            raise ValueError(track)
        return self.headers[track], track

    def press(self, app, candidates):
        for path in candidates:
            if tuple(path) in self.paths:
                self.perform(self.paths[tuple(path)], "AXPress")
                return {"path": list(path), "pressed": True}
        raise RuntimeError(f"missing {candidates}")

    def attr(self, el, name):
        if el is self:
            return self.mb if name == "AXMenuBar" else None
        return el.attr(name)

    def children(self, el):
        return children(el)

    def role(self, el):
        return el.attr("AXRole")

    def title(self, el):
        return el.attr("AXTitle")

    def sleep(self, seconds):
        pass

    def actions(self, el):
        return ["AXShowMenu"] if self.context else []

    def perform(self, el, action, timeout=4.0):
        if action == "AXShowMenu":
            el.children.append(El("AXMenu", children=[El("AXMenuItem", title="Hide Selected Track")]))
        elif action == "AXCancel":
            self.sync()
        elif el.attr("AXRole") == "AXCheckBox":
            self.events.append(("button", el.track))
            self.hidden.symmetric_difference_update({el.track})
            self.sync()
        elif el.attr("AXTitle") == "Toggle Hide View":
            self.show_hidden = not self.show_hidden
            self.events.append("toggle")
            self.sync()
        elif el.attr("AXTitle") in tm._HIDE_COMMANDS:
            self.events.append(el.attr("AXTitle"))
            self.hidden.update(self.selected)
            self.sync()
        else:
            raise AssertionError(f"Unexpected action {action} on {el.attr('AXTitle')}")
        return 0


class HiddenTrackTests(unittest.TestCase):
    def model(self, **kw):
        from logic_studio_mcp import appearance
        m = HideModel(**kw)
        st = ExitStack()
        self.addCleanup(st.close)
        for obj, name, opts in (
            (tm, "_app", {"return_value": m}),
            (tm, "_names", {"side_effect": m.names}),
            (tm, "_select", {"side_effect": m.select}),
            (tm, "_press_menu", {"side_effect": m.press}),
            (tm.time, "sleep", {}),
            (pm, "AXBackend", {"side_effect": lambda app: m}),
            (pm, "find_open_menus", {"return_value": []}),
            (appearance, "_find_header", {"side_effect": m.find}),
            (appearance, "_attr", {"side_effect": lambda e, k: e.attr(k)}),
            (appearance, "_children", {"side_effect": children}),
            (appearance, "selected_tracks", {"side_effect": lambda: list(m.selected)}),
        ):
            st.enter_context(mock.patch.object(obj, name, **opts))
        from logic_studio_mcp import locale_strings
        st.enter_context(mock.patch.object(locale_strings, "current_locale", return_value="en"))
        self.click = st.enter_context(mock.patch.object(appearance, "_click"))
        return m

    def roundtrip(self, m, tracks):
        res = tm.set_track_hidden(tracks, hidden=True, confirm=True)
        self.assertTrue(res["verified"], res)
        self.assertEqual(m.hidden, set(tracks))
        res2 = tm.set_track_hidden(tracks, hidden=False, confirm=True)
        self.assertTrue(res2["verified"], res2)
        self.assertEqual(m.hidden, set())
        self.assertFalse(m.show_hidden)
        self.click.assert_not_called()
        return res

    def test_plural_menu(self):
        m = self.model(commands=["Hide Selected Tracks"])
        self.roundtrip(m, ["Track A", "Track B"])
        self.assertIn("Hide Selected Tracks", m.events)

    def test_singular_menu(self):
        m = self.model(commands=["Hide Selected Track"])
        self.roundtrip(m, ["Track B"])
        self.assertIn("Hide Selected Track", m.events)

    def test_track_other_submenu(self):
        m = self.model(other=["Hide Selected Tracks"])
        res = self.roundtrip(m, ["Track B"])
        self.assertEqual(res["menu"]["path"], ["Track", "Other", "Hide Selected Tracks"])

    def test_context_menu_fallback(self):
        m = self.model(context=True)
        res = self.roundtrip(m, ["Track B"])
        self.assertEqual(res["menu"]["path"][0], "Track header Track B")

    def test_header_button_fallback_ignores_unrelated_hide_commands(self):
        m = self.model()
        self.roundtrip(m, ["Track B"])
        self.assertIn(("button", "Track B"), m.events)
        self.assertNotIn(("button", "Track A"), m.events)

    def test_refuses_to_hide_extra_selected_tracks(self):
        m = self.model(commands=["Hide Selected Tracks"])
        with mock.patch.object(tm, "_select", side_effect=lambda app, n: m.select(app, ["Track A", "Track B"])):
            with self.assertRaisesRegex(RuntimeError, "no tracks were hidden"):
                tm.set_track_hidden(["Track B"], confirm=True)
        self.assertEqual(m.hidden, set())


class OfflineGuardTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(guard.installed(), "Refusing to exercise live entry points without the offline guard")
        self.start = len(guard.violations)
        self.addCleanup(self._mark_expected)

    def _mark_expected(self):
        for v in guard.violations[self.start:]:
            v["expected"] = True

    def test_logic_activation_and_accessibility_are_blocked(self):
        if sys.platform != "darwin":
            self.skipTest("macOS frameworks")
        import ApplicationServices as AS
        from logic_studio_mcp import plugins
        with self.assertRaises(guard.OfflineAccessError):
            plugins._get_logic_app(activate=True)
        with self.assertRaises(guard.OfflineAccessError):
            AS.AXUIElementPerformAction(None, "AXPress")

    def test_midi_is_blocked(self):
        import rtmidi
        with self.assertRaises(guard.OfflineAccessError):
            rtmidi.MidiOut()
        with self.assertRaises(guard.OfflineAccessError):
            rtmidi.MidiIn()
        with self.assertRaises(guard.OfflineAccessError):
            ctypes.CDLL("/System/Library/Frameworks/CoreMIDI.framework/CoreMIDI")


    def test_daemon_and_osc_are_blocked_but_test_sockets_work(self):
        from logic_studio_mcp import mcu_daemon
        with self.assertRaises(ConnectionRefusedError):
            mcu_daemon._rpc_once({"cmd": "ping"})
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            with self.assertRaises(guard.OfflineAccessError):
                s.sendto(b"test", ("127.0.0.1", 7000))
        with tempfile.TemporaryDirectory(prefix="lsm-", dir="/tmp") as td:
            path = os.path.join(td, "test.sock")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    server.bind(path)
                    server.listen(1)
                    client.connect(path)


    def test_live_subprocesses_are_blocked(self):
        commands = [["/usr/bin/osascript", "-e", ""], [sys.executable, "-m", "logic_studio_mcp.mcu_daemon"]]
        for cmd in commands:
            with self.subTest(cmd=cmd):
                with self.assertRaises(guard.OfflineAccessError):
                    subprocess.run(cmd, check=False)

    def test_child_process_inherits_guard_with_custom_environment(self):
        env = {"PYTHONPATH": str(Path(guard.__file__).resolve().parents[1])}
        code = "from logic_studio_mcp import _offline_guard as g; print(g.installed())"
        p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "True")


    def test_direct_test_script_enables_guard(self):
        root = Path(__file__).resolve().parents[1]
        env = {"PYTHONPATH": str(root / "src")}
        p = subprocess.run(
            [sys.executable, "tests/test_parallel_offline_2.py", "OfflineGuardTests.test_midi_is_blocked"],
            cwd=str(root), env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
