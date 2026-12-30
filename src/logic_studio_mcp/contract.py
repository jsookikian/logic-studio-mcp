"""Registration of the outcome contract, resources, doctor, targets and offline reading."""
from __future__ import annotations

from typing import Any


def register_mcp_tools(mcp: Any) -> None:
    from .doctor import doctor as _doctor
    from .offline_project import offline_read_project as _offline
    from .targets import inspect_session as _inspect
    from .resources import register_resources
    from .outcome import apply_outcome_contract

    tools = mcp._tool_manager._tools
    if "doctor" not in tools:
        @mcp.tool()
        def doctor() -> dict[str, Any]:
            """Read-only setup doctor: macOS and Logic versions, Accessibility/Automation/Screen Recording permissions for this process, LogicMCP MIDI port, Mackie Control surface setup, UA Mixer Engine, Python dependencies and local config, with remediation for each failure."""
            return _doctor()

    if "inspect_session" not in tools:
        @mcp.tool()
        def inspect_session(include_markers: bool = True) -> dict[str, Any]:
            """Read the open session and return tracks with stable target_refs (index + name + occurrence + channel-strip fingerprint). Pass a target_ref, or expected_name, to mutating track tools to guard against shifted indices. Read-only; also clears the session guard after a timed-out write. Not yet live-verified."""
            return _inspect(include_markers=include_markers)

    if "offline_read_project" not in tools:
        @mcp.tool()
        def offline_read_project(path: str, alternative: str | None = None) -> dict[str, Any]:
            """Read a saved .logicx package from disk without opening Logic: tempo, sample rate, time signature, key, track count, audio files with durations, alternatives, backups and autosaves. Reports what is and is not parseable. Never writes."""
            return _offline(path=path, alternative=alternative)

    from . import log

    log.register_mcp_tools(mcp)
    register_resources(mcp)
    apply_outcome_contract(mcp)
    log.apply_logging(mcp)
