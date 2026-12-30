"""Offline unit tests for parallel-offline-5 fixes:
- channel strip save/load/list (probe_submenus=False, fast _wait_dialog exit)
- copy_channel_strip_setting (no full-tree menu walk, 2 locates, fast polling)
- set_plugin_sidechain (submenu selection/activation, bounded _ax_thread timeout)
- history.redo / history.undo (Edit > Undo History live button fallback for stale Edit menu)
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from logic_studio_mcp import advanced, file_ops, history, popup_menu as pm


class FakeEl:
    def __init__(self, role: str, title: str = "", value: str = "", enabled: bool = True, children=None, parent=None):
        self.a = {
            "AXRole": role,
            "AXTitle": title,
            "AXValue": value,
            "AXEnabled": enabled,
            "AXParent": parent,
        }
        self.children: list[FakeEl] = []
        for ch in (children or []):
            ch.a["AXParent"] = self
            self.children.append(ch)
        self.selected = False
        self.pressed = 0

    def attr(self, k: str):
        if k == "AXChildren":
            return list(self.children)
        return self.a.get(k)


class TestFileOpsChannelStripFixes(unittest.TestCase):
    def test_channel_strip_tools_disable_probe_submenus(self):
        b = mock.Mock()
        btn = object()
        with mock.patch.object(file_ops, "_setting_button", return_value=(b, btn, "Track A")),              mock.patch.object(pm, "read_popup", return_value={"items": [], "checked_paths": [], "menu_closed": True}) as rd,              mock.patch.object(pm, "select_popup_path", return_value={"matched_path": ["My Strip"]}) as sel,              mock.patch.object(advanced, "_read_plugin_names", return_value=[]):
            file_ops.list_channel_strip_settings("Track A")
            file_ops.load_channel_strip_setting("Track A", "My Strip", confirm=False)
            file_ops.load_channel_strip_setting("Track A", "My Strip", confirm=True)
            file_ops.save_channel_strip_setting("Track A", "My Strip", confirm=False)

        self.assertEqual(len(rd.call_args_list), 3)
        for call in rd.call_args_list:
            self.assertIs(call.kwargs.get("probe_submenus"), False)
        # save dry-run should also skip expanding factory submenus
        self.assertIs(rd.call_args_list[2].kwargs.get("expand"), False)
        self.assertIs(sel.call_args.kwargs.get("probe_submenus"), False)

    def test_wait_dialog_exits_early_when_parent_dialog_closes(self):
        dlg = object()
        b = mock.Mock()
        sleeps = []
        b.sleep.side_effect = lambda s: sleeps.append(s)
        # First poll: dlg still open; second poll: dlg closed; grace check: still no replacement dialog
        with mock.patch.object(file_ops, "_dialogs", side_effect=[[dlg], [], []]):
            got = file_ops._wait_dialog(b, timeout=10.0, exclude=[dlg], stop_when_closed=dlg)
        self.assertIsNone(got)
        self.assertLessEqual(len(sleeps), 2)

    def test_save_confirm_passes_stop_when_closed_and_skips_expand_on_readback(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            save_item = FakeEl("AXMenuItem", title="Save Channel Strip Setting as…")
            menu = FakeEl("AXMenu", children=[save_item])
            field = FakeEl("AXTextField")
            field.a["AXIdentifier"] = "saveAsNameTextField"
            dlg = FakeEl("AXWindow", children=[field])
            b = mock.Mock()
            b.role.side_effect = lambda e: e.attr("AXRole")
            b.attr.side_effect = lambda e, k: e.attr(k)
            b.children.side_effect = lambda e: list(e.children)

            def files(name):
                p = folder / (name + ".cst")
                return {str(p): (p.stat().st_mtime_ns, p.stat().st_size)} if p.exists() else {}

            def press(backend, d, titles):
                (folder / "New.cst").write_bytes(b"data")
                return "Save"

            with mock.patch.object(file_ops, "_saved_strip_files", side_effect=files),                  mock.patch.object(file_ops, "_setting_button", side_effect=[(b, "b1", "Track A"), (b, "b2", "Track A")]),                  mock.patch.object(pm, "open_popup", return_value=(menu, "AXPress")),                  mock.patch.object(pm, "walk_menu", return_value=[{"title": "Save Channel Strip Setting as…", "_el": save_item}]),                  mock.patch.object(pm, "close_menus") as close_m,                  mock.patch.object(file_ops, "_wait_dialog", side_effect=[dlg, None]) as wd,                  mock.patch.object(file_ops, "_press_button", side_effect=press),                  mock.patch.object(pm, "read_popup", return_value={"items": []}) as rd:
                res = file_ops.save_channel_strip_setting("Track A", "New", confirm=True)

            self.assertTrue(res["verified"])
            close_m.assert_not_called()
            self.assertIs(wd.call_args_list[1].kwargs.get("stop_when_closed"), dlg)
            self.assertIs(rd.call_args.kwargs.get("expand"), False)
            self.assertIs(rd.call_args.kwargs.get("probe_submenus"), False)


class TestCopyChannelStripSettingFixes(unittest.TestCase):
    def test_copy_uses_two_locates_no_full_tree_walk_and_bounded_ax_thread(self):
        src_btn = FakeEl("AXButton", title="setting")
        dst_strip = FakeEl("AXLayoutItem")
        dst_btn = FakeEl("AXButton", title="setting")
        dst_btn.a["AXParent"] = dst_strip
        dst_strip.children.append(dst_btn)

        copy_mi = FakeEl("AXMenuItem", title="Copy Channel Strip Setting")
        paste_mi = FakeEl("AXMenuItem", title="Paste Channel Strip Setting")
        src_menu = FakeEl("AXMenu", children=[copy_mi])
        dst_menu = FakeEl("AXMenu", children=[paste_mi])

        fx_state = [[]]  # starts empty, becomes ["Compressor"] upon Paste press

        def perform(el, action):
            if el is paste_mi and action == "AXPress":
                fx_state[0] = [(object(), "Compressor", None)]
            return 0

        timeouts = []

        def fake_ax_thread(fn, timeout=8.0):
            timeouts.append(timeout)
            return None

        with mock.patch("logic_studio_mcp.channel_strip_settings.locate",
                        side_effect=[(object(), src_btn, "LSMV A", False), (object(), dst_btn, "LSMV B", False)]) as loc,              mock.patch.object(advanced, "_close_open_menus", side_effect=AssertionError("must not full-tree walk")),              mock.patch.object(advanced, "_ax_thread", side_effect=fake_ax_thread),              mock.patch.object(advanced, "_wait_open_menu", side_effect=[src_menu, dst_menu]),              mock.patch.object(advanced, "_children", side_effect=lambda e: list(e.children)),              mock.patch.object(advanced, "_attr", side_effect=lambda e, k: e.attr(k)),              mock.patch.object(advanced, "_strip_audio_fx_groups", side_effect=lambda s: list(fx_state[0])),              mock.patch.object(advanced, "AS") as ax,              mock.patch.object(advanced.time, "sleep"):
            ax.AXUIElementPerformAction.side_effect = perform
            res = advanced.copy_channel_strip_setting("LSMV A", "LSMV B")

        self.assertEqual(loc.call_count, 2)
        self.assertEqual(timeouts, [0.1, 0.1])
        self.assertEqual(res["to_plugin_count_before"], 0)
        self.assertEqual(res["to_plugin_count_after"], 1)
        self.assertEqual(res["to_plugins_after"], ["Compressor"])


class TestSidechainSubmenuFixes(unittest.TestCase):
    def _make_menu(self):
        leaf = FakeEl("AXMenuItem", title="LSMV B (Audio 5)")
        sub = FakeEl("AXMenu", children=[leaf])
        parent = FakeEl("AXMenuItem", title="Audio", children=[sub])
        internal = FakeEl("AXMenuItem", title="Internal")
        menu = FakeEl("AXMenu", children=[internal, parent])
        return menu, parent, leaf

    def test_submenu_selects_parent_and_leaf_pure_ax_attempt1(self):
        menu, parent, leaf = self._make_menu()
        sc_popup = FakeEl("AXPopUpButton", value="Internal")
        win = FakeEl("AXWindow", children=[sc_popup])
        events = []

        def set_attr(el, k, v):
            if k == "AXSelected" and v is True:
                el.selected = True
                events.append(("select", el.attr("AXTitle")))
            return 0

        def perform(el, action):
            events.append((action, el.attr("AXTitle")))
            if el is leaf and action == "AXPress" and parent.selected:
                sc_popup.a["AXValue"] = "Audio: LSMV B (Audio 5)"
            return 0

        timeouts = []
        with mock.patch.object(advanced._plugins, "open_plugin", return_value={"track": "LSMV A", "slot": 1}),              mock.patch.object(advanced._plugins, "close_plugin_windows"),              mock.patch.object(advanced, "_get_logic_app", return_value=(1, object())),              mock.patch.object(advanced, "_get_plugin_windows", return_value=[win]),              mock.patch.object(advanced, "_find_sidechain_popup", return_value=sc_popup),              mock.patch.object(advanced, "_close_open_menus", side_effect=AssertionError("must not full-tree walk")),              mock.patch.object(advanced, "_ax_thread", side_effect=lambda fn, timeout=8.0: timeouts.append(timeout)),              mock.patch.object(advanced, "_wait_open_menu", return_value=menu),              mock.patch.object(advanced, "_hover_element", side_effect=AssertionError("must not hover when pure AX works")),              mock.patch.object(advanced, "_children", side_effect=lambda e: list(e.children)),              mock.patch.object(advanced, "_attr", side_effect=lambda e, k: e.attr(k)),              mock.patch.object(advanced, "AS") as ax,              mock.patch.object(advanced.time, "sleep"):
            ax.AXUIElementSetAttributeValue.side_effect = set_attr
            ax.AXUIElementPerformAction.side_effect = perform
            res = advanced.set_plugin_sidechain("LSMV A", "Compressor", "LSMV B")

        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(timeouts, [0.1])
        self.assertEqual(events[:3], [("select", "Audio"), ("select", "LSMV B (Audio 5)"), ("AXPress", "LSMV B (Audio 5)")])

    def test_submenu_falls_back_to_parent_axpress_in_attempt2(self):
        menu, parent, leaf = self._make_menu()
        sc_popup = FakeEl("AXPopUpButton", value="Internal")
        win = FakeEl("AXWindow", children=[sc_popup])
        parent_pressed = [False]

        def perform(el, action):
            if el is parent and action == "AXPress":
                parent_pressed[0] = True
            elif el is leaf and action == "AXPress" and parent_pressed[0]:
                sc_popup.a["AXValue"] = "Audio: LSMV B (Audio 5)"
            return 0

        def fake_ax_thread(fn, timeout=8.0):
            fn()
            return 0

        with mock.patch.object(advanced._plugins, "open_plugin", return_value={"track": "LSMV A", "slot": 1}),              mock.patch.object(advanced._plugins, "close_plugin_windows"),              mock.patch.object(advanced, "_get_logic_app", return_value=(1, object())),              mock.patch.object(advanced, "_get_plugin_windows", return_value=[win]),              mock.patch.object(advanced, "_find_sidechain_popup", return_value=sc_popup),              mock.patch.object(advanced, "_ax_thread", side_effect=fake_ax_thread),              mock.patch.object(advanced, "_wait_open_menu", return_value=menu),              mock.patch.object(advanced, "_hover_element", side_effect=AssertionError("must not hover when attempt 2 works")),              mock.patch.object(advanced, "_children", side_effect=lambda e: list(e.children)),              mock.patch.object(advanced, "_attr", side_effect=lambda e, k: e.attr(k)),              mock.patch.object(advanced, "AS") as ax,              mock.patch.object(advanced.time, "sleep"):
            ax.AXUIElementSetAttributeValue.return_value = 0
            ax.AXUIElementPerformAction.side_effect = perform
            res = advanced.set_plugin_sidechain("LSMV A", "Compressor", "LSMV B")

        self.assertTrue(res["ok"])
        self.assertTrue(parent_pressed[0])


class TestHistoryRedoFallback(unittest.TestCase):
    def _make_app(self, *, undo_enabled=True, redo_enabled=False, uh_redo_enabled=True, uh_undo_enabled=True, uh_open=False):
        undo_mi = FakeEl("AXMenuItem", title="Undo Renaming", enabled=undo_enabled)
        redo_mi = FakeEl("AXMenuItem", title="Can’t Redo" if not redo_enabled else "Redo Renaming", enabled=redo_enabled)
        uh_mi = FakeEl("AXMenuItem", title="Undo History…", enabled=True)
        edit_menu = FakeEl("AXMenu", children=[undo_mi, redo_mi, uh_mi])
        edit_mbi = FakeEl("AXMenuBarItem", title="Edit", children=[edit_menu])
        mb = FakeEl("AXMenuBar", children=[edit_mbi])

        close_btn = FakeEl("AXButton", title="")
        uh_undo_btn = FakeEl("AXButton", title="Undo", enabled=uh_undo_enabled)
        uh_redo_btn = FakeEl("AXButton", title="Redo", enabled=uh_redo_enabled)
        uh_win = FakeEl("AXWindow", title="Undo History", children=[uh_undo_btn, uh_redo_btn])
        uh_win.a["AXCloseButton"] = close_btn

        app = FakeEl("AXApplication")
        app.a["AXMenuBar"] = mb
        app.a["AXWindows"] = [uh_win] if uh_open else []
        return app, undo_mi, redo_mi, uh_mi, uh_win, uh_undo_btn, uh_redo_btn, close_btn

    def test_redo_falls_back_to_undo_history_button_when_edit_menu_stale(self):
        app, _, redo_mi, uh_mi, uh_win, _, uh_redo_btn, close_btn = self._make_app(redo_enabled=False, uh_redo_enabled=True)
        pressed = []

        def fake_press(el):
            pressed.append(el)
            if el is uh_mi:
                app.a["AXWindows"] = [uh_win]
            elif el is close_btn:
                app.a["AXWindows"] = []
            return 0

        with mock.patch.object(history, "_get_logic_app", return_value=(1, app)),              mock.patch.object(history, "_attr", side_effect=lambda e, k: e.attr(k)),              mock.patch.object(history, "_children", side_effect=lambda e: list(e.children)),              mock.patch.object(history, "_press", side_effect=fake_press),              mock.patch.object(history.time, "sleep"):
            res = history.redo()

        self.assertTrue(res["performed"])
        self.assertEqual(res["method"], "undo_history_button")
        self.assertEqual(pressed, [uh_mi, uh_redo_btn, close_btn])
        self.assertNotIn(redo_mi, pressed)

    def test_redo_returns_false_when_live_history_button_also_disabled(self):
        app, _, _, uh_mi, uh_win, _, uh_redo_btn, close_btn = self._make_app(redo_enabled=False, uh_redo_enabled=False)
        pressed = []

        def fake_press(el):
            pressed.append(el)
            if el is uh_mi:
                app.a["AXWindows"] = [uh_win]
            elif el is close_btn:
                app.a["AXWindows"] = []
            return 0

        with mock.patch.object(history, "_get_logic_app", return_value=(1, app)),              mock.patch.object(history, "_attr", side_effect=lambda e, k: e.attr(k)),              mock.patch.object(history, "_children", side_effect=lambda e: list(e.children)),              mock.patch.object(history, "_press", side_effect=fake_press),              mock.patch.object(history.time, "sleep"):
            res = history.redo()

        self.assertFalse(res["performed"])
        self.assertEqual(pressed, [uh_mi, close_btn])
        self.assertNotIn(uh_redo_btn, pressed)

    def test_redo_leaves_already_open_undo_history_window_open(self):
        app, _, _, uh_mi, _, _, uh_redo_btn, close_btn = self._make_app(redo_enabled=False, uh_redo_enabled=True, uh_open=True)
        pressed = []

        with mock.patch.object(history, "_get_logic_app", return_value=(1, app)),              mock.patch.object(history, "_attr", side_effect=lambda e, k: e.attr(k)),              mock.patch.object(history, "_children", side_effect=lambda e: list(e.children)),              mock.patch.object(history, "_press", side_effect=lambda el: (pressed.append(el), 0)[1]),              mock.patch.object(history.time, "sleep"):
            res = history.redo()

        self.assertTrue(res["performed"])
        self.assertEqual(pressed, [uh_redo_btn])
        self.assertNotIn(uh_mi, pressed)
        self.assertNotIn(close_btn, pressed)

    def test_redo_fast_path_when_edit_menu_enabled(self):
        app, _, redo_mi, uh_mi, _, _, _, _ = self._make_app(redo_enabled=True)
        pressed = []

        with mock.patch.object(history, "_get_logic_app", return_value=(1, app)),              mock.patch.object(history, "_attr", side_effect=lambda e, k: e.attr(k)),              mock.patch.object(history, "_children", side_effect=lambda e: list(e.children)),              mock.patch.object(history, "_press", side_effect=lambda el: (pressed.append(el), 0)[1]),              mock.patch.object(history.time, "sleep"):
            res = history.redo()

        self.assertTrue(res["performed"])
        self.assertEqual(pressed, [redo_mi])
        self.assertNotIn(uh_mi, pressed)

    def test_undo_falls_back_to_undo_history_button_when_edit_menu_stale(self):
        app, _, _, uh_mi, uh_win, uh_undo_btn, _, close_btn = self._make_app(undo_enabled=False, uh_undo_enabled=True)
        pressed = []

        def fake_press(el):
            pressed.append(el)
            if el is uh_mi:
                app.a["AXWindows"] = [uh_win]
            elif el is close_btn:
                app.a["AXWindows"] = []
            return 0

        with mock.patch.object(history, "_get_logic_app", return_value=(1, app)),              mock.patch.object(history, "_attr", side_effect=lambda e, k: e.attr(k)),              mock.patch.object(history, "_children", side_effect=lambda e: list(e.children)),              mock.patch.object(history, "_press", side_effect=fake_press),              mock.patch.object(history.time, "sleep"):
            res = history.undo()

        self.assertTrue(res["performed"])
        self.assertEqual(res["method"], "undo_history_button")
        self.assertEqual(pressed, [uh_mi, uh_undo_btn, close_btn])


if __name__ == "__main__":
    unittest.main()
