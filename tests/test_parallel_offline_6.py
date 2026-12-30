"""Evidence-based offline tests for parallel-offline-6 global_tracks fixes."""
from __future__ import annotations

import unittest
from unittest import mock

from logic_studio_mcp import global_tracks as gt
from logic_studio_mcp import project_ui as ui
from test_global_mastering_recording import Backend, El, menu_entry, menubar


class SteppingBackend(Backend):
    """Models Logic Pro 11.2.2 AXSlider behavior: AXValue steps +/-1, AXIncrement/AXDecrement steps +/-10."""

    def set_attr(self, el, name, value):
        if name == "AXValue" and self.role(el) == "AXSlider":
            cur = float(el.a.get("AXValue", 0))
            target = float(value)
            if abs(target - cur) >= 1.0:
                nxt = cur + (1.0 if target > cur else -1.0)
            else:
                nxt = target
            el.a["AXValue"] = str(int(nxt)) if nxt.is_integer() else str(nxt)
            el.a["AXValueDescription"] = el.a["AXValue"]
            return 0
        return super().set_attr(el, name, value)

    def perform(self, el, action, timeout=4.0):
        if self.role(el) == "AXSlider" and action in ("AXIncrement", "AXDecrement"):
            cur = float(el.a.get("AXValue", 0))
            nxt = cur + (10.0 if action == "AXIncrement" else -10.0)
            el.a["AXValue"] = str(int(nxt)) if nxt.is_integer() else str(nxt)
            el.a["AXValueDescription"] = el.a["AXValue"]
            return 0
        return super().perform(el, action, timeout=timeout)


class TestTempoSliderStepping(unittest.TestCase):
    def test_set_slider_number_steps_coarse_and_fine_up_and_down(self):
        sl = El("AXSlider", value="96")
        sl.a["AXValueDescription"] = "96"
        b = SteppingBackend()
        self.assertTrue(gt._set_slider_number(b, sl, 133.0))
        self.assertEqual(float(sl.a["AXValue"]), 133.0)
        self.assertTrue(gt._set_slider_number(b, sl, 96.0))
        self.assertEqual(float(sl.a["AXValue"]), 96.0)

    def test_set_slider_number_direct_write_finishes_immediately(self):
        sl = El("AXSlider", value="96")
        b = Backend()
        self.assertTrue(gt._set_slider_number(b, sl, 133.0))
        self.assertEqual(float(sl.a["AXValue"]), 133.0)


class TestSignatureListLiveStructure(unittest.TestCase):
    def _live_sig_pane(self):
        # Exact AX structure from 20261230-060804/failures/set_time_signature/failure.json
        num_sl = El("AXSlider", value="4")
        num_sl.a["AXValueDescription"] = "4"
        den_pop = El("AXPopUpButton", value="/4")
        time_cell = El("AXCell", desc="Time", children=[num_sl, den_pop])
        time_row = El("AXRow", children=[El("AXCell"), El("AXCell"), El("AXCell"), time_cell])

        key_pop = El("AXPopUpButton", value="Cmaj")
        key_cell = El("AXCell", desc="Key", children=[key_pop])
        key_row = El("AXRow", children=[El("AXCell"), El("AXCell"), El("AXCell"), key_cell])

        tbl = El("AXTable", children=[time_row, key_row])
        tbl.a["AXRows"] = [time_row, key_row]
        pane = El("AXGroup", desc="Signature", children=[tbl])
        return pane, num_sl, den_pop, key_pop

    def test_reads_unpositioned_time_and_key_rows_with_slash_denominator(self):
        pane, num_sl, den_pop, key_pop = self._live_sig_pane()
        b = SteppingBackend()
        evs = gt.read_events(b, pane, "signature")
        by_kind = {e["kind"]: e for e in evs}
        self.assertIn("time_signature", by_kind)
        self.assertIn("key_signature", by_kind)
        self.assertEqual(by_kind["time_signature"]["value"], "4/4")
        self.assertEqual(by_kind["time_signature"]["position"], "1 1 1 1")
        self.assertIs(by_kind["time_signature"]["_value_el"], num_sl)
        self.assertIs(by_kind["time_signature"]["_value_el2"], den_pop)
        self.assertEqual(by_kind["key_signature"]["value"], "C major")
        self.assertIs(by_kind["key_signature"]["_value_el"], key_pop)

    def test_edits_time_signature_inline_without_double_click(self):
        pane, num_sl, den_pop, _ = self._live_sig_pane()
        b = SteppingBackend()
        plan = {"action": "edit", "kind": "time_signature", "bar": 1, "beat": 1, "value": "3/4"}
        with mock.patch.object(gt, "_open_edit_dialog", side_effect=AssertionError("must not double-click")),              mock.patch.object(gt, "_choose_any") as choose:
            gt._edit_value(b, pane, plan, "signature")
        self.assertEqual(num_sl.a["AXValue"], "3")
        choose.assert_not_called()  # denominator already /4

        plan2 = {"action": "edit", "kind": "time_signature", "bar": 1, "beat": 1, "value": "6/8"}
        with mock.patch.object(gt, "_open_edit_dialog", side_effect=AssertionError("must not double-click")),              mock.patch.object(gt, "_choose_any") as choose2:
            gt._edit_value(b, pane, plan2, "signature")
        self.assertEqual(num_sl.a["AXValue"], "6")
        choose2.assert_called_once_with(b, den_pop, ["/8", "8"])

    def test_multiple_unpositioned_rows_of_same_kind_are_rejected(self):
        r1 = El("AXRow", children=[El("AXCell", desc="Time", children=[El("AXSlider", value="4"), El("AXPopUpButton", value="/4")])])
        r2 = El("AXRow", children=[El("AXCell", desc="Time", children=[El("AXSlider", value="3"), El("AXPopUpButton", value="/4")])])
        tbl = El("AXTable", children=[r1, r2])
        tbl.a["AXRows"] = [r1, r2]
        pane = El("AXGroup", desc="Signature", children=[tbl])
        self.assertEqual(gt.read_events(Backend(), pane, "signature"), [])


