"""Offline tests for track management and project file planning (no Logic UI)."""
from __future__ import annotations

import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from logic_studio_mcp import project_files as pf
from logic_studio_mcp import tracks_mgmt as tm

NAMES = ["Kick", "Snare", "Bass", "Guitar 1", "Guitar 2"]


class NameResolutionTests(unittest.TestCase):
    def test_exact_case_insensitive(self):
        self.assertEqual(tm.resolve_name("bass", NAMES), "Bass")

    def test_unique_partial(self):
        self.assertEqual(tm.resolve_name("snar", NAMES), "Snare")

    def test_ambiguous_partial(self):
        with self.assertRaises(ValueError):
            tm.resolve_name("guitar", NAMES)

    def test_missing(self):
        with self.assertRaises(ValueError):
            tm.resolve_name("Keys", NAMES)

    def test_duplicate_exact_names(self):
        with self.assertRaises(ValueError):
            tm.resolve_name("Audio", ["Audio", "Audio"])

    def test_protected_rejected(self):
        for n in ("Master", "stereo out"):
            with self.assertRaises(ValueError):
                tm.resolve_names([n], NAMES + ["Master", "Stereo Out"])
        self.assertEqual(tm.resolve_names("Master", NAMES + ["Master"], allow_protected=True), ["Master"])

    def test_dedupes_and_accepts_string(self):
        self.assertEqual(tm.resolve_names(["Kick", "kick"], NAMES), ["Kick"])
        self.assertEqual(tm.resolve_names("Bass", NAMES), ["Bass"])

    def test_header_name(self):
        self.assertEqual(tm.header_name("Track 3 \u201cBass\u201d"), "Bass")
        self.assertEqual(tm.header_name("Bass"), "Bass")


class DuplicateDeleteTests(unittest.TestCase):
    def test_modes(self):
        self.assertEqual(tm.canonical_duplicate_mode("content"), "settings_and_content")
        self.assertEqual(tm.canonical_duplicate_mode("Same Instrument"), "same_instrument")
        with self.assertRaises(ValueError):
            tm.canonical_duplicate_mode("nope")

    def test_plan_duplicate(self):
        p = tm.plan_duplicate(NAMES, "snare", "settings", "Snare Copy")
        self.assertEqual(p["track"], "Snare")
        self.assertEqual(p["expected_new_index"], 2)
        with self.assertRaises(ValueError):
            tm.plan_duplicate(NAMES, "Snare", "settings", "bass")

    def test_plan_delete(self):
        p = tm.plan_delete(NAMES, ["Kick", "Bass"])
        self.assertEqual(p["tracks"], ["Kick", "Bass"])
        self.assertEqual(p["expected_count_after"], 3)
        with self.assertRaises(ValueError):
            tm.plan_delete(NAMES + ["Master"], "Master")

    def test_new_and_missing_names(self):
        self.assertEqual(tm.new_names(["A", "B"], ["A", "B", "B"]), ["B"])
        self.assertEqual(tm.missing_names(["A", "B", "C"], ["A", "C"]), ["B"])


class MoveTests(unittest.TestCase):
    def test_to_index(self):
        p = tm.plan_move(NAMES, "Guitar 2", to_index=1)
        self.assertEqual(p["expected_order"], ["Guitar 2", "Kick", "Snare", "Bass", "Guitar 1"])
        self.assertEqual(p["from_index"], 5)

    def test_before_after(self):
        p = tm.plan_move(NAMES, "Kick", after="Bass")
        self.assertEqual(p["expected_order"], ["Snare", "Bass", "Kick", "Guitar 1", "Guitar 2"])
        p = tm.plan_move(NAMES, "Bass", before="Kick")
        self.assertEqual(p["expected_order"], ["Bass", "Kick", "Snare", "Guitar 1", "Guitar 2"])

    def test_noop(self):
        self.assertTrue(tm.plan_move(NAMES, "Bass", to_index=3)["noop"])

    def test_validation(self):
        for kw in ({}, {"to_index": 1, "before": "Kick"}, {"to_index": 0}, {"to_index": 6}, {"before": "Bass"}):
            with self.assertRaises(ValueError, msg=str(kw)):
                tm.plan_move(NAMES, "Bass", **kw)


