"""Dynamic tool discovery and verification-case registry."""
from __future__ import annotations

import importlib
import pkgutil
from typing import Any

from .model import Case
from . import cases_core


def registered_tools(server_module: Any | None = None) -> dict[str, Any]:
    """Every tool registered on the FastMCP server, discovered at runtime (includes register_mcp_tools hooks)."""
    if server_module is None:
        server_module = importlib.import_module("logic_studio_mcp.server")
    return dict(server_module.mcp._tool_manager._tools)


def load_cases() -> dict[str, Case]:
    """Import every cases module in this package and collect their cases."""
    pkg = importlib.import_module(__package__)
    cases: dict[str, Case] = {}
    collected: list[tuple[str, Case]] = []
    for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
        if not info.name.startswith("cases"):
            continue
        mod = importlib.import_module(f"{__package__}.{info.name}")
        for c in getattr(mod, "CASES", None) or []:
            collected.append((info.name, c))
    # Case modules share the decorator in cases_core, which appends to cases_core.CASES.
    for c in cases_core.CASES:
        if all(c is not x for _, x in collected):
            collected.append((c.module, c))
    for mod_name, c in collected:
        if c.tool in cases:
            raise RuntimeError(f"duplicate verification case for tool {c.tool!r}")
        if not c.module:
            c.module = mod_name
        cases[c.tool] = c
    return cases


def coverage(tools: dict[str, Any] | list[str], cases: dict[str, Case]) -> dict[str, list[str]]:
    names = set(tools)
    have = set(cases)
    return {
        "covered": sorted(names & have),
        "missing": sorted(names - have),
        "orphan_cases": sorted(have - names),
    }


def order_cases(cases: list[Case]) -> list[Case]:
    return sorted(cases, key=lambda c: (c.order, c.tool))
