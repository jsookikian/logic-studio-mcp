"""UAD plug-in authorization state (demo / unauthorized) from the read-only UA Mixer Engine catalog.

The engine's /plugins/<n> catalog reports, per installed UAD plug-in, `Authorized` and `Status`
(for example "Authorized for all devices" or "Demo not started"). A UAD plug-in that is not
authorized runs as a demo and can pass audio through unprocessed, so plugin reads and inserts
report this state. No screenshots are used.
"""
from __future__ import annotations

import re
import time
from typing import Any

_CACHE: dict[str, Any] = {"time": 0.0, "catalog": None}
_TTL_S = 60.0


def _key(name: Any) -> str:
    s = str(name or "").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def is_uad_name(name: Any) -> bool:
    return _key(name).startswith("uad ")


def catalog(refresh: bool = False) -> list[dict[str, Any]] | None:
    now = time.monotonic()
    if not refresh and _CACHE["catalog"] is not None and now - _CACHE["time"] < _TTL_S:
        return _CACHE["catalog"]
    try:
        from .uad_console import UaMixerReadOnlyClient
        out: list[dict[str, Any]] = []
        with UaMixerReadOnlyClient() as ua:
            _, kids = ua.get_node("/plugins")
            for k in kids:
                node = ua.get_node_optional(f"/plugins/{k}")
                if not node:
                    continue
                p = node[0]
                g = lambda key: (p.get(key) or {}).get("value")  # noqa: E731
                out.append({
                    "name": g("Name"),
                    "authorized": g("Authorized"),
                    "status": g("Status"),
                    "demo_available": g("DemoAvailable"),
                })
    except Exception:
        return None
    _CACHE.update({"time": now, "catalog": out})
    return out


def lookup(name: Any, entries: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Catalog entry for a UAD insert name. Logic abbreviates names (e.g. 'UAD Pultec'), so prefix matches count."""
    if not is_uad_name(name):
        return None
    entries = catalog() if entries is None else entries
    if not entries:
        return None
    q = _key(name)
    exact = [e for e in entries if _key(e.get("name")) == q]
    if len(exact) == 1:
        return exact[0]
    pref = [e for e in entries if _key(e.get("name")).startswith(q + " ") or q.startswith(_key(e.get("name")) + " ")]
    if not pref and len(q) >= 6:
        # TouchOSC truncates long insert names (e.g. 'UAD Ampeg S' for 'UAD Ampeg SVT3Pro').
        pref = [e for e in entries if _key(e.get("name")).replace(" ", "").startswith(q.replace(" ", ""))]
    if not pref:
        return None
    states = {(e.get("authorized"), e.get("status")) for e in pref}
    if len(states) == 1:
        e = dict(pref[0])
        if len(pref) > 1:
            e["matched_names"] = [x.get("name") for x in pref]
        return e
    return {"ambiguous": [{"name": x.get("name"), "authorized": x.get("authorized"), "status": x.get("status")} for x in pref]}


def annotate(plugins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add `uad_state` to UAD entries in a plugin list, and `uad_warning` when not authorized."""
    if not any(is_uad_name(p.get("name")) for p in plugins if isinstance(p, dict)):
        return plugins
    entries = catalog()
    for p in plugins:
        if not isinstance(p, dict) or not is_uad_name(p.get("name")):
            continue
        if entries is None:
            p["uad_state"] = {"known": False, "detail": "UA Mixer Engine catalog unavailable"}
            continue
        hit = lookup(p.get("name"), entries)
        if hit is None:
            p["uad_state"] = {"known": False, "detail": "no catalog match"}
        elif "ambiguous" in hit:
            p["uad_state"] = {"known": False, "candidates": hit["ambiguous"]}
            if any(c.get("authorized") is False for c in hit["ambiguous"]):
                p["uad_warning"] = "Some matching UAD plug-ins are not authorized (demo); check the plug-in."
        else:
            st = {"known": True, "catalog_name": hit.get("name"), "authorized": hit.get("authorized"),
                  "status": hit.get("status")}
            if hit.get("matched_names"):
                st["matched_names"] = hit["matched_names"]
            p["uad_state"] = st
            if hit.get("authorized") is False:
                p["uad_warning"] = (f"{hit.get('name')} is not authorized ({hit.get('status')}); "
                                    "a demo UAD plug-in can pass audio through unprocessed.")
    return plugins