class TestStopIfPlaying(unittest.TestCase):
    def test_stops_transport_when_playing(self):
        play_cb = El("AXCheckBox", title="Play", value=1)
        stop_btn = El("AXButton", title="Stop", value=0)
        bar = El("AXGroup", desc="Control Bar", children=[play_cb, stop_btn])
        mw = El("AXWindow", title="proj - Tracks", children=[bar])

        class TransportBackend(Backend):
            def perform(self, el, action, timeout=4.0):
                if el is stop_btn and action == "AXPress":
                    play_cb.a["AXValue"] = 0
                return 0

        b = TransportBackend(windows=[mw])
        with mock.patch.object(ui, "main_window", return_value=mw):
            self.assertTrue(gt._stop_if_playing(b))
            self.assertEqual(play_cb.a["AXValue"], 0)
            self.assertFalse(gt._stop_if_playing(b))


class TestGlobalTracksTopSplitVisibility(unittest.TestCase):
    def _make_tracks_window(self, *, shown: bool):
        if shown:
            lane = El("AXLayoutItem", desc="Arrangement")
            top_split = El("AXSplitGroup", children=[lane])
            top_rect = (361.0, -1291.0, 1964.0, 66.0)
        else:
            top_split = El("AXSplitGroup", children=[])
            top_rect = (361.0, -1291.0, 1964.0, 30.0)
        bot_split = El("AXSplitGroup", children=[])
        outer_split = El("AXSplitGroup", children=[top_split, bot_split])
        inner_tracks = El("AXGroup", desc="Tracks", children=[outer_split])
        tracks = El("AXGroup", desc="Tracks", children=[El("AXGroup", desc="Tracks"), inner_tracks])
        mw = El("AXWindow", title="proj - Tracks", children=[tracks])
        items = [menu_entry("Show/Hide Global Tracks", checked=False)] + [
            menu_entry(name, checked=False) for name in gt.GLOBAL_TRACKS
        ]

        class RectBackend(Backend):
            def rect(self, el):
                if el is top_split:
                    return top_rect
                return (0.0, 0.0, 100.0, 20.0)

        return RectBackend(windows=[mw], menubar=menubar({"Track": {"Global Tracks": items}})), mw

    def test_reads_visible_true_and_arrangement_lane_from_top_split(self):
        b, mw = self._make_tracks_window(shown=True)
        with mock.patch.object(ui, "main_window", return_value=mw):
            st = gt._global_state(b)
        self.assertTrue(st["visible"])
        self.assertTrue(st["tracks"]["Arrangement"])

    def test_reads_visible_false_when_top_split_collapsed(self):
        b, mw = self._make_tracks_window(shown=False)
        with mock.patch.object(ui, "main_window", return_value=mw):
            st = gt._global_state(b)
        self.assertFalse(st["visible"])


if __name__ == "__main__":
    unittest.main()
