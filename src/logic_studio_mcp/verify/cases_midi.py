"""Verification cases: MIDI composition, instruments and Session Players."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import cases_support as cs
from .cases_core import case
from .model import Ctx, SkipCase, check

NOTES = [{"pitch": "C3", "bar": 1, "beat": 1, "duration_beats": 1, "velocity": 100},
         {"pitch": "Eb3", "bar": 1, "beat": 2, "duration_beats": 1, "velocity": 90},
         {"pitch": "G3", "bar": 1, "beat": 3, "duration_beats": 2, "velocity": 80}]
INST = "LSMV Inst"


def smf_note_ons(path: Path) -> list[int]:
    """Independent Standard MIDI File scan: pitches of note-on events with velocity > 0."""
    data = Path(path).read_bytes()
    check(data[:4] == b"MThd", f"{path} is not a Standard MIDI File")
    pitches: list[int] = []
    i = 8 + int.from_bytes(data[4:8], "big")
    while i < len(data):
        if data[i:i + 4] != b"MTrk":
            break
        ln = int.from_bytes(data[i + 4:i + 8], "big")
        body = data[i + 8:i + 8 + ln]
        i += 8 + ln
        j = 0
        status = 0

        def vlq():
            nonlocal j
            v = 0
            while True:
                b = body[j]
                j += 1
                v = (v << 7) | (b & 0x7F)
                if not b & 0x80:
                    return v
        while j < len(body):
            vlq()
            b = body[j]
            if b & 0x80:
                status = b
                j += 1
            if status == 0xFF:
                j += 1
                n = 0
                while True:
                    c = body[j]
                    j += 1
                    n = (n << 7) | (c & 0x7F)
                    if not c & 0x80:
                        break
                j += n
            elif status in (0xF0, 0xF7):
                n = 0
                while True:
                    c = body[j]
                    j += 1
                    n = (n << 7) | (c & 0x7F)
                    if not c & 0x80:
                        break
                j += n
            else:
                hi = status & 0xF0
                if hi in (0xC0, 0xD0):
                    j += 1
                else:
                    d1, d2 = body[j], body[j + 1]
                    j += 2
                    if hi == 0x90 and d2 > 0:
                        pitches.append(d1)
    return pitches


def _midi_file(ctx: Ctx, name: str = "lsmv.mid") -> Path:
    p = ctx.path("midi", name)
    if p.exists():
        p.unlink()
    ctx.call("write_midi_file", path=str(p), notes=NOTES, confirm=True)
    return p


def _ensure_inst(ctx: Ctx) -> str:
    if INST in cs.names():
        return INST
    before = cs.names()
    ctx.call("create_software_instrument_track", name=INST, confirm=True)
    time.sleep(0.5)
    if INST in cs.names():
        return INST
    new = cs.new_names(before, cs.names())
    if new:
        ctx.call("rename_track", track_name=new[-1], new_name=INST)
    if INST not in cs.names():
        raise SkipCase(f"could not create software instrument fixture track; tracks {cs.names()}")
    return INST


def _regions_on(track: str) -> list[dict[str, Any]]:
    return cs.regions(track)


def _ensure_midi_region(ctx: Ctx) -> str:
    t = _ensure_inst(ctx)
    if _regions_on(t):
        return t
    if ctx.fixtures.get("midi_region_failed"):
        raise SkipCase(f"create_midi_region unavailable: {ctx.fixtures['midi_region_failed']}")
    try:
        ctx.call("create_midi_region", track_name=t, bar=1, notes=NOTES, length_bars=2, confirm=True)
        time.sleep(0.5)
    except Exception as exc:
        ctx.fixtures["midi_region_failed"] = f"{type(exc).__name__}: {exc}"
        raise SkipCase(f"create_midi_region failed: {exc}")
    if not _regions_on(t):
        ctx.fixtures["midi_region_failed"] = f"no MIDI region on {t!r}"
        raise SkipCase(f"no MIDI region on {t!r} after create_midi_region")
    return t


@case("write_midi_file", order=12, destructive=True)
def c_write_midi(ctx: Ctx) -> None:
    p = ctx.path("midi", "lsmv_write.mid")
    if p.exists():
        p.unlink()
    dry = ctx.call("write_midi_file", path=str(p), notes=NOTES, confirm=False)
    cs.expect_dry(dry, "write_midi_file", not p.exists())
    res = ctx.call("write_midi_file", path=str(p), notes=NOTES, confirm=True)
    ons = smf_note_ons(p) if p.exists() else []
    ctx.note("notes", ons)
    cs.expect_write(res, "write_midi_file", len(ons) == 3)
    check(sorted(ons) == [48, 51, 55], f"MIDI file note-ons {ons}, expected C3/Eb3/G3 (48, 51, 55)")


@case("read_midi_file", order=13)
def c_read_midi(ctx: Ctx) -> None:
    p = _midi_file(ctx, "lsmv_read.mid")
    res = ctx.call("read_midi_file", path=str(p))
    ons = smf_note_ons(p)
    notes = res.get("notes") or []
    ctx.note("read", {"tool": len(notes), "independent": len(ons)})
    check(len(notes) == len(ons) == 3, f"read_midi_file notes {len(notes)} vs independent {len(ons)}")


@case("create_software_instrument_track", order=67, destructive=True)
def c_create_inst(ctx: Ctx) -> None:
    before = cs.names()
    try:
        dry = ctx.call("create_software_instrument_track", name="LSMV Inst Dry", confirm=False)
        cs.expect_dry(dry, "create_software_instrument_track", cs.names() == before)
        res = ctx.call("create_software_instrument_track", name=INST, confirm=True)
        time.sleep(0.5)
        created = cs.new_names(before, cs.names())
        ctx.note("created", created)
        cs.expect_write(res, "create_software_instrument_track", bool(created))
        check(created, "no new track after create_software_instrument_track")
    finally:
        for n in cs.new_names(before, cs.names()):
            try:
                ctx.call("delete_tracks", tracks=[n], confirm=True, force=True)
            except Exception:
                pass


@case("create_midi_region", order=68, destructive=True, timeout_s=30.0)
def c_create_midi_region(ctx: Ctx) -> None:
    t = _ensure_inst(ctx)
    before = _regions_on(t)
    tracks_before = cs.names()
    all_before = {tr: len(_regions_on(tr)) for tr in set(tracks_before) if tr != t}
    try:
        dry = ctx.call("create_midi_region", track_name=t, bar=1, notes=NOTES, length_bars=2, confirm=False)
        cs.expect_dry(dry, "create_midi_region", len(_regions_on(t)) == len(before))
        res = ctx.call("create_midi_region", track_name=t, bar=1, notes=NOTES, length_bars=2, confirm=True)
        time.sleep(0.5)
        after = _regions_on(t)
        tracks_after = cs.names()
        check(len(tracks_after) == len(tracks_before),
              f"create_midi_region left extra track(s): before={tracks_before} after={tracks_after}")
        other_changed = {tr: (all_before[tr], len(_regions_on(tr))) for tr in all_before if len(_regions_on(tr)) != all_before[tr]}
        check(not other_changed, f"create_midi_region changed other track regions: {other_changed}")
        ctx.note("regions", cs.region_summary(t))
        ok = len(after) == len(before) + 1
        cs.expect_write(res, "create_midi_region", ok)
        check(ok, f"MIDI region count {len(before)} -> {len(after)}")
    finally:
        _drop_inst(ctx)


def _drop_inst(ctx: Ctx) -> None:
    if INST in cs.names():
        try:
            ctx.call("delete_tracks", tracks=[INST], confirm=True, force=True)
        except Exception:
            pass


@case("import_midi_file", order=69, destructive=True)
def c_import_midi(ctx: Ctx) -> None:
    p = _midi_file(ctx, "lsmv_import.mid")
    t = _ensure_inst(ctx)
    before = _regions_on(t)
    try:
        dry = ctx.call("import_midi_file", path=str(p), track_name=t, bar=5, confirm=False)
        cs.expect_dry(dry, "import_midi_file", len(_regions_on(t)) == len(before))
        res = ctx.call("import_midi_file", path=str(p), track_name=t, bar=5, confirm=True)
        time.sleep(0.6)
        after = _regions_on(t)
        ctx.note("import", cs.region_summary(t))
        ok = len(after) > len(before)
        cs.expect_write(res, "import_midi_file", ok)
        check(ok, f"no region appeared on {t!r} after import_midi_file")
    finally:
        _drop_inst(ctx)


@case("export_selection_as_midi", order=70, requires=("midi_region",), destructive=True)
def c_export_midi(ctx: Ctx) -> None:
    try:
        t = _ensure_midi_region(ctx)
        out = ctx.path("midi", "lsmv_export.mid")
        if out.exists():
            out.unlink()
        dry = ctx.call("export_selection_as_midi", track_name=t, region_index=0, output_path=str(out), confirm=False)
        cs.expect_dry(dry, "export_selection_as_midi", not out.exists())
        res = ctx.call("export_selection_as_midi", track_name=t, region_index=0, output_path=str(out), confirm=True)
        time.sleep(0.5)
        ons = smf_note_ons(out) if out.exists() else []
        ctx.note("exported_notes", ons)
        cs.expect_write(res, "export_selection_as_midi", out.exists())
        check(out.exists(), "exported MIDI file missing")
        check(len(ons) >= 1, "exported MIDI file contains no notes")
    finally:
        _drop_inst(ctx)


@case("read_region_notes", order=70, requires=("midi_region",), destructive=True)
def c_read_region_notes(ctx: Ctx) -> None:
    try:
        t = _ensure_midi_region(ctx)
        res = ctx.call("read_region_notes", track_name=t, region_index=0)
        out = res.get("path") or res.get("output_path") or res.get("midi_path")
        notes = res.get("notes") or []
        ctx.note("region_notes", {"count": len(notes), "path": out})
        if out and Path(out).exists():
            check(len(notes) == len(smf_note_ons(Path(out))), "note count differs from independent scan of exported file")
        check(len(notes) >= 1 or res.get("dry_run"), f"read_region_notes returned no notes: {res}")
    finally:
        _drop_inst(ctx)


def _inspector_value(prefix: str) -> Any:
    from .. import midi_compose as mc
    for key, label, value, _ in mc._inspector_rows():
        if str(key).lower().startswith(prefix) or str(label).lower().startswith(prefix):
            return value
    return None


@case("get_region_midi_params", order=70, requires=("midi_region",))
def c_get_midi_params(ctx: Ctx) -> None:
    try:
        t = _ensure_midi_region(ctx)
        ctx.call("select_regions", tracks=[t], region_indices=[0])
        res = ctx.call("get_region_midi_params", track_name=t, region_index=0)
        check(isinstance(res, dict) and res.get("ok") is not False, f"bad result {res}")
        ctx.note("params", res.get("params") or res)
    finally:
        _drop_inst(ctx)


def _param_case(ctx: Ctx, tool: str, kwargs: dict[str, Any], prefix: str, expect: str | None) -> None:
    try:
        t = _ensure_midi_region(ctx)
        ctx.call("select_regions", tracks=[t], region_indices=[0])
        v0 = _inspector_value(prefix)
        dry = ctx.call(tool, track_name=t, region_index=0, confirm=False, **kwargs)
        cs.expect_dry(dry, tool, _inspector_value(prefix) == v0)
        res = ctx.call(tool, track_name=t, region_index=0, confirm=True, **kwargs)
        time.sleep(0.3)
        v1 = _inspector_value(prefix)
        ctx.note(tool, {"before": v0, "after": v1})
        changed = v1 != v0
        cs.expect_write(res, tool, changed, noop_ok=True)
        if expect is not None and v1 is not None:
            check(expect.lower() in str(v1).lower() or changed, f"{tool}: inspector {prefix} reads {v1!r}")
        check(isinstance(res, dict) and res.get("ok") is not False, f"{tool} failed: {res}")
    finally:
        _drop_inst(ctx)


@case("set_region_midi_params", order=71, requires=("midi_region",), destructive=True)
def c_set_midi_params(ctx: Ctx) -> None:
    _param_case(ctx, "set_region_midi_params", {"transpose": 2}, "transpose", "2")


@case("quantize_region", order=71, requires=("midi_region",), destructive=True)
def c_quantize(ctx: Ctx) -> None:
    _param_case(ctx, "quantize_region", {"grid": "1/8"}, "quantize", "8")


@case("transpose_region", order=71, requires=("midi_region",), destructive=True)
def c_transpose(ctx: Ctx) -> None:
    _param_case(ctx, "transpose_region", {"semitones": 3}, "transpose", "3")


@case("set_region_velocity", order=71, requires=("midi_region",), destructive=True)
def c_velocity(ctx: Ctx) -> None:
    _param_case(ctx, "set_region_velocity", {"offset": 10}, "velocity", "10")


def _sources() -> list[str]:
    import subprocess
    try:
        out = subprocess.run(["swift", "-e", ""], capture_output=True, timeout=1)
    except Exception:
        pass
    return []


@case("list_midi_ports", order=12)
def c_ports(ctx: Ctx) -> None:
    res = ctx.call("list_midi_ports")
    check(isinstance(res, dict), "not a dict")
    ctx.note("ports", res)


def _coremidi_sources() -> list[str] | None:
    try:
        import CoreMIDI  # type: ignore
    except Exception:
        return None
    names = []
    try:
        for i in range(CoreMIDI.MIDIGetNumberOfSources()):
            src = CoreMIDI.MIDIGetSource(i)
            err, name = CoreMIDI.MIDIObjectGetStringProperty(src, CoreMIDI.kMIDIPropertyDisplayName, None)
            names.append(str(name))
    except Exception:
        return None
    return names


@case("open_midi_play_port", order=13)
def c_open_port(ctx: Ctx) -> None:
    res = ctx.call("open_midi_play_port", name="LogicMCP Notes")
    srcs = _coremidi_sources()
    ctx.note("sources", srcs)
    check(isinstance(res, dict) and res.get("ok") is not False, f"open_midi_play_port failed: {res}")
    if srcs is not None:
        check(any("LogicMCP Notes" in s for s in srcs), f"virtual source 'LogicMCP Notes' not in CoreMIDI sources {srcs}")
    cs.expect_write(res, "open_midi_play_port", True, noop_ok=True)


@case("close_midi_play_port", order=89)
def c_close_port(ctx: Ctx) -> None:
    ctx.call("open_midi_play_port", name="LogicMCP Notes")
    res = ctx.call("close_midi_play_port")
    time.sleep(0.3)
    srcs = _coremidi_sources()
    ctx.note("sources", srcs)
    closed = srcs is None or not any(s == "LogicMCP Notes" for s in srcs)
    cs.expect_write(res, "close_midi_play_port", closed, noop_ok=True)
    check(closed, f"virtual source still published after close: {srcs}")


@case("send_midi", order=72)
def c_send_midi(ctx: Ctx) -> None:
    t = _ensure_inst(ctx)
    try:
        ctx.call("select_tracks", tracks=[t])
        ctx.call("open_midi_play_port", name="LogicMCP Notes")
        res = ctx.call("send_midi", kind="note", note="C3", velocity=90, duration_ms=150)
        ctx.note("send", res)
        check(isinstance(res, dict) and res.get("ok") is not False, f"send_midi failed: {res}")
        cs.expect_write(res, "send_midi", True, noop_ok=True)
        # Proxy: the message was handed to CoreMIDI; Logic does not expose received MIDI via AX.
    finally:
        _drop_inst(ctx)


@case("play_midi_sequence", order=72, destructive=True)
def c_play_seq(ctx: Ctx) -> None:
    t = _ensure_inst(ctx)
    try:
        ctx.call("select_tracks", tracks=[t])
        events = [{"kind": "note", "note": n["pitch"], "velocity": 90, "bar": n["bar"], "beat": n["beat"],
                   "duration_beats": 0.5} for n in NOTES]
        dry = ctx.call("play_midi_sequence", events=events, tempo=240.0, confirm=False)
        cs.expect_dry(dry, "play_midi_sequence", True)
        res = ctx.call("play_midi_sequence", events=events, tempo=240.0, confirm=True)
        ctx.note("play", res)
        check(isinstance(res, dict) and res.get("ok") is not False, f"play_midi_sequence failed: {res}")
        cs.expect_write(res, "play_midi_sequence", True, noop_ok=True)
    finally:
        _drop_inst(ctx)


@case("get_instrument_slot", order=70)
def c_inst_slot(ctx: Ctx) -> None:
    from .. import instruments as ins
    try:
        t = _ensure_inst(ctx)
        res = ctx.call("get_instrument_slot", track_name=t)
        _, _, slots = ins._strip_slots(t)
        ctx.note("slot", {"tool": res, "slots": [s.get("name") for s in slots]})
        check(isinstance(res, dict), "not a dict")
    finally:
        _drop_inst(ctx)


@case("list_library_patches", order=18)
def c_lib(ctx: Ctx) -> None:
    res = ctx.call("list_library_patches", max_items=50)
    check(isinstance(res, dict), "not a dict")
    patches = res.get("patches") or res.get("items") or []
    ctx.note("patches", patches[:10])
    check(isinstance(patches, list), "patches is not a list")


@case("load_library_patch", order=73, destructive=True)
def c_load_patch(ctx: Ctx) -> None:
    try:
        t = _ensure_inst(ctx)
        lib = ctx.call("list_library_patches", max_items=20)
        patches = lib.get("patches") or lib.get("items") or []
        names = [p.get("name") if isinstance(p, dict) else str(p) for p in patches]
        names = [n for n in names if n]
        if not names:
            raise SkipCase("Library shows no patches to load")
        dry = ctx.call("load_library_patch", track_name=t, patch=names[0], confirm=False)
        cs.expect_dry(dry, "load_library_patch", True)
        res = ctx.call("load_library_patch", track_name=t, patch=names[0], confirm=True)
        time.sleep(0.8)
        ctx.note("load", res)
        check(isinstance(res, dict) and res.get("ok") is not False, f"load_library_patch failed: {res}")
        cs.expect_write(res, "load_library_patch", True, noop_ok=True)
    finally:
        _drop_inst(ctx)


@case("insert_instrument_plugin", order=73, destructive=True)
def c_insert_inst(ctx: Ctx) -> None:
    from .. import instruments as ins
    try:
        t = _ensure_inst(ctx)
        dry = ctx.call("insert_instrument_plugin", track_name=t, instrument="Retro Synth", confirm=False)
        cs.expect_dry(dry, "insert_instrument_plugin", True)
        res = ctx.call("insert_instrument_plugin", track_name=t, instrument="Retro Synth", confirm=True)
        time.sleep(0.8)
        _, _, slots = ins._strip_slots(t)
        names = " ".join(str(s.get("name") or "") for s in slots).lower()
        ctx.note("slots", names)
        ok = "retro synth" in names
        cs.expect_write(res, "insert_instrument_plugin", ok, noop_ok=True)
        check(ok or (isinstance(res, dict) and res.get("verified")), f"Retro Synth not visible in instrument slot: {names}")
    finally:
        _drop_inst(ctx)
        cs.close_window("retro synth")


SP = "LSMV Player"


@case("create_session_player_track", order=74, destructive=True)
def c_sp_create(ctx: Ctx) -> None:
    before = cs.names()
    try:
        dry = ctx.call("create_session_player_track", player="drummer", name=SP, confirm=False)
        cs.expect_dry(dry, "create_session_player_track", cs.names() == before)
        try:
            res = ctx.call("create_session_player_track", player="drummer", name=SP, confirm=True)
        except Exception as exc:
            raise SkipCase(f"Session Player track could not be created: {exc}")
        time.sleep(1.0)
        created = cs.new_names(before, cs.names())
        ctx.note("created", created)
        if not created and isinstance(res, dict) and res.get("ok") is False:
            raise SkipCase(f"Session Players unavailable: {res.get('error')}")
        cs.expect_write(res, "create_session_player_track", bool(created))
        check(created, "no Session Player track appeared")
    finally:
        for n in cs.new_names(before, cs.names()):
            try:
                ctx.call("delete_tracks", tracks=[n], confirm=True, force=True)
            except Exception:
                pass


def _sp_track(ctx: Ctx) -> str:
    before = cs.names()
    try:
        ctx.call("create_session_player_track", player="drummer", name=SP, confirm=True)
    except Exception as exc:
        raise SkipCase(f"Session Player fixture unavailable: {exc}")
    time.sleep(1.0)
    new = cs.new_names(before, cs.names())
    if not new:
        raise SkipCase("Session Player fixture track was not created")
    return new[-1]


@case("list_session_player_styles", order=18)
def c_sp_styles(ctx: Ctx) -> None:
    try:
        res = ctx.call("list_session_player_styles", player="drummer")
    except Exception as exc:
        raise SkipCase(f"Session Player styles unavailable: {exc}")
    check(isinstance(res, dict), "not a dict")
    ctx.note("styles", res)


@case("get_session_player_params", order=75)
def c_sp_get(ctx: Ctx) -> None:
    before = cs.names()
    try:
        t = _sp_track(ctx)
        res = ctx.call("get_session_player_params", track_name=t)
        check(isinstance(res, dict), "not a dict")
        ctx.note("params", res)
    finally:
        for n in cs.new_names(before, cs.names()):
            try:
                ctx.call("delete_tracks", tracks=[n], confirm=True, force=True)
            except Exception:
                pass


@case("set_session_player_params", order=75, destructive=True)
def c_sp_set(ctx: Ctx) -> None:
    before = cs.names()
    try:
        t = _sp_track(ctx)
        p0 = ctx.call("get_session_player_params", track_name=t)
        dry = ctx.call("set_session_player_params", track_name=t, complexity=0.7, confirm=False)
        cs.expect_dry(dry, "set_session_player_params", True)
        res = ctx.call("set_session_player_params", track_name=t, complexity=0.7, confirm=True)
        p1 = ctx.call("get_session_player_params", track_name=t)
        ctx.note("params", {"before": p0, "after": p1})
        # Proxy: re-read via get_session_player_params (Session Player editor AX).
        cs.expect_write(res, "set_session_player_params", isinstance(res, dict) and res.get("ok") is not False, noop_ok=True)
        check(isinstance(res, dict) and res.get("ok") is not False, f"set_session_player_params failed: {res}")
    finally:
        for n in cs.new_names(before, cs.names()):
            try:
                ctx.call("delete_tracks", tracks=[n], confirm=True, force=True)
            except Exception:
                pass
