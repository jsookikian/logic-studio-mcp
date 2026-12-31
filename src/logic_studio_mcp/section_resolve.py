"""Resolve a section named by marker (or by the audio section guess) to a bar range."""
from __future__ import annotations

from typing import Any


def resolve_section(name: str, markers: list[dict[str, Any]] | None, audio_sections: list[dict[str, Any]] | None,
                    song_end_bar: int | None, song_last_bar: int | None = None) -> dict[str, Any]:
    want = name.strip().lower()
    src = "markers"
    ms = [m for m in (markers or []) if song_last_bar is None or int(m["bar"]) <= song_last_bar + 1]
    items = [{"name": m.get("name"), "start_bar": int(m["bar"])} for m in sorted(ms, key=lambda m: int(m["bar"]))]
    if not items:
        src = "audio"
        items = [{"name": s["name"], "start_bar": int(s["start_bar"]), "end_bar": s.get("end_bar")} for s in (audio_sections or [])]
    idx = next((i for i, it in enumerate(items) if str(it["name"]).strip().lower() == want), None)
    if idx is None:
        idx = next((i for i, it in enumerate(items) if want in str(it["name"]).strip().lower()), None)
    if idx is None:
        raise ValueError(f"section {name!r} not found among {src}: {[it['name'] for it in items]}")
    it = items[idx]
    if idx + 1 < len(items):
        end = items[idx + 1]["start_bar"]
    elif it.get("end_bar"):
        end = int(it["end_bar"])
    else:
        end = song_end_bar
    if end is None:
        raise ValueError(f"cannot determine end of section {name!r}")
    return {"section": it["name"], "start": it["start_bar"], "end": int(end), "source": src}
