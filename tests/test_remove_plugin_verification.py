import unittest
from unittest.mock import patch
from logic_studio_mcp import postconditions_core as C


class RemovalVerificationTests(unittest.TestCase):
    def run_check(self, target, before, after):
        chains = [
            {"source": "mixer_slot_plugin_details", "names": before},
            {"source": "mixer_slot_plugin_details", "names": after},
        ]
        state = {"i": 0}

        def read(_track):
            i = min(state["i"], 1)
            state["i"] += 1
            return chains[i]

        kw = {"track_name": "Aux 4", "slot_or_name": target}
        with patch.object(C, "read_plugins", return_value={"source": "mixer_ax_slots", "slots": []}), \
             patch.object(C, "_removal_chain", side_effect=read), \
             patch.object(C.time, "sleep"):
            snap = C.snapshot_before("remove_plugin", kw)
            return C.check("remove_plugin", kw, {"verified": True}, snap)

    def test_removed_numbered_plugin(self):
        r = self.run_check(2, ["chromaverb", "gain"], ["chromaverb"])
        self.assertEqual(r["status"], "confirmed")

    def test_removed_named_plugin(self):
        r = self.run_check("Gain", ["gain"], [])
        self.assertEqual(r["status"], "confirmed")

    def test_wrong_plugin_removed(self):
        r = self.run_check(2, ["chromaverb", "gain"], ["gain"])
        self.assertEqual(r["status"], "mismatch")

    def test_nothing_removed(self):
        r = self.run_check(1, ["chromaverb"], ["chromaverb"])
        self.assertEqual(r["status"], "mismatch")

    def test_unreadable_plugin(self):
        r = self.run_check(2, ["chromaverb", "gain"], [""])
        self.assertEqual(r["status"], "unverified")


if __name__ == "__main__":
    unittest.main()
