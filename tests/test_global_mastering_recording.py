"""Offline tests for global tracks, automation, mastering, Stem Splitter and recording tools."""
from __future__ import annotations

import contextlib
import unittest
from unittest import mock

from logic_studio_mcp import automation_ext as au
from logic_studio_mcp import global_tracks as gt
from logic_studio_mcp import mastering as ma
from logic_studio_mcp import project_ui as ui
from logic_studio_mcp import recording as rec
from logic_studio_mcp import stem_splitter as ss


class El:
    def __init__(self, role, title="", value=None, children=(), desc="", checked=False):
        self.a = {"AXRole": role, "AXTitle": title, "AXValue": value, "AXDescription": desc,
                  "AXEnabled": True, "AXMenuItemMarkChar": "✓" if checked else None}
        self.kids = list(children)
        self.cb = None
        for k in self.kids:
            k.a["AXParent"] = self

    def add(self, *kids):
        for k in kids:
            k.a["AXParent"] = self
            self.kids.append(k)
        return self


class Backend:
    def __init__(self, windows=(), menubar=None):
        self.app = El("AXApplication")
        self.app.a["AXMenuBar"] = menubar
        self.ws = list(windows)
        self.pressed = []

    def attr(self, el, name):
        return el.a.get(name)

    def children(self, el):
        return list(el.kids)

    def role(self, el):
        return el.a["AXRole"]

    def title(self, el):
        return el.a.get("AXTitle") or ""

    def actions(self, el):
        return ["AXPress"]

    def set_attr(self, el, name, value):
        el.a[name] = value
        return 0

    def perform(self, el, action, timeout=4.0):
        if action == "AXPress":
            self.pressed.append(self.title(el))
            if el.cb:
                el.cb()
            elif el.a["AXRole"] == "AXCheckBox":
                el.a["AXValue"] = 0 if el.a["AXValue"] else 1
        return 0

    def windows(self):
        return list(self.ws)

    def sleep(self, s):
        pass

    def rect(self, el):
        return None


def menu_entry(title, child=None, **kw):
    e = El("AXMenuItem", title, **kw)
    if isinstance(child, list):
        e.add(El("AXMenu", children=child))
    return e


def menubar(tree):
    def build(t):
        return [menu_entry(k, build(v) if isinstance(v, dict) else v) for k, v in t.items()]
    return El("AXMenuBar", children=build(tree))


def row(*values):
    return El("AXRow", children=[El("AXCell", children=[El("AXTextField", value=v)]) for v in values])


class ValidationTests(unittest.TestCase):
    def test_tempo_and_position(self):
        self.assertEqual(gt.tempo(120), 120)
        for bad in (4, 991, float("nan"), float("inf"), True, "abc"):
            with self.assertRaises(ValueError):
                gt.tempo(bad)
        self.assertEqual(ui.position(3, 2), (3, 2, 1, 1))
        for bad in ((0, 1), (1, 0), (1.5, 1)):
            with self.assertRaises(ValueError):
                ui.position(*bad)

    def test_signatures(self):
        self.assertEqual(gt.parse_time_signature(" 6 / 8 "), "6/8")
        for bad in ("4/3", "0/4", "four", "100/4"):
            with self.assertRaises(ValueError):
                gt.parse_time_signature(bad)
        self.assertEqual(gt.parse_key("F#m"), "F# minor")
        self.assertEqual(gt.parse_key("B♭ major"), "Bb major")
        self.assertEqual(gt.parse_key("c"), "C major")
        with self.assertRaises(ValueError):
            gt.parse_key("H major")

    def test_parse_rows(self):
        e = gt.parse_event("tempo", ["9", "5 1 1 1"][1:] + ["128.0000", "0"])
        self.assertEqual((e["bar"], e["value"]), (5, 128.0))
        self.assertEqual(gt.parse_event("signature", ["3 1 1 1", "Time Signature", "7/8"])["value"], "7/8")
        split = gt.parse_event("signature", ["3 1 1 1", "Time Signature", "3", "4"])
        self.assertEqual(split["value"], "3/4")
        self.assertEqual(gt.parse_event("signature", ["1 1 1 1", "Key Signature", "E minor"])["value"], "E minor")
        self.assertEqual(gt.parse_event("signature", ["1 1 1 1", "Key Signature", "C"])["value"], "C major")
        self.assertIsNone(gt.parse_event("signature", ["2 1 1 1", "Repeat"]))
        self.assertIsNone(gt.parse_event("tempo", ["header"]))

    def test_event_plans(self):
        events = [gt.parse_event("tempo", ["1 1 1 1", "120"]), gt.parse_event("tempo", ["9 1 1 1", "100"])]
        self.assertEqual(gt.plan_event(events, "tempo", 9, 1, 100)["action"], "none")
        self.assertEqual(gt.plan_event(events, "tempo", 9, 1, 90)["action"], "conflict")
        self.assertEqual(gt.plan_event(events, "tempo", 9, 1, 90, replace=True)["action"], "edit")
        self.assertEqual(gt.plan_event(events, "tempo", 5, 1, 90)["action"], "create")
        self.assertEqual(gt.effective(events, "tempo", (8, 4, 1, 1))["value"], 120)
        with self.assertRaises(ValueError):
            gt.plan_event([], "time_signature", 2, 2, "3/4")
        with self.assertRaises(ValueError):
            gt.plan_delete(events, "tempo", 1)
        self.assertEqual(gt.plan_delete(events, "tempo", 9)["value"], 100)

    def test_smart_and_global(self):
        self.assertEqual(gt.plan_smart("adapt", "on", None, False),
                         {"mode": "Adapt", "new_recordings": "Flex On, Smart Tempo On", "trim_new_regions": False})
        self.assertTrue(gt.match_smart_default("Flex On, Smart Tempo On + Align Bars", gt.SMART_DEFAULTS["align_bars"]))
        self.assertEqual(gt.plan_global_visibility(True, {"tempo": False}),
                         {"visible": True, "tracks": {"Tempo": False}})
        with self.assertRaises(ValueError):
            gt.plan_global_visibility(None, {"Unknown": True})
        with self.assertRaises(ValueError):
            gt.plan_smart("guess", None, None, None)


