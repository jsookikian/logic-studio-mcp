"""Offline tests for region editing planning helpers and tool registration (no Logic UI)."""
from __future__ import annotations

import unittest

from logic_studio_mcp import region_ops as ro


def regs():
    return [
        {"track": "Kick", "region_index": 0, "name": "Kick A", "start_bar": 1.0, "end_bar": 9.0},
        {"track": "Kick", "region_index": 1, "name": "Kick B", "start_bar": 9.0, "end_bar": 17.0},
        {"track": "Bass", "region_index": 0, "name": "Bass A", "start_bar": 5.0, "end_bar": 17.0},
        {"track": "Guitar 1", "region_index": 0, "name": "Gtr", "start_bar": 20.0, "end_bar": 24.0},
        {"track": "Guitar 1", "region_index": 1, "name": "Unknown", "start_bar": None, "end_bar": None},
    ]


class PositionTests(unittest.TestCase):
    def test_parse_positions(self):
        self.assertEqual(ro.parse_position("5 1 1 1"), (5, 1, 1, 1))
        self.assertEqual(ro.parse_position("5.2.1.1"), (5, 2, 1, 1))
        self.assertEqual(ro.parse_position("7 3"), (7, 3, 1, 1))
        self.assertIsNone(ro.parse_position(""))
        self.assertIsNone(ro.parse_position(None))

    def test_position_to_bars(self):
        self.assertEqual(ro.position_to_bars((5, 1, 1, 1)), 5.0)
        self.assertEqual(ro.position_to_bars((5, 3, 1, 1)), 5.5)
        self.assertIsNone(ro.position_to_bars(None))


class SelectionTests(unittest.TestCase):
    def test_requires_criterion(self):
        with self.assertRaises(ValueError):
            ro.plan_selection(regs())

    def test_by_track(self):
        got = ro.plan_selection(regs(), tracks=["kick"])
        self.assertEqual([r["name"] for r in got], ["Kick A", "Kick B"])

    def test_partial_track_name(self):
        got = ro.plan_selection(regs(), tracks=["guitar"])
        self.assertEqual(len(got), 2)

    def test_by_index_negative(self):
        got = ro.plan_selection(regs(), tracks=["Kick"], region_indices=[-1])
        self.assertEqual([r["name"] for r in got], ["Kick B"])

    def test_range_overlap(self):
        got = ro.plan_selection(regs(), start_bar=8, end_bar=10)
        self.assertEqual(sorted(r["name"] for r in got), ["Bass A", "Kick A", "Kick B"])

    def test_range_excludes_touching_boundary(self):
        got = ro.plan_selection(regs(), tracks=["Kick"], start_bar=9, end_bar=12)
        self.assertEqual([r["name"] for r in got], ["Kick B"])

    def test_bad_range(self):
        with self.assertRaises(ValueError):
            ro.plan_selection(regs(), start_bar=10, end_bar=10)

    def test_all_and_name(self):
        self.assertEqual(len(ro.plan_selection(regs(), all_regions=True)), 5)
        got = ro.plan_selection(regs(), name_contains="bass")
        self.assertEqual([r["name"] for r in got], ["Bass A"])

    def test_unknown_positions_skipped_by_range(self):
        got = ro.plan_selection(regs(), tracks=["Guitar 1"], start_bar=1, end_bar=100)
        self.assertEqual([r["name"] for r in got], ["Gtr"])


class MenuAndTrimTests(unittest.TestCase):
    def test_menu_title_matches(self):
        self.assertTrue(ro.menu_title_matches("Regions in Place\u2026", "Regions in Place"))
        self.assertTrue(ro.menu_title_matches("  Copy ", "copy"))
        self.assertFalse(ro.menu_title_matches("Copy", "Paste"))

    def test_find_menu_candidate(self):
        c = ro.find_menu_candidate(["Join", "Join per Tracks"], [["Edit", "Bounce or Join", "Join"]])
        self.assertEqual(c[-1], "Join")
        self.assertIsNone(ro.find_menu_candidate(["Paste"], [["Edit", "Copy"]]))

    def test_trim(self):
        self.assertEqual(ro.compute_trim(1.0, 9.0, 2.0, None)["length_bars"], 7.0)
        self.assertEqual(ro.compute_trim(1.0, 9.0, None, 5.0), {"start_bar": 1.0, "end_bar": 5.0, "length_bars": 4.0})
        with self.assertRaises(ValueError):
            ro.compute_trim(1.0, 9.0, None, None)
        with self.assertRaises(ValueError):
            ro.compute_trim(1.0, 9.0, 5.0, 4.0)

    def test_split_inside(self):
        self.assertTrue(ro.split_inside(1.0, 9.0, 4.0))
        self.assertFalse(ro.split_inside(1.0, 9.0, 1.0))
        self.assertFalse(ro.split_inside(1.0, 9.0, 9.0))
        self.assertTrue(ro.split_inside(None, None, 3.0))


class ValidationTests(unittest.TestCase):
    def test_bounce_validation(self):
        with self.assertRaises(ValueError):
            ro.bounce_regions_in_place(destination="elsewhere")
        with self.assertRaises(ValueError):
            ro.bounce_regions_in_place(source="erase")
        with self.assertRaises(ValueError):
            ro.bounce_regions_in_place(normalize="maybe")

    def test_normalize_validation(self):
        with self.assertRaises(ValueError):
            ro.normalize_region_gain(method="rms")
        with self.assertRaises(ValueError):
            ro.normalize_region_gain(process="all")

    def test_move_requires_target(self):
        with self.assertRaises(ValueError):
            ro.move_region("Kick")

    def test_duplicate_copies(self):
        with self.assertRaises(ValueError):
            ro.duplicate_regions(copies=0)


class RegistrationTests(unittest.TestCase):
    def test_tools_registered_and_documented(self):
        import logic_studio_mcp.server as srv
        tools = srv.mcp._tool_manager._tools
        for name, fn in ro.TOOLS.items():
            self.assertIn(name, tools)
            self.assertIn("live-verified", (fn.__doc__ or "").lower(), name)

    def test_destructive_default_dry_run(self):
        import inspect
        for name in ("move_region", "trim_region", "join_regions", "delete_regions",
                     "bounce_regions_in_place", "normalize_region_gain", "strip_silence"):
            sig = inspect.signature(ro.TOOLS[name])
            self.assertIs(sig.parameters["confirm"].default, False, name)


if __name__ == "__main__":
    unittest.main()