class CreateTracksTests(unittest.TestCase):
    def test_types(self):
        self.assertEqual(tm.plan_create_tracks("Software Instrument")["track_type"], "software_instrument")
        self.assertEqual(tm.plan_create_tracks("external midi", 2)["count"], 2)
        with self.assertRaises(ValueError):
            tm.plan_create_tracks("video")

    def test_bus_requires_bus(self):
        with self.assertRaises(ValueError):
            tm.plan_create_tracks("bus")
        self.assertEqual(tm.plan_create_tracks("bus", bus="Bus 5")["bus"], 5)

    def test_names_validation(self):
        with self.assertRaises(ValueError):
            tm.plan_create_tracks("audio", 2, names=["A"])
        with self.assertRaises(ValueError):
            tm.plan_create_tracks("audio", 1, names=["bass"], existing=NAMES)
        with self.assertRaises(ValueError):
            tm.plan_create_tracks("audio", 2, names=["A", "a"])
        self.assertEqual(tm.plan_create_tracks("audio", 2, names=["A", "B"])["names"], ["A", "B"])

    def test_format_and_count(self):
        self.assertEqual(tm.plan_create_tracks("audio", channel_format="mono")["channel_format"], "Mono")
        for kw in ({"count": 0}, {"count": 100}, {"channel_format": "quad"}):
            with self.assertRaises(ValueError):
                tm.plan_create_tracks("audio", **kw)
        with self.assertRaises(ValueError):
            tm.plan_create_tracks("software_instrument", input="Input 1")

    def test_stack_plan(self):
        p = tm.plan_stack(NAMES, ["Guitar 1", "Guitar 2"], "folder", "Guitars")
        self.assertEqual(p["stack_type"], "folder")
        with self.assertRaises(ValueError):
            tm.plan_stack(NAMES, ["Kick"], "weird")
        with self.assertRaises(ValueError):
            tm.plan_stack(NAMES, ["Kick"], name="Bass")


