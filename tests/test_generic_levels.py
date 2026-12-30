
"""Offline tests for generic level reporting and audio selection."""
from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

from logic_studio_mcp import analyze, organize, sessions
from logic_studio_mcp import server as server_mod
from logic_studio_mcp import track_mapping as tm


def write_wav(path: Path, segments: list[tuple[float, float | None]], sr: int = 8000) -> None:
    chunks = []
    for seconds, db in segments:
        n = int(round(seconds * sr))
        if db is None:
            chunks.append(np.zeros(n, dtype=np.float64))
        else:
            t = np.arange(n)
            chunks.append((10.0 ** (db / 20.0)) * np.where(t % 2 == 0, 1.0, -1.0))
    data = np.concatenate(chunks)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(np.round(data * 32767).astype("<i2").tobytes())


class TestGenericLevels(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name) / "session.logicx"
        self.aud = self.proj / "Media" / "Audio Files"
        self.aud.mkdir(parents=True)
        self.patches = [
            mock.patch.object(tm, "_read_reference_track_regions_ax", return_value=(None, [])),
            mock.patch.object(tm, "_safe_list_markers", return_value=[]),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def add(self, name: str, segments: list[tuple[float, float | None]]) -> None:
        write_wav(self.aud / f"{name}#1.wav", segments)

    def standard(self) -> None:
        self.add("Overhead", [(3, -25)])
        self.add("Bass", [(3, -10)])
        self.add("Guitar 1", [(3, -14)])
        self.add("Piano", [(3, None)])
        self.add("Main Vocal", [(3, -50)])
        self.add("Percussion Aux", [(3, -22)])

    def run_map(self, **kw):
        return tm.track_mapping(project_path=str(self.proj), bpm=120, min_active_sec=1, **kw)["takes"][0]

    def test_ok_low_absent_and_gaps(self) -> None:
        self.standard()
        tk = self.run_map()
        lv = tk["levels"]
        self.assertEqual({g: v["status"] for g, v in lv.items()}, {
            "drums": "low", "bass": "ok", "guitars": "ok",
            "keys": "absent", "vocals": "absent", "other": "low",
        })
        self.assertEqual(lv["bass"]["gap_db"], 0.0)
        self.assertAlmostEqual(lv["drums"]["gap_db"], 15.0, delta=0.1)
        self.assertAlmostEqual(lv["vocals"]["gap_db"], 40.0, delta=0.1)
        self.assertEqual(set(tk["low_groups"]), {"drums", "other"})
        self.assertEqual(set(tk["absent_groups"]), {"keys", "vocals"})
        self.assertTrue(tk["drum_low"])

    def test_default_and_per_group_margins(self) -> None:
        self.standard()
        tk = self.run_map(level_margin_db=20, level_margins={"guitars": 3})
        self.assertEqual(tk["low_groups"], ["guitars"])
        self.assertFalse(tk["drum_low"])
        tk = self.run_map(level_margins={"drums": 18})
        self.assertEqual(tk["levels"]["drums"]["status"], "ok")
        self.assertEqual(tk["levels"]["other"]["status"], "low")

    def test_deprecated_alias(self) -> None:
        self.standard()
        tk = self.run_map(drum_low_margin_db=18)
        self.assertEqual(tk["levels"]["drums"]["status"], "ok")
        self.assertFalse(tk["drum_low"])
        self.assertEqual(tk["levels"]["other"]["status"], "low")
        tk = self.run_map(level_margin_db=20, drum_low_margin_db=6)
        self.assertEqual(tk["levels"]["drums"]["status"], "low")
        tk = self.run_map(drum_low_margin_db=6, level_margins={"drums": 18})
        self.assertEqual(tk["levels"]["drums"]["status"], "ok")

    def test_drum_flag_compatibility_and_absent_threshold(self) -> None:
        self.add("Bass", [(3, -20)])
        self.assertFalse(self.run_map()["drum_low"])
        self.add("Kick", [(3, -45)])
        tk = self.run_map(level_margin_db=60)
        self.assertEqual(tk["levels"]["drums"]["status"], "absent")
        self.assertTrue(tk["drum_low"])
        tk = self.run_map(level_margin_db=60, absent_thresh_db=-60)
        self.assertEqual(tk["levels"]["drums"]["status"], "ok")
        self.assertFalse(tk["drum_low"])

    def test_boundaries_single_and_all_absent(self) -> None:
        lv = tm._compute_levels({"bass": -10.0, "keys": -22.0, "vocals": -42.0})
        self.assertEqual(lv["keys"]["status"], "low")
        self.assertEqual(lv["vocals"]["status"], "low")
        self.assertEqual(tm._compute_levels({"keys": -20.0, "bass": -60.0})["keys"]["status"], "ok")
        lv = tm._compute_levels({"keys": -60.0, "bass": -50.0})
        self.assertEqual([v["status"] for v in lv.values()], ["absent", "absent"])
        self.assertEqual(lv["keys"]["gap_db"], 10.0)
        self.assertEqual(tm._compute_levels({}), {})
        # A tie on the loudest group leaves both ok.
        lv = tm._compute_levels({"bass": -12.0, "keys": -12.0})
        self.assertEqual([v["status"] for v in lv.values()], ["ok", "ok"])

    def test_active_span_uses_all_groups_or_selection(self) -> None:
        self.add("Kick", [(5, -80), (4, -12)])
        self.add("Bass", [(5, -80), (4, -12)])
        self.add("Guitar 1", [(5, -80), (4, -12)])
        self.add("Piano", [(4, -8), (5, -80)])
        self.add("Main Vocal", [(9, None)])
        tk = self.run_map()
        self.assertEqual(tk["active_span_groups"], ["drums", "bass", "guitars", "keys"])
        self.assertLess(tk["active_start_offset_sec"], 1.0)
        self.assertGreater(tk["active_end_offset_sec"], 8.0)
        selected = self.run_map(analysis_groups=["keys"])
        self.assertEqual(selected["active_span_groups"], ["keys"])
        self.assertLess(selected["active_end_offset_sec"], 5.0)
        self.assertIn("vocals", selected["levels"])

    def test_representative_file_is_loudest_regardless_of_name(self) -> None:
        self.add("Overhead", [(3, None)])
        self.add("Tom", [(3, -15)])
        tk = self.run_map()
        self.assertAlmostEqual(tk["levels"]["drums"]["rms_db"], -15.0, delta=0.2)

    def test_invalid_settings(self) -> None:
        self.add("Bass", [(3, -20)])
        for kw in (
            {"level_margins": {"unknown": 3}},
            {"level_margin_db": -1},
            {"level_margin_db": float("nan")},
            {"analysis_groups": []},
            {"analysis_groups": ["unknown"]},
        ):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.run_map(**kw)

    def test_server_forwards_level_and_selection_options(self) -> None:
        self.standard()
        tool = server_mod.mcp._tool_manager._tools["track_mapping"].fn
        tk = tool(project_path=str(self.proj), bpm=120, min_active_sec=1,
                  level_margin_db=20, level_margins={"guitars": 3},
                  absent_thresh_db=-60, analysis_groups=["bass"])["takes"][0]
        self.assertEqual(tk["low_groups"], ["guitars", "vocals"])
        self.assertEqual(tk["levels"]["vocals"]["status"], "low")
        self.assertEqual(tk["active_span_groups"], ["bass"])

    def test_detect_tunes_generic_and_selected_references(self) -> None:
        self.add("Kick", [(2, None)])
        self.add("Audio A", [(2, -12)])
        self.add("Audio B", [(3, -20)])
        self.add("Audio C", [(2, -30)])
        res = sessions.detect_tunes(str(self.proj), min_tune_sec=0.1, min_silence_sec=0.5, bpm=120)
        self.assertEqual(res["tunes"][0]["scanned_stems"], ["Audio B#1.wav", "Audio A#1.wav", "Audio C#1.wav"])
        res = sessions.detect_tunes(str(self.proj), min_tune_sec=0.1, bpm=120, reference_stems=["Audio C"])
        self.assertEqual(res["tunes"][0]["scanned_stems"], ["Audio C#1.wav"])
        with self.assertRaises(ValueError):
            sessions.detect_tunes(str(self.proj), min_tune_sec=0.1, bpm=120, reference_stems=["missing"])


class TestGenericOrganization(unittest.TestCase):
    def test_stacks_for_every_group_and_custom_selection(self) -> None:
        names = ["Kick", "Snare", "Guitar 1", "Guitar 2", "Piano 1", "Piano 2", "Audio A", "Audio B"]
        plan = organize.build_session_plan(names)
        self.assertEqual([s["name"] for s in plan["stacks"]], ["Drums", "Guitars", "Keys"])
        plan = organize.build_session_plan(names, stack_groups=["keys", "other"])
        self.assertEqual([s["name"] for s in plan["stacks"]], ["Keys", "Other"])
        self.assertEqual(organize.build_session_plan(names, stack_groups=[])["stacks"], [])
        with self.assertRaises(ValueError):
            organize.build_session_plan(names, stack_groups=["unknown"])

    def test_generic_analysis_band_alias(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.wav"
            write_wav(p, [(1, -12)], sr=48000)
            bands = analyze.analyze_mix(str(p))["tonal_balance"]
            self.assertEqual(bands["upper_mid"], bands["upper_mid_vocal"])


if __name__ == "__main__":
    unittest.main()