class GlobalFlowTests(unittest.TestCase):
    def setUp(self):
        self.first = row("1 1 1 1", "120")
        self.table = El("AXTable", children=[self.first])
        self.add = El("AXButton", "Add Tempo")
        self.add.cb = lambda: self.table.add(row("5 1 1 1", "120"))
        self.win = El("AXWindow", "Tempo List", children=[self.add, self.table])
        self.b = Backend([self.win])

    def run_tool(self, **kw):
        from logic_studio_mcp import regions
        with mock.patch.object(ui, "connect", return_value=self.b),              mock.patch.object(regions, "get_playhead", return_value={"bar": 1, "beat": 1, "div": 1, "tick": 1}),              mock.patch.object(ui, "move_playhead") as move,              mock.patch.object(ui, "restore_playhead"):
            out = gt.add_tempo_change(5, 96, **kw)
        return out, move

    def test_dry_run_then_create(self):
        out, move = self.run_tool()
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["plan"]["action"], "create")
        self.assertEqual(self.b.pressed, [])
        move.assert_not_called()
        out, _ = self.run_tool(confirm=True)
        self.assertTrue(out["verified"], out)
        self.assertEqual([e["value"] for e in out["after"]], [120, 96])

    def test_menu_exact_match(self):
        safe = menu_entry("Delete All Automation on Selected Track")
        other = menu_entry("Delete All Track Automation")
        b = Backend(menubar=menubar({"Mix": {"Delete Automation": [other, safe]}}))
        safe.cb = lambda: None
        ui.press_menu(b, [au.DELETE_ALL_PATH])
        self.assertIn("Delete All Automation on Selected Track", b.pressed)
        self.assertNotIn("Delete All Track Automation", b.pressed)
        with self.assertRaises(RuntimeError):
            ui.press_menu(b, [["Mix", "Delete"]])

    def test_global_visibility(self):
        hide = menu_entry("Hide Global Tracks")
        tempo = menu_entry("Tempo", checked=True)
        b = Backend(menubar=menubar({"Track": {"Global Tracks": [hide, tempo]}}))
        tempo.cb = lambda: tempo.a.update(AXMenuItemMarkChar=None if tempo.a["AXMenuItemMarkChar"] else "✓")
        with mock.patch.object(ui, "connect", return_value=b):
            dry = gt.set_global_tracks(tracks={"Tempo": False})
            self.assertTrue(dry["dry_run"])
            self.assertTrue(tempo.a["AXMenuItemMarkChar"])
            out = gt.set_global_tracks(tracks={"Tempo": False}, confirm=True)
        self.assertTrue(out["verified"], out)


