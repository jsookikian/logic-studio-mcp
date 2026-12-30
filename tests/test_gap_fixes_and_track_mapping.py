"""Unit tests for MCP gap fixes and the fast track_mapping tool."""
from __future__ import annotations

import math
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from logic_studio_mcp import mcu as mcu_mod
from logic_studio_mcp import plugins as plugins_mod
from logic_studio_mcp import save as save_mod
from logic_studio_mcp import server as server_mod
from logic_studio_mcp import track_mapping as tm_mod


def _write_24bit_mono_wav(path: Path, samples: np.ndarray, sr: int = 48000) -> None:
    """Write a 24-bit PCM mono WAV file from float32 samples in [-1, 1]."""
    clipped = np.clip(samples, -1.0, 0.999999)
    ints = np.round(clipped * 8388607.0).astype(np.int32)
    u = np.where(ints < 0, ints + 0x1000000, ints)
    raw = np.empty((ints.size, 3), dtype=np.uint8)
    raw[:, 0] = u & 0xFF
    raw[:, 1] = (u >> 8) & 0xFF
    raw[:, 2] = (u >> 16) & 0xFF
    data = raw.tobytes()
    hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(data),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sr,
        sr * 3,
        3,
        24,
        b"data",
        len(data),
    )
    path.write_bytes(hdr + data)


class TestSliderScalingAndMenuPaths(unittest.TestCase):
    def test_parse_display_value(self) -> None:
        self.assertEqual(plugins_mod._parse_display_value("3.50"), (3.5, ""))
        self.assertEqual(plugins_mod._parse_display_value("-18.2 dB"), (-18.2, "db"))
        self.assertEqual(plugins_mod._parse_display_value("8 kHz"), (8000.0, "hz"))
        self.assertEqual(plugins_mod._parse_display_value("0.5 s"), (500.0, "ms"))
        n, u = plugins_mod._parse_display_value("-∞")
        self.assertTrue(math.isinf(n) and n < 0)
        self.assertEqual(u, "db")

    def test_slider_solver_uad_0_10000(self) -> None:
        state = {"raw": 0.0}
        def set_raw(r: float) -> None:
            state["raw"] = r
        def get_desc() -> str:
            return f"{state['raw'] / 1000.0:.2f}"

        res = plugins_mod._solve_slider_raw_for_display(get_desc, set_raw, 0.0, 10000.0, "3.5")
        self.assertTrue(res["converged"])
        self.assertAlmostEqual(state["raw"], 3500.0, delta=60.0)
        self.assertAlmostEqual(float(res["display_after"]), 3.5, delta=0.06)

    def test_slider_solver_nonlinear_db_with_neg_inf(self) -> None:
        state = {"raw": 0.0}
        def set_raw(r: float) -> None:
            state["raw"] = r
        def get_desc() -> str:
            if state["raw"] <= 1.0:
                return "-∞"
            # Nonlinear dB mapping: 0..10000 -> -60..+6 dB
            frac = (state["raw"] / 10000.0) ** 0.7
            return f"{-60.0 + 66.0 * frac:.1f} dB"

        res = plugins_mod._solve_slider_raw_for_display(get_desc, set_raw, 0.0, 10000.0, "-18.2 dB")
        self.assertTrue(res["converged"])
        val, _ = plugins_mod._parse_display_value(res["display_after"])
        self.assertAlmostEqual(val, -18.2, delta=0.3)

    def test_slider_solver_discrete_label(self) -> None:
        labels = ["0.1 ms", "0.3 ms", "1 ms", "3 ms", "10 ms", "30 ms"]
        state = {"raw": 0.0}
        def set_raw(r: float) -> None:
            state["raw"] = r
        def get_desc() -> str:
            idx = min(len(labels) - 1, int(state["raw"] / 10000.0 * len(labels)))
            return labels[idx]

        res = plugins_mod._solve_slider_raw_for_display(get_desc, set_raw, 0.0, 10000.0, "10 ms")
        self.assertTrue(res["converged"])
        self.assertEqual(res["display_after"], "10 ms")

    def test_match_plugin_slot_strict_refuses_ambiguous(self) -> None:
        slots = [
            {"slot": 1, "name": "audio plug-in", "bypassed": False},
            {"slot": 2, "name": "audio plug-in", "bypassed": False},
            {"slot": 3, "name": "UAD Pultec EQP-1A", "bypassed": False},
        ]
        with self.assertRaises(ValueError):
            plugins_mod._match_plugin_slot(slots, "audio plug-in", strict=True)
        self.assertEqual(plugins_mod._match_plugin_slot(slots, 2, strict=True)["slot"], 2)
        self.assertEqual(plugins_mod._match_plugin_slot(slots, "pultec", strict=True)["slot"], 3)

    def test_build_plugin_menu_paths(self) -> None:
        p1 = plugins_mod._build_plugin_menu_paths("Audio Units > Universal Audio > UAD Pultec EQP-1A > Mono", "Stereo")
        self.assertEqual(p1, [["Audio Units", "Universal Audio", "UAD Pultec EQP-1A", "Mono"]])
        p2 = plugins_mod._build_plugin_menu_paths("UAD Pultec EQP-1A", "Mono")
        self.assertIn(["Audio Units", "Universal Audio", "UAD Pultec EQP-1A", "Mono"], p2)


