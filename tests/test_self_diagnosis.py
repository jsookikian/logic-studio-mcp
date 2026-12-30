import json
import logging
import tempfile
import unittest
from pathlib import Path

from logic_studio_mcp import log
from logic_studio_mcp.verify.diagnose import explain_last_failure, write_failure_bundle
from logic_studio_mcp.verify.ledger import FailureLedger
from logic_studio_mcp.verify.model import BlockedCase


class TestSelfDiagnosisAndLedger(unittest.TestCase):
    def test_trace_level_and_decision(self):
        self.assertEqual(log.parse_level("TRACE"), log.TRACE)
        self.assertLess(log.TRACE, logging.DEBUG)
        with tempfile.TemporaryDirectory() as td:
            log.configure(force=True, level="DEBUG", directory=td)
            self.assertTrue(log.S.debug)
            self.assertFalse(log.S.trace)
            log.decision(
                "unit.step",
                "chose inspector route",
                route="ax",
                chosen="ax_inspector",
                reason="mcu bank mismatch",
                candidates=[{"role": "AXButton", "title": "Mute", "value": "off", "rect": [0, 0, 10, 10]}],
                action="AXPress",
                ax_error=0,
                expected=True,
                observed=True,
            )
            log.configure(force=True, level="TRACE", directory=td)
            self.assertTrue(log.S.trace)
            lines = (Path(td) / "server.jsonl").read_text(encoding="utf-8").splitlines()
            dec = [json.loads(l) for l in lines if '"event": "decision"' in l or '"event":"decision"' in l]
            self.assertTrue(dec)
            self.assertEqual(dec[-1]["step"], "unit.step")
            self.assertEqual(dec[-1]["candidates_count"], 1)
            self.assertEqual(dec[-1]["ax_error"], 0)

    def test_failure_bundle_and_explain_last_failure(self):
        with tempfile.TemporaryDirectory() as td:
            runs = Path(td)
            run_dir = runs / "20261229-233500"
            log_path = runs / "server.jsonl"
            log_path.write_text(
                json.dumps({"case": "edit_marker", "step": "marker.edit_bar", "route": "ax", "expected": 19, "observed": 17, "message": "bar mismatch"}) + "\n",
                encoding="utf-8",
            )
            info = write_failure_bundle(
                run_dir,
                "edit_marker",
                {"tool": "edit_marker", "status": "fail", "error": "bar 17 != 19", "calls": []},
                capture_live=False,
                log_path=log_path,
            )
            bdir = Path(info["bundle_dir"])
            for fn in ("trace.jsonl", "ax_snapshot.json", "windows.json", "mcu_state.json", "failure.json", "summary.md"):
                self.assertTrue((bdir / fn).exists(), f"missing {fn}")
            self.assertEqual(len((bdir / "summary.md").read_text(encoding="utf-8").strip().splitlines()), 5)
            explained = explain_last_failure(runs_dir=str(runs))
            self.assertTrue(explained["found"])
            self.assertEqual(explained["case"], "edit_marker")
            self.assertEqual(explained["failure"]["failing_step"], "marker.edit_bar")
            self.assertEqual(explained["failure"]["expected"], 19)
            self.assertEqual(explained["failure"]["observed"], 17)

    def test_failure_ledger_incremental_and_flaky(self):
        with tempfile.TemporaryDirectory() as td:
            runs = Path(td)
            ledger = FailureLedger(runs)
            e1 = ledger.record("edit_marker", {"status": "fail", "error": "bar 17 != 19"}, bundle_info={"failing_step": "marker.edit_bar", "route": "ax", "bundle_dir": "/tmp/b1", "summary_md": "sum"})
            self.assertEqual(e1["consecutive_fails"], 1)
            self.assertFalse(e1["flaky"])
            self.assertTrue((runs / "ledger.json").exists())
            self.assertTrue((runs / "ledger.md").exists())
            # Pass resolves it
            e2 = ledger.record("edit_marker", {"status": "pass"})
            self.assertEqual(e2["status"], "resolved")
            self.assertEqual(e2["consecutive_passes"], 1)
            # Fail again marks it flaky!
            e3 = ledger.record("edit_marker", {"status": "fail", "error": "bar 17 != 19"})
            self.assertEqual(e3["status"], "fail")
            self.assertTrue(e3["flaky"])
            # Blocked case records blocked_by
            eb = ledger.record("delete_marker", {"status": "blocked", "blocked_by": "create_marker", "error": "blocked"})
            self.assertEqual(eb["status"], "blocked")
            self.assertEqual(eb["blocked_by"], "create_marker")

    def test_blocked_case_exception(self):
        exc = BlockedCase("missing setup", blocked_by="create_marker")
        self.assertEqual(exc.blocked_by, "create_marker")


if __name__ == "__main__":
    unittest.main()
