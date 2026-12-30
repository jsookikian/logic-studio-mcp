import contextlib
import unittest
from unittest import mock

from logic_studio_mcp import file_ops as fo
from logic_studio_mcp import project_ui as ui, recording as rec
from logic_studio_mcp import popup_menu as pm
from logic_studio_mcp.verify import cases_global_auto as cases
from test_global_mastering_recording import Backend, El, menubar, menu_entry


class MenuTests(unittest.TestCase):
    def setUp(self):
        from logic_studio_mcp import locale_strings
        patcher = mock.patch.object(locale_strings, "exact", side_effect=lambda a, b: a == b)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, populate=None, separators=False):
        edit = menu_entry("Edit Assignments…")
        keys = menu_entry("Key Commands", [menu_entry("")] if separators else [])
        other = menu_entry("About Logic Pro")
        bar = menubar({"File": [menu_entry("Save")]})
        appmenu = El("AXMenuBarItem", "Logic Pro", children=[El("AXMenu", children=[other, keys])])
        bar.add(appmenu)
        b = Backend(menubar=bar)
        self.actions = []
        orig_set, orig_perform = b.set_attr, b.perform

        def trigger(el, action):
            self.actions.append((b.title(el), action))
            if el is keys and action == populate:
                keys.kids = [El("AXMenu", children=[edit])]

        def perform(el, action, timeout=4.0):
            trigger(el, action)
            return orig_perform(el, action, timeout)

        def set_attr(el, name, value):
            if value:
                trigger(el, name)
            return orig_set(el, name, value)

        b.perform = perform
        b.set_attr = set_attr
        b.actions = lambda el: ["AXPress", "AXShowMenu"]
        return b, keys, edit

    path = ["Logic Pro", "Key Commands", "Edit Assignments…"]

    def test_populated_menu_only_presses_target(self):
        b, keys, edit = self.make()
        keys.kids = [El("AXMenu", children=[edit])]
        self.assertTrue(fo.press_menu_bar_path(b, self.path)["pressed"])
        self.assertEqual(self.actions, [("Edit Assignments…", "AXPress")])

    def test_loads_with_ax_selection_or_show_menu_or_press(self):
        for action in ("AXSelected", "AXShowMenu", "AXPress"):
            with self.subTest(action=action):
                b, _, _ = self.make(populate=action, separators=True)
                self.assertTrue(fo.press_menu_bar_path(b, self.path)["pressed"])
                self.assertIn(("Key Commands", action), self.actions)
                self.assertIn(("Edit Assignments…", "AXPress"), self.actions)
                self.assertFalse(any(t == "Logic Pro" for t, _ in self.actions))

    def test_empty_submenu_reports_level_and_closes_only_that_menu(self):
        b, _, _ = self.make()
        with self.assertRaises(RuntimeError) as cm:
            fo.press_menu_bar_path(b, self.path)
        msg = str(cm.exception)
        self.assertIn("Logic Pro > Key Commands", msg)
        self.assertIn("AXPress", msg)
        self.assertNotIn(("Edit Assignments…", "AXPress"), self.actions)
        self.assertFalse(any(t == "Logic Pro" for t, _ in self.actions))
        self.assertIn(("", "AXCancel"), self.actions)

    def test_empty_top_level_menu_is_never_opened(self):
        b, _, _ = self.make()
        b.app.a["AXMenuBar"].kids[-1].kids = []
        with self.assertRaises(RuntimeError):
            fo.press_menu_bar_path(b, self.path)
        self.assertEqual(self.actions, [])

    def test_disabled_submenu_is_not_opened(self):
        b, keys, _ = self.make()
        keys.a["AXEnabled"] = False
        with self.assertRaises(RuntimeError):
            fo.press_menu_bar_path(b, self.path)
        self.assertEqual(self.actions, [])


def toggle(name, value=0):
    return El("AXCheckBox", name, value=value, desc=name)


def locator(bar, desc="", help_text=""):
    g = El("AXGroup", desc=desc or f"{bar} 1 1 1",
           children=[El("AXSlider", value=bar, desc="bar"), El("AXSlider", value=1, desc="beat"),
                     El("AXSlider", value=1, desc="division"), El("AXSlider", value=1, desc="tick")])
    if help_text:
        g.kids[0].a["AXHelp"] = help_text
    return g


