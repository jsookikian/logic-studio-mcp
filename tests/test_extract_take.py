"""Offline tests for extract_take (bar/sample math, WAV slicing, mapping, path guards, plans)."""
from __future__ import annotations

import math
import plistlib
import struct
import os
import tempfile
from unittest import mock
import unittest
from pathlib import Path

import numpy as np

from logic_studio_mcp import extract_take as et
from logic_studio_mcp import save as save_mod


def _tone(n: int, freq: float, sr: int = 48000, amp: float = 0.3) -> np.ndarray:
    t = np.arange(n) / sr
    return amp * np.sin(2 * np.pi * freq * t)


def _pcm24(x: np.ndarray) -> bytes:
    v = np.clip(np.round(x * 8388607), -8388608, 8388607).astype(np.int32)
    b = np.empty((len(v), 3), dtype=np.uint8)
    b[:, 0] = v & 0xFF
    b[:, 1] = (v >> 8) & 0xFF
    b[:, 2] = (v >> 16) & 0xFF
    return b.tobytes()


def _make_project(root: Path, files: dict[str, np.ndarray], bpm: float = 120.0) -> Path:
    proj = root / "Source.logicx"
    media = proj / "Media" / "Audio Files"
    media.mkdir(parents=True)
    alt = proj / "Alternatives" / "000"
    alt.mkdir(parents=True)
    refs = []
    for name, x in files.items():
        et.write_wav(media / name, _pcm24(x), 1, 48000, 24)
        refs.append(f"Audio Files/{name}")
    with (alt / "MetaData.plist").open("wb") as f:
        plistlib.dump({"AudioFiles": refs, "BeatsPerMinute": bpm, "SampleRate": 48000,
                       "SongSignatureNumerator": 4, "SongSignatureDenominator": 4}, f)
    return proj


class BarMathTests(unittest.TestCase):
    def test_samples_per_bar(self):
        self.assertEqual(et.samples_per_bar(120, 48000), 96000)
        self.assertEqual(et.samples_per_bar(60, 48000), 192000)
        self.assertAlmostEqual(et.samples_per_bar(120, 48000, 3, 4), 72000)
        self.assertAlmostEqual(et.samples_per_bar(120, 48000, 6, 8), 72000)

    def test_bar_to_sample(self):
        self.assertEqual(et.bar_to_sample(1, 120, 48000), 0)
        self.assertEqual(et.bar_to_sample(5, 120, 48000), 384000)
        # non-integer samples per bar rounds to nearest sample
        spb = et.samples_per_bar(113, 44100)
        self.assertEqual(et.bar_to_sample(11, 113, 44100), int(round(10 * spb)))
        with self.assertRaises(ValueError):
            et.bar_to_sample(0, 120, 48000)

    def test_range_padding(self):
        r = et.compute_range(10, 20, 1, 2)
        self.assertEqual((r["extract_start_bar"], r["extract_end_bar"]), (9, 22))
        self.assertEqual(r["take_start_bar_in_new_project"], 2)
        r = et.compute_range(1, 4, 3, 0)
        self.assertEqual(r["extract_start_bar"], 1)
        self.assertEqual(r["pre_roll_bars_actual"], 0)
        self.assertEqual(r["take_start_bar_in_new_project"], 1)
        for bad in [(0, 4), (5, 5), (6, 5)]:
            with self.assertRaises(ValueError):
                et.compute_range(*bad)
        with self.assertRaises(ValueError):
            et.compute_range(5, 9, -1, 0)


