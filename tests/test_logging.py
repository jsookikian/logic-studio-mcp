"""Offline tests for structured logging, tracing and verifier progress."""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from logic_studio_mcp import log, outcome, support


class LoggingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.logs = self.root / "logs"
        self.config = self.root / "config"
        self.config.mkdir()
        keys = {k: v for k, v in os.environ.items()
                if k not in ("LOGIC_MCP_LOG_LEVEL", "LOGIC_MCP_STDERR_LOG_LEVEL",
                             "LOGIC_MCP_SCREENSHOT_ON_FAILURE")}
        keys.update({"LOGIC_MCP_LOG_DIR": str(self.logs), "LOGIC_MCP_CONFIG_DIR": str(self.config),
                     "LOGIC_MCP_STATE_DIR": str(self.root / "state"),
                     "LOGIC_MCP_STDERR_LOG_LEVEL": "OFF"})
        self.env = mock.patch.dict(os.environ, keys, clear=True)
        self.env.start()
        log.S.overrides.clear()
        log.configure(force=True)

    def tearDown(self):
        if log.S.verifier is not None:
            live = getattr(log.S.verifier, "close_live", None)
            log._detach_verify()
            if live:
                live()
        self.env.stop()
        log.S.overrides.clear()
        log.configure(force=True)
        self.tmp.cleanup()

    def set_level(self, level):
        os.environ["LOGIC_MCP_LOG_LEVEL"] = level
        log.configure(force=True)

    def records(self):
        out = []
        for p in reversed(log.log_files(self.logs)):
            out.extend(json.loads(line) for line in p.read_text().splitlines() if line)
        return out


class RedactionTests(LoggingBase):
    def test_redacts_home_and_secrets(self):
        home = str(Path.home())
        data = log.redact({
            "path": f"{home}/Music/a.wav",
            "other": "/Users/anotherperson/Music/b.wav",
            "nested": {"api_key": "abc123", "password": "hunter2"},
            "message": "token=xyz987 Authorization: Bearer verysecret",
            "url": "https://user:pass123@example.org/x",
            "command": ["curl", "--token", "cmdsecret"],
            "key": "C major",
            "email": "person@example.com",
        })
        text = json.dumps(data)
        self.assertEqual(data["path"], "~/Music/a.wav")
        self.assertEqual(data["other"], "~/Music/b.wav")
        for secret in ("anotherperson", "abc123", "hunter2", "xyz987", "verysecret", "pass123",
                       "cmdsecret", "person@example.com", home):
            self.assertNotIn(secret, text)
        self.assertEqual(data["key"], "C major")

    def test_tool_records_and_exceptions_are_redacted(self):
        self.set_level("DEBUG")

        def fail(path, password=None):
            raise ValueError(f"cannot open {path}; password={password}")

        with self.assertRaises(ValueError):
            log.wrap_tool("failing_tool", fail)(path=f"{Path.home()}/x", password="topsecret")
        raw = (self.logs / "server.jsonl").read_text()
        self.assertNotIn(str(Path.home()), raw)
        self.assertNotIn("topsecret", raw)
        end = self.records()[-1]
        self.assertEqual(end["status"], "failed")
        self.assertEqual(end["error_type"], "ValueError")
        self.assertIn("traceback", end)

    def test_traceback_only_at_debug(self):
        def fail():
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            log.wrap_tool("failing_tool", fail)()
        self.assertNotIn("traceback", self.records()[-1])

    def test_large_and_cyclic_values_are_bounded(self):
        cyclic = []
        cyclic.append(cyclic)
        log.redact(cyclic)
        self.assertLess(len(json.dumps(log.summary({"items": ["x" * 1000] * 100}))), 1200)


