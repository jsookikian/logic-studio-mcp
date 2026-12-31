"""Deterministic, reorder-invariant track IDs for Logic Pro channel strips."""
from __future__ import annotations

import hashlib
import re
from typing import Any


def _norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def make_track_id(name: str, occurrence: int = 1) -> str:
    """Compute a deterministic track_id independent of 1-based track index."""
    norm = _norm_name(name)
    key = f"{norm}#{occurrence}" if occurrence > 1 else norm
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
    return f"trk_{digest}"


def assign_track_ids(tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach a reorder-invariant `track_id` to every track dict in place and return the list."""
    seen: dict[str, int] = {}
    for t in tracks:
        norm = _norm_name(str(t.get("name") or ""))
        occ = seen.get(norm, 0) + 1
        seen[norm] = occ
        t["track_id"] = make_track_id(norm, occ)
    return tracks


def resolve_track_id(tracks: list[dict[str, Any]], track_id_or_name: str) -> dict[str, Any] | None:
    """Look up a track entry by exact `track_id` first, then by case-insensitive name."""
    q = (track_id_or_name or "").strip()
    if not q:
        return None
    for t in tracks:
        if t.get("track_id") == q:
            return t
    ql = _norm_name(q)
    for t in tracks:
        if _norm_name(str(t.get("name") or "")) == ql:
            return t
    return None