class WavTests(unittest.TestCase):
    def test_24bit_roundtrip_and_slice(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            x = _tone(48000, 220)
            et.write_wav(d / "a.wav", _pcm24(x), 1, 48000, 24)
            info = et.read_wav_info(d / "a.wav")
            self.assertEqual((info["bits"], info["channels"], info["sample_rate"], info["n_frames"]), (24, 1, 48000, 48000))
            y = et.pcm_to_float(et.read_frames(info, 1000, 500), 24, 1)[:, 0]
            np.testing.assert_allclose(y, x[1000:1500], atol=2e-6)
            # padding outside the file is silence
            z = et.pcm_to_float(et.read_frames(info, -10, 20), 24, 1)[:, 0]
            self.assertTrue(np.all(z[:10] == 0))
            tail = et.read_frames(info, 47990, 20)
            self.assertEqual(len(tail), 60)
            self.assertEqual(tail[-30:], b"\x00" * 30)

    def test_slice_project_phase1(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            n = 48000 * 20  # 10 bars at 120 bpm
            rng = np.random.default_rng(1)
            base = 0.1 * rng.standard_normal(n)
            proj = _make_project(d, {"Kick#01.wav": base, "Snare#01.wav": base * 0.5 + 0.01 * rng.standard_normal(n)})
            out = d / "out"
            dry = et.extract_take_audio(3, 6, str(out), source_project_path=str(proj))
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["plan"]["method"], "slice")
            self.assertFalse(out.exists())
            res = et.extract_take_audio(3, 6, str(out), source_project_path=str(proj), confirm=True)
            self.assertTrue(res["ok"], res["result"]["validation"])
            outs = res["result"]["outputs"]
            self.assertEqual(set(outs), {"Kick", "Snare"})
            # bars 2..7 = 5 bars = 480000 frames, starting at sample 96000
            for t, p in outs.items():
                info = et.read_wav_info(p)
                self.assertEqual(info["n_frames"], 5 * 96000)
                self.assertEqual(info["bits"], 24)
            k = et.read_wav_info(outs["Kick"])
            got = et.pcm_to_float(et.read_frames(k, 0, k["n_frames"]), 24, 1)[:, 0]
            np.testing.assert_allclose(got, base[96000:96000 + 5 * 96000], atol=2e-6)
            self.assertEqual(res["plan"]["range"]["take_start_bar_in_new_project"], 2)

    def test_multi_file_track_not_sliceable_plans_export(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            n = 48000 * 4
            proj = _make_project(d, {"Kick#01.wav": _tone(n, 100), "Kick#02.wav": _tone(n, 100)})
            dry = et.extract_take_audio(2, 3, str(d / "o"), source_project_path=str(proj))
            self.assertEqual(dry["plan"]["method"], "export")
            self.assertFalse(dry["plan"]["slice_check"]["eligible"])
            bad = et.extract_take_audio(2, 3, str(d / "o"), source_project_path=str(proj), method="slice")
            self.assertFalse(bad["ok"])
            self.assertTrue(bad["plan"]["blockers"])

    def test_alignment_flags_shifted_track(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sr = 48000
            n = sr * 12
            rng = np.random.default_rng(3)
            # shared transient pattern (bleed) on three tracks
            env = np.zeros(n)
            for pos in rng.integers(0, n - 2000, 60):
                env[pos:pos + 1500] += np.exp(-np.arange(1500) / 300.0)
            paths = {}
            for i, name in enumerate(["A", "B", "C"]):
                x = env * (0.3 - 0.05 * i) * np.sign(rng.standard_normal(n)) * 0 + env * (0.3 - 0.05 * i)
                x = x + 0.005 * rng.standard_normal(n)
                et.write_wav(d / f"{name}.wav", _pcm24(x), 1, sr, 24)
                paths[name] = d / f"{name}.wav"
            v = et.validate_outputs(paths)
            self.assertEqual(v["alignment"]["misaligned"], [], v["alignment"])
            shift = int(0.1 * sr)
            x = env * 0.25 + 0.005 * rng.standard_normal(n)
            x = np.concatenate([np.zeros(shift), x[:-shift]])
            et.write_wav(d / "C.wav", _pcm24(x), 1, sr, 24)
            v = et.validate_outputs(paths)
            self.assertIn("C", v["alignment"]["misaligned"], v["alignment"])
            self.assertFalse(v["ok"])


class MappingTests(unittest.TestCase):
    targets = ["Kick", "Snare", "Overhead", "Bass", "Guitar 1", "Guitar 2", "Keys", "Lead Vocal", "Vocal 2", "Vocal 3"]

    def setUp(self):
        # Isolate from the machine's local config so [track_aliases] there cannot change results.
        self._cfg = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(save_mod, "CONFIG_DIR", Path(self._cfg.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._cfg.cleanup()

    def _write_config(self, text):
        (Path(self._cfg.name) / "config.toml").write_text(text)

    def test_alias_exact_fuzzy(self):
        m = et.map_tracks(["Kick", "Lead Vocals", "Piano (Mono)", "Gtr 2", "Guitar 1"],
                          self.targets)
        got = {x["source"]: (x["target"], x["match"]) for x in m}
        self.assertEqual(got["Kick"], ("Kick", "exact"))
        self.assertEqual(got["Lead Vocals"][0], "Lead Vocal")
        self.assertEqual(et.map_tracks(["Vox"], self.targets)[0]["target"], "Lead Vocal")
        self.assertEqual(got["Piano (Mono)"][0], "Keys")
        self.assertEqual(got["Gtr 2"][0], "Guitar 2")
        self.assertEqual(got["Guitar 1"], ("Guitar 1", "exact"))

    def test_identical_name_beats_alias(self):
        m = et.map_tracks(["Piano (Mono)"], ["Piano (Mono)", "Keys"])
        self.assertEqual(m[0]["target"], "Piano (Mono)")

    def test_numbers_must_agree_and_unmatched_creates(self):
        m = et.map_tracks(["Guitar 3", "Theremin"], ["Guitar 1", "Guitar 2"])
        self.assertTrue(all(x["action"] == "create_track" for x in m))

    def test_targets_used_once(self):
        m = et.map_tracks(["Kick", "Kick"], ["Kick", "Snare"])
        self.assertEqual(m[0]["target"], "Kick")
        self.assertEqual(m[1]["action"], "create_track")

    def test_config_track_aliases(self):
        self._write_config('[track_aliases]\n"Source Name A" = "Vocal 2"\n"Source Name B" = "Vocal 3"\n')
        self.assertEqual(et.config_track_aliases(), {"Source Name A": "Vocal 2", "Source Name B": "Vocal 3"})
        m = et.map_tracks(["Source Name A", "Source Name B"], self.targets)
        got = {x["source"]: (x["target"], x["match"]) for x in m}
        self.assertEqual(got["Source Name A"], ("Vocal 2", "alias"))
        self.assertEqual(got["Source Name B"], ("Vocal 3", "alias"))
        # an explicit name_map overrides the config
        m = et.map_tracks(["Source Name A"], self.targets, name_map={"Source Name A": "Lead Vocal"})
        self.assertEqual(m[0]["target"], "Lead Vocal")

    def test_config_track_aliases_missing_or_invalid(self):
        self.assertEqual(et.config_track_aliases(), {})
        self._write_config('[track_aliases\nbroken')
        self.assertEqual(et.config_track_aliases(), {})
        self._write_config('track_aliases = 3\n')
        self.assertEqual(et.config_track_aliases(), {})

    def test_custom_name_map(self):
        m = et.map_tracks(["Vox Lead X"], ["Lead Vocal"], name_map={"Vox Lead X": "Lead Vocal"})
        self.assertEqual(m[0]["target"], "Lead Vocal")

    def test_stem_names(self):
        self.assertEqual(et.audio_stem_track("Kick#05.wav"), "Kick")
        self.assertEqual(et.audio_stem_track("03_Guitar 1.wav"), "Guitar 1")
        self.assertEqual(et.audio_stem_track("Bass.wav"), "Bass")


class PathGuardTests(unittest.TestCase):
    def test_guards(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            tpl = d / "Tpl.logicx"
            tpl.mkdir()
            src = d / "Src.logicx"
            src.mkdir()
            self.assertTrue(et.guard_paths(d / "New.logicx", tpl, src)["ok"])
            self.assertFalse(et.guard_paths(d / "New.logic", tpl, src)["ok"])
            self.assertFalse(et.guard_paths(tpl, tpl, src)["ok"])
            self.assertFalse(et.guard_paths(tpl / "Inner.logicx", tpl, src)["ok"])
            self.assertFalse(et.guard_paths(src, tpl, src)["ok"])
            (d / "Exists.logicx").mkdir()
            self.assertFalse(et.guard_paths(d / "Exists.logicx", tpl, src)["ok"])
            self.assertFalse(et.guard_paths(d / "X.logicx", d / "Missing.logicx", src)["ok"])


class PlanTests(unittest.TestCase):
    def test_dry_run_plan_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            tpl = d / "Tpl.logicx"
            (tpl / "Alternatives" / "000").mkdir(parents=True)
            n = 48000 * 8
            proj = _make_project(d, {"Kick#01.wav": _tone(n, 80), "Bass#01.wav": _tone(n, 60)})
            new = d / "Take.logicx"
            r = et.extract_take_to_new_project(2, 4, str(new), template=str(tpl), source_project_path=str(proj),
                                               target_track_names=["Kick", "Bass", "Lead Vocal"])
            self.assertTrue(r["dry_run"])
            self.assertTrue(r["ok"])
            plan = r["plan"]
            self.assertEqual(plan["phase1"]["method"], "slice")
            self.assertEqual(plan["audio_dir"], str(new.resolve() / "Media" / "Extracted Take"))
            self.assertEqual({m["target"] for m in plan["mapping_preview"]}, {"Kick", "Bass"})
            self.assertFalse(new.exists())
            self.assertFalse(plan["save_new"])
            self.assertTrue(any("bar 1" in s for s in plan["steps"]))

    def test_plan_blocks_existing_destination(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            tpl = d / "Tpl.logicx"
            tpl.mkdir()
            new = d / "Take.logicx"
            new.mkdir()
            r = et.extract_take_to_new_project(2, 4, str(new), template=str(tpl))
            self.assertFalse(r["ok"])
            self.assertTrue(r["plan"]["blockers"])

    def test_default_template_from_config(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            tpl = d / "Tpl.logicx"
            tpl.mkdir()
            import os
            old = os.environ.get("LOGIC_MCP_DEFAULT_TEMPLATE")
            os.environ["LOGIC_MCP_DEFAULT_TEMPLATE"] = str(tpl)
            try:
                plan = et.plan_extract_take(2, 4, str(d / "N.logicx"))
            finally:
                if old is None:
                    os.environ.pop("LOGIC_MCP_DEFAULT_TEMPLATE", None)
                else:
                    os.environ["LOGIC_MCP_DEFAULT_TEMPLATE"] = old
            self.assertEqual(plan["template"], str(tpl.resolve()))


if __name__ == "__main__":
    unittest.main()
