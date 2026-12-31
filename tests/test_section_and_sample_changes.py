import re
import unittest

import numpy as np


class SectionAndSampleTests(unittest.TestCase):
    def test_section_vocabulary_and_order(self):
        from logic_studio_mcp import audio_audit as a

        sr = 12000
        rng = np.random.default_rng(4)
        # (bars, lead vocal dB or None)
        layout = [(8, None), (12, -32), (6, None), (12, -32), (6, None),
                  (10, -23), (40, None), (10, -23), (8, None)]
        vocal, drums, g1, g2 = [], [], [], []
        for n, v in layout:
            size = n * sr
            vocal.append(rng.normal(0, 10 ** (v / 20) if v is not None else 1e-4, size))
            drums.append(rng.normal(0, 0.1, size))
            g1.append(rng.normal(0, 0.03, size))
            g2.append(rng.normal(0, 0.03, size))

        def stat(name, chunks):
            return {"name": name, "_x": np.concatenate(chunks), "sr": sr, "silent": False}

        result = a.section_map([stat("Lead Vocal", vocal), stat("Kick", drums),
                                stat("Guitar 1", g1), stat("Guitar 2", g2)], 1.0)
        kinds = [s["kind"] for s in result["sections"]]
        self.assertEqual(kinds, ["intro", "verse", "interlude", "verse", "interlude",
                                 "chorus", "jam", "chorus", "outro"])
        for s in result["sections"]:
            self.assertTrue(s["name"].startswith(s["kind"].capitalize()))
            self.assertIn(s["confidence"], ("low", "medium", "high"))
            self.assertEqual(s["low_confidence"], s["confidence"] == "low")

    def test_unclear_vocals_are_low_confidence(self):
        from logic_studio_mcp import audio_audit as a
        sr = 12000
        rng = np.random.default_rng(1)
        n = 8 * sr
        v = np.concatenate([np.full(n, 0.0), rng.normal(0, .03, n), np.full(n, 0.0),
                            rng.normal(0, .03, n), np.full(n, 0.0)])
        band = rng.normal(0, .1, len(v))
        stats = [{"name": "Lead Vocal", "_x": v, "sr": sr, "silent": False},
                 {"name": "Kick", "_x": band, "sr": sr, "silent": False}]
        r = a.section_map(stats, 1.0)
        self.assertTrue(r["low_confidence_sections"])

    def test_marker_changes_use_position(self):
        from logic_studio_mcp.marker_edit import marker_changes
        before = [{"index": 1, "bar": 1, "beat": 1, "name": "Intro"},
                  {"index": 2, "bar": 9, "beat": 1, "name": "Verse 1"}]
        reordered = [dict(before[1], index=1), dict(before[0], index=2)]
        self.assertEqual(marker_changes(before, reordered), [])
        wrong = [dict(before[0]), dict(before[1], name="Outro")]
        self.assertEqual(marker_changes(before, wrong), [
            {"bar": 9, "beat": 1, "before": "Verse 1", "after": "Outro"}])

    def test_sample_comparison(self):
        from scipy.signal import butter, sosfilt
        from logic_studio_mcp.sample_compare import compare_arrays

        sr = 48000
        rng = np.random.default_rng(2)
        x = rng.normal(0, .1, (sr * 4, 2))
        same = compare_arrays(x, x.copy(), sr)
        self.assertTrue(same["warning"])
        shifted = np.concatenate([np.zeros((100, 2)), x[:-100]])
        al = compare_arrays(x, shifted, sr)
        self.assertEqual(al["lag_samples"], 100)
        self.assertLess(al["residual_db"], -80)

        sos = butter(2, [150, 400], btype="band", fs=sr, output="sos")
        y = x - .6 * sosfilt(sos, x, axis=0)
        changed = compare_arrays(x, y, sr)
        self.assertTrue(changed["changed"])
        self.assertFalse(changed["warning"])
        self.assertTrue(changed["largest_third_octave_moves"])

        louder = compare_arrays(x, x * 1.2, sr)
        self.assertTrue(louder["changed"])


if __name__ == "__main__":
    unittest.main()