class AutomationTests(unittest.TestCase):
    def test_modes(self):
        self.assertEqual(au.mode_plan("Read", "Trim"), ["Touch", "Trim"])
        self.assertEqual(au.mode_plan("Latch", "trim"), ["Trim"])
        self.assertEqual(au.mode_plan("Read", "Read"), [])
        self.assertEqual(au.parse_mode("T-Touch"), "Trim")
        self.assertIsNone(au.parse_mode("something"))
        with self.assertRaises(ValueError):
            au.normalize_mode("Loop")
        with self.assertRaises(ValueError):
            au.set_track_automation_mode("Master", "Read", confirm=True)

    def test_parameter_menu(self):
        paths = [["Main", "Volume"], ["Main", "Pan"], ["1 Channel EQ", "Gain"], ["2 Channel EQ", "Gain"],
                 ["3 Compressor", "Threshold"]]
        items = [{"path": p, "title": p[-1], "has_submenu": False} for p in paths]
        self.assertEqual(au.resolve_parameter(items, au.automation_parameter("volume")), ["Main", "Volume"])
        self.assertEqual(au.resolve_parameter(items, au.automation_parameter("Threshold", "Compressor")),
                         ["3 Compressor", "Threshold"])
        with self.assertRaises(ValueError):
            au.resolve_parameter(items, au.automation_parameter("Gain", "Channel EQ"))
        with self.assertRaises(ValueError):
            au.automation_parameter("Threshold")

    def test_points(self):
        vol = au.automation_parameter("volume")
        pan = au.automation_parameter("pan")
        existing = [{"bar": 2, "beat": 1, "div": 1, "tick": 1, "value": "-6.0 dB"}]
        p = au.plan_points([{"bar": 4, "value": "-inf"}, {"bar": 2, "value": -6}], existing, vol)
        self.assertEqual([x["action"] for x in p], ["none", "create"])
        self.assertEqual(au.plan_points([{"bar": 2, "value": -3}], existing, vol)[0]["action"], "conflict")
        self.assertTrue(au.values_match(pan, "L 12", au.automation_value(pan, -12)))
        for bad in ([], [{"bar": 1}], [{"bar": 1, "value": 10}], [{"bar": 1, "value": 0}] * 2):
            with self.assertRaises(ValueError):
                au.plan_points(bad, [], vol)
        self.assertEqual(len(au.select_points_for_delete(existing, start_bar=1, end_bar=2)), 1)
        with self.assertRaises(ValueError):
            au.select_points_for_delete(existing)

    def test_parse_automation(self):
        cols = ["position", "status", "ch", "value"]
        cells = [["3 1 1 1"], ["Volume"], ["1"], ["-4.5"]]
        e = au.parse_automation_cells([c for g in cells for c in g], cols, cells)
        self.assertEqual(e["value"], "-4.5")
        self.assertTrue(au.point_matches(e, au.automation_parameter("volume")))
        self.assertFalse(au.point_matches(e, au.automation_parameter("pan")))
        self.assertIsNone(au.parse_automation_cells(["3 1 1 1", "1", "80"], [], []))
        lane = au.parse_lane_point("Pan automation point, position: 4 2 1 1, value: 10")
        self.assertEqual((lane["bar"], lane["beat"], lane["value"]), (4, 2, "10"))
        self.assertTrue(au.point_matches(lane, au.automation_parameter("pan")))
        self.assertIsNone(au.parse_lane_point("Audio region"))

    def test_delete_all_dry_run_does_not_select(self):
        b = Backend()
        with mock.patch.object(ui, "connect", return_value=b),              mock.patch.object(au, "_header", return_value=(None, "Track A")),              mock.patch.object(ui, "select_track") as select:
            out = au.delete_all_track_automation("Track A")
        self.assertTrue(out["dry_run"])
        select.assert_not_called()
        self.assertEqual(out["plan"]["command"], "Mix > Delete Automation > Delete All Automation on Selected Track")


