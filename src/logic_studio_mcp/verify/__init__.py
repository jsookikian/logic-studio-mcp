"""Live verification harness for logic-studio-mcp.

Run from the command line only::

    python -m logic_studio_mcp.verify --help

It is deliberately NOT exposed as an MCP tool, so no client can start a live run by accident.
"""
from __future__ import annotations

SCRATCH_PROJECT_NAME = "_lsm_verify_scratch.logicx"

__all__ = ["SCRATCH_PROJECT_NAME"]
