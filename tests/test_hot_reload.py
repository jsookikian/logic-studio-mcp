"""Hot-reload tests, isolated in a subprocess running a temporary copy of the package."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


SCENARIOS = r'''
import asyncio, os, sys, time, unittest
from pathlib import Path
from unittest import mock

from logic_studio_mcp import server as srv
from logic_studio_mcp import _runtime, hot_reload

ROOT = Path(srv.__file__).parent


class ReloadTests(unittest.TestCase):
    def setUp(self):
        self.created = []
        self.original = {}

    def tearDown(self):
        hot = sys.modules["logic_studio_mcp.hot_reload"]
        hot.stop_watcher()
        for p, data in self.original.items():
            p.write_bytes(data)
        for p in self.created:
            if p.exists():
                p.unlink()
        result = hot.reload_all()
        self.assertTrue(result["ok"], result)

    def write(self, name, text):
        p = ROOT / name
        if p.exists() and p not in self.original:
            self.original[p] = p.read_bytes()
        elif not p.exists():
            self.created.append(p)
        p.write_text(text)
        return p

    def reload(self, **kw):
        return sys.modules["logic_studio_mcp.hot_reload"].reload_all(**kw)

    def tools(self):
        return _runtime.mcp._tool_manager._tools

    def test_reload_keeps_count_and_preserves_connection(self):
        live = srv.mcp
        mcu = srv._mcu
        port = object()
        mcu._midi_in = None
        mcu._midi_out = port
        mcu._connected = True
        try:
            count = len(live._tool_manager._tools)
            old_analyze = sys.modules["logic_studio_mcp.analyze"].analyze_mix
            result = asyncio.run(self.tools()["reload_server"].fn())
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["tool_count_before"], count)
            self.assertEqual(result["tool_count_after"], count)
            self.assertEqual(result["added_tools"], [])
            self.assertEqual(result["removed_tools"], [])
            self.assertEqual(result["errors"], [])
            self.assertIs(srv.mcp, live)
            self.assertIs(srv._mcu, mcu)
            self.assertIs(mcu._midi_out, port)
            self.assertTrue(mcu._connected)
            self.assertIs(mcu.__class__, sys.modules["logic_studio_mcp.mcu"].LogicMcu)
            for name in ("automation", "plugins", "routing"):
                self.assertIs(sys.modules["logic_studio_mcp." + name]._BOUND_MCU, mcu)
            self.assertIs(sys.modules["logic_studio_mcp._runtime"], _runtime)
            self.assertIsNot(old_analyze, sys.modules["logic_studio_mcp.analyze"].analyze_mix)
            order = result["reloaded_modules"]
            self.assertEqual(order[-1], "logic_studio_mcp.server")
            self.assertNotIn("logic_studio_mcp._runtime", order)
            self.assertLess(order.index("logic_studio_mcp.plugins"), order.index("logic_studio_mcp.appearance"))
        finally:
            mcu._midi_out = None
            mcu._connected = False

    def test_new_extension_tool_and_removal(self):
        live = srv.mcp
        p = self.write("_reload_fixture.py", """
def register_mcp_tools(mcp):
    @mcp.tool()
    def reload_fixture_tool() -> str:
        \"\"\"Temporary test tool.\"\"\"
        return "one"