class RecordingTests(unittest.TestCase):
    def setup_ui(self, extra=()):
        self.count = toggle("Count In", 0)
        self.metro = toggle("Metronome Click", 0)
        self.punch = toggle("Autopunch", 0)
        self.cycle = toggle("Cycle", 0)
        self.display = El("AXPopUpButton", value="Custom", desc="Display Mode")
        self.lcd = El("AXGroup", desc="Control Bar",
                      children=[self.display, locator(2), locator(6)])
        self.main = El("AXWindow", "_scratch - Tracks")
        self.bar = El("AXGroup", desc="Control Bar",
                      children=[self.lcd, self.metro, self.punch, self.cycle, *extra])
        self.main.add(self.bar)
        menus = menubar({"Record": {"Count-in": [
            menu_entry("None"), menu_entry("1 Bar", checked=True), menu_entry("2 Bars")]}})
        self.b = Backend(windows=[self.main], menubar=menus)
        self.panel = None
        self.custom_opens = 0
        self.pin = locator(1, help_text="Drag to edit the start point of the autopunch area.")
        self.pout = locator(4, help_text="Drag to edit the end point of the autopunch area.")
        self.only_when_enabled = False

        def punch_changed():
            self.punch.a["AXValue"] = 0 if self.punch.a["AXValue"] else 1
            self.refresh()
        self.punch.cb = punch_changed

        count_cb = toggle("Count In", 0)
        punch_cb = toggle("Locators or Punch Locators", 0)
        self.count_cb, self.punch_cb = count_cb, punch_cb

        def count_visible():
            count_cb.a["AXValue"] = 0 if count_cb.a["AXValue"] else 1
            if count_cb.a["AXValue"]:
                self.bar.add(self.count)
            elif self.count in self.bar.kids:
                self.bar.kids.remove(self.count)
        count_cb.cb = count_visible

        def punch_visible():
            punch_cb.a["AXValue"] = 0 if punch_cb.a["AXValue"] else 1
            self.refresh()
        punch_cb.cb = punch_visible
        done = El("AXButton", "Done")
        panel = El("AXWindow", "Customize Control Bar", children=[count_cb, punch_cb, done])
        done.cb = lambda: self.b.ws.remove(panel)
        self.panel_obj = panel
        customize = menu_entry("Customize Control Bar and Display…")

        def open_panel():
            self.custom_opens += 1
            self.b.ws.append(panel)
        customize.cb = open_panel
        self.popup = El("AXMenu", children=[menu_entry("Beats & Project"), customize])

        def set_locator(g, bar, beat=1):
            g.kids[0].a["AXValue"] = bar
            g.kids[1].a["AXValue"] = beat
            return bar, beat, 1, 1

        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for obj, name, kw in [
            (ui, "connect", {"return_value": self.b}),
            (ui, "main_window", {"return_value": self.main}),
            (rec, "_control_bar", {"return_value": self.bar}),
            (rec, "_display_mode", {"return_value": (self.lcd, self.display, "Custom")}),
            (pm, "open_popup", {"return_value": (self.popup, "AXPress")}),
            (pm, "close_menus", {"return_value": 0}),
            (__import__("logic_studio_mcp.regions", fromlist=["x"]), "_set_lcd_locator", {"side_effect": set_locator}),
        ]:
            self.stack.enter_context(mock.patch.object(obj, name, **kw))

    def refresh(self):
        show = bool(self.punch_cb.a["AXValue"]) and (not self.only_when_enabled or bool(self.punch.a["AXValue"]))
        for g in (self.pin, self.pout):
            if show and g not in self.lcd.kids:
                self.lcd.add(g)
            elif not show and g in self.lcd.kids:
                self.lcd.kids.remove(g)

    def test_metronome_uses_actual_control_bar_label(self):
        self.setup_ui()
        self.assertTrue(rec.set_metronome(True)["dry_run"])
        self.assertEqual(self.metro.a["AXValue"], 0)
        self.assertTrue(rec.set_metronome(True, confirm=True)["verified"])
        self.assertEqual(self.metro.a["AXValue"], 1)
        self.assertEqual(rec.get_recording_settings()["settings"]["metronome"], True)
        self.assertEqual(self.custom_opens, 0)

    def test_count_in_reveals_hidden_control_only_when_confirmed(self):
        self.setup_ui()
        self.assertTrue(rec.set_count_in(True)["dry_run"])
        self.assertEqual(self.custom_opens, 0)
        res = rec.set_count_in(True, confirm=True)
        self.assertTrue(res["verified"], res)
        self.assertFalse(res["before"]["enabled"])
        self.assertEqual(self.count.a["AXValue"], 1)
        self.assertEqual(res["revealed_controls"], ["Count In"])
        self.assertEqual(self.b.ws, [self.main])
        self.assertTrue(rec.set_count_in(False, confirm=True)["verified"])
        self.assertEqual(self.custom_opens, 1)

    def test_autopunch_reveals_labeled_locators_without_changing_cycle(self):
        self.setup_ui()
        self.assertTrue(rec.set_autopunch(enabled=True, start_bar=3, end_bar=5)["dry_run"])
        self.assertEqual(self.custom_opens, 0)
        res = rec.set_autopunch(enabled=True, start_bar=3, end_bar=5, confirm=True)
        self.assertTrue(res["verified"], res)
        self.assertEqual(rec._read_punch(self.b)["in"]["bar"], 3)
        self.assertEqual(rec._read_punch(self.b)["out"]["bar"], 5)
        self.assertEqual([self.lcd.kids[1].kids[0].a["AXValue"], self.lcd.kids[2].kids[0].a["AXValue"]], [2, 6])

    def test_autopunch_discovers_unlabeled_locators_shown_when_enabled(self):
        self.setup_ui()
        self.only_when_enabled = True
        self.pin.kids[0].a.pop("AXHelp")
        self.pout.kids[0].a.pop("AXHelp")
        res = rec.set_autopunch(start_bar=3, end_bar=5, confirm=True)
        self.assertTrue(res["verified"], res)
        self.assertEqual((self.pin.kids[0].a["AXValue"], self.pout.kids[0].a["AXValue"]), (3, 5))
        self.assertEqual(self.punch.a["AXValue"], 0)
        self.assertEqual([self.lcd.kids[1].kids[0].a["AXValue"], self.lcd.kids[2].kids[0].a["AXValue"]], [2, 6])

    def test_monitoring_uses_exposed_control_bar_toggle(self):
        software = toggle("Software Monitoring", 1)
        self.setup_ui(extra=[software])
        with mock.patch.object(rec, "_settings", side_effect=AssertionError("settings window not needed")):
            dry = rec.set_monitoring_settings(software_monitoring=False)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(software.a["AXValue"], 1)
            res = rec.set_monitoring_settings(software_monitoring=False, confirm=True)
        self.assertTrue(res["verified"])
        self.assertEqual(software.a["AXValue"], 0)

    def ctx(self):
        calls = []
        tools = {
            "set_cycle_recording": rec.set_cycle_recording,
            "set_monitoring_settings": rec.set_monitoring_settings,
            "set_count_in": rec.set_count_in,
            "set_autopunch": rec.set_autopunch,
        }

        class Ctx:
            def call(_, name, **kw):
                calls.append((name, kw))
                return tools[name](**kw)

            def note(_, *args):
                pass
        return Ctx(), calls

    def test_cycle_verification_calls_with_real_setting_and_restores(self):
        self.setup_ui()
        ctx, calls = self.ctx()
        with mock.patch.object(cases.time, "sleep"):
            cases.c_cycle_rec(ctx)
        self.assertEqual([kw.get("enabled") for _, kw in calls], [True, True, False])
        self.assertEqual(self.cycle.a["AXValue"], 0)
        with self.assertRaises(ValueError):
            rec.set_cycle_recording(confirm=True)

    def test_monitoring_verification_reads_nested_settings_and_changes_value(self):
        software = toggle("Software Monitoring", 1)
        self.setup_ui(extra=[software])
        ctx, calls = self.ctx()
        with mock.patch.object(rec, "get_monitoring_settings",
                               side_effect=lambda: {"ok": True, "settings": {
                                   "software_monitoring": bool(software.a["AXValue"])}}):
            cases.c_set_mon(ctx)
        self.assertEqual([kw.get("software_monitoring") for _, kw in calls], [False, False, True])
        self.assertEqual(software.a["AXValue"], 1)

    def test_count_in_verification_exercises_hidden_control_and_restores(self):
        self.setup_ui()
        ctx, calls = self.ctx()
        with mock.patch.object(cases.time, "sleep"):
            cases.c_count_in(ctx)
        self.assertEqual(self.count.a["AXValue"], 0)
        self.assertEqual(self.count_cb.a["AXValue"], 0)
        self.assertNotIn(self.count, self.bar.kids)

    def test_autopunch_verification(self):
        self.setup_ui()
        ctx, _ = self.ctx()
        with mock.patch.object(cases.time, "sleep"):
            cases.c_punch(ctx)
        self.assertEqual(self.punch.a["AXValue"], 0)


if __name__ == "__main__":
    unittest.main()