class DryRunTests(unittest.TestCase):
    """Dry runs must only read track names and never press menus or change selection."""

    def setUp(self):
        self.patches = [
            mock.patch.object(tm, "_app", return_value=object()),
            mock.patch.object(tm, "_names", return_value=list(NAMES)),
            mock.patch.object(tm, "_press_menu", side_effect=AssertionError("menu pressed in dry run")),
            mock.patch.object(tm, "_select", side_effect=AssertionError("selection changed in dry run")),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_dry_runs(self):
        for res in (
            tm.duplicate_track("Kick"),
            tm.delete_tracks(["Kick", "Snare"]),
            tm.move_track("Kick", to_index=3),
            tm.set_track_hidden("Bass"),
            tm.set_record_enable("Bass", True),
            tm.set_input_monitoring("Bass", True),
            tm.create_tracks("audio", 2),
            tm.create_stack(["Guitar 1", "Guitar 2"]),
        ):
            self.assertTrue(res["dry_run"])
            self.assertFalse(res["live_verified"])

    def test_flatten_dry_run_reads_menu_only(self):
        with mock.patch.object(tm, "_menu_enabled", return_value=(["Track", "Flatten Stack"], True)):
            res = tm.flatten_stack("Kick")
        self.assertTrue(res["dry_run"])
        self.assertTrue(res["plan"]["flatten_menu_enabled"])

    def test_record_enable_rejects_master(self):
        with self.assertRaises(ValueError):
            tm.set_record_enable("Master", True)


class ProjectPathTests(unittest.TestCase):
    def test_normalize(self):
        p = pf.normalize_project_path("/tmp/x/Song")
        self.assertEqual(p.name, "Song.logicx")
        with self.assertRaises(ValueError):
            pf.normalize_project_path("/tmp/x/Song.wav")
        with self.assertRaises(ValueError):
            pf.normalize_project_path("")

    def test_guard_destination(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "New.logicx"
            g = pf.guard_destination(str(dest), None)
            self.assertEqual(g["blockers"], [])
            dest.mkdir()
            self.assertTrue(pf.guard_destination(str(dest), None)["blockers"])
            self.assertEqual(pf.guard_destination(str(dest), None, overwrite=True)["blockers"], [])
            g = pf.guard_destination(str(dest), str(dest), overwrite=True)
            self.assertIn("currently open", g["blockers"][0])
            g = pf.guard_destination(str(Path(d) / "missing" / "A.logicx"), None)
            self.assertTrue(any("folder does not exist" in b for b in g["blockers"]))

    def test_backup_package(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "P.logicx"
            src.mkdir()
            (src / "f").write_text("x")
            with mock.patch.object(pf, "BACKUP_DIR", Path(d) / "bk"):
                b = pf.backup_package(src, "t")
            self.assertTrue((Path(b) / "f").is_file())
            self.assertIsNone(pf.backup_package(Path(d) / "none.logicx", "t"))


class TemplateTests(unittest.TestCase):
    def test_resolve_by_name(self):
        pool = [Path("/t/Studio Recording.logicx"), Path("/t/Empty.logicx"), Path("/f/Studio Live.logicx")]
        self.assertEqual(pf.resolve_template("studio recording", candidates=pool).name, "Studio Recording.logicx")
        self.assertEqual(pf.resolve_template("Empty.logicx", candidates=pool).name, "Empty.logicx")
        with self.assertRaises(ValueError):
            pf.resolve_template("studio", candidates=pool)
        with self.assertRaises(FileNotFoundError):
            pf.resolve_template("Nope", candidates=pool)

    def test_resolve_by_path(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "T.logicx"
            t.mkdir()
            self.assertEqual(pf.resolve_template(str(t)), t)
            with self.assertRaises(FileNotFoundError):
                pf.resolve_template(str(Path(d) / "Missing.logicx"))


class SettingsAndRecentTests(unittest.TestCase):
    def test_sample_rate_parsing(self):
        for v, want in ((48000, 48000), ("48 kHz", 48000), ("44.1 kHz", 44100), (96, 96000), ("192000 Hz", 192000), ("88,200", 88200)):
            self.assertEqual(pf.parse_sample_rate(v), want, v)
        for bad in ("50 kHz", "abc", 12345):
            with self.assertRaises(ValueError):
                pf.parse_sample_rate(bad)

    def test_label_match(self):
        self.assertTrue(pf.sample_rate_label_matches("48 kHz", 48000))
        self.assertFalse(pf.sample_rate_label_matches("44.1 kHz", 48000))

    def test_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            alt = Path(d) / "P.logicx" / "Alternatives" / "000"
            alt.mkdir(parents=True)
            (alt / "MetaData.plist").write_bytes(plistlib.dumps({"BeatsPerMinute": 97, "SampleRate": 44100,
                                                                 "SongSignatureNumerator": 3, "SongSignatureDenominator": 4}))
            m = pf.read_metadata_settings(Path(d) / "P.logicx")
            self.assertEqual((m["tempo_bpm"], m["sample_rate"], m["time_signature"]), (97.0, 44100, "3/4"))
        self.assertFalse(pf.read_metadata_settings(None)["metadata_found"])

    def test_match_recent(self):
        items = ["Song A", "Song B.logicx", "Clear Menu"]
        self.assertEqual(pf.match_recent(items, 2), "Song B.logicx")
        self.assertEqual(pf.match_recent(items, "song b"), "Song B.logicx")
        self.assertEqual(pf.match_recent(items, "Song A.logicx"), "Song A")
        with self.assertRaises(ValueError):
            pf.match_recent(items, "song")
        with self.assertRaises(ValueError):
            pf.match_recent(items, 3)

    def test_replacement_blockers(self):
        self.assertEqual(pf.replacement_blockers({"open": False}, False), [])
        self.assertTrue(pf.replacement_blockers({"open": True, "dirty": True}, False))
        self.assertTrue(pf.replacement_blockers({"open": True, "dirty": False}, False))
        self.assertEqual(pf.replacement_blockers({"open": True, "dirty": True}, True), [])


class ProjectDryRunTests(unittest.TestCase):
    def setUp(self):
        self.info = {"open": True, "dirty": True, "project_path": "/tmp/open.logicx", "title": "open"}
        p = mock.patch.object(pf, "_open_info", return_value=self.info)
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(pf, "_backend", side_effect=AssertionError("UI touched in dry run"))
        p2.start()
        self.addCleanup(p2.stop)

    def test_new_blocked_when_dirty(self):
        r = pf.new_empty_project()
        self.assertTrue(r["dry_run"])
        self.assertFalse(r["ok"])
        r = pf.new_empty_project(confirm=True)
        self.assertFalse(r["ok"])
        self.assertFalse(r["dry_run"])

    def test_close_requires_discard(self):
        r = pf.close_project()
        self.assertFalse(r["ok"])
        r = pf.close_project(discard_unsaved=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r["dry_run"])

    def test_save_as_guards(self):
        with tempfile.TemporaryDirectory() as d:
            r = pf.save_project_as(str(Path(d) / "Copy"))
            self.assertTrue(r["dry_run"] and r["ok"])
            r = pf.save_copy_as("/tmp/open.logicx", overwrite=True)
            self.assertFalse(r["ok"])

    def test_sample_rate_dry_run(self):
        r = pf.set_project_sample_rate("44.1 kHz")
        self.assertEqual(r["plan"]["sample_rate"], 44100)
        self.assertTrue(r["dry_run"])

    def test_new_from_template_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "Tpl.logicx"
            t.mkdir()
            r = pf.new_from_template(str(t), destination_path=str(Path(d) / "Out"), close_current_without_saving=True)
            self.assertTrue(r["dry_run"] and r["ok"])
            self.assertFalse((Path(d) / "Out.logicx").exists())
            r = pf.new_from_template(str(t), destination_path=str(t), close_current_without_saving=True, overwrite=True)
            self.assertFalse(r["ok"])


class RegistrationTests(unittest.TestCase):
    def test_tools_registered_in_one_block(self):
        import logic_studio_mcp.server as srv
        tools = srv.mcp._tool_manager._tools
        for n in ("select_tracks", "duplicate_track", "delete_tracks", "move_track", "set_track_hidden",
                  "list_hidden_tracks", "set_record_enable", "set_input_monitoring", "create_tracks", "create_stack",
                  "flatten_stack", "set_stack_collapsed", "get_track_group", "assign_tracks_to_group",
                  "new_empty_project", "new_from_template", "save_project_as", "save_copy_as", "list_recent_projects",
                  "open_recent_project", "close_project", "get_project_settings", "set_project_sample_rate"):
            self.assertIn(n, tools)
        src = Path(srv.__file__).read_text()
        self.assertEqual(src.count("# --- tracks & project-file tools ---"), 1)


if __name__ == "__main__":
    unittest.main()
