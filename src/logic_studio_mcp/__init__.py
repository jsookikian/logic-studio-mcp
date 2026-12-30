"""Logic Studio MCP. Offline test runs are isolated from live Logic, MIDI and the daemon."""
import os as _os
import sys as _sys


def _enable_offline_test_guard():
    if (
        _os.environ.get("LOGIC_MCP_OFFLINE_TESTS") == "1"
        or _os.environ.get("PYTEST_CURRENT_TEST")
        or "pytest" in _sys.modules
        or "unittest" in _sys.modules
        or "unittest.__main__" in _sys.modules
    ):
        from . import _offline_guard
        if _offline_guard.is_test_process():
            _offline_guard.install()
    elif any(
        _arg.replace("\\", "/").split("/")[-1].startswith("test_")
        for _arg in _sys.argv[:1]
    ):
        from . import _offline_guard
        if _offline_guard.is_test_process():
            _offline_guard.install()


_enable_offline_test_guard()
del _enable_offline_test_guard, _os, _sys
