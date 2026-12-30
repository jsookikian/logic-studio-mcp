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


def expand_with_dependencies(selected: list[str], cases: dict[str, Case]) -> list[str]:
    """Ensure every declared depends_on prerequisite is included at least once for subset runs."""
    seen: set[str] = set()
    out: list[str] = []
    def _add(name: str) -> None:
        if name in seen or name not in cases:
            return
        seen.add(name)
        for dep in cases[name].depends_on:
            _add(dep)
        out.append(name)
    for t in selected:
        _add(t)
    return out


def order_cases(cases: list[Case]) -> list[Case]:
    """Topological sort by depends_on (respecting (order, tool) priority); rejects cycles."""
    import heapq
    by_tool = {c.tool: c for c in cases}
    indeg: dict[str, int] = {c.tool: 0 for c in cases}
    dependents: dict[str, list[str]] = {c.tool: [] for c in cases}
    for c in cases:
        for dep in c.depends_on:
            if dep in by_tool:
                if dep == c.tool:
                    raise ValueError(f"Dependency cycle detected: {c.tool} depends on itself")
                indeg[c.tool] += 1
                dependents[dep].append(c.tool)
    heap: list[tuple[int, str]] = [(by_tool[t].order, t) for t, d in indeg.items() if d == 0]
    heapq.heapify(heap)
    ordered: list[Case] = []
    while heap:
        _, t = heapq.heappop(heap)
        ordered.append(by_tool[t])
        for nxt in dependents[t]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                heapq.heappush(heap, (by_tool[nxt].order, nxt))
    if len(ordered) != len(cases):
        cyc = sorted(t for t, d in indeg.items() if d > 0)
        raise ValueError(f"Dependency cycle detected involving: {cyc}")
    return ordered
