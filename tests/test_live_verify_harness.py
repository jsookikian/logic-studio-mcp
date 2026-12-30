"""Offline unit tests for the live verification harness (never touches Logic Pro)."""
from __future__ import annotations

import json
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace

from logic_studio_mcp.verify import registry
from logic_studio_mcp.verify.audio import audio_stats, write_tone
from logic_studio_mcp.verify.model import Ctx, SkipCase, check
from logic_studio_mcp.verify.report import render_markdown, update_status_registry, write_reports
from logic_studio_mcp.verify.runner import previous_failures, select_tools
from logic_studio_mcp.verify.safety import SafetyError, ScratchGuard, ensure_scratch_file, is_scratch


class CoverageTests(unittest.TestCase):
    def test_every_registered_tool_has_a_verification_case(self):
        tools = registry.registered_tools()
        cases = registry.load_cases()
        cov = registry.coverage(tools, cases)
        self.assertEqual(cov["missing"], [], f"tools without a verification case: {cov['missing']}")
        self.assertGreaterEqual(len(tools), 100)

    def test_missing_case_is_reported(self):
        cov = registry.coverage({"a": 1, "b": 2}, {"a": object(), "zzz": object()})
        self.assertEqual(cov["missing"], ["b"])
        self.assertEqual(cov["orphan_cases"], ["zzz"])
        self.assertEqual(cov["covered"], ["a"])

    def test_cases_are_ordered_by_dependency(self):
        cases = registry.load_cases()
        ordered = [c.tool for c in registry.order_cases(list(cases.values()))]
        self.assertLess(ordered.index("create_audio_track"), ordered.index("set_fader_db"))
        self.assertLess(ordered.index("import_audio_file"), ordered.index("set_region_gain"))
        self.assertEqual(ordered[-1], "close_project_without_saving")

    def test_destructive_cases_exist_for_confirm_tools(self):
        tools = registry.registered_tools()
        cases = registry.load_cases()
        import inspect
        for name, t in tools.items():
            params = inspect.signature(t.fn).parameters
            if any(p == "confirm" or p.startswith("confirm_") for p in params):
                self.assertTrue(cases[name].destructive, f"{name} has a confirm flag but its case is not marked destructive")


class ResourceCoverageTests(unittest.TestCase):
    def test_every_registered_resource_has_a_verification_case(self):
        from logic_studio_mcp.verify.cases_resources import RESOURCE_CASES, registered_resources
        from logic_studio_mcp.verify.runner import resource_coverage
        res = registered_resources()
        self.assertGreaterEqual(len(res), 12)
        self.assertEqual(resource_coverage(res, RESOURCE_CASES)["missing"], [])