class ConfigAndRotationTests(LoggingBase):
    def test_config_and_environment_precedence(self):
        (self.config / "config.toml").write_text(
            '[logging]\nlevel = "DEBUG"\nmax_bytes = 2048\nbackup_count = 2\nscreenshot_on_failure = true\n')
        os.environ.pop("LOGIC_MCP_STDERR_LOG_LEVEL")
        cfg = log.configure(force=True)
        self.assertEqual(cfg["level"], logging.DEBUG)
        self.assertEqual(cfg["stderr_level"], logging.INFO)
        self.assertEqual(cfg["max_bytes"], 2048)
        self.assertEqual(cfg["backup_count"], 2)
        self.assertTrue(cfg["screenshot_on_failure"])
        self.set_level("WARNING")
        self.assertEqual(log.S.config["level"], logging.WARNING)
        self.assertEqual(log.S.config["stderr_level"], logging.WARNING)
        log.configure(force=True)
        ours = [h for h in logging.getLogger("logic_studio_mcp").handlers if getattr(h, "_logic_handler", False)]
        self.assertEqual(len(ours), 2)

    def test_rotation_keeps_configured_backups(self):
        h = log.RotatingJSONHandler(self.root / "rot" / "server.jsonl", max_bytes=600, backup_count=2)
        try:
            for i in range(30):
                rec = logging.LogRecord("logic_studio_mcp", logging.INFO, __file__, 0, f"record {i} " + "x" * 80, (), None)
                h.handle(rec)
        finally:
            h.close()
        files = sorted(p.name for p in (self.root / "rot").iterdir() if not p.name.endswith(".lock"))
        self.assertEqual(files, ["server.jsonl", "server.jsonl.1", "server.jsonl.2"])
        lines = [json.loads(l) for l in (self.root / "rot" / "server.jsonl").read_text().splitlines()]
        self.assertIn("record 29", lines[-1]["message"])
        for name in files:
            self.assertLessEqual((self.root / "rot" / name).stat().st_size, 600)

    def test_recent_logs_reads_rotated_files_and_filters(self):
        log.configure(force=True, max_bytes=700, backup_count=20)

        def good(track_name="a"):
            return {"outcome": {"status": "confirmed", "before": 1, "after": 2}}

        def bad():
            return {"ok": False, "error": "nope"}

        g = log.wrap_tool("set_a", good)
        b = log.wrap_tool("set_b", bad)
        for _ in range(3):
            g()
            b()
        self.assertGreater(len(log.log_files()), 1)
        warnings = log.read_recent_logs()
        self.assertEqual(warnings["count"], 3)
        self.assertTrue(all(r["tool"] == "set_b" for r in warnings["records"]))
        cid = warnings["records"][0]["call_id"]
        trace = log.read_recent_logs(level="DEBUG", call_id=cid)
        self.assertEqual([r["event"] for r in trace["records"]], ["tool.start", "tool.end"])
        limited = log.read_recent_logs(level="INFO", tool="set_a", limit=2)
        self.assertEqual(limited["count"], 2)
        self.assertTrue(limited["truncated"])
        self.assertFalse(log.read_recent_logs(level="bogus")["ok"])

    def test_support_bundle_contains_redacted_structured_logs(self):
        log.wrap_tool("set_a", lambda path: {"outcome": {"status": "confirmed"}})(path="x")
        rotated = self.logs / "server.jsonl.1"
        rotated.write_text(json.dumps({"message": "opened /Users/anotherperson/a", "password": "bundle-secret"}) + "\n")
        out = self.root / "bundle.zip"
        with mock.patch.object(support, "diagnostics", return_value={"source": "test", "checks": []}):
            result = support.support_bundle(str(out))
        self.assertTrue(result["ok"])
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            self.assertIn("logs/structured/server.jsonl", names)
            self.assertIn("logs/structured/server.jsonl.1", names)
            content = z.read("logs/structured/server.jsonl").decode() + z.read("logs/structured/server.jsonl.1").decode()
            self.assertIn("set_a", content)
            self.assertNotIn("anotherperson", content)
            self.assertNotIn("bundle-secret", content)
            for line in content.splitlines():
                json.loads(line)


