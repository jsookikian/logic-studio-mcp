"""Sequence fixtures: generated audio, dedicated tracks, imported regions and markers.

Fixtures are built with the MCP tools themselves (that is the point: the tools are what we test),
but their success is confirmed by independent AX/file read-back. A fixture that cannot be built
makes every dependent case 'skip' with the reason, instead of producing misleading failures.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from . import observe as obs
from .audio import write_tone
from .model import Ctx

TRACK_A = "LSMV A"
TRACK_B = "LSMV B"
TONE_STEM = "lsmv_tone"


def _names_contain(names: list[str], want: str) -> str | None:
    for n in names:
        if n.strip().lower() == want.lower():
            return n
    return None


def fx_tone(ctx: Ctx) -> dict[str, Any]:
    p = write_tone(ctx.path("fixtures", f"{TONE_STEM}.wav"), seconds=6.0)
    q = write_tone(ctx.path("fixtures", "lsmv_tone_b.wav"), seconds=6.0, freq=660.0)
    return {"tone": str(p), "tone_b": str(q)}


def _ensure_track(ctx: Ctx, want: str) -> str:
    names = obs.track_names()
    found = _names_contain(names, want)
    if found:
        return found
    before = set(names)
    try:
        ctx.call("create_audio_track", name=want)
    except Exception:
        pass
    names = obs.track_names()
    found = _names_contain(names, want)
    if found:
        return found
    new = [n for n in names if n not in before]
    if new:
        ctx.call("rename_track", track_name=new[-1], new_name=want)
        found = _names_contain(obs.track_names(), want)
        if found:
            return found
    raise RuntimeError(f"could not create fixture track {want!r}; tracks now: {names}")


def fx_tracks(ctx: Ctx) -> dict[str, Any]:
    a = _ensure_track(ctx, TRACK_A)
    b = _ensure_track(ctx, TRACK_B)
    return {"track_a": a, "track_b": b}


def fx_region(ctx: Ctx) -> dict[str, Any]:
    a = ctx.track_a
    if obs.region_count(a) == 0:
        tone = ctx.fixtures.get("tone")
        ctx.call("import_audio_file", path=tone, track_name=a, bar=1, beat=1, confirm=True, sample_rate_mismatch="convert")
        time.sleep(0.5)
    n = obs.region_count(a)
    if n == 0:
        raise RuntimeError(f"no region on fixture track {a!r} after importing the test tone")
    return {"region_track": a, "region_count": n}


def fx_markers(ctx: Ctx) -> dict[str, Any]:
    ms = obs.markers()
    if not any(str(m.get("name", "")).startswith("LSMV") for m in ms):
        ctx.call("create_marker", bar=5, name="LSMV Fixture")
    ms = obs.markers()
    if not ms:
        raise RuntimeError("no markers present after creating the fixture marker")
    return {"marker_count": len(ms)}


INST_TRACK = "LSMV Inst"
MIDI_NOTES = [
    {"pitch": "C3", "bar": 1, "beat": 1, "duration_beats": 1, "velocity": 100},
    {"pitch": "Eb3", "bar": 1, "beat": 2, "duration_beats": 1, "velocity": 90},
    {"pitch": "G3", "bar": 1, "beat": 3, "duration_beats": 2, "velocity": 80},
]


def fx_midi_region(ctx: Ctx) -> dict[str, Any]:
    names = obs.track_names()
    found = _names_contain(names, INST_TRACK)
    if not found:
        before = set(names)
        ctx.call("create_software_instrument_track", name=INST_TRACK, confirm=True)
        time.sleep(0.5)
        names = obs.track_names()
        found = _names_contain(names, INST_TRACK)
        if not found:
            new = [n for n in names if n not in before]
            if new:
                ctx.call("rename_track", track_name=new[-1], new_name=INST_TRACK)
                found = _names_contain(obs.track_names(), INST_TRACK)
    if not found:
        raise RuntimeError(f"could not create MIDI fixture track {INST_TRACK!r}")
    if obs.region_count(found) == 0:
        ctx.call("create_midi_region", track_name=found, bar=1, notes=MIDI_NOTES, length_bars=2, confirm=True)
        time.sleep(0.5)
    n = obs.region_count(found)
    if n == 0:
        raise RuntimeError(f"no MIDI region on {found!r} after create_midi_region")
    return {"midi_track": found, "midi_region_count": n}


FIXTURES: dict[str, tuple[tuple[str, ...], Callable[[Ctx], dict[str, Any]]]] = {
    "tone": ((), fx_tone),
    "tracks": ((), fx_tracks),
    "region": (("tone", "tracks"), fx_region),
    "markers": ((), fx_markers),
    "midi_region": ((), fx_midi_region),
}


def _fixture_still_valid(ctx: Ctx, name: str) -> bool:
    if name == "tracks":
        names = obs.track_names()
        return bool(_names_contain(names, TRACK_A) and _names_contain(names, TRACK_B))
    if name == "region":
        a = ctx.fixtures.get("track_a") or TRACK_A
        names = obs.track_names()
        return bool(_names_contain(names, a) and obs.region_count(a) > 0)
    if name == "midi_region":
        m = ctx.fixtures.get("midi_track") or INST_TRACK
        names = obs.track_names()
        return bool(_names_contain(names, m) and obs.region_count(m) > 0)
    return True


def ensure_fixture(ctx: Ctx, name: str, status: dict[str, Any]) -> tuple[bool, str]:
    if name in status:
        s = status[name]
        if not s["ok"]:
            return False, s.get("reason", "")
        if _fixture_still_valid(ctx, name):
            return True, ""
        # Cached fixture was removed by an earlier case (e.g. undo/delete); rebuild it.
        status.pop(name, None)
    deps, fn = FIXTURES[name]
    for d in deps:
        ok, why = ensure_fixture(ctx, d, status)
        if not ok:
            status[name] = {"ok": False, "reason": f"fixture {d!r} unavailable: {why}"}
            return False, status[name]["reason"]
    try:
        info = fn(ctx) or {}
        ctx.fixtures.update(info)
        status[name] = {"ok": True, "info": info}
        return True, ""
    except Exception as exc:
        status[name] = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        return False, status[name]["reason"]