class OutcomeAuditTests(unittest.TestCase):
    def test_audit_flags_confirmed_dry_run(self):
        from logic_studio_mcp.verify.cases_support import audit_outcomes, expect_write
        from logic_studio_mcp.verify.model import VerifyFailure
        bad = [{"tool": "x", "result": {"dry_run": True, "outcome": {"status": "confirmed"}}}]
        self.assertTrue(audit_outcomes(bad))
        self.assertEqual(audit_outcomes([{"tool": "x", "result": {"dry_run": True, "outcome": {"status": "planned"}}}]), [])
        with self.assertRaises(VerifyFailure):
            expect_write({"outcome": {"status": "confirmed"}}, "x", changed=False)
        expect_write({"outcome": {"status": "confirmed"}}, "x", changed=True)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.cases = registry.load_cases()
        self.tools = sorted(registry.registered_tools())

    def test_only(self):
        sel = select_tools(self.tools, self.cases, ["undo,redo", "set_mute"], None, False, Path("/nonexistent"))
        self.assertEqual(sorted(sel), ["redo", "set_mute", "undo"])

    def test_module(self):
        sel = select_tools(self.tools, self.cases, None, ["offline"], False, Path("/nonexistent"))
        self.assertIn("analyze_mix", sel)
        self.assertNotIn("undo", sel)

    def test_since_failed(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            (runs / "20260101-000000").mkdir()
            (runs / "20260101-000000" / "report.json").write_text(json.dumps({"results": [
                {"tool": "undo", "status": "fail"}, {"tool": "redo", "status": "pass"}, {"tool": "set_pan", "status": "skip"}]}))
            self.assertEqual(previous_failures(runs), {"undo", "set_pan"})
            sel = select_tools(self.tools, self.cases, None, None, True, runs)
            self.assertEqual(sorted(sel), ["set_pan", "undo"])


class ScratchGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.scratch = Path(self.tmp.name) / "_lsm_verify_scratch.logicx"

    def tearDown(self):
        self.tmp.cleanup()

    def _guard(self, states, calls):
        it = iter(states)
        last = {"s": states[-1]}

        def get_state():
            try:
                last["s"] = next(it)
            except StopIteration:
                pass
            return last["s"]

        def opener(path):
            calls.append(("open", path))
            last["s"] = {"running": True, "open": True, "title": "_lsm_verify_scratch", "project_path": path}
            states.append(last["s"])
            return {"ok": True}

        def closer():
            calls.append(("close", last["s"].get("title")))
            return {"ok": True}

        return ScratchGuard(self.scratch, get_state=get_state, open_project=opener, close_without_saving=closer)

    def test_refuses_when_another_project_is_open(self):
        calls = []
        g = self._guard([{"running": True, "open": True, "title": "Some User Song", "project_path": "/x/Some User Song.logicx"}], calls)
        with self.assertRaises(SafetyError):
            g.prepare()
        self.assertEqual(calls, [])

    def test_refuses_when_logic_not_running(self):
        g = self._guard([{"running": False, "open": False}], [])
        with self.assertRaises(SafetyError):
            g.check_front()

    def test_creates_scratch_from_template_and_opens_it(self):
        tpl = Path(self.tmp.name) / "Generic.logicx"
        (tpl / "Alternatives").mkdir(parents=True)
        calls = []
        g = ScratchGuard(self.scratch, template=tpl,
                         get_state=lambda: {"running": True, "open": False},
                         open_project=lambda p: calls.append(("open", p)) or {"ok": True},
                         close_without_saving=lambda: {"ok": True})
        # after opening, state should report scratch; emulate by switching state
        state = {"running": True, "open": False}
        g._get_state = lambda: state

        def opener(p):
            calls.append(("open", p))
            state.update(open=True, title="_lsm_verify_scratch", project_path=p)
            return {"ok": True}
        g._open = opener
        info = g.prepare()
        self.assertTrue(info["created"])
        self.assertTrue(self.scratch.is_dir())
        self.assertEqual(calls, [("open", str(self.scratch))])

    def test_missing_template_raises(self):
        with self.assertRaises(SafetyError):
            ensure_scratch_file(self.scratch, template=Path(self.tmp.name) / "nope.logicx")

    def test_teardown_closes_only_scratch(self):
        calls = []
        g = self._guard([{"running": True, "open": True, "title": "User Project", "project_path": "/x/User Project.logicx"}], calls)
        res = g.teardown()
        self.assertFalse(res["closed"])
        self.assertEqual(calls, [])
        g2 = self._guard([{"running": True, "open": True, "title": "_lsm_verify_scratch - Tracks",
                           "project_path": str(self.scratch)},
                          {"running": True, "open": False}], calls)
        res2 = g2.teardown()
        self.assertEqual(calls, [("close", "_lsm_verify_scratch - Tracks")])
        self.assertTrue(res2["closed"])

    def test_is_scratch(self):
        self.assertTrue(is_scratch({"open": True, "title": "_lsm_verify_scratch – Tracks"}, self.scratch))
        self.assertFalse(is_scratch({"open": True, "title": "Untitled"}, self.scratch))
        self.assertFalse(is_scratch({"open": False, "title": "_lsm_verify_scratch"}, self.scratch))


class ModelTests(unittest.TestCase):
    def test_ctx_records_calls_and_errors(self):
        def ok(x: int = 1):
            return {"ok": True, "x": x}

        def bad():
            raise ValueError("Master is read-only")

        ctx = Ctx(tools={"ok": SimpleNamespace(fn=ok), "bad": SimpleNamespace(fn=bad)},
                  run_dir=Path(tempfile.mkdtemp()), scratch=Path("/tmp/s.logicx"))
        self.assertEqual(ctx.call("ok", x=3), {"ok": True, "x": 3})
        self.assertIn("Master", ctx.call_expect_error("bad"))
        self.assertIsNone(ctx.call_expect_error("ok"))
        self.assertEqual(len(ctx.calls), 3)
        with self.assertRaises(AssertionError):
            ctx.call("missing")

    def test_async_tool(self):
        async def areload():
            return {"ok": True}
        ctx = Ctx(tools={"r": SimpleNamespace(fn=areload)}, run_dir=Path("."), scratch=Path("."))
        self.assertEqual(ctx.call("r"), {"ok": True})

    def test_check_and_skip(self):
        with self.assertRaises(AssertionError):
            check(False, "nope")
        self.assertTrue(issubclass(SkipCase, Exception))


class AudioTests(unittest.TestCase):
    def test_tone_and_stats(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_tone(Path(d) / "t.wav", seconds=2.0)
            with wave.open(str(p)) as w:
                self.assertEqual(w.getnchannels(), 2)
            st = audio_stats(p)
            self.assertTrue(st["readable"])
            self.assertAlmostEqual(st["duration_s"], 2.0, places=2)
            self.assertFalse(st["silent"])
            s = write_tone(Path(d) / "s.wav", seconds=1.0, amplitude=0.0)
            self.assertTrue(audio_stats(s)["silent"])
            self.assertFalse(audio_stats(Path(d) / "missing.wav")["exists"])


class ReportTests(unittest.TestCase):
    def _report(self):
        return {
            "date": "2026-01-01T00:00:00-05:00", "logic_version": "11.2.2", "scratch": "/s",
            "registered_tools": ["undo", "redo", "brand_new_tool"],
            "missing_cases": ["brand_new_tool"],
            "results": [
                {"tool": "undo", "status": "pass", "duration_s": 1.0, "evidence": {"names": []}},
                {"tool": "redo", "status": "fail", "duration_s": 2.0, "error": "boom"},
            ],
        }

    def test_reports_and_registry(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            paths = write_reports(root / "run", self._report())
            self.assertTrue(Path(paths["json"]).is_file())
            md = Path(paths["markdown"]).read_text()
            self.assertIn("| undo | pass |", md)
            self.assertIn("brand_new_tool", md)
            update_status_registry(self._report(), root)
            st = json.loads((root / "verify" / "status.json").read_text())
            self.assertTrue(st["tools"]["undo"]["live_verified"])
            self.assertEqual(st["tools"]["redo"]["status"], "fail")
            self.assertEqual(st["tools"]["brand_new_tool"]["status"], "no_case")
            self.assertEqual(st["logic_version"], "11.2.2")
            self.assertTrue((root / "docs" / "TOOL_STATUS.md").is_file())
            # a later partial run keeps earlier results
            rep2 = self._report()
            rep2["results"] = [{"tool": "redo", "status": "pass"}]
            rep2["missing_cases"] = []
            update_status_registry(rep2, root)
            st = json.loads((root / "verify" / "status.json").read_text())
            self.assertTrue(st["tools"]["undo"]["live_verified"])
            self.assertTrue(st["tools"]["redo"]["live_verified"])

    def test_render(self):
        self.assertIn("Live verification report", render_markdown(self._report()))


if __name__ == "__main__":
    unittest.main()
