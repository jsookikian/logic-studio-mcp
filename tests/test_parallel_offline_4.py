"""Offline tests for embedded Tempo/Signature lists and global track visibility."""
import unittest
from unittest import mock

from logic_studio_mcp import global_tracks as gt
from logic_studio_mcp import project_ui as ui, regions
from logic_studio_mcp.verify import cases_global_auto as cases
from test_global_mastering_recording import Backend, El, menu_entry, menubar, row


class ListBackend(Backend):
    def perform(self, el, action, timeout=4.0):
        if action != "AXPress" and hasattr(el, "custom") and action in el.custom:
            el.custom[action]()
            return 0
        return super().perform(el, action, timeout)

    def actions(self, el):
        return list(getattr(el, "custom", {})) or super().actions(el)


class EmbeddedListTests(unittest.TestCase):
    def setUp(self):
        self.table = El("AXTable", children=[row("1 1 1 1", "96.0000")])
        self.wrapper = El("AXGroup")
        self.add = El("AXButton", desc="Create new Tempo Event")
        self.add.cb = lambda: self.table.add(row(f"{self.ph} 1 1 1", "96.0000"))
        self.ph = 1
        self.unrelated = El("AXButton", "+", desc="+")
        self.tabs = [El("AXRadioButton", desc=n, value=int(n == "Tempo"))
                     for n in ("Event", "Marker", "Tempo", "Signature")]
        self.ignore_press = False

        def render(name):
            for t in self.tabs:
                t.a["AXValue"] = int(t.a["AXDescription"] == name)
            table = self.sig_table if name == "Signature" else self.table
            self.wrapper.kids = []
            self.wrapper.add(self.add, El("AXGroup", desc=name, children=[El("AXScrollArea", children=[table])]))

        self.render = render
        self.sig_table = El("AXTable", children=[
            El("AXRow", desc="1 1 1 1, Time Signature: 4/4"),
            El("AXRow", desc="1 1 1 1, Key Signature: C major"),
        ])
        for t in self.tabs:
            def click(t=t):
                if not self.ignore_press:
                    self.render(t.a["AXDescription"])
            t.cb = click
        self.toggle = El("AXCheckBox", "List Editors", value=0)
        self.radios = El("AXRadioGroup", children=self.tabs)
        self.tracks = El("AXGroup", desc="Tracks", children=[self.unrelated])
        self.main = El("AXWindow", "Project - Tracks", children=[
            El("AXGroup", desc="Control Bar", children=[self.toggle]), self.tracks])
        self.opens = 0

        def toggle():
            self.toggle.a["AXValue"] = 0 if self.toggle.a["AXValue"] else 1
            if self.toggle.a["AXValue"]:
                self.opens += 1
                self.main.add(self.radios, self.wrapper)
            else:
                self.main.kids = [k for k in self.main.kids if k is not self.radios and k is not self.wrapper]
        self.toggle.cb = toggle
        render("Tempo")
        window_menu = menu_entry("Window", [menu_entry("Open Signature List…"), menu_entry("Open Tempo List…")])
        self.b = ListBackend([self.main], El("AXMenuBar", children=[window_menu]))

        def move(bar, beat=1):
            self.ph = bar

        def write(b, el, value):
            el.a["AXValue"] = str(value)
            return True

        for p in [
            mock.patch.object(ui, "connect", return_value=self.b),
            mock.patch.object(ui, "main_window", return_value=self.main),
            mock.patch.object(regions, "get_playhead", side_effect=lambda: {"bar": self.ph, "beat": 1, "div": 1, "tick": 1}),
            mock.patch.object(ui, "move_playhead", side_effect=move),
            mock.patch.object(ui, "restore_playhead", side_effect=lambda p: move(p["bar"])),
            mock.patch.object(ui, "write_value", side_effect=write),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def selected(self):
        return [t.a["AXDescription"] for t in self.tabs if t.a["AXValue"]]

    def test_set_tempo_opens_editor_once(self):
        dry = gt.set_tempo(133)
        self.assertEqual(dry["plan"]["action"], "edit")
        self.assertEqual(self.opens, 1)
        out = gt.set_tempo(133, confirm=True)
        self.assertTrue(out["verified"], out)
        self.assertEqual(out["after"][0]["value"], 133)
        self.assertEqual(self.opens, 2)
        self.assertEqual(self.toggle.a["AXValue"], 0)

    def test_create_and_delete_using_list_accessibility(self):
        out = gt.add_tempo_change(17, 140, confirm=True)
        self.assertTrue(out["verified"], out)
        self.assertEqual([(e["bar"], e["value"]) for e in out["after"]], [(1, 96), (17, 140)])
        target = self.table.kids[1]
        action = "Name:Delete\nTarget:0x0\nSelector:(null)"
        target.custom = {action: lambda: self.table.kids.remove(target)}
        self.table.a["AXSelectedRows"] = [target]
        with mock.patch.object(ui, "press_menu", side_effect=AssertionError("unexpected menu")):
            deleted = gt.delete_global_event("tempo", 17, confirm=True)
        self.assertTrue(deleted["verified"], deleted)
        self.assertEqual([e["bar"] for e in deleted["after"]], [1])
        self.assertNotIn("+", self.b.pressed)

    def test_initial_event_is_protected(self):
        with self.assertRaises(ValueError):
            gt.delete_global_event("tempo", 1, confirm=True)
        self.assertEqual(len(self.table.kids), 1)

    def test_plus_button_fallback_stays_in_list(self):
        self.add.a["AXDescription"] = "+"
        self.assertIs(gt._create_button(self.b, self.wrapper.kids[1], "tempo"), self.add)
        self.add.a["AXDescription"] = ""
        with self.assertRaisesRegex(RuntimeError, "no create button"):
            gt._create_button(self.b, self.wrapper.kids[1], "tempo")

    def test_signature_switches_tabs_and_restores_previous(self):
        self.toggle.cb()
        out = gt.set_key_signature("C major", bar=1)
        self.assertEqual(out["plan"]["action"], "none")
        self.assertEqual(self.selected(), ["Tempo"])
        ts = gt.set_time_signature("3/4", bar=1)
        self.assertEqual(ts["plan"]["action"], "edit")
        self.assertEqual(self.selected(), ["Tempo"])
        self.assertNotIn("Open Signature List…", self.b.pressed)

    def test_signature_tab_accepts_selection_when_press_is_ignored(self):
        self.toggle.cb()
        original = self.b.set_attr

        def set_attr(el, name, value):
            if el is self.tabs[3] and name == "AXValue":
                self.render("Signature")
                return 0
            return original(el, name, value)

        self.ignore_press = True
        with mock.patch.object(self.b, "set_attr", side_effect=set_attr):
            with gt.editor(self.b, "signature") as pane:
                self.assertEqual(len(gt.read_events(self.b, pane, "signature")), 2)

    def test_unreadable_signature_list_reports_accessibility(self):
        self.sig_table.kids = [El("AXRow", desc="unreadable row")]
        with self.assertRaisesRegex(RuntimeError, "refusing to edit.*unreadable row"):
            gt.set_key_signature("F minor", confirm=True)

    def test_alternate_signature_fields(self):
        image_row = El("AXRow", children=[
            El("AXCell", children=[El("AXStaticText", value="5 1 1 1")]),
            El("AXCell", children=[El("AXImage", desc="F# minor")]),
        ])
        split = El("AXRow", desc="Time Signature", children=[
            El("AXCell", children=[El("AXStaticText", value="9 1 1 1")]),
            El("AXCell", children=[El("AXIncrementor", value=6)]),
            El("AXCell", children=[El("AXIncrementor", value=8)]),
        ])
        table = El("AXTable", children=[image_row, split, row("10 1 1 1", "Repeat")])
        events = gt.read_events(self.b, table, "signature")
        self.assertEqual([(e["kind"], e["value"]) for e in events],
                         [("key_signature", "F# minor"), ("time_signature", "6/8")])
        self.assertEqual(self.b.role(events[0]["_value_el"]), "AXImage")

    def test_verification_shares_editor_and_closes_on_error(self):
        @cases._shared_list_editor("tempo")
        def run(ctx):
            gt.set_tempo(120)
            gt.set_tempo(121)
            raise RuntimeError("stop")

        with self.assertRaisesRegex(RuntimeError, "stop"):
            run(None)
        self.assertEqual(self.opens, 1)
        self.assertEqual(self.toggle.a["AXValue"], 0)


class GlobalVisibilityTests(unittest.TestCase):
    def make(self):
        button = El("AXCheckBox", desc="Global Tracks", value=0)
        toggle = menu_entry("Show/Hide Global Tracks")
        toggle.cb = lambda: button.a.update(AXValue=0 if button.a["AXValue"] else 1)
        main = El("AXWindow", "Project - Tracks", children=[El("AXGroup", desc="Tracks", children=[button])])
        b = Backend([main], menubar({"Track": {"Global Tracks": [toggle, menu_entry("Configure Global Tracks…")]}}))
        return b, button, toggle

    def test_visibility_from_tracks_button(self):
        b, button, toggle = self.make()
        with mock.patch.object(ui, "connect", return_value=b), mock.patch.object(ui, "main_window", return_value=b.ws[0]):
            self.assertIs(gt.get_global_tracks()["visible"], False)
            out = gt.set_global_tracks(visible=True, confirm=True)
            self.assertTrue(out["verified"], out)
            self.assertEqual(button.a["AXValue"], 1)
            out = gt.set_global_tracks(visible=True, confirm=True)
            self.assertTrue(out["verified"], out)
            self.assertEqual(b.pressed.count("Show/Hide Global Tracks"), 1)

    def test_visibility_uses_button_when_menu_toggle_disabled(self):
        b, button, toggle = self.make()
        toggle.a["AXEnabled"] = False
        with mock.patch.object(ui, "connect", return_value=b), mock.patch.object(ui, "main_window", return_value=b.ws[0]):
            out = gt.set_global_tracks(visible=True, confirm=True)
        self.assertTrue(out["verified"], out)
        self.assertEqual(button.a["AXValue"], 1)

    def test_unknown_visibility_does_not_toggle(self):
        b, button, toggle = self.make()
        b.ws[0].kids[0].kids = []
        with mock.patch.object(ui, "connect", return_value=b), mock.patch.object(ui, "main_window", return_value=b.ws[0]):
            with self.assertRaisesRegex(RuntimeError, "visibility could not be read"):
                gt.set_global_tracks(visible=True, confirm=True)
        self.assertEqual(b.pressed, [])

    def test_individual_track_menu_aliases(self):
        item = menu_entry("Show/Hide Tempo Track", checked=True)
        item.cb = lambda: item.a.update(AXMenuItemMarkChar=None if item.a["AXMenuItemMarkChar"] else "✓")
        b = Backend(menubar=menubar({"Track": {"Global Tracks": [menu_entry("Hide Global Tracks"), item]}}))
        with mock.patch.object(ui, "connect", return_value=b):
            out = gt.set_global_tracks(tracks={"Tempo": False}, confirm=True)
        self.assertTrue(out["verified"], out)
        self.assertEqual(out["after"]["tracks"], {"Tempo": False})


class SmartVerificationTests(unittest.TestCase):
    def test_changes_and_restores_nested_mode(self):
        state = {"mode": "Keep"}
        notes = {}

        class Context:
            def call(inner, tool, **kw):
                if not kw.get("confirm"):
                    return {"dry_run": True, "outcome": {"status": "planned"}}
                state["mode"] = kw["mode"].title()
                return {"ok": True, "outcome": {"status": "confirmed"}}

            def note(inner, key, value):
                notes[key] = value

        with mock.patch.object(cases, "_smart", side_effect=lambda: {"ok": True, "settings": dict(state)}):
            cases.c_set_smart(Context())
        self.assertEqual(notes["smart"], {"orig": "Keep", "got": "adapt"})
        self.assertEqual(state["mode"], "Keep")