class TestMcuGuards(unittest.TestCase):
    def test_refuses_empty_channel(self) -> None:
        m = mcu_mod.LogicMcu("LogicMCP")
        m._use_daemon = False
        m.state.rx_count = 1
        fake_st = {"channels": [{"channel": i + 1, "name": "Kick" if i == 0 else ""} for i in range(8)]}
        with mock.patch.object(m, "ensure_synced"), mock.patch.object(m, "get_mixer_state", return_value=fake_st):
            with self.assertRaises(ValueError):
                m.set_fader_db(2, -6.0)

    def test_flags_unexpected_track_count_change(self) -> None:
        m = mcu_mod.LogicMcu("LogicMCP")
        m._use_daemon = False
        m.state.rx_count = 1
        fake_st = {"channels": [{"channel": 1, "name": "Kick", "fader_db": -6.0}] + [{"channel": i, "name": ""} for i in range(2, 9)]}
        with (
            mock.patch.object(m, "ensure_synced"),
            mock.patch.object(m, "get_mixer_state", return_value=fake_st),
            mock.patch.object(m, "_send"),
            mock.patch.object(mcu_mod, "_count_logic_tracks", side_effect=[20, 21]),
        ):
            res = m.set_fader_db(1, -6.0)
            self.assertFalse(res["track_count_unchanged"])
            self.assertTrue(res["unexpected_track_created"])
            self.assertFalse(res["verified"])


class TestSafeProjectQuery(unittest.TestCase):
    def test_decode_document_url(self) -> None:
        home = Path.home()
        encoded_home = home.as_uri()
        u = encoded_home + "/Music/Logic/band%20rehearsal%20session.logicx/"
        self.assertEqual(save_mod._decode_document_url(u), str(home / "Music" / "Logic" / "band rehearsal session.logicx"))

    def test_get_open_project_hard_timeout(self) -> None:
        def slow(_t: float) -> dict:
            time.sleep(2.0)
            return {"running": True, "open": True}

        with mock.patch.object(save_mod, "_query_open_project_ax", side_effect=slow):
            t0 = time.monotonic()
            res = save_mod.get_open_project(timeout_s=0.25)
            dt = time.monotonic() - t0
            self.assertTrue(res["timed_out"])
            self.assertLess(dt, 1.0)

    def test_open_project_validates_extension(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "not_a_project.txt"
            bad.write_text("x")
            with self.assertRaises(ValueError):
                save_mod.open_project(str(bad))


class TestTrackMapping(unittest.TestCase):
    def test_fast_envelope_active_span_and_drum_low(self) -> None:
        sr = 48000
        dur = 35.0
        n = int(sr * dur)
        t = np.arange(n, dtype=np.float32) / sr
        tone = 0.25 * np.sin(2.0 * np.pi * 220.0 * t)
        # 5s silence, 1.5s tuning blip, 3.5s silence, 18s song (10..28s), 7s silence
        gtr = np.zeros(n, dtype=np.float32)
        gtr[int(5.0 * sr) : int(6.5 * sr)] = tone[int(5.0 * sr) : int(6.5 * sr)]
        gtr[int(10.0 * sr) : int(28.0 * sr)] = tone[int(10.0 * sr) : int(28.0 * sr)]
        # Quiet drums (-50 dB bleed)
        drm = np.zeros(n, dtype=np.float32)
        drm[int(10.0 * sr) : int(28.0 * sr)] = 0.002 * np.sin(2.0 * np.pi * 110.0 * t[int(10.0 * sr) : int(28.0 * sr)])

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "band_rehearsal.logicx"
            aud = proj / "Media" / "Audio Files"
            aud.mkdir(parents=True)
            _write_24bit_mono_wav(aud / "Guitar 1#16.wav", gtr, sr=sr)
            _write_24bit_mono_wav(aud / "Overhead#16.wav", drm, sr=sr)

            with (
                mock.patch.object(tm_mod, "_read_reference_track_regions_ax", return_value=(None, [])),
                mock.patch.object(tm_mod, "_safe_list_markers", return_value=[]),
            ):
                res = tm_mod.track_mapping(project_path=str(proj), bpm=120.0, create_markers=False)

            self.assertEqual(res["take_count"], 1)
            tk = res["takes"][0]
            self.assertEqual(tk["take"], 16)
            # Should skip the 1.5s tuning blip at 5s and lock onto the 10..28s song
            self.assertAlmostEqual(tk["active_start_offset_sec"], 10.0, delta=1.2)
            self.assertAlmostEqual(tk["active_end_offset_sec"], 28.0, delta=1.2)
            self.assertTrue(tk["drum_low"])
            self.assertIn("guitars", tk["instrument_rms_db"])
            self.assertIn("drums", tk["instrument_rms_db"])

    def test_server_registers_new_tools(self) -> None:
        tools = server_mod.mcp._tool_manager._tools
        for name in ("get_open_project", "close_project_without_saving", "open_project", "track_mapping"):
            self.assertIn(name, tools)


if __name__ == "__main__":
    unittest.main()