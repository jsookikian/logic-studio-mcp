"""Offline tests for phase.py, mono_ref.py and uad_dsp.py (no Logic Pro, MIDI or Accessibility).

Run:  .venv/bin/python -m unittest discover -s tests -p 'test_offline_dsp.py' -v
Synthetic audio is generated deterministically in /tmp/logic_mcp_offline_tests_* and removed afterwards.
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from scipy import signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from logic_studio_mcp.phase import check_phase_alignment  # noqa: E402
from logic_studio_mcp.mono_ref import ab_reference, load_audio, mono_check  # noqa: E402
from logic_studio_mcp import uad_dsp  # noqa: E402

SR = 48000


def write_wav(path: str, audio: np.ndarray, sr: int = SR) -> None:
    audio = np.atleast_2d(audio.T).T if audio.ndim == 1 else audio
    pcm = np.clip(audio, -1.0, 1.0)
    pcm = (pcm * 8388607.0).astype(np.int32)
    raw = pcm.astype("<i4").view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    with wave.open(path, "wb") as wf:
        wf.setnchannels(audio.shape[1])
        wf.setsampwidth(3)
        wf.setframerate(sr)
        wf.writeframes(raw)


def drum_like(seed: int, seconds: float = 4.0, sr: int = SR) -> np.ndarray:
    """Deterministic broadband, slightly low-heavy signal (filtered noise + decaying hits)."""
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    x = signal.lfilter([1.0], [1.0, -0.95], rng.standard_normal(n))
    t = np.arange(n) / sr
    for k in range(int(seconds * 2)):
        start = int(k * 0.5 * sr)
        env = np.exp(-np.arange(n - start) / (0.08 * sr))
        x[start:] += 3.0 * env * np.sin(2 * np.pi * (60 + 20 * (k % 3)) * t[: n - start])
    return 0.3 * x / np.max(np.abs(x))


def pink(seed: int, n: int, sr: int = SR) -> np.ndarray:
    rng = np.random.default_rng(seed)
    w = rng.standard_normal(n)
    W = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1 / sr)
    f[0] = f[1]
    return np.fft.irfft(W / np.sqrt(f), n)


class _TmpDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="logic_mcp_offline_tests_", dir="/tmp")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def p(self, name: str) -> str:
        return os.path.join(self.tmp, name)


class TestPhaseAlignment(_TmpDirCase):
    def test_identical_pair(self) -> None:
        a = drum_like(1)
        write_wav(self.p("a.wav"), a)
        write_wav(self.p("b.wav"), a.copy())
        r = check_phase_alignment(self.p("a.wav"), self.p("b.wav"))
        self.assertEqual(r["sample_rate"], SR)
        self.assertAlmostEqual(r["duration_analyzed_sec"], 4.0, places=2)
        self.assertEqual(r["best_lag_samples"], 0)
        self.assertAlmostEqual(r["best_lag_ms"], 0.0, places=3)
        self.assertFalse(r["invert_b_recommended"])
        self.assertGreater(r["zero_lag_correlation"]["full_band"], 0.999)
        self.assertGreater(r["zero_lag_correlation"]["low_end_below_250hz"], 0.999)
        self.assertAlmostEqual(r["peak_correlation_same_polarity"], 1.0, places=3)
        self.assertAlmostEqual(r["sum_gain_db_before"], 3.01, places=1)
        self.assertAlmostEqual(r["sum_gain_db_aligned"], 3.01, places=1)
        self.assertIn("Already well phase-aligned", r["recommendation"])
        self.assertIn("AFTER file_a", r["sign_convention"])

    def test_delayed_pair_plus_2ms(self) -> None:
        a = drum_like(2)
        d = int(round(0.002 * SR))  # 96 samples
        b = np.concatenate([np.zeros(d), a[:-d]])  # B arrives 2.0 ms AFTER A
        write_wav(self.p("a.wav"), a)
        write_wav(self.p("b.wav"), b)
        r = check_phase_alignment(self.p("a.wav"), self.p("b.wav"))
        self.assertEqual(r["best_lag_samples"], d)
        self.assertAlmostEqual(r["best_lag_ms"], 2.0, delta=0.05)
        self.assertFalse(r["invert_b_recommended"])
        self.assertGreater(r["peak_correlation_same_polarity"], 0.999)
        self.assertGreater(r["sum_gain_db_aligned"], r["sum_gain_db_before"])
        self.assertIn("B arrives 2.00 ms", r["recommendation"])

    def test_negative_delay_sign_convention(self) -> None:
        a = drum_like(3)
        b = np.concatenate([a[40:], np.zeros(40)])  # B arrives 40 samples BEFORE A
        write_wav(self.p("a.wav"), a)
        write_wav(self.p("b.wav"), b)
        r = check_phase_alignment(self.p("a.wav"), self.p("b.wav"))
        self.assertEqual(r["best_lag_samples"], -40)
        self.assertAlmostEqual(r["best_lag_ms"], -40 * 1000 / SR, delta=0.05)
        self.assertIn("before A", r["recommendation"])

    def test_inverted_polarity_pair(self) -> None:
        a = drum_like(4)
        write_wav(self.p("a.wav"), a)
        write_wav(self.p("b.wav"), -a)
        r = check_phase_alignment(self.p("a.wav"), self.p("b.wav"))
        self.assertTrue(r["invert_b_recommended"])
        self.assertEqual(r["best_lag_samples"], 0)
        self.assertLess(r["zero_lag_correlation"]["full_band"], -0.999)
        self.assertAlmostEqual(r["peak_correlation_inverted_polarity"], 1.0, places=3)
        self.assertLess(r["sum_gain_db_before"], -20.0)
        self.assertAlmostEqual(r["sum_gain_db_aligned"], 3.01, places=1)
        self.assertIn("Flip polarity on B", r["recommendation"])

    def test_inverted_and_delayed_pair(self) -> None:
        a = drum_like(5)
        d = 96
        b = -np.concatenate([np.zeros(d), a[:-d]])
        write_wav(self.p("a.wav"), a)
        write_wav(self.p("b.wav"), b)
        r = check_phase_alignment(self.p("a.wav"), self.p("b.wav"))
        self.assertTrue(r["invert_b_recommended"])
        self.assertEqual(r["best_lag_samples"], d)
        self.assertAlmostEqual(r["best_lag_ms"], 2.0, delta=0.05)
        self.assertAlmostEqual(r["sum_gain_db_aligned"], 3.01, places=1)

    def test_stereo_inputs_resample_window_and_lowpass(self) -> None:
        a = drum_like(6)
        d = 96
        b = np.concatenate([np.zeros(d), a[:-d]])
        write_wav(self.p("a_st.wav"), np.stack([a, 0.8 * a], axis=1))
        b44 = signal.resample_poly(b, 441, 480)
        write_wav(self.p("b_44k.wav"), np.stack([b44, b44], axis=1), sr=44100)
        r = check_phase_alignment(self.p("a_st.wav"), self.p("b_44k.wav"), start_sec=0.5, end_sec=3.5, lowpass_hz=500.0)
        self.assertEqual(r["file_b_resampled_from_hz"], 44100)
        self.assertAlmostEqual(r["duration_analyzed_sec"], 3.0, places=2)
        self.assertAlmostEqual(r["best_lag_ms"], 2.0, delta=0.05)
        self.assertIn("lowpass_500hz", r["bands"])
        self.assertFalse(r["invert_b_recommended"])


def _band_pink(seed: int, n: int) -> np.ndarray:
    x = pink(seed, n)
    x = x / np.max(np.abs(x)) * 0.3
    F = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    F[(f >= 55) & (f < 125)] = 0.0  # leave the bass band to the explicit bass part
    return np.fft.irfft(F, n)


class TestMonoCheck(_TmpDirCase):
    def _signals(self):
        n = SR * 8
        t = np.arange(n) / SR
        bass = 0.3 * np.sin(2 * np.pi * 80 * t)
        mid = _band_pink(11, n)
        side = _band_pink(12, n) * 0.3
        return bass, mid, side

    def test_clean_mono_compatible(self) -> None:
        bass, mid, side = self._signals()
        st = np.stack([bass + mid + side, bass + mid - side], axis=1)
        write_wav(self.p("clean.wav"), st)
        r = mono_check(self.p("clean.wav"))
        self.assertGreater(r["stereo_correlation"], 0.8)
        self.assertLess(r["mono_loss_db"], 0.5)
        self.assertLess(abs(r["mono_loss_lufs"]), 0.5)
        self.assertFalse(r["low_end_warning"])
        self.assertEqual(r["warnings"], [])
        self.assertEqual(len(r["bands"]), 7)
        self.assertEqual([b["label"] for b in r["bands"].values()][0], "Sub 20-60 Hz")
        self.assertIn("Mono compatible", r["verdict"])

    def test_out_of_phase_bass_warns(self) -> None:
        bass, mid, side = self._signals()
        st = np.stack([bass + mid + side, -bass + mid - side], axis=1)
        write_wav(self.p("oop.wav"), st)
        r = mono_check(self.p("oop.wav"))
        self.assertTrue(r["low_end_warning"])
        bass_band = r["bands"]["bass"]
        self.assertTrue(bass_band["flagged"])
        self.assertLess(bass_band["correlation"], -0.9)
        self.assertGreater(bass_band["mono_collapse_db"], 3.0)
        self.assertTrue(any("Bass 60-120 Hz" in w and "LOW-END" in w for w in r["warnings"]))
        self.assertFalse(r["bands"]["mid"]["flagged"])
        self.assertGreater(r["mono_loss_db"], 3.0)
        self.assertIn("low end", r["verdict"])

    def test_wide_but_correlated_low_end_not_flagged_and_window(self) -> None:
        bass, mid, side = self._signals()
        st = np.stack([bass + mid + side, bass + mid - side], axis=1)
        write_wav(self.p("clean.wav"), st)
        r = mono_check(self.p("clean.wav"), start_sec=1.0, end_sec=6.0)
        self.assertAlmostEqual(r["duration_analyzed_sec"], 5.0, places=2)
        self.assertFalse(r["bands"]["sub"]["flagged"])


class TestABReference(_TmpDirCase):
    def _build(self):
        n = SR * 10
        t = np.arange(n) / SR
        m = _band_pink(21, n) / 0.3 * 0.4
        s = _band_pink(22, n) / 0.3 * 0.06
        bass = 0.01 * np.sin(2 * np.pi * 85 * t)
        ref = np.stack([m + bass + s, m + bass - s], axis=1)
        boosted = bass * 10 ** (6 / 20)
        mix = np.stack([m + boosted + s, m + boosted - s], axis=1) * 10 ** (-4 / 20)
        write_wav(self.p("ref.wav"), ref)
        write_wav(self.p("mix.wav"), mix)

    def test_lufs_matched_reports_bass_boost(self) -> None:
        self._build()
        r = ab_reference(self.p("mix.wav"), self.p("ref.wav"), match_lufs=True)
        # broadband -4 dB offset (bass boost adds a little loudness, so measured delta is close to -4)
        self.assertAlmostEqual(r["lufs_delta_mix_minus_ref"], -4.0, delta=0.25)
        self.assertAlmostEqual(r["gain_offset_db"], -r["lufs_delta_mix_minus_ref"], places=2)
        raw = r["band_deltas_raw_db"]
        for k in ("low_mid", "mid", "upper_mid", "presence", "air"):
            self.assertAlmostEqual(raw[k], -4.0, delta=0.1)  # broadband offset present before matching
            self.assertAlmostEqual(r["band_deltas_db"][k], 0.0, delta=0.35)  # cancelled by LUFS matching
        self.assertAlmostEqual(r["band_deltas_db"]["bass"], 6.0, delta=0.5)
        self.assertTrue(any("Bass 60-120 Hz" in x and "cut" in x for x in r["recommendations"]))
        for key in ("integrated_lufs", "short_term_max_lufs", "true_peak_dbtp", "rms_dbfs", "crest_factor_db",
                    "stereo_correlation", "side_to_mid_db", "spectral_balance_7band"):
            self.assertIn(key, r["mix"])
            self.assertIn(key, r["reference"])
        self.assertEqual(len(r["band_deltas_db"]), 7)

    def test_without_matching(self) -> None:
        self._build()
        r = ab_reference(self.p("mix.wav"), self.p("ref.wav"), match_lufs=False)
        self.assertEqual(r["gain_offset_db"], 0.0)
        self.assertAlmostEqual(r["band_deltas_db"]["mid"], -4.0, delta=0.1)
        self.assertAlmostEqual(r["band_deltas_db"]["bass"], 2.0, delta=0.15)

    def test_identical_files_zero_deltas(self) -> None:
        self._build()
        r = ab_reference(self.p("ref.wav"), self.p("ref.wav"))
        self.assertEqual(r["gain_offset_db"], 0.0)
        for v in r["band_deltas_db"].values():
            self.assertAlmostEqual(v, 0.0, places=2)

    def test_other_formats_decode(self) -> None:
        self._build()
        conv = shutil.which("afconvert") or shutil.which("ffmpeg")
        if not conv:
            self.skipTest("no afconvert/ffmpeg")
        for ext in ("aiff", "flac", "m4a"):
            out = self.p("ref." + ext)
            if conv.endswith("afconvert"):
                fmt = {"aiff": ["-f", "AIFF", "-d", "BEI24"], "flac": ["-f", "flac", "-d", "flac"],
                       "m4a": ["-f", "m4af", "-d", "aac"]}[ext]
                subprocess.run([conv] + fmt + [self.p("ref.wav"), out], check=True, capture_output=True)
            else:
                subprocess.run([conv, "-v", "error", "-y", "-i", self.p("ref.wav"), out], check=True, capture_output=True)
            audio, sr, dec = load_audio(out)
            self.assertEqual(sr, SR)
            self.assertEqual(audio.shape[1], 2)
            r = ab_reference(self.p("mix.wav"), out)
            tol = 0.6 if ext == "m4a" else 0.1
            self.assertAlmostEqual(r["band_deltas_db"]["bass"], 6.0, delta=0.5 + tol)
        self.assertEqual(glob.glob("/tmp/logic_mcp_decode_*"), [])


SESSION = {
    "Kick In": [{"slot": 1, "name": "UAD Neve 1073", "bypassed": False},
                {"slot": 2, "name": "Channel EQ", "bypassed": False}],
    "Snare Top": [{"slot": 1, "name": "UAD UA 1176LN Rev E", "bypassed": False}],
    "Lead Vocal": [{"slot": 1, "name": "UAD Neve 1073", "bypassed": False},
                   {"slot": 2, "name": "UAD Teletronix LA-2A", "bypassed": False},
                   {"slot": 3, "name": "UADx LA-2A", "bypassed": False}],
    "Bass DI": [{"slot": 1, "name": "UAD Teletronix LA-2A Silver", "bypassed": True}],
    "Guitar L": [{"slot": 1, "name": "Compressor", "bypassed": False}],
    "Stereo Out": [{"slot": 1, "name": "UAD SSL G Bus Compressor", "bypassed": False},
                   {"slot": 2, "name": "UAD Ampex ATR-102", "bypassed": False}],
}


class TestUADDsp(unittest.TestCase):
    def test_classify(self) -> None:
        c = uad_dsp.classify_plugin("UAD Neve 1073", is_stereo=False)
        self.assertEqual(c["category"], "UAD-2 DSP")
        self.assertEqual(c["estimated_sharc_percent_single_core"], 40.1)
        self.assertEqual(uad_dsp.classify_plugin("UAD Neve 1073", is_stereo=True)["estimated_sharc_percent_single_core"], 67.6)
        self.assertEqual(uad_dsp.classify_plugin("UADx Neve 1073")["category"], "UADx Native")
        self.assertEqual(uad_dsp.classify_plugin("UADx Neve 1073")["estimated_sharc_percent_single_core"], 0.0)
        self.assertEqual(uad_dsp.classify_plugin("Channel EQ")["category"], "Logic Stock")
        self.assertEqual(uad_dsp.classify_plugin("ChromaVerb")["category"], "Logic Stock")
        self.assertEqual(uad_dsp.classify_plugin("FabFilter Pro-Q 3")["category"], "Third-Party Native")
        self.assertEqual(uad_dsp.classify_plugin("UAD Ampex ATR-102")["estimated_sharc_percent_single_core"], 29.0)
        self.assertTrue(uad_dsp.classify_plugin("UAD Ampex ATR-102")["high_leverage_uad_slot"])
        self.assertEqual(uad_dsp.classify_plugin("UAD Capitol Chambers")["estimated_sharc_percent_single_core"], 74.1)
        self.assertEqual(uad_dsp.classify_plugin("UAD Lexicon 480L")["estimated_sharc_percent_single_core"], 60.3)
        unknown = uad_dsp.classify_plugin("UAD Ocean Way Studios")
        self.assertEqual(unknown["category"], "UAD-2 DSP")
        self.assertFalse(unknown["load_known"])

    def test_inventory_totals(self) -> None:
        r = uad_dsp.analyze_uad_dsp_inventory(SESSION)
        # mono instances on individual tracks: 1073 40.1 x2 + 1176 17.5 + LA-2A 21.1 = 118.8 active
        # Stereo Out stereo instances: SSL G 17.7 + ATR-102 29.0 = 46.7
        self.assertAlmostEqual(r["uad_dsp_active_percent_single_core"], 165.5, places=2)
        self.assertAlmostEqual(r["uad_dsp_bypassed_percent_single_core"], 21.1, places=2)
        self.assertAlmostEqual(r["uad_dsp_loaded_percent_single_core"], 186.6, places=2)
        self.assertEqual(r["sharc_cores"], 6)
        self.assertEqual(r["total_capacity_percent_single_core"], 600.0)
        self.assertAlmostEqual(r["percent_of_apollo_capacity_loaded"], 31.1, places=2)
        self.assertAlmostEqual(r["percent_of_apollo_capacity_active"], 27.58, places=2)
        self.assertEqual(r["plugin_counts_by_category"]["UAD-2 DSP"], 7)
        self.assertEqual(r["plugin_counts_by_category"]["UADx Native"], 1)

    def test_stereo_tracks_option(self) -> None:
        r = uad_dsp.analyze_uad_dsp_inventory(SESSION, stereo_tracks=["Kick In"])
        # Kick In 1073 counted as stereo 67.6 instead of mono 40.1
        self.assertAlmostEqual(r["uad_dsp_active_percent_single_core"], 165.5 + 27.5, places=2)

    def test_individual_track_swaps_and_master_kept(self) -> None:
        r = uad_dsp.analyze_uad_dsp_inventory(SESSION)
        burners = {(b["track"], b["plugin"]) for b in r["individual_track_dsp_burners"]}
        self.assertIn(("Kick In", "UAD Neve 1073"), burners)
        self.assertIn(("Snare Top", "UAD UA 1176LN Rev E"), burners)
        self.assertIn(("Lead Vocal", "UAD Teletronix LA-2A"), burners)
        self.assertEqual(len(burners), 5)
        kept = {(k["track"], k["plugin"]) for k in r["kept_high_leverage_or_native"]}
        self.assertIn(("Stereo Out", "UAD Ampex ATR-102"), kept)
        self.assertNotIn(("Stereo Out", "UAD Ampex ATR-102"), burners)
        self.assertAlmostEqual(r["sharc_percent_recoverable_by_swapping_individual_tracks"], 118.8, places=2)
        self.assertTrue(r["top_dsp_savers"])
        self.assertTrue(any("bypassed" in s["action"] for s in r["top_dsp_savers"]))
        opts = [o for b in r["individual_track_dsp_burners"] if b["plugin"] == "UAD Neve 1073" for o in b["replacement_options"]]
        self.assertTrue(any("Channel EQ" in o for o in opts))

    def test_suggest_native_swap(self) -> None:
        s = uad_dsp.suggest_native_swap("UAD Ampex ATR-102", track_name="Stereo Out")
        self.assertEqual(s["action"], "keep_uad_dsp")
        self.assertFalse(s["swap_recommended"])
        s = uad_dsp.suggest_native_swap("UAD Ampex ATR-102", is_master_bus=True)
        self.assertEqual(s["action"], "keep_uad_dsp")
        s = uad_dsp.suggest_native_swap("UAD Ampex ATR-102", track_name="Drum Bus")
        self.assertTrue(s["swap_recommended"])
        s = uad_dsp.suggest_native_swap("UAD UA 1176LN Rev E", track_name="Snare Top")
        self.assertTrue(s["swap_recommended"])
        self.assertTrue(any("Studio FET" in o for o in s["replacement_options"]))
        s = uad_dsp.suggest_native_swap("UAD Teletronix LA-2A", track_name="Lead Vocal")
        self.assertTrue(any("Vintage Opto" in o for o in s["replacement_options"]))
        s = uad_dsp.suggest_native_swap("Channel EQ", track_name="Lead Vocal")
        self.assertEqual(s["action"], "keep")
        self.assertFalse(s["swap_recommended"])

    def test_accepts_list_track_plugins_shape(self) -> None:
        wrapped = {k: {"track_name": k, "plugins": v} for k, v in SESSION.items()}
        r = uad_dsp.analyze_uad_dsp_inventory(wrapped)
        self.assertAlmostEqual(r["uad_dsp_loaded_percent_single_core"], 186.6, places=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