class MasteringStemRecordingTests(unittest.TestCase):
    def test_mastering_plan(self):
        self.assertEqual(ma.plan_mastering({"character": "valve", "excite": True, "width": None, "low_gain": -2}),
                         {"character": "Valve", "excite": True, "low_gain": -2.0})
        for bad in ({}, {"character": "Warm"}, {"low_freq": 500}, {"eq": 1}, {"high_gain": 7}):
            with self.assertRaises(ValueError):
                ma.plan_mastering(bad)

    def test_mastering_settings_flow(self):
        width = El("AXSlider", value=0, desc="Width")
        width.a.update(AXMinValue=-1, AXMaxValue=1)
        excite = El("AXCheckBox", "Excite", value=0)
        w = El("AXWindow", "Mastering Assistant", children=[width, excite])
        b = Backend([w])
        with mock.patch.object(ui, "connect", return_value=b), mock.patch.object(ma, "_open", return_value=w):
            dry = ma.set_mastering_assistant(width=0.5, excite=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(width.a["AXValue"], 0)
            out = ma.set_mastering_assistant(width=0.5, excite=True, confirm=True)
        self.assertTrue(out["verified"], out)

    def test_chromaglow_plan(self):
        self.assertEqual(ma.plan_chromaglow("Track A", [], None)["action"], "insert")
        existing = [{"slot": 1, "name": "ChromaGlow"}]
        self.assertEqual(ma.plan_chromaglow("Track A", existing, None)["action"], "reuse")
        self.assertEqual(ma.plan_chromaglow("Track A", existing, None, True)["action"], "insert")
        with self.assertRaises(ValueError):
            ma.plan_chromaglow("Master", [], None)

    def test_stems(self):
        available = {s: s == "Vocals" for s in ss.STEMS}
        available["Submix"] = False
        plan = ss.plan_stem_checks(available, ["piano", "Guitar"], True)
        self.assertEqual([k for k, v in plan.items() if v], ["Guitar", "Piano", "Submix"])
        with self.assertRaises(RuntimeError):
            ss.plan_stem_checks({"Vocals": True, "Drums": False}, ["Guitar"])
        for bad in ([], ["Vocals", "vocals"], ["Strings"]):
            with self.assertRaises(ValueError):
                ss.normalize_stems(bad)

    def test_recording_validation(self):
        self.assertEqual(rec.normalize_count_in(1), "1 Bar")
        self.assertEqual(rec.normalize_count_in("0"), "None")
        self.assertEqual(rec.normalize_count_in("2/4"), "2/4")
        with self.assertRaises(ValueError):
            rec.normalize_count_in(7)
        self.assertEqual(rec.plan_metronome(False, {"simple_mode": True}),
                         {"enabled": False, "settings": {"simple_mode": True}})
        with self.assertRaises(ValueError):
            rec.plan_metronome(None, {"unknown": True})
        self.assertEqual(rec.plan_cycle(True, 1, 5, "create take folder", None, None)["audio_mode"], "Create Take Folder")
        with self.assertRaises(ValueError):
            rec.plan_cycle(True, 5, 1, None, None, None)
        with self.assertRaises(ValueError):
            rec.plan_autopunch(True, 4, 4, 2, 2)
        self.assertEqual(rec.plan_autopunch(None, 4, 6)["out"], {"bar": 6, "beat": 1})

    def test_control_toggles(self):
        metro = El("AXCheckBox", "Metronome", value=0)
        auto =El("AXGroup", desc="Autopunch")
        def loc(name, bar):
            return El("AXGroup", desc=name, children=[El("AXSlider", value=bar, desc="bar"),
                                                       El("AXSlider", value=1, desc="beat")])
        auto.add(loc("a", 3), loc("b", 7))
        bar = El("AXGroup", children=[metro, auto])
        b = Backend()
        with mock.patch.object(ui, "connect", return_value=b),              mock.patch.object(rec, "_control_bar", return_value=bar),              mock.patch.object(rec, "_custom_lcd", side_effect=lambda _: contextlib.nullcontext()):
            self.assertTrue(rec.set_metronome(True)["dry_run"])
            self.assertEqual(metro.a["AXValue"], 0)
            self.assertTrue(rec.set_metronome(True, confirm=True)["verified"])
            self.assertEqual(rec._read_punch(b)["out"], {"bar": 7, "beat": 1})
            dry = rec.set_autopunch(start_bar=2, end_bar=8)
            self.assertEqual(dry["before"]["in"]["bar"], 3)

    def test_overlap_sections(self):
        midi = El("AXPopUpButton", value="Merge")
        audio = El("AXPopUpButton", value="Create Take Folder")
        w = El("AXWindow", children=[
            El("AXStaticText", value="Overlapping Track Recordings: MIDI"),
            El("AXStaticText", value="Cycle On:"), midi,
            El("AXStaticText", value="Overlapping Track Recordings: Audio"),
            El("AXStaticText", value="Cycle On:"), audio,
        ])
        got = rec._overlap_controls(Backend(), w)
        self.assertIs(got["midi_cycle_on"], midi)
        self.assertIs(got["audio_cycle_on"], audio)


class RegistrationTests(unittest.TestCase):
    def test_tools_registered_and_dry_run_by_default(self):
        import inspect
        from logic_studio_mcp import server
        tools = server.mcp._tool_manager._tools
        for module in (gt, au, ma, ss, rec):
            prefix = module.__name__.rsplit(".", 1)[-1]
            for name, fn in vars(module).items():
                if name.startswith("_") or not inspect.isfunction(fn) or fn.__module__ != module.__name__:
                    continue
                if name not in tools:
                    continue
                wrapper = tools[name].fn
                self.assertIn("Not yet live-verified", wrapper.__doc__, prefix + "." + name)
                params = inspect.signature(wrapper).parameters
                if name.startswith(("set_", "add_", "delete_", "show_", "insert_", "split_", "analyze_")):
                    self.assertIn("confirm", params, name)
                    self.assertIs(params["confirm"].default, False, name)
        for name in ("get_tempo", "add_automation_points", "set_mastering_assistant", "split_stems", "set_autopunch"):
            self.assertIn(name, tools)


if __name__ == "__main__":
    unittest.main()




class TestGlobalTracksApplyGuards(unittest.TestCase):
    def test_apply_rejects_wrong_position_and_noop(self):
        from unittest import mock
        from logic_studio_mcp import global_tracks as gt
        ev_bar1 = {"bar": 1, "beat": 1, "div": 1, "tick": 1, "position": "1 1 1 1", "kind": "time_signature", "value": "4/4"}
        ev_bar9 = {"bar": 9, "beat": 1, "div": 1, "tick": 1, "position": "9 1 1 1", "kind": "time_signature", "value": "3/4"}

        class FakeB:
            def windows(self): return []

        class FakeSess:
            def __enter__(self): return object()
            def __exit__(self, *a): return False

        with (
            mock.patch.object(gt.ui, "connect", return_value=FakeB()),
            mock.patch.object(gt, "editor", return_value=FakeSess()),
            mock.patch.object(gt, "_edit_value", side_effect=RuntimeError("boom")),
            mock.patch.object(gt, "_stop_if_playing"),
            mock.patch.object(gt.ui, "move_playhead"),
            mock.patch.object(gt.ui, "restore_playhead"),
            mock.patch("logic_studio_mcp.regions.get_playhead", return_value={"bar": 1, "beat": 1}),
            mock.patch.object(gt, "_signature_selector", return_value=None),
            mock.patch.object(gt, "_create_button", return_value=object()),
            mock.patch.object(gt, "_press_create"),
            mock.patch.object(gt.ui, "dialogs", return_value=[]),
            mock.patch.object(gt.ui, "new_dialog", return_value=None),
        ):
            # 1) Wrong position: target is bar 5 = 3/4, after only has bar 9 = 3/4 -> MUST be ok=False
            with mock.patch.object(gt, "read_events", side_effect=[[ev_bar1], [ev_bar1, ev_bar9], [ev_bar1, ev_bar9]]):
                res_wrong = gt._apply("set_time_signature", "time_signature", 5, 1, "3/4", True, True)
            self.assertFalse(res_wrong["ok"])

            # 2) No-op: bar 1 already 4/4 -> returns changed=False without editing
            with mock.patch.object(gt, "read_events", return_value=[ev_bar1]):
                res_noop = gt._apply("set_time_signature", "time_signature", 1, 1, "4/4", True, True)
            self.assertTrue(res_noop["ok"])
            self.assertFalse(res_noop["changed"])

            # 3) Verified edit at exact bar 1: before=4/4, after=3/4 -> ok=True with warning
            ev_bar1_34 = {**ev_bar1, "value": "3/4"}
            with mock.patch.object(gt, "read_events", side_effect=[[ev_bar1], [ev_bar1_34]]):
                res_ok = gt._apply("set_time_signature", "time_signature", 1, 1, "3/4", True, True)
            self.assertTrue(res_ok["ok"])
            self.assertIn("warning", res_ok)
