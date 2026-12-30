"""Offline unit tests for shared AX, keystroke, and cheap daemon Master guards."""
from __future__ import annotations

import unittest
from unittest import mock

from logic_studio_mcp import master_guard as mg
from logic_studio_mcp import outcome
from logic_studio_mcp.mcu import MasterFaderMovedError, MasterWriteRefusedError


class _FakeEl:
    def __init__(self, role: str, desc: str = "", title: str = "", parent=None, children=None, subrole: str = ""):
        self.attrs = {
            "AXRole": role,
            "AXDescription": desc,
            "AXTitle": title,
            "AXSubrole": subrole,
            "AXParent": parent,
            "AXChildren": list(children or []),
        }

    def attr(self, name: str):
        return self.attrs.get(name)


def _fake_attr(el, name: str):
    return el.attr(name) if el is not None else None


class TestMasterGuard(unittest.TestCase):
    def test_refuses_control_bar_master_volume_and_indicator(self):
        ctrl_bar = _FakeEl("AXGroup", desc="Control Bar")
        slider = _FakeEl("AXSlider", desc="Master Volume", parent=ctrl_bar)
        ind = _FakeEl("AXValueIndicator", parent=slider)
        for target in (slider, ind):
            hit, reason = mg.is_master_ax_element(target, attr_fn=_fake_attr)
            self.assertTrue(hit)
            self.assertIn("Master Volume", reason)
            with self.assertRaises(MasterWriteRefusedError):
                mg.assert_not_master_ax(target, "AXSet", attr_fn=_fake_attr)

    def test_refuses_mixer_and_inspector_master_strip_fader(self):
        strip = _FakeEl("AXLayoutItem", desc="Master")
        fader = _FakeEl("AXSlider", desc="Volume", parent=strip)
        hit, reason = mg.is_master_ax_element(fader, attr_fn=_fake_attr)
        self.assertTrue(hit)
        self.assertIn("Master channel strip", reason)
        with self.assertRaises(MasterWriteRefusedError):
            mg.assert_not_master_ax(fader, "AXSet", attr_fn=_fake_attr)

    def test_allows_normal_track_and_lcd_sliders(self):
        strip_a = _FakeEl("AXLayoutItem", desc="LSMV A")
        fader_a = _FakeEl("AXSlider", desc="Volume", parent=strip_a)
        strip_mb = _FakeEl("AXLayoutItem", desc="Master Bus")
        fader_mb = _FakeEl("AXSlider", desc="Volume", parent=strip_mb)
        lcd = _FakeEl("AXGroup", desc="Playhead Position")
        bar_sl = _FakeEl("AXSlider", desc="bar", parent=lcd)
        for target in (fader_a, fader_mb, bar_sl):
            hit, _ = mg.is_master_ax_element(target, attr_fn=_fake_attr)
            self.assertFalse(hit)
            mg.assert_not_master_ax(target, "AXSet", attr_fn=_fake_attr)

    def test_ensure_focus_moves_off_master_volume(self):
        tracks_hdr = _FakeEl("AXGroup", desc="Tracks header")
        tracks_grp = _FakeEl("AXGroup", desc="Tracks", children=[tracks_hdr])
        win = _FakeEl("AXWindow", title="proj.logicx - Tracks", subrole="AXStandardWindow", children=[tracks_grp])
        master_sl = _FakeEl("AXSlider", desc="Master Volume")
        app = _FakeEl("AXApplication", title="Logic Pro")
        app.attrs["AXWindows"] = [win]
        app.attrs["AXFocusedUIElement"] = master_sl

        focused_calls = []
        def fake_set(el, name, val):
            focused_calls.append((el, name, val))
            if name == "AXFocused" and val is True:
                app.attrs["AXFocusedUIElement"] = el
            return 0

        info = mg.ensure_focus_not_on_master(app_el=app, attr_fn=_fake_attr, set_attr_fn=fake_set)
        self.assertTrue(info["moved"])
        self.assertIs(app.attrs["AXFocusedUIElement"], tracks_hdr)
        self.assertEqual(len(focused_calls), 1)

    def test_ensure_focus_refuses_if_stuck_on_master(self):
        master_sl = _FakeEl("AXSlider", desc="Master Volume")
        app = _FakeEl("AXApplication", title="Logic Pro")
        app.attrs["AXWindows"] = []
        app.attrs["AXFocusedUIElement"] = master_sl
        with self.assertRaises(MasterWriteRefusedError):
            mg.ensure_focus_not_on_master(app_el=app, attr_fn=_fake_attr, set_attr_fn=lambda *a: 0)

    def test_cheap_master_unchanged_and_outcome_wrapper(self):
        vals = iter([12443, 12443, 12443, 0])
        with (
            mock.patch.object(mg, "read_master_raw_cheap", side_effect=lambda timeout=0.5: next(vals)),
            mock.patch.object(outcome, "check_preconditions", return_value=[]),
            mock.patch("logic_studio_mcp.postconditions_core.snapshot_before", return_value=None),
            mock.patch("logic_studio_mcp.postconditions_core.apply", side_effect=lambda n, kw, r, b: r),
        ):
            def dummy_write(track_name: str = "LSMV A", pan: int = 0):
                return {"ok": True, "track": track_name, "pan": pan}

            wrapped = outcome.wrap_mutating_tool("set_pan", dummy_write)
            res = wrapped(track_name="LSMV A", pan=0)
            self.assertTrue(res["ok"])

            with self.assertRaises(MasterFaderMovedError):
                wrapped(track_name="LSMV A", pan=0)

    def test_time_group_accepts_only_segmented_time_groups(self):
        segs = [_FakeEl("AXSlider", desc=f"Segment {i}") for i in range(4)]
        grp = _FakeEl("AXGroup", children=segs)
        grp.attrs["AXValue"] = "\t1\t1\t1\t1"
        self.assertEqual(len(mg.assert_time_group(grp, attr_fn=_fake_attr)), 4)

        master = _FakeEl("AXSlider", desc="Master Volume")
        with self.assertRaises(MasterWriteRefusedError):
            mg.assert_time_group(master, attr_fn=_fake_attr)

        strip = _FakeEl("AXLayoutItem", desc="Master")
        bad = _FakeEl("AXGroup", children=[_FakeEl("AXSlider", parent=strip) for _ in range(4)], parent=strip)
        bad.attrs["AXValue"] = "\t1\t1\t1\t1"
        with self.assertRaises(MasterWriteRefusedError):
            mg.assert_time_group(bad, attr_fn=_fake_attr)

        three = _FakeEl("AXGroup", children=segs[:3])
        three.attrs["AXValue"] = "\t1\t1\t1\t1"
        with self.assertRaises(MasterWriteRefusedError):
            mg.assert_time_group(three, attr_fn=_fake_attr)


if __name__ == "__main__":
    unittest.main()