class TracingTests(LoggingBase):
    def test_call_id_propagates_to_helpers_and_routes(self):
        from logic_studio_mcp.routes import RouteResult, dispatch_route

        self.set_level("DEBUG")

        @log.traced("mcu", "mcu.send", args=(0,))
        def send(data):
            return True

        def helper():
            send(b"\x01\x02")
            th = threading.Thread(target=log.run_in_context(lambda: send(b"\x03")))
            th.start()
            th.join()
            log.subprocess_run([sys.executable, "-c", "pass"], timeout=10)
            dispatch_route("test.operation", {
                "osc": lambda: RouteResult("osc", "not_applicable", detail="unavailable"),
                "ax_window": lambda: RouteResult("ax_window", "confirmed"),
            }, config_dir=self.config, env={})
            return {"outcome": {"status": "confirmed", "before": {"db": 0}, "after": {"db": -3}}}

        log.wrap_tool("set_fader_db", helper)()
        rows = self.records()
        ids = {r["call_id"] for r in rows}
        self.assertEqual(len(ids), 1)
        self.assertIsNotNone(next(iter(ids)))
        self.assertEqual(rows[0]["event"], "tool.start")
        end = rows[-1]
        self.assertEqual(end["event"], "tool.end")
        self.assertEqual(end["status"], "confirmed")
        self.assertEqual(end["route"], "ax")
        self.assertEqual(end["before"], {"db": 0})
        self.assertEqual(end["after"], {"db": -3})
        self.assertEqual(end["fallbacks"][0]["from"], "osc")
        self.assertGreaterEqual(end["duration_ms"], 0)
        steps = [r for r in rows if r["event"] == "step"]
        self.assertEqual(len(steps), 2)
        self.assertTrue(all("duration_ms" in r for r in steps))
        self.assertTrue(any(r["event"] == "subprocess" for r in rows))
        self.assertIsNone(log.current_call())

        log.wrap_tool("second", lambda: {"ok": True})()
        self.assertNotEqual(self.records()[-1]["call_id"], end["call_id"])

    def test_disabled_debug_does_not_format_helper_data(self):
        self.assertFalse(log.S.debug)
        helper = log.traced("ax", "ax.set", args=(0, 1))(lambda a, b: "done")
        reader = log.ax_read(lambda el, name: 1)

        def tool():
            with mock.patch.object(log, "_detail_value", side_effect=AssertionError("formatted")), \
                 mock.patch.object(log, "_ax_debug", side_effect=AssertionError("formatted")):
                self.assertEqual(helper(object(), object()), "done")
                self.assertEqual(reader(object(), "AXTitle"), 1)
            return {"ok": True}

        log.wrap_tool("get_x", tool)()
        rows = self.records()
        self.assertEqual([r["event"] for r in rows], ["tool.start", "tool.end"])
        self.assertEqual(rows[-1]["routes"], ["ax"])

    def test_timeouts_and_failure_diagnostics(self):
        state = {"frontmost_window": {"title": "Project"}, "dialogs": [], "focused_element": None,
                 "project": "Project"}
        log.configure(force=True, capture_logic_state=True, screenshot_on_failure=True)

        @log.traced("osc", "osc.wait_for_echo", none_timeout=True)
        def wait():
            return None

        def tool():
            wait()
            try:
                log.subprocess_run(["fake"], timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
            return {"ok": False, "error": "failed"}

        def fake_capture(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"png")
            return SimpleNamespace(returncode=0)

        with mock.patch.object(log, "_collect_logic_state", return_value=state), \
             mock.patch.object(log, "_original_subprocess_run", side_effect=fake_capture) as cap, \
             mock.patch.object(log.subprocess, "run", side_effect=subprocess.TimeoutExpired(["fake"], 0.1)):
            log.wrap_tool("set_x", tool)()
        end = self.records()[-1]
        self.assertEqual(end["timeout_hits"], 2)
        self.assertEqual(end["logic_state"]["project"], "Project")
        self.assertTrue(end["screenshot"].endswith(".png"))
        self.assertEqual(cap.call_args.args[0][:2], ["screencapture", "-x"])
        self.assertIn("timeout", cap.call_args.kwargs)

    def test_nested_and_async_calls(self):
        inner = log.wrap_tool("inner", lambda: {"verified": True})

        async def outer(ctx=None):
            inner()
            return {"ok": True, "verified": True}

        asyncio.run(log.wrap_tool("outer", outer)(ctx=object()))
        ends = {r["tool"]: r for r in self.records() if r["event"] == "tool.end"}
        self.assertEqual(ends["inner"]["parent_call_id"], ends["outer"]["call_id"])
        self.assertEqual(ends["outer"]["args"], {})

    def test_all_registered_tools_are_logged_and_log_reads_keep_guard(self):
        from logic_studio_mcp import resources, server

        tools = server.mcp._tool_manager._tools
        self.assertTrue(all(getattr(t.fn, "__logging_wrapped__", False) for t in tools.values()))
        self.assertIn("get_recent_logs", tools)
        self.assertIn("logic://logs/recent", resources.RESOURCE_URIS)
        before = outcome.guard_status()
        try:
            outcome.mark_state_unknown("set_mute", "test")
            result = tools["get_recent_logs"].fn(level="INFO", limit=5)
            self.assertTrue(result["ok"])
            self.assertTrue(outcome.guard_status()["unknown"])
        finally:
            if not before.get("unknown"):
                outcome.clear_state_unknown("test")


class VerifierProgressTests(LoggingBase):
    def test_progress_json_run_log_and_summary(self):
        from logic_studio_mcp.verify import runner

        runs = self.root / "runs"
        run_dir = runs / "20260101-000000"
        run_dir.mkdir(parents=True)

        @log.verify_case("tool")
        def one(tool, run_dir):
            log.wrap_tool(tool, lambda: {"verified": True})()
            return {"tool": tool, "status": "pass", "duration_s": 0.412}

        @log.verify_run
        def fake_run():
            live = runner._LiveLogger(run_dir, runs, total=3, started_at="2026-01-01T00:00:00-05:00")
            initial = json.loads((run_dir / "progress.json").read_text())
            self.assertEqual(initial["done"], 0)
            live.start_case("set_fader_db", 10)
            self.assertEqual(json.loads((run_dir / "progress.json").read_text())["current_case"], "set_fader_db")
            live.step(f"open {Path.home()}/secret-file")
            live.record("set_fader_db", one("set_fader_db", run_dir))
            p = json.loads((run_dir / "progress.json").read_text())
            self.assertEqual((p["done"], p["pass"]), (1, 1))
            self.assertIsInstance(p["eta_s"], float)
            live.record("bounce_section", {"status": "fail", "timed_out": True, "error": "timed out", "duration_s": 2})
            live.record("other", {"status": "skip", "reason": "missing fixture", "duration_s": 0})
            live.close()
            return 1, {}

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fake_run()
        p = json.loads((run_dir / "progress.json").read_text())
        for key in ("total", "done", "pass", "fail", "skip", "timeouts", "current_case", "started_at",
                    "elapsed_s", "eta_s", "last_failures"):
            self.assertIn(key, p)
        self.assertEqual((p["total"], p["done"], p["pass"], p["fail"], p["skip"], p["timeouts"]),
                         (3, 3, 1, 1, 1, 1))
        self.assertIsNone(p["current_case"])
        self.assertEqual(p["state"], "finished")
        self.assertEqual(p["eta_s"], 0.0)
        self.assertEqual(p["last_failures"][0]["case"], "bounce_section")
        self.assertEqual((runs / "latest").resolve(), run_dir.resolve())
        text = (run_dir / "run.log").read_text()
        self.assertIn("[case=set_fader_db]", text)
        self.assertIn("Verification summary", text)
        self.assertNotIn(str(Path.home()), text)
        self.assertIn("[1/3] set_fader_db PASS 412ms", out.getvalue())
        self.assertIn("slowest cases:", out.getvalue())
        self.assertIsNone(log.S.verifier)

    def test_interrupted_run_is_marked(self):
        from logic_studio_mcp.verify import runner

        run_dir = self.root / "runs" / "run"
        run_dir.mkdir(parents=True)

        @log.verify_run
        def fake_run():
            runner._LiveLogger(run_dir, run_dir.parent, total=1, started_at="now")
            raise KeyboardInterrupt

        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            fake_run()
        self.assertEqual(json.loads((run_dir / "progress.json").read_text())["state"], "interrupted")

    def test_logging_verification_cases_offline(self):
        from logic_studio_mcp.verify import cases_logging, cases_resources, registry
        from logic_studio_mcp.verify.model import Ctx

        ctx = Ctx(tools=registry.registered_tools(), run_dir=self.root, scratch=self.root / "scratch")
        cases_logging.c_get_recent_logs(ctx)
        cases_resources.r_logs_recent(ctx)


if __name__ == "__main__":
    unittest.main()
