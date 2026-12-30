"""Ordered control-route selection layer for silent mixing.

Each Logic operation has an ordered list of routes (for example:
plugin.set_param -> ["osc", "ax_window"]).

Strict fallback invariant (no double actions):
- A route may return status="not_applicable" with sent=False when its
  transport is unavailable or it could not prove the target before mutating
  anything. In that case the router tries the next configured route.
- Once ANY route has transmitted a mutation (sent=True), the router stops
  immediately and never falls back, even if the write could not be confirmed or
  failed. This guarantees we never double-toggle or double-send an action.

Route order is configurable via ~/.config/logic-studio-mcp/config.toml
(under [routes]) and environment variables:
- LOGIC_MCP_ROUTES: JSON object mapping operation name -> list of route names.
- LOGIC_MCP_DISABLE_OSC=1: strips "osc" from all route orders.
- LOGIC_MCP_DISABLE_KEYCMD=1: strips "keycmd" from all route orders.
"""
from __future__ import annotations

from . import log as _log

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

RouteStatus = Literal["confirmed", "unverified", "not_applicable", "failed"]

CONFIG_DIR = Path("~/.config/logic-studio-mcp")

DEFAULT_ROUTES: dict[str, list[str]] = {
    "plugin.get_params": ["ax_window", "osc"],
    "plugin.set_param": ["ax_window", "osc"],
    "plugin.toggle_bypass": ["osc", "ax_window"],
    "plugin.list": ["osc", "ax_mixer"],
    "eq.get_band": ["osc", "ax_window"],
    "eq.set_band": ["osc", "ax_window"],
    "send.set_level": ["ax_mcu", "osc"],
    "send.toggle_bypass": ["ax_mixer"],
    "send.list": ["ax_mixer", "osc"],
    "track.select": ["osc", "ax_header"],
    "transport.pause": ["keycmd", "mcu"],
    "transport.resume": ["keycmd", "mcu"],
    "transport.action": ["mcu", "osc", "keycmd"],
    "automation.open_event_list": ["keystroke", "keycmd", "menu"],
    "automation.toggle_view": ["keycmd", "menu"],
    "region.split_at_playhead": ["keycmd", "menu"],
}


@dataclass
class RouteResult:
    route: str
    status: RouteStatus
    sent: bool = False
    data: dict[str, Any] = field(default_factory=dict)
    detail: str = ""

    def to_payload(self, attempted: list[dict[str, Any]]) -> dict[str, Any]:
        out = dict(self.data)
        out["route"] = self.route
        out["route_status"] = self.status
        out["route_sent"] = self.sent
        if self.detail and "route_detail" not in out:
            out["route_detail"] = self.detail
        out["attempted_routes"] = attempted
        return out


def _read_config_file(config_dir: Path | None = None) -> dict[str, Any]:
    base = (config_dir or CONFIG_DIR).expanduser()
    toml_path = base / "config.toml"
    json_path = base / "config.json"
    try:
        if toml_path.is_file():
            import tomllib

            data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        if json_path.is_file():
            data = json.loads(json_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}
    return {}


def _is_truthy(val: str | None) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


def get_route_order(
    operation: str,
    *,
    config_dir: Path | None = None,
    env: dict[str, str] | None = None,
) -> list[str]:
    """Return the configured ordered list of route names for an operation."""
    environ = os.environ if env is None else env
    order = list(DEFAULT_ROUTES.get(operation, []))

    cfg = _read_config_file(config_dir)
    routes_cfg = cfg.get("routes")
    if isinstance(routes_cfg, dict):
        alt_key = operation.replace(".", "_")
        override = routes_cfg.get(operation, routes_cfg.get(alt_key))
        if isinstance(override, list) and all(isinstance(x, str) for x in override):
            order = [x.strip() for x in override if x.strip()]

    env_json = (environ.get("LOGIC_MCP_ROUTES") or "").strip()
    if env_json:
        try:
            parsed = json.loads(env_json)
            if isinstance(parsed, dict):
                alt_key = operation.replace(".", "_")
                override = parsed.get(operation, parsed.get(alt_key))
                if isinstance(override, list) and all(isinstance(x, str) for x in override):
                    order = [x.strip() for x in override if x.strip()]
        except Exception:
            pass

    if _is_truthy(environ.get("LOGIC_MCP_DISABLE_OSC")):
        order = [r for r in order if r != "osc"]
    if _is_truthy(environ.get("LOGIC_MCP_DISABLE_KEYCMD")):
        order = [r for r in order if r != "keycmd"]

    return order


def dispatch_route(
    operation: str,
    handlers: dict[str, Callable[[], RouteResult]],
    *,
    config_dir: Path | None = None,
    env: dict[str, str] | None = None,
) -> RouteResult:
    """Execute handlers in configured order, enforcing the no-double-action rule.

    - Only falls back when a handler returns status == "not_applicable" AND
      sent is False.
    - If a handler has sent is True (regardless of status), returns immediately.
    """
    order = get_route_order(operation, config_dir=config_dir, env=env)
    for name in handlers:
        if name not in order:
            order.append(name)

    attempted: list[dict[str, Any]] = []
    last_result: RouteResult | None = None

    for route_name in order:
        fn = handlers.get(route_name)
        if fn is None:
            continue
        res = fn()
        _log.route_attempt(operation, attempted, route_name, res)
        attempted.append(
            {
                "route": route_name,
                "status": res.status,
                "sent": res.sent,
                "detail": res.detail,
            }
        )
        last_result = res
        if res.sent:
            res.data = res.to_payload(attempted)
            return res
        if res.status != "not_applicable":
            res.data = res.to_payload(attempted)
            return res

    if last_result is not None:
        last_result.data = last_result.to_payload(attempted)
        return last_result

    empty = RouteResult(
        route="none",
        status="not_applicable",
        sent=False,
        detail=f"No routes available for operation {operation!r}",
    )
    empty.data = empty.to_payload(attempted)
    return empty


def get_routing_config(
    *,
    config_dir: Path | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return the active route priority table and environment flags."""
    environ = os.environ if env is None else env
    return {
        "operations": {
            op: get_route_order(op, config_dir=config_dir, env=environ)
            for op in sorted(DEFAULT_ROUTES)
        },
        "osc_disabled": _is_truthy(environ.get("LOGIC_MCP_DISABLE_OSC")),
        "keycmd_disabled": _is_truthy(environ.get("LOGIC_MCP_DISABLE_KEYCMD")),
        "config_dir": str((config_dir or CONFIG_DIR).expanduser()),
    }
