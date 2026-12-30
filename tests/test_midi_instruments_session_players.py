"""Offline tests for MIDI composition, instrument and Session Player planning (no Logic control)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from logic_studio_mcp import instruments, midi_compose as mc, session_players as sp


class NoteMathTests(unittest.TestCase):
    def test_note_names(self):
        self.assertEqual(mc.note_to_midi("C4"), 60)
        self.assertEqual(mc.note_to_midi("C3", middle_c_octave=3), 60)
        self.assertEqual(mc.note_to_midi("A4"), 69)
        self.assertEqual(mc.note_to_midi("Bb3"), 58)
        self.assertEqual(mc.note_to_midi("F#2"), 42)
        self.assertEqual(mc.note_to_midi("C-1"), 0)
        self.assertEqual(mc.note_to_midi(127), 127)
        self.assertEqual(mc.note_to_midi("60"), 60)
        self.assertEqual(mc.midi_to_note_name(61), "C#4")

    def test_bad_notes(self):
        for bad in ("H4", "C", 128, -1, "C10", True):
            with self.assertRaises(ValueError):
                mc.note_to_midi(bad)

    def test_positions(self):
        self.assertEqual(mc.position_to_beats(1, 1), 0)
        self.assertEqual(mc.position_to_beats(3, 2.5), 9.5)
        self.assertEqual(mc.position_to_beats(2, 1, "6/8"), 6)
        self.assertEqual(mc.beats_to_position(9.5), {"bar": 3, "beat": 2.5})
        self.assertEqual(mc._event_position({"start": "2.3"}, None), 6)
        self.assertEqual(mc._event_position({"start": [2, 3]}, None), 6)
        with self.assertRaises(ValueError):
            mc.position_to_beats(0, 1)
        with self.assertRaises(ValueError):
            mc.parse_time_signature("4/5")


class ChordTests(unittest.TestCase):
    def test_symbols(self):
        self.assertEqual(mc.parse_chord_symbol("Cm7"), ("C", "m7", None))
        self.assertEqual(mc.parse_chord_symbol("F#maj7"), ("F#", "maj7", None))
        self.assertEqual(mc.parse_chord_symbol("Bb/D"), ("Bb", "major", "D"))
        self.assertEqual(mc.parse_chord_symbol("G"), ("G", "major", None))

    def test_pitches(self):
        self.assertEqual(mc.chord_pitches("C", "major"), [60, 64, 67])
        self.assertEqual(mc.chord_pitches("A", "m7", octave=3), [57, 60, 64, 67])
        self.assertEqual(mc.chord_pitches("C", "major", inversion=1), [64, 67, 72])
        self.assertEqual(mc.chord_pitches("G", "major", bass="B"), [59, 67, 71, 74])
        with self.assertRaises(ValueError):
            mc.chord_pitches("C", "weird")


class MidiFileTests(unittest.TestCase):
    def test_roundtrip_all_event_types(self):
        data = mc.build_midi_file(
            notes=[{"pitch": "C4", "bar": 1, "beat": 1, "length_beats": 1, "velocity": 90},
                   {"pitch": 64, "start": "1.2", "length_beats": 0.5, "channel": 2}],
            chords=[{"symbol": "Am7", "bar": 2}],
            cc=[{"controller": 1, "value": 64, "bar": 1}],
            program_changes=[{"program": 5}],
            pitch_bends=[{"value": 1000, "beat": 2}, {"unsigned": 0, "beat": 3}],
            aftertouch=[{"value": 50}, {"value": 40, "pitch": "C4"}],
            sysex=[{"data": "7E 7F 09 01"}],
            tempo=100, time_signature="4/4", name="demo")
        self.assertEqual(data[:4], b"MThd")
        p = mc.parse_midi_file(data)
        self.assertEqual(p["format"], 0)
        s = mc.summarize_midi(p)
        self.assertEqual(s["tempo_bpm"], 100.0)
        self.assertEqual(s["time_signature"], "4/4")
        self.assertEqual(s["note_count"], 6)
        first = s["notes"][0]
        self.assertEqual((first["pitch"], first["velocity"], first["bar"], first["beat"], first["length_beats"]),
                         (60, 90, 1, 1.0, 1.0))
        second = next(n for n in s["notes"] if n["pitch"] == 64)
        self.assertEqual((second["channel"], second["beat"], second["length_beats"]), (2, 2.0, 0.5))
        chord = [n["pitch"] for n in s["notes"] if n["bar"] == 2]
        self.assertEqual(chord, [69, 72, 76, 79])
        kinds = sorted(e["kind"] for e in s["other_events"])
        self.assertEqual(kinds, ["aftertouch", "cc", "pitch_bend", "pitch_bend", "poly_aftertouch", "program", "sysex"])
        sx = next(e for e in s["other_events"] if e["kind"] == "sysex")
        self.assertEqual(sx["bytes"], [0xF0, 0x7E, 0x7F, 0x09, 0x01, 0xF7])
        bends = sorted(e["value"] for e in s["other_events"] if e["kind"] == "pitch_bend")
        self.assertEqual(bends, [-8192, 1000])

    def test_note_off_before_next_note_on_same_pitch(self):
        data = mc.build_midi_file(notes=[{"pitch": 60, "beat": 1, "length_beats": 1},
                                         {"pitch": 60, "beat": 2, "length_beats": 1}])
        s = mc.summarize_midi(mc.parse_midi_file(data))
        self.assertEqual(s["note_count"], 2)
        self.assertEqual([n["length_beats"] for n in s["notes"]], [1.0, 1.0])

    def test_multitrack_format1(self):
        data = mc.build_midi_file(tracks=[{"name": "a", "notes": [{"pitch": 60}]},
                                          {"name": "b", "notes": [{"pitch": 62}, {"pitch": 64}]}],
                                  tempo=90)
        p = mc.parse_midi_file(data)
        self.assertEqual(p["format"], 1)
        self.assertEqual(len(p["tracks"]), 3)
        s = mc.summarize_midi(p)
        self.assertEqual(s["note_count"], 3)
        self.assertEqual(s["track_names"][1:], ["a", "b"])

    def test_length_bars_extends_track(self):
        data = mc.build_midi_file(notes=[{"pitch": 60}], length_bars=4)
        track = mc.parse_midi_file(data)["tracks"][0]
        self.assertEqual(track[-1]["tick"], 4 * 4 * mc.DEFAULT_PPQ)

    def test_eighth_denominator(self):
        data = mc.build_midi_file(notes=[{"pitch": 60, "bar": 2, "beat": 1}], time_signature="6/8")
        s = mc.summarize_midi(mc.parse_midi_file(data))
        self.assertEqual((s["notes"][0]["bar"], s["notes"][0]["beat"]), (2, 1.0))

    def test_vlq(self):
        self.assertEqual(mc._vlq(0), b"\x00")
        self.assertEqual(mc._vlq(127), b"\x7f")
        self.assertEqual(mc._vlq(128), b"\x81\x00")
        self.assertEqual(mc._vlq(0x0FFFFFFF), b"\xff\xff\xff\x7f")
        self.assertEqual(mc._read_vlq(b"\x81\x00", 0), (128, 2))

    def test_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            mc.build_midi_file(pitch_bends=[{"value": 9000}])
        with self.assertRaises(ValueError):
            mc.build_midi_file(notes=[{"pitch": 60, "velocity": 0}])
        with self.assertRaises(ValueError):
            mc.build_midi_file(notes=[{"pitch": 60}], tracks=[{"notes": []}])
        with self.assertRaises(ValueError):
            mc.parse_midi_file(b"RIFFxxxx")
        with self.assertRaises(ValueError):
            mc.normalize_sysex("F0 90 F7")


class RealtimeEncodingTests(unittest.TestCase):
    def test_messages(self):
        self.assertEqual(mc.encode_channel_message("note_on", 1, note="C4"), [0x90, 60, 100])
        self.assertEqual(mc.encode_channel_message("cc", 10, controller=1, value=5), [0xB9, 1, 5])
        self.assertEqual(mc.encode_channel_message("program", 1, program=7), [0xC0, 7])
        self.assertEqual(mc.encode_channel_message("pitch_bend", 1, value=0), [0xE0, 0, 64])
        self.assertEqual(mc.encode_channel_message("aftertouch", 1, value=20), [0xD0, 20])
        self.assertEqual(mc.encode_channel_message("aftertouch", 1, value=20, note=60), [0xA0, 60, 20])
        with self.assertRaises(ValueError):
            mc.encode_channel_message("cc", 17, controller=1, value=1)

    def test_sequence_plan(self):
        plan = mc.plan_sequence([{"type": "chord", "symbol": "C", "bar": 1},
                                 {"type": "note", "pitch": 60, "bar": 2, "length_beats": 0.5},
                                 {"type": "cc", "controller": 64, "value": 127, "time_ms": 10}], tempo=120)
        times = [(round(m["t_ms"], 3), m["msg"][0] & 0xF0) for m in plan]
        self.assertEqual(times[0], (0.0, 0x90))
        self.assertIn((10.0, 0xB0), times)
        offs = [m for m in plan if m["msg"][0] & 0xF0 == 0x80]
        self.assertEqual(len(offs), 4)
        self.assertEqual(sorted(round(m["t_ms"]) for m in offs), [500, 500, 500, 2250])
        # note-offs precede note-ons at the same time
        long_chord = mc.plan_sequence([{"type": "chord", "symbol": "C", "length_bars": 1},
                                      {"type": "note", "pitch": 72, "bar": 2}], tempo=120)
        at2 = [m["msg"][0] & 0xF0 for m in long_chord if round(m["t_ms"]) == 2000]
        self.assertEqual(at2, [0x80, 0x80, 0x80, 0x90])

    def test_play_port_name_reserved(self):
        with self.assertRaises(ValueError):
            mc.open_midi_play_port("LogicMCP")


class PlanTests(unittest.TestCase):
    def test_write_midi_file_dry_run_and_write(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "x.mid")
            r = mc.write_midi_file(path=path, notes=[{"pitch": "C4"}])
            self.assertTrue(r["dry_run"])
            self.assertFalse(Path(path).exists())
            r = mc.write_midi_file(path=path, notes=[{"pitch": "C4"}], confirm=True)
            self.assertTrue(r["verified"])
            r = mc.write_midi_file(path=path, notes=[{"pitch": "C4"}], confirm=True)
            self.assertFalse(r["ok"])
            self.assertIn("blockers", r["plan"])
            self.assertEqual(mc.read_midi_file(path)["note_count"], 1)

    def test_create_midi_region_plan(self):
        r = mc.create_midi_region("Keys", bar=5, notes=[{"pitch": "E3"}], chords=["G/B"])
        self.assertTrue(r["dry_run"])
        self.assertEqual(r["plan"]["note_count"], 5)
        self.assertFalse(Path(r["plan"]["midi_file"]).exists())
        with self.assertRaises(ValueError):
            mc.create_midi_region("Master", notes=[{"pitch": 60}])

    def test_export_plan(self):
        p = mc.plan_export_selection_midi("Keys", 0, None, False)
        self.assertTrue(p["output_path"].endswith(".mid"))
        with self.assertRaises(ValueError):
            mc.plan_export_selection_midi("Master", 0, None, False)

    def test_quantize_names(self):
        self.assertEqual(mc.normalize_quantize("1/16"), "1/16")
        self.assertEqual(mc.normalize_quantize("1/8 Triplet"), "1/8t")
        self.assertEqual(mc.normalize_quantize("Off"), "off")
        with self.assertRaises(ValueError):
            mc.normalize_quantize("1/7")
        p = mc.plan_region_midi_params("Keys", 0, {"quantize": "1/8T", "transpose": 2, "velocity": None})
        self.assertEqual(p["values"], {"quantize": "1/8t", "transpose": 2})
        with self.assertRaises(ValueError):
            mc.plan_region_midi_params("Keys", 0, {"transpose": 200})

    def test_instrument_plans(self):
        p = instruments.plan_create_instrument_track("Keys", "software_instrument", "Grand Piano", None)
        self.assertEqual(p["kind"], "software_instrument")
        self.assertTrue(any("Grand Piano" in s for s in p["steps"]))
        with self.assertRaises(ValueError):
            instruments.plan_create_instrument_track(None, "audio", None, None)
        r = instruments.create_software_instrument_track(name="Keys")
        self.assertTrue(r["dry_run"])

    def test_patch_resolution(self):
        names = ["Grand Piano", "Electric Piano", "Studio Grand Piano"]
        self.assertEqual(instruments.resolve_patch(names, "grand piano")["index"], 0)
        self.assertIsNone(instruments.resolve_patch(names, "Piano")["index"])
        self.assertEqual(len(instruments.resolve_patch(names, "Piano")["ambiguous"]), 3)
        self.assertEqual(instruments.resolve_patch(names, "Electric")["match"], "substring")
        self.assertIsNone(instruments.resolve_patch(names, "Organ")["match"])

    def test_instrument_slot_detection(self):
        slots = [{"description": "setting"}, {"description": "Instrument"}, {"description": "Channel EQ"}]
        self.assertEqual(instruments.find_instrument_slot(slots), 1)
        self.assertIsNone(instruments.find_instrument_slot([{"description": "Channel EQ"}]))
        self.assertEqual(instruments.find_instrument_slot([{"description": "Retro Synth"}], ["Retro Synth"]), 0)

    def test_session_player_plans(self):
        self.assertEqual(sp.normalize_player_type("Bass Player"), "Bass Player")
        self.assertEqual(sp.normalize_player_type("keyboard"), "Keyboard Player")
        with self.assertRaises(ValueError):
            sp.normalize_player_type("guitar")
        p = sp.plan_session_player_track("drummer", "Kit", "Style A", False)
        self.assertTrue(any("Style A" in s for s in p["steps"]))
        r = sp.create_session_player_track("bass_player")
        self.assertTrue(r["dry_run"])

    def test_editor_matching_and_scaling(self):
        controls = [{"label": "Fill Complexity", "role": "AXSlider"}, {"label": "Complexity", "role": "AXSlider"},
                    {"label": "Fill Amount", "role": "AXSlider"}, {"label": "Intensity", "role": "AXSlider"}]
        self.assertEqual(sp.match_editor_param(controls, "complexity")["label"], "Complexity")
        self.assertEqual(sp.match_editor_param(controls, "fill_amount")["label"], "Fill Amount")
        self.assertEqual(sp.match_editor_param(controls, "intensity")["label"], "Intensity")
        self.assertIsNone(sp.match_editor_param(controls, "swing"))
        self.assertEqual(sp.normalize_control_value(50, 0, 100), 0.5)
        self.assertEqual(sp.denormalize_control_value(0.25, 0, 100), 25.0)
        p = sp.plan_session_player_params("Kit", 0, {"complexity": 0.7})
        self.assertEqual(p["values"], {"complexity": 0.7})
        with self.assertRaises(ValueError):
            sp.plan_session_player_params(None, 0, {"loud": 1})


class RegistrationTests(unittest.TestCase):
    def test_tools_registered_once(self):
        import logic_studio_mcp.server as srv
        tools = srv.mcp._tool_manager._tools
        for name in ("write_midi_file", "create_midi_region", "read_region_notes", "quantize_region",
                     "send_midi", "play_midi_sequence", "create_software_instrument_track", "load_library_patch",
                     "insert_instrument_plugin", "create_session_player_track", "set_session_player_params"):
            self.assertIn(name, tools)
        src = Path(srv.__file__).read_text()
        self.assertEqual(src.count("# --- midi / instruments / session players tools ---"), 1)
        self.assertEqual(src.count("# --- end midi / instruments / session players tools ---"), 1)


if __name__ == "__main__":
    unittest.main()
