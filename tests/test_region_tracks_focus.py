import unittest
from unittest import mock

from logic_studio_mcp import regions as R


class El:
    def __init__(self, role, desc=None, parent=None, title=None, focusable=True):
        self.a = {"AXRole": role, "AXDescription": desc, "AXParent": parent,
                  "AXTitle": title, "AXChildren": []}
        self.focusable = focusable
        if parent is not None:
            parent.a["AXChildren"].append(self)

    def child(self, role, desc=None, **kw):
        return El(role, desc, self, **kw)


class TracksFocusTests(unittest.TestCase):
    def setUp(self):
        self.app = El("AXApplication")
        win = self.app.child("AXWindow")
        win.a["AXSubrole"] = "AXStandardWindow"
        outer = win.child("AXGroup", "Tracks", focusable=False)
        outer.child("AXGroup", "Tracks", focusable=False)
        self.inner = outer.child("AXGroup", "Tracks")
        self.contents = self.inner.child("AXGroup", "Tracks contents")
        self.mixer = win.child("AXGroup", "Mixer")
        self.app.a["AXFocusedUIElement"] = self.mixer
        bar = El("AXMenuBar")
        self.app.a["AXMenuBar"] = bar
        self.edit_menu = bar.child("AXMenuBarItem", title="Edit").child("AXMenu")
        self.sub = El("AXMenuItem", title="Select")
        self.deselect = self.sub.child("AXMenu").child("AXMenuItem", title="Deselect All")

    def attr(self, el, name):
        if el is None:
            return None
        if el is self.edit_menu and name == "AXChildren":
            f = self.app.a["AXFocusedUIElement"]
            return [self.sub] if f in (self.inner, self.contents) else []
        return el.a.get(name)

    def set_attr(self, el, name, value):
        if el.focusable:
            self.app.a["AXFocusedUIElement"] = el
        return 0

    def run_with_mocks(self, fn):
        with mock.patch.object(R, "_attr", self.attr),              mock.patch.object(R.AS, "AXUIElementSetAttributeValue", self.set_attr),              mock.patch.object(R, "_press") as press,              mock.patch.object(R.time, "sleep"):
            result = fn()
            return result, press.call_args_list

    def test_deselect_moves_focus_from_mixer_to_focusable_tracks_group(self):
        _, calls = self.run_with_mocks(lambda: R._deselect_all_regions(self.app))
        self.assertIs(self.app.a["AXFocusedUIElement"], self.inner)
        self.assertEqual(calls, [mock.call(self.deselect)])

    def test_focus_inside_tracks_is_preserved(self):
        self.app.a["AXFocusedUIElement"] = self.contents
        result, _ = self.run_with_mocks(lambda: R._focus_tracks_area(self.app))
        self.assertTrue(result)
        self.assertIs(self.app.a["AXFocusedUIElement"], self.contents)

    def test_returns_false_when_no_tracks_group_takes_focus(self):
        self.inner.focusable = False
        result, _ = self.run_with_mocks(lambda: R._focus_tracks_area(self.app))
        self.assertFalse(result)