""")
        result = asyncio.run(self.tools()["reload_server"].fn())
        self.assertTrue(result["ok"], result)
        self.assertIn("reload_fixture_tool", result["added_tools"])
        self.assertEqual(live._tool_manager._tools["reload_fixture_tool"].fn(), "one")

        # Same-size edit must still be picked up.
        p.write_text(p.read_text().replace('return "one"', 'return "two"'))
        result = self.reload()
        self.assertTrue(result["ok"], result)
        self.assertEqual(live._tool_manager._tools["reload_fixture_tool"].fn(), "two")

        p.unlink()
        result = self.reload()
        self.assertTrue(result["ok"], result)
        self.assertIn("reload_fixture_tool", result["removed_tools"])
        self.assertNotIn("reload_fixture_tool", live._tool_manager._tools)

    def test_tool_added_directly_to_server(self):
        p = ROOT / "server.py"
        text = p.read_text()
        marker = "_install_hot_reload()\n"
        self.assertIn(marker, text)
        addition = '@mcp.tool()\ndef another_fixture_tool() -> int:\n    """Temporary test tool."""\n    return 3\n\n\n'
        self.write("server.py", text.replace(marker, addition + marker, 1))
        result = self.reload()
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.tools()["another_fixture_tool"].fn(), 3)

    def test_failed_reload_restores_previous_state(self):
        for broken in ("this is not valid python !!!\n", "raise RuntimeError('broken import')\n"):
            with self.subTest(broken=broken):
                live = srv.mcp
                before = dict(live._tool_manager._tools)
                old_fn = sys.modules["logic_studio_mcp.analyze"].analyze_mix
                mcu = srv._mcu
                old_cls = mcu.__class__
                # Change an earlier module too, to verify a partial reload is rolled back.
                self.write("_reload_fixture.py", broken)
                result = self.reload()
                self.assertFalse(result["ok"])
                self.assertTrue(result["errors"])
                self.assertEqual(result["errors"][0]["module"], "logic_studio_mcp._reload_fixture")
                self.assertEqual(dict(live._tool_manager._tools), before)
                self.assertIs(sys.modules["logic_studio_mcp.analyze"].analyze_mix, old_fn)
                self.assertIs(srv.mcp, live)
                self.assertIs(mcu.__class__, old_cls)
                self.assertNotIn("logic_studio_mcp._reload_fixture", sys.modules)
                self.assertEqual(result["tool_count_before"], result["tool_count_after"])

    def test_reload_waits_for_active_tool(self):
        with _runtime.condition:
            _runtime.active_calls += 1
        try:
            result = self.reload(timeout=0.01)
            self.assertFalse(result["ok"])
        finally:
            with _runtime.condition:
                _runtime.active_calls -= 1

    def test_notifications(self):
        class Session:
            count = 0
            async def send_tool_list_changed(self):
                self.count += 1

        class Ctx:
            session = Session()

        ctx = Ctx()
        hot = sys.modules["logic_studio_mcp.hot_reload"]
        try:
            result = asyncio.run(self.tools()["reload_server"].fn(ctx=ctx))
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["clients_notified"])
            self.assertEqual(ctx.session.count, 1)
            self.assertTrue(_runtime.mcp._lowlevel_server.create_initialization_options().capabilities.tools.list_changed)
        finally:
            _runtime.sessions.clear()
            _runtime.loop = None

    def test_watcher_polls_and_debounces(self):
        import tempfile, threading
        hot = sys.modules["logic_studio_mcp.hot_reload"]
        calls = []
        event = threading.Event()
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "module.py"
            p.write_text("a = 1\n")
            def cb():
                calls.append(time.monotonic())
                event.set()
            with mock.patch.dict(sys.modules, {"watchfiles": None}):
                hot.start_watcher(Path(td), interval=0.03, debounce=0.08, callback=cb)
            p.write_text("a = 2\n")
            p.write_text("a = 3\n")
            self.assertTrue(event.wait(3.0))
            time.sleep(0.15)
            hot.stop_watcher()
        self.assertEqual(len(calls), 1)

    def test_watcher_is_opt_in(self):
        hot = sys.modules["logic_studio_mcp.hot_reload"]
        with mock.patch.object(hot, "start_watcher") as start:
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("LOGIC_MCP_AUTORELOAD", None)
                hot.start_watcher_from_env()
                start.assert_not_called()
                os.environ["LOGIC_MCP_AUTORELOAD"] = "1"
                hot.start_watcher_from_env()
                start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
'''


class TestHotReload(unittest.TestCase):
    def test_hot_reload_in_isolated_copy(self) -> None:
        source = Path(__file__).resolve().parents[1] / "src" / "logic_studio_mcp"
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)
            shutil.copytree(source, dest / "logic_studio_mcp", ignore=shutil.ignore_patterns("__pycache__"))
            script = dest / "reload_scenarios.py"
            script.write_text(textwrap.dedent(SCENARIOS), encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(dest)
            env.pop("LOGIC_MCP_AUTORELOAD", None)
            proc = subprocess.run(
                [sys.executable, str(script), "-v"],
                cwd=str(dest),
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)


if __name__ == "__main__":
    unittest.main()

