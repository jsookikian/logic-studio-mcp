import concurrent.futures
import importlib
import multiprocessing as mp
import tempfile
import unittest
from pathlib import Path

from logic_studio_mcp.verify import _offline_worker, runner


class TestOfflineWorkerReload(unittest.TestCase):
    def test_spawn_pickle_survives_runner_reload(self) -> None:
        # Keep a reference to the worker function BEFORE reloading runner (simulating pool submit race)
        fn_before = _offline_worker.run_offline_worker
        importlib.reload(runner)
        # _offline_worker is excluded from hot_reload.PERSISTENT and must remain identical
        from logic_studio_mcp import hot_reload
        self.assertIn("logic_studio_mcp.verify._offline_worker", hot_reload.PERSISTENT)
        self.assertIs(fn_before, _offline_worker.run_offline_worker)
        with tempfile.TemporaryDirectory() as td:
            with concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("spawn")) as pool:
                fut = pool.submit(fn_before, "__nonexistent_offline_case__", td, str(Path(td) / "s.logicx"))
                res = fut.result(timeout=20)
        self.assertEqual(res["status"], "skip")
        self.assertEqual(res["tool"], "__nonexistent_offline_case__")


if __name__ == "__main__":
    unittest.main()