"""Offline tests for the popup-menu helper, menu-based I/O tools and file-op planning (no Logic UI)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from logic_studio_mcp import file_ops as fo
from logic_studio_mcp import popup_menu as pm
from logic_studio_mcp import track_io as tio


class Node:
    def __init__(self, role, title="", children=None, mark=None, enabled=True, desc="", rect=None):
        self.role = role
        self.title = title
        self.children = children or []
        self.mark = mark
        self.enabled = enabled
        self.desc = desc
        self.rect = rect
        self.parent = None
        for c in self.children:
            c.parent = self


def item(title, children=None, checked=False, enabled=True):
    return Node("AXMenuItem", title, children=children, mark="\u2713" if checked else None, enabled=enabled)


def submenu(title, items):
    return item(title, children=[Node("AXMenu", children=items)])


class FakeBackend:
    """A control whose popup menu appears as a child AXMenu after AXPress."""

    def __init__(self, control_menu_items):
        self.menu = Node("AXMenu", children=control_menu_items)
        self.control = Node("AXButton", desc="input")
        self.open = False
        self.pressed: list[str] = []
        self.cancelled = 0
        self.app = Node("AXApplication")
        self.selection_closes = True

    # backend API
    def attr(self, el, name):
        return {
            "AXRole": el.role, "AXTitle": el.title, "AXDescription": el.desc,
            "AXMenuItemMarkChar": el.mark, "AXEnabled": el.enabled, "AXParent": el.parent,
        }.get(name)

    def children(self, el):
        if el is self.control:
            return [self.menu] if self.open else []
        return list(el.children)

    def role(self, el):
        return el.role

    def title(self, el):
        return el.title

    def actions(self, el):
        return ["AXPress", "AXShowMenu"]

    def perform(self, el, action, timeout=4.0):
        if el is self.control and action in ("AXPress", "AXShowMenu"):
            self.open = True
        elif el.role == "AXMenu" and action == "AXCancel":
            self.open = False
            self.cancelled += 1
        elif el.role == "AXMenuItem" and action == "AXPress":
            self.pressed.append(el.title)
            self._check(el)
            self.open = False
        return 0

    def _all_items(self, menu):
        for it in menu.children:
            yield it
            for c in it.children:
                if c.role == "AXMenu":
                    yield from self._all_items(c)

    def _check(self, target):
        for it in self._all_items(self.menu):
            it.mark = "\u2713" if it is target else None

    def rect(self, el):
        return el.rect

    def element_at(self, x, y):
        return None

    def click_at(self, x, y):
        self.open = True

    def move_to(self, x, y):
        pass

    def set_attr(self, el, name, value):
        return 0

    def windows(self):
        return [self.menu] if self.open else []

    def sleep(self, s):
        pass


def io_menu(checked="Input 2"):
    return [
        item("No Input"),
        submenu("Input", [item("Input 1"), item("Input 2", checked=checked == "Input 2"), item("Input 3")]),
        submenu("Bus", [item("Bus 1"), item("Bus 2 (Verb)")]),
    ]


class TestPureHelpers(unittest.TestCase):
    def test_parse_path(self):
        self.assertEqual(pm.parse_path("Bus > Bus 5"), ["Bus", "Bus 5"])
        self.assertEqual(pm.parse_path("Bus \u2192 Bus 5"), ["Bus", "Bus 5"])
        self.assertEqual(pm.parse_path(["Input", " Input 3 "]), ["Input", "Input 3"])
        self.assertEqual(pm.parse_path("Output 3-4"), ["Output 3-4"])
        self.assertEqual(pm.parse_path("Input/Input 3"), ["Input", "Input 3"])
        self.assertEqual(pm.parse_path(""), [])

    def test_match_full_and_leaf(self):
        items = [
            {"path": ["Input", "Input 1"], "has_submenu": False},
            {"path": ["Input", "Input 2"], "has_submenu": False},
            {"path": ["Bus", "Bus 2 (Verb)"], "has_submenu": False},
        ]
        self.assertEqual(pm.match_path(items, "Input > Input 2")["path"], ["Input", "Input 2"])
        self.assertEqual(pm.match_path(items, "input 1")["path"], ["Input", "Input 1"])
        self.assertEqual(pm.match_path(items, "Bus 2")["path"], ["Bus", "Bus 2 (Verb)"])
        with self.assertRaises(ValueError):
            pm.match_path(items, "2")  # matches both Input 2 and Bus 2
        with self.assertRaises(ValueError):
            pm.match_path(items, "Input 9")

    def test_ambiguous_leaf(self):
        items = [
            {"path": ["Mono", "Bus 3"], "has_submenu": False},
            {"path": ["Stereo", "Bus 3"], "has_submenu": False},
        ]
        with self.assertRaises(ValueError):
            pm.match_path(items, "Bus 3")
        self.assertEqual(pm.match_path(items, "Stereo > Bus 3")["path"], ["Stereo", "Bus 3"])

    def test_leaf_matches(self):
        self.assertTrue(pm.leaf_matches(["Bus", "Bus 5"], ["Bus 5"]))
        self.assertTrue(pm.leaf_matches(["Bus", "Bus 5 (Drums)"], ["Bus", "Bus 5"]))
        self.assertFalse(pm.leaf_matches(["Input", "Input 3"], ["Input 4"]))
        self.assertFalse(pm.leaf_matches(None, ["Input 4"]))


class TestPopupHelper(unittest.TestCase):
    def test_read_popup_reports_checked_path_and_closes(self):
        b = FakeBackend(io_menu())
        r = pm.read_popup(b, b.control)
        self.assertEqual(r["checked_path"], ["Input", "Input 2"])
        self.assertEqual(r["opened_via"], "AXPress")
        paths = [it["path_str"] for it in r["items"]]
        self.assertIn("Bus > Bus 2 (Verb)", paths)
        self.assertIn("No Input", paths)
        self.assertFalse(b.open)
        self.assertTrue(r["menu_closed"])

    def test_parent_submenu_mark_is_ignored(self):
        items = io_menu()
        items[1].mark = "✓"  # Logic also marks the "Input" submenu that holds the choice
        b = FakeBackend(items)
        r = pm.read_popup(b, b.control)
        self.assertEqual(r["checked_path"], ["Input", "Input 2"])
        self.assertEqual(r["checked_paths"], [["Input", "Input 2"]])

    def test_select_changes_and_verifies(self):
        b = FakeBackend(io_menu())
        r = pm.select_popup_path(b, b.control, "Bus > Bus 1")
        self.assertEqual(b.pressed, ["Bus 1"])
        self.assertTrue(r["changed"])
        self.assertTrue(r["verified"])
        self.assertEqual(r["after_checked"], [["Bus", "Bus 1"]])
        self.assertFalse(b.open)

    def test_select_by_leaf_only(self):
        b = FakeBackend(io_menu())
        r = pm.select_popup_path(b, b.control, "Input 3")
        self.assertTrue(r["verified"])
        self.assertEqual(r["matched_path"], ["Input", "Input 3"])

    def test_select_already_checked_does_not_press(self):
        b = FakeBackend(io_menu())
        r = pm.select_popup_path(b, b.control, "Input > Input 2")
        self.assertEqual(b.pressed, [])
        self.assertFalse(r["changed"])
        self.assertTrue(r["verified"])

    def test_missing_path_closes_menu(self):
        b = FakeBackend(io_menu())
        with self.assertRaises(ValueError):
            pm.select_popup_path(b, b.control, "Input 42")
        self.assertFalse(b.open)
        self.assertEqual(b.pressed, [])

    def test_submenu_target_rejected(self):
        b = FakeBackend(io_menu())
        with self.assertRaises(ValueError):
            pm.select_popup_path(b, b.control, "Bus")
        self.assertFalse(b.open)

    def test_disabled_item_rejected(self):
        b = FakeBackend([item("Mono", checked=True), item("Surround", enabled=False)])
        with self.assertRaises(ValueError):
            pm.select_popup_path(b, b.control, "Surround")
        self.assertEqual(b.pressed, [])

    def test_menu_fails_to_open(self):
        b = FakeBackend(io_menu())
        b.perform = lambda el, action, timeout=4.0: 0  # nothing opens
        b.click_at = lambda x, y: None
        b.control.rect = (0, 0, 10, 10)
        with self.assertRaises(pm.PopupMenuError):
            pm.read_popup(b, b.control)


class TestSlotPicking(unittest.TestCase):
    def test_generic_descriptions_use_vertical_order(self):
        slots = tio.pick_slots([
            {"desc": "setting", "y": 10}, {"desc": "output", "y": 200}, {"desc": "input", "y": 60},
            {"desc": "channel mode", "y": 220},
        ])
        self.assertEqual(slots["input"]["y"], 60)
        self.assertEqual(slots["output"]["y"], 200)

    def test_named_descriptions(self):
        slots = tio.pick_slots([{"desc": "Input 3", "y": 60}, {"desc": "Stereo Output", "y": 200}])
        self.assertEqual(slots["input"]["desc"], "Input 3")
        self.assertEqual(slots["output"]["desc"], "Stereo Output")

    def test_aux_bus_input_above_output(self):
        slots = tio.pick_slots([{"desc": "Bus 5", "y": 60}, {"desc": "Stereo Output", "y": 200}])
        self.assertEqual(slots["input"]["desc"], "Bus 5")
        self.assertEqual(slots["output"]["desc"], "Stereo Output")

    def test_track_output_to_bus(self):
        slots = tio.pick_slots([{"desc": "Input 1", "y": 60}, {"desc": "Bus 7", "y": 200}])
        self.assertEqual(slots["input"]["desc"], "Input 1")
        self.assertEqual(slots["output"]["desc"], "Bus 7")


class TestTrackIoGuards(unittest.TestCase):
    def test_master_rejected_before_ui(self):
        for fn in (tio.set_track_input, tio.set_track_output):
            with self.assertRaises(ValueError):
                fn("Master", "Bus 1")
        with self.assertRaises(ValueError):
            tio.set_send_destination("master", 1, 2)

    def test_empty_path_rejected(self):
        with self.assertRaises(ValueError):
            tio.set_track_input("Kick", "")

    def test_legacy_keyword_names_accepted(self):
        import inspect
        self.assertIn("input_source", inspect.signature(tio.set_track_input).parameters)
        self.assertIn("output", inspect.signature(tio.set_track_output).parameters)
        self.assertIs(inspect.signature(tio.set_track_input).parameters["confirm"].default, True)


class TestFileOpPlanning(unittest.TestCase):
    def test_import_plan(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "take.wav"
            f.write_bytes(b"RIFF")
            plan = fo.plan_import(str(f), "Bass", 17, 1)
            self.assertEqual(plan["track"], "Bass")
            self.assertEqual(plan["bar"], 17)
            self.assertTrue(any("Import" in s for s in plan["steps"]))
            bad = Path(td) / "notes.txt"
            bad.write_text("x")
            with self.assertRaises(ValueError):
                fo.plan_import(str(bad), None, None)
            with self.assertRaises(FileNotFoundError):
                fo.plan_import(str(Path(td) / "missing.wav"), None, None)
            with self.assertRaises(ValueError):
                fo.plan_import(str(f), "Master", None)
            with self.assertRaises(ValueError):
                fo.plan_import(str(f), "Bass", 0)

    def test_import_dry_run_does_not_touch_logic(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "take.aif"
            f.write_bytes(b"x")
            r = fo.import_audio_file(str(f), "Bass", 5)
            self.assertTrue(r["dry_run"])

    def test_export_plan_range(self):
        with tempfile.TemporaryDirectory() as td:
            plan = fo.plan_export_tracks(td, 10, 20)
            self.assertEqual(plan["range"]["start_bar"], 10)
            with self.assertRaises(ValueError):
                fo.plan_export_tracks(td, 10, None)
            with self.assertRaises(ValueError):
                fo.plan_export_tracks(td, 20, 10)
            (Path(td) / "old.wav").write_bytes(b"x")
            r = fo.export_all_tracks(td)
            self.assertTrue(r["dry_run"])
            self.assertFalse(r["ok"])
            self.assertIn("blockers", r["plan"])

    def test_setting_name_validation(self):
        with self.assertRaises(ValueError):
            fo.save_channel_strip_setting("Bass", "a/b")
        with self.assertRaises(ValueError):
            fo.save_channel_strip_setting("Master", "ok")


class TestRegistration(unittest.TestCase):
    def test_tools_registered(self):
        import logic_studio_mcp.server as srv
        tools = srv.mcp._tool_manager._tools
        for name in ("get_track_io", "set_track_input", "set_track_output", "list_track_io_options",
                     "set_track_input_mcu", "set_track_output_mcu", "set_send_destination",
                     "import_audio_file", "export_all_tracks", "list_channel_strip_settings",
                     "load_channel_strip_setting", "save_channel_strip_setting", "list_undo_history"):
            self.assertIn(name, tools)
        self.assertIn("not yet live-verified", tools["set_track_input"].description.lower())

