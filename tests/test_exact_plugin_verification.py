import unittest
from unittest.mock import patch, MagicMock
from logic_studio_mcp import plugins as P, postconditions_core as C
from logic_studio_mcp.exact_values import display_equal

class ExactPluginVerificationTests(unittest.TestCase):
    def parameter_check(self, displayed, requested="100 Hz"):
        with patch.object(P, "_get_logic_app", return_value=(None, object())), \
             patch.object(P, "_get_plugin_windows", return_value=[object()]), \
             patch.object(P, "_plugin_window_meta", return_value={"window_title": "Bass"}), \
             patch.object(P, "_parse_controls_rows", return_value=[
                 {"name": "Frequency", "role": "AXSlider", "value": 10, "value_description": displayed}]):
            return C.check("set_plugin_param",
                           {"track_name": "Bass", "slot_or_name": 1, "param_name": "Frequency",
                            "value_display": requested}, {"verified": True})

    def test_display_values_are_exact(self):
        self.assertEqual(self.parameter_check("100 Hz")["status"], "confirmed")
        self.assertEqual(self.parameter_check("102 Hz")["status"], "mismatch")
        self.assertEqual(self.parameter_check("1000 Hz", "1 kHz")["status"], "confirmed")
        self.assertFalse(display_equal("100 Hz", "100 ms"))

    def test_boolean_values(self):
        for value in (True, False):
            with patch.object(P, "_get_logic_app", return_value=(None, object())), \
                 patch.object(P, "_get_plugin_windows", return_value=[object()]), \
                 patch.object(P, "_plugin_window_meta", return_value={"window_title": "Bass"}), \
                 patch.object(P, "_parse_controls_rows", return_value=[
                     {"name": "Power", "role": "AXCheckBox", "value": value, "value_description": None}]):
                r = C.check("set_plugin_param", {"track_name": "Bass", "slot_or_name": 1,
                            "param_name": "Power", "value": value}, {})
                self.assertEqual(r["status"], "confirmed")

    def test_solver_does_not_stop_at_nearby_value(self):
        state = {"raw": 50.0}
        def write(v):
            state["raw"] = v
        result = P._solve_slider_raw_for_display(
            lambda: f"{round(state['raw'] * 2)} Hz", write, 0, 100, "100 Hz",
            current_raw=51, exact=True)
        self.assertFalse(result["converged"] and result["display_after"] != "100 Hz")
        state["raw"] = 50.5
        result = P._solve_slider_raw_for_display(
            lambda: f"{round(state['raw'] * 2)} Hz", write, 0, 100, "100 Hz",
            current_raw=50.5, exact=True)
        self.assertTrue(result["converged"])
        self.assertEqual(state["raw"] * 2, 100)

    def test_auxiliary_insertion_reads_slot(self):
        obs = {"source": "mixer_ax_slots", "slots": [{"slot": 1, "name": "audio plug-in", "bypassed": None}]}
        with patch.object(C, "_fresh_verification_slots", return_value=obs), \
             patch.object(P, "read_mixer_slot_details", return_value={"slot": 1, "name": "ChromaVerb", "bypassed": False}):
            r = C.check("insert_plugin", {"track_name": "Aux 4", "plugin_name": "ChromaVerb"}, {}, {"count": 0})
        self.assertEqual(r["status"], "confirmed")

    def test_bypass_uses_fresh_slot(self):
        for actual, status in ((True, "confirmed"), (False, "mismatch")):
            def read(_):
                return {"source": "inspector_ax_slots", "slots": [
                    {"slot": 1, "name": "Channel EQ", "bypassed": actual}]}
            with patch.object(C, "_fresh_verification_slots", side_effect=read), patch.object(C.time, "sleep"):
                r = C.check("toggle_plugin_bypass",
                            {"track_name": "Bass", "slot_or_name": 1, "bypassed": True},
                            {"slot": 1, "plugin_name": "Channel EQ"})
            self.assertEqual(r["status"], status)

if __name__ == "__main__":
    unittest.main()
