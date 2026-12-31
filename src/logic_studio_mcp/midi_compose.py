"""MIDI composition, MIDI file import/export and real-time MIDI sending (zero keystrokes).

Pure logic (Standard MIDI File writer/parser, note and position math, chord
building, message encoding, plans) is kept separate from the Logic UI code so it
can be unit-tested offline.

Routes:
- Write MIDI: build a Standard MIDI File in Python, then import it with
  File > Import > MIDI File... (menu-bar AX + open panel AX) onto the selected
  track at the playhead.
- Read a region's notes: select the region, File > Export > Selection as MIDI
  File..., then parse the exported file.
- Quantize / transpose / velocity: Region Inspector fields (AX value or popup).
- Real-time play: a second virtual MIDI source (default name "LogicMCP Notes"),
  separate from the MCU port "LogicMCP".

Not yet live-verified.
"""
from __future__ import annotations

import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

LIVE_VERIFIED = False
DEFAULT_PPQ = 960
PLAY_PORT_NAME = "LogicMCP Notes"
MCU_PORT_NAME = "LogicMCP"
MIDI_EXTS = {".mid", ".midi", ".smf"}
WORK_DIR = Path("~/logic-mcp-midi")

# ---------------------------------------------------------------------------
# Note names and positions
# ---------------------------------------------------------------------------

_NOTE_OFFSETS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_to_midi(note: int | str, middle_c_octave: int = 4) -> int:
    """Convert a MIDI number or note name ('C4', 'F#3', 'Bb2', 'C-1') to 0..127.

    By default C4 = 60 (middle C). Pass middle_c_octave=3 for the C3 = 60 convention.
    """
    if isinstance(note, bool):
        raise ValueError(f"Invalid note: {note!r}")
    if isinstance(note, (int, float)) and float(note).is_integer():
        n = int(note)
    else:
        s = str(note).strip()
        if re.fullmatch(r"\d+", s):
            n = int(s)
        else:
            m = re.fullmatch(r"([A-Ga-g])([#b♯♭x]?)(-?\d+)", s)
            if not m:
                raise ValueError(f"Invalid note name: {note!r}")
            letter, acc, octv = m.group(1).upper(), m.group(2), int(m.group(3))
            semi = _NOTE_OFFSETS[letter]
            if acc in ("#", "♯"):
                semi += 1
            elif acc in ("b", "♭"):
                semi -= 1
            elif acc == "x":
                semi += 2
            n = (octv + (4 - int(middle_c_octave)) + 1) * 12 + semi
    if not 0 <= n <= 127:
        raise ValueError(f"Note out of MIDI range 0..127: {note!r} -> {n}")
    return n


def midi_to_note_name(n: int, middle_c_octave: int = 4) -> str:
    n = int(n)
    octave = n // 12 - 1 - (4 - int(middle_c_octave))
    return f"{_SHARP_NAMES[n % 12]}{octave}"


def parse_time_signature(ts: str | Sequence[int] | None) -> tuple[int, int]:
    if ts is None:
        return 4, 4
    if isinstance(ts, str):
        m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", ts)
        if not m:
            raise ValueError(f"Invalid time signature: {ts!r}")
        num, den = int(m.group(1)), int(m.group(2))
    else:
        num, den = int(ts[0]), int(ts[1])
    if num < 1 or den < 1 or den & (den - 1):
        raise ValueError(f"Invalid time signature: {ts!r}")
    return num, den


def position_to_beats(bar: float = 1, beat: float = 1, time_signature: Any = None) -> float:
    """Musical position (bar >= 1, beat >= 1, beat counted in denominator units) -> beats from 1 1 1 1.

    One 'beat' here is one denominator note (a quarter in x/4, an eighth in x/8).
    """
    num, _ = parse_time_signature(time_signature)
    bar = float(bar)
    beat = float(beat)
    if bar < 1:
        raise ValueError("bar must be >= 1")
    if beat < 1:
        raise ValueError("beat must be >= 1")
    return (bar - 1) * num + (beat - 1)


def beats_to_position(beats: float, time_signature: Any = None) -> dict[str, float]:
    num, _ = parse_time_signature(time_signature)
    bar = int(beats // num) + 1
    beat = beats - (bar - 1) * num + 1
    return {"bar": bar, "beat": round(beat, 6)}


def _event_position(ev: dict[str, Any], time_signature: Any) -> float:
    if "start" in ev and ev["start"] is not None:
        st = ev["start"]
        if isinstance(st, str):
            parts = st.split(".")
            bar = float(parts[0])
            beat = float(parts[1]) if len(parts) > 1 and parts[1] else 1.0
            if len(parts) > 2 and parts[2]:
                beat += (float(parts[2]) - 1) / 4.0
            return position_to_beats(bar, beat, time_signature)
        if isinstance(st, (list, tuple)):
            return position_to_beats(st[0], st[1] if len(st) > 1 else 1, time_signature)
        raise ValueError(f"start must be 'bar.beat' or [bar, beat]: {st!r}")
    return position_to_beats(ev.get("bar", ev.get("start_bar", 1)), ev.get("beat", ev.get("start_beat", 1)),
                             time_signature)


def _length_beats(ev: dict[str, Any], time_signature: Any, default: float = 1.0) -> float:
    num, _ = parse_time_signature(time_signature)
    if ev.get("length_beats") is not None:
        v = float(ev["length_beats"])
    elif ev.get("length_bars") is not None:
        v = float(ev["length_bars"]) * num
    elif ev.get("length") is not None:
        v = float(ev["length"])
    else:
        v = default
    if v <= 0:
        raise ValueError("note length must be > 0")
    return v


def _channel(ev: dict[str, Any], default: int = 1) -> int:
    ch = int(ev.get("channel", default))
    if not 1 <= ch <= 16:
        raise ValueError(f"channel must be 1..16, got {ch}")
    return ch - 1


def _clamp7(v: Any, name: str, lo: int = 0) -> int:
    v = int(v)
    if not lo <= v <= 127:
        raise ValueError(f"{name} must be {lo}..127, got {v}")
    return v


# ---------------------------------------------------------------------------
# Chords
# ---------------------------------------------------------------------------

CHORD_INTERVALS: dict[str, tuple[int, ...]] = {
    "major": (0, 4, 7), "maj": (0, 4, 7), "m": (0, 3, 7), "minor": (0, 3, 7), "min": (0, 3, 7),
    "dim": (0, 3, 6), "diminished": (0, 3, 6), "aug": (0, 4, 8), "augmented": (0, 4, 8),
    "sus2": (0, 2, 7), "sus4": (0, 5, 7), "5": (0, 7),
    "7": (0, 4, 7, 10), "dom7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11), "m7": (0, 3, 7, 10),
    "min7": (0, 3, 7, 10), "m7b5": (0, 3, 6, 10), "dim7": (0, 3, 6, 9), "mMaj7": (0, 3, 7, 11),
    "6": (0, 4, 7, 9), "m6": (0, 3, 7, 9), "9": (0, 4, 7, 10, 14), "maj9": (0, 4, 7, 11, 14),
    "m9": (0, 3, 7, 10, 14), "add9": (0, 4, 7, 14), "7sus4": (0, 5, 7, 10),
}
_QUALITY_ALIASES = {"": "major", "M": "major", "-": "minor", "+": "aug", "o": "dim", "°": "dim",
                    "min7b5": "m7b5", "ø": "m7b5", "Maj7": "maj7", "M7": "maj7"}


def parse_chord_symbol(symbol: str) -> tuple[str, str, str | None]:
    """'Cm7', 'F#maj7', 'Bb/D' -> (root, quality, bass or None)."""
    s = str(symbol).strip()
    bass = None
    if "/" in s:
        s, bass = s.split("/", 1)
        bass = bass.strip()
    m = re.match(r"^([A-Ga-g][#b♯♭]?)(.*)$", s)
    if not m:
        raise ValueError(f"Invalid chord symbol: {symbol!r}")
    root = m.group(1)[0].upper() + m.group(1)[1:]
    q = m.group(2).strip()
    q = _QUALITY_ALIASES.get(q, q)
    if q not in CHORD_INTERVALS:
        raise ValueError(f"Unknown chord quality {q!r} in {symbol!r}. Known: {sorted(set(CHORD_INTERVALS))}")
    return root, q, bass


def chord_pitches(root: int | str, quality: str = "major", octave: int = 4, inversion: int = 0,
                  bass: int | str | None = None, middle_c_octave: int = 4) -> list[int]:
    q = _QUALITY_ALIASES.get(str(quality).strip(), str(quality).strip())
    if q not in CHORD_INTERVALS:
        raise ValueError(f"Unknown chord quality {quality!r}")
    if isinstance(root, str) and not re.search(r"-?\d+$", root.strip()):
        root_midi = note_to_midi(f"{root.strip()}{int(octave)}", middle_c_octave)
    else:
        root_midi = note_to_midi(root, middle_c_octave)
    pitches = [root_midi + i for i in CHORD_INTERVALS[q]]
    inv = int(inversion)
    if not 0 <= inv < len(pitches):
        raise ValueError(f"inversion must be 0..{len(pitches) - 1}")
    for _ in range(inv):
        pitches.append(pitches.pop(0) + 12)
    if bass is not None:
        if isinstance(bass, str) and not re.search(r"-?\d+$", bass.strip()):
            b = note_to_midi(f"{bass.strip()}{int(octave)}", middle_c_octave)
        else:
            b = note_to_midi(bass, middle_c_octave)
        while b >= pitches[0]:
            b -= 12
        pitches.insert(0, b)
    for p in pitches:
        if not 0 <= p <= 127:
            raise ValueError(f"Chord note out of MIDI range: {p}")
    return pitches


# ---------------------------------------------------------------------------
# Standard MIDI File writer / parser
# ---------------------------------------------------------------------------

def _vlq(value: int) -> bytes:
    if value < 0:
        raise ValueError("negative delta time")
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def _read_vlq(data: bytes, i: int) -> tuple[int, int]:
    value = 0
    for _ in range(4):
        b = data[i]
        i += 1
        value = (value << 7) | (b & 0x7F)
        if not b & 0x80:
            return value, i
    raise ValueError("Invalid variable-length quantity")


@dataclass
class MidiEvent:
    tick: int
    kind: str  # note, cc, program, pitch_bend, aftertouch, poly_aftertouch, sysex, meta, other
    data: dict[str, Any] = field(default_factory=dict)
    order: int = 0

    def to_bytes(self) -> bytes:
        d = self.data
        k = self.kind
        ch = int(d.get("channel", 0))
        if k == "note_on":
            return bytes([0x90 | ch, d["pitch"], d["velocity"]])
        if k == "note_off":
            return bytes([0x80 | ch, d["pitch"], d.get("velocity", 0)])
        if k == "cc":
            return bytes([0xB0 | ch, d["controller"], d["value"]])
        if k == "program":
            return bytes([0xC0 | ch, d["program"]])
        if k == "aftertouch":
            return bytes([0xD0 | ch, d["value"]])
        if k == "poly_aftertouch":
            return bytes([0xA0 | ch, d["pitch"], d["value"]])
        if k == "pitch_bend":
            v = int(d["value14"])
            return bytes([0xE0 | ch, v & 0x7F, (v >> 7) & 0x7F])
        if k == "sysex":
            payload = bytes(d["bytes"])
            if payload[:1] == b"\xf0":
                payload = payload[1:]  # the F0 status byte is written separately
            return bytes([0xF0]) + _vlq(len(payload)) + payload
        if k == "meta":
            payload = bytes(d["bytes"])
            return bytes([0xFF, d["type"]]) + _vlq(len(payload)) + payload
        if k == "raw":
            return bytes(d["bytes"])
        raise ValueError(f"Unknown event kind {k}")


def _meta_text(kind: int, text: str) -> MidiEvent:
    return MidiEvent(0, "meta", {"type": kind, "bytes": str(text).encode("utf-8")})


def tempo_meta(bpm: float) -> MidiEvent:
    if not 5 <= float(bpm) <= 999:
        raise ValueError("tempo must be 5..999 BPM")
    us = int(round(60_000_000 / float(bpm)))
    return MidiEvent(0, "meta", {"type": 0x51, "bytes": us.to_bytes(3, "big")})


def time_signature_meta(ts: Any) -> MidiEvent:
    num, den = parse_time_signature(ts)
    return MidiEvent(0, "meta", {"type": 0x58, "bytes": bytes([num, den.bit_length() - 1, 24, 8])})


def build_track_events(spec: dict[str, Any], ppq: int = DEFAULT_PPQ, time_signature: Any = None,
                       middle_c_octave: int = 4) -> list[MidiEvent]:
    """Turn a track spec (notes, chords, cc, program_changes, pitch_bends, aftertouch, sysex) into events."""
    _, den = parse_time_signature(time_signature)
    tpb = ppq * 4.0 / den  # ticks per denominator beat
    evs: list[MidiEvent] = []
    order = 0

    def add(tick: float, kind: str, data: dict[str, Any], prio: int = 1) -> None:
        nonlocal order
        evs.append(MidiEvent(max(0, int(round(tick))), kind, data, order * 4 + prio))
        order += 1

    def add_note(pitch: int, vel: int, start: float, length: float, ch: int) -> None:
        s = start * tpb
        e = (start + length) * tpb
        add(s, "note_on", {"channel": ch, "pitch": pitch, "velocity": vel}, prio=2)
        add(max(e, s + 1), "note_off", {"channel": ch, "pitch": pitch, "velocity": 0}, prio=0)

    for n in spec.get("notes") or []:
        if not isinstance(n, dict):
            raise ValueError(f"Each note must be an object, got {n!r}")
        pitch = note_to_midi(n.get("pitch", n.get("note")), middle_c_octave)
        vel = _clamp7(n.get("velocity", 100), "velocity", 1)
        add_note(pitch, vel, _event_position(n, time_signature), _length_beats(n, time_signature), _channel(n))
    for c in spec.get("chords") or []:
        if isinstance(c, str):
            c = {"symbol": c}
        c = dict(c)
        if c.get("symbol"):
            root, quality, bass = parse_chord_symbol(c["symbol"])
            c.setdefault("root", root)
            c.setdefault("quality", quality)
            if bass and c.get("bass") is None:
                c["bass"] = bass
        if c.get("notes"):
            pitches = [note_to_midi(p, middle_c_octave) for p in c["notes"]]
        else:
            pitches = chord_pitches(c["root"], c.get("quality", "major"), int(c.get("octave", 4)),
                                    int(c.get("inversion", 0)), c.get("bass"), middle_c_octave)
        vel = _clamp7(c.get("velocity", 90), "velocity", 1)
        start = _event_position(c, time_signature)
        length = _length_beats(c, time_signature, default=float(parse_time_signature(time_signature)[0]))
        ch = _channel(c)
        strum = float(c.get("strum_beats", 0) or 0)
        for i, p in enumerate(pitches):
            add_note(p, vel, start + i * strum, max(length - i * strum, 1e-3), ch)
    for e in spec.get("cc") or []:
        add(_event_position(e, time_signature) * tpb, "cc",
            {"channel": _channel(e), "controller": _clamp7(e["controller"], "controller"),
             "value": _clamp7(e["value"], "value")})
    for e in spec.get("program_changes") or []:
        add(_event_position(e, time_signature) * tpb, "program",
            {"channel": _channel(e), "program": _clamp7(e["program"], "program")})
    for e in spec.get("pitch_bends") or []:
        add(_event_position(e, time_signature) * tpb, "pitch_bend",
            {"channel": _channel(e), "value14": bend_to_14bit(e)})
    for e in spec.get("aftertouch") or []:
        d: dict[str, Any] = {"channel": _channel(e), "value": _clamp7(e["value"], "value")}
        if e.get("pitch", e.get("note")) is not None:
            d["pitch"] = note_to_midi(e.get("pitch", e.get("note")), middle_c_octave)
            add(_event_position(e, time_signature) * tpb, "poly_aftertouch", d)
        else:
            add(_event_position(e, time_signature) * tpb, "aftertouch", d)
    for e in spec.get("sysex") or []:
        add(_event_position(e, time_signature) * tpb, "sysex", {"bytes": normalize_sysex(e.get("data", e.get("bytes")))})
    return evs


def bend_to_14bit(e: dict[str, Any] | int) -> int:
    """Pitch bend: 'value' is signed -8192..8191 (0 = centre); 'unsigned' is 0..16383."""
    if isinstance(e, (int, float)):
        e = {"value": int(e)}
    if e.get("unsigned") is not None:
        v = int(e["unsigned"])
        if not 0 <= v <= 16383:
            raise ValueError("unsigned pitch bend must be 0..16383")
        return v
    v = int(e.get("value", 0))
    if not -8192 <= v <= 8191:
        raise ValueError("pitch bend value must be -8192..8191 (use 'unsigned' for 0..16383)")
    return v + 8192


def normalize_sysex(data: Any) -> list[int]:
    """Accept a list of ints or a hex string; return bytes framed with F0 ... F7."""
    if isinstance(data, str):
        s = re.sub(r"(0x|[\s,])", "", data)
        if len(s) % 2:
            raise ValueError("SysEx hex string must have an even number of digits")
        vals = [int(s[i:i + 2], 16) for i in range(0, len(s), 2)]
    else:
        vals = [int(x) for x in (data or [])]
    if not vals:
        raise ValueError("SysEx data is empty")
    if vals[0] != 0xF0:
        vals.insert(0, 0xF0)
    if vals[-1] != 0xF7:
        vals.append(0xF7)
    for v in vals:
        if not 0 <= v <= 255:
            raise ValueError("SysEx bytes must be 0..255")
    for v in vals[1:-1]:
        if v > 0x7F:
            raise ValueError("SysEx data bytes must be 0..127")
    return vals


def encode_track(events: Sequence[MidiEvent], end_tick: int | None = None) -> bytes:
    evs = sorted(events, key=lambda e: (e.tick, e.order))
    body = bytearray()
    last = 0
    for e in evs:
        body += _vlq(e.tick - last) + e.to_bytes()
        last = e.tick
    # The end-of-track meta event carries the padding delta (a bare delta with no event is invalid).
    pad = int(end_tick) - last if end_tick is not None and end_tick > last else 0
    body += _vlq(pad) + bytes([0xFF, 0x2F, 0x00])
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def build_midi_file(notes: Sequence[dict] | None = None, chords: Sequence[Any] | None = None,
                    cc: Sequence[dict] | None = None, program_changes: Sequence[dict] | None = None,
                    pitch_bends: Sequence[dict] | None = None, aftertouch: Sequence[dict] | None = None,
                    sysex: Sequence[dict] | None = None, tracks: Sequence[dict] | None = None,
                    tempo: float | None = None, time_signature: Any = None, ppq: int = DEFAULT_PPQ,
                    name: str | None = None, length_bars: float | None = None,
                    middle_c_octave: int = 4) -> bytes:
    """Build a Standard MIDI File (format 0 for one track, format 1 for several)."""
    ppq = int(ppq)
    if not 24 <= ppq <= 32767:
        raise ValueError("ppq must be 24..32767")
    num, den = parse_time_signature(time_signature)
    single = {"notes": notes, "chords": chords, "cc": cc, "program_changes": program_changes,
              "pitch_bends": pitch_bends, "aftertouch": aftertouch, "sysex": sysex, "name": name}
    specs = [dict(t) for t in tracks] if tracks else [single]
    if tracks and any(single[k] for k in ("notes", "chords", "cc", "program_changes", "pitch_bends", "aftertouch", "sysex")):
        raise ValueError("Pass either top-level notes/chords/... or tracks, not both")
    conductor: list[MidiEvent] = []
    if name and len(specs) > 1:
        conductor.append(_meta_text(0x03, name))
    if tempo is not None:
        conductor.append(tempo_meta(tempo))
    if time_signature is not None:
        conductor.append(time_signature_meta(time_signature))
    tpb_bar = ppq * 4.0 / den * num
    end_tick = int(round(float(length_bars) * tpb_bar)) if length_bars else None
    track_chunks: list[bytes] = []
    for spec in specs:
        evs = build_track_events(spec, ppq, time_signature, middle_c_octave)
        if spec.get("name"):
            evs.insert(0, MidiEvent(0, "meta", {"type": 0x03, "bytes": str(spec["name"]).encode("utf-8")}, -1))
        track_chunks.append(evs)
    multi = len(specs) > 1
    chunks: list[bytes] = []
    if multi:
        chunks.append(encode_track(conductor))
        chunks += [encode_track(ev, end_tick) for ev in track_chunks]
    else:
        chunks.append(encode_track(conductor + track_chunks[0], end_tick))
    header = b"MThd" + struct.pack(">IHHH", 6, 1 if multi else 0, len(chunks), ppq)
    return header + b"".join(chunks)


def parse_midi_file(data: bytes) -> dict[str, Any]:
    """Parse a Standard MIDI File (format 0 or 1) into tracks of decoded events."""
    if data[:4] != b"MThd":
        raise ValueError("Not a Standard MIDI File (missing MThd)")
    hlen, fmt, ntrks, division = struct.unpack(">IHHH", data[4:14])
    if division & 0x8000:
        raise ValueError("SMPTE time division is not supported")
    ppq = division
    i = 8 + hlen
    tracks = []
    for _ in range(ntrks):
        if data[i:i + 4] != b"MTrk":
            raise ValueError("Expected MTrk chunk")
        tlen = struct.unpack(">I", data[i + 4:i + 8])[0]
        tracks.append(_parse_track(data[i + 8:i + 8 + tlen]))
        i += 8 + tlen
    return {"format": fmt, "ppq": ppq, "tracks": tracks}


def _parse_track(body: bytes) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    i = 0
    tick = 0
    running: int | None = None
    while i < len(body):
        delta, i = _read_vlq(body, i)
        tick += delta
        status = body[i]
        if status < 0x80:
            if running is None:
                raise ValueError("Running status without previous status")
            status = running
        else:
            i += 1
            if status < 0xF0:
                running = status
        if status == 0xFF:
            mtype = body[i]
            ln, i = _read_vlq(body, i + 1)
            payload = body[i:i + ln]
            i += ln
            ev: dict[str, Any] = {"tick": tick, "kind": "meta", "type": mtype}
            if mtype == 0x51:
                ev["tempo_bpm"] = round(60_000_000 / int.from_bytes(payload, "big"), 4)
            elif mtype == 0x58:
                ev["time_signature"] = f"{payload[0]}/{1 << payload[1]}"
            elif mtype in (0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07):
                ev["text"] = payload.decode("utf-8", "replace")
            out.append(ev)
            if mtype == 0x2F:
                break
            continue
        if status in (0xF0, 0xF7):
            ln, i = _read_vlq(body, i)
            payload = body[i:i + ln]
            i += ln
            out.append({"tick": tick, "kind": "sysex", "bytes": ([0xF0] if status == 0xF0 else []) + list(payload)})
            continue
        hi, ch = status & 0xF0, status & 0x0F
        if hi in (0xC0, 0xD0):
            d1 = body[i]
            i += 1
            if hi == 0xC0:
                out.append({"tick": tick, "kind": "program", "channel": ch + 1, "program": d1})
            else:
                out.append({"tick": tick, "kind": "aftertouch", "channel": ch + 1, "value": d1})
            continue
        d1, d2 = body[i], body[i + 1]
        i += 2
        if hi == 0x90 and d2 > 0:
            out.append({"tick": tick, "kind": "note_on", "channel": ch + 1, "pitch": d1, "velocity": d2})
        elif hi in (0x80, 0x90):
            out.append({"tick": tick, "kind": "note_off", "channel": ch + 1, "pitch": d1, "velocity": d2})
        elif hi == 0xA0:
            out.append({"tick": tick, "kind": "poly_aftertouch", "channel": ch + 1, "pitch": d1, "value": d2})
        elif hi == 0xB0:
            out.append({"tick": tick, "kind": "cc", "channel": ch + 1, "controller": d1, "value": d2})
        elif hi == 0xE0:
            out.append({"tick": tick, "kind": "pitch_bend", "channel": ch + 1, "value14": (d2 << 7) | d1,
                        "value": ((d2 << 7) | d1) - 8192})
    return out


def summarize_midi(parsed: dict[str, Any], time_signature: Any = None) -> dict[str, Any]:
    """Pair note-ons with note-offs and report notes in bars/beats plus other events."""
    ppq = parsed["ppq"]
    ts = time_signature
    tempo = None
    for tr in parsed["tracks"]:
        for e in tr:
            if e["kind"] == "meta" and e.get("type") == 0x58 and ts is None:
                ts = e["time_signature"]
            if e["kind"] == "meta" and e.get("type") == 0x51 and tempo is None:
                tempo = e["tempo_bpm"]
    num, den = parse_time_signature(ts)
    tpb = ppq * 4.0 / den
    notes, others = [], []
    names = []
    for ti, tr in enumerate(parsed["tracks"]):
        open_notes: dict[tuple[int, int], list[dict]] = {}
        tname = next((e.get("text") for e in tr if e["kind"] == "meta" and e.get("type") == 0x03), None)
        names.append(tname)
        for e in tr:
            if e["kind"] == "note_on":
                open_notes.setdefault((e["channel"], e["pitch"]), []).append(e)
            elif e["kind"] == "note_off":
                stack = open_notes.get((e["channel"], e["pitch"]))
                if stack:
                    on = stack.pop(0)
                    start = on["tick"] / tpb
                    length = (e["tick"] - on["tick"]) / tpb
                    pos = beats_to_position(start, ts)
                    notes.append({"track": ti, "channel": on["channel"], "pitch": on["pitch"],
                                  "note": midi_to_note_name(on["pitch"]), "velocity": on["velocity"],
                                  "bar": pos["bar"], "beat": pos["beat"], "length_beats": round(length, 6),
                                  "start_tick": on["tick"], "duration_ticks": e["tick"] - on["tick"]})
            elif e["kind"] in ("cc", "program", "pitch_bend", "aftertouch", "poly_aftertouch", "sysex"):
                pos = beats_to_position(e["tick"] / tpb, ts)
                item = {k: v for k, v in e.items() if k != "tick"}
                item.update({"track": ti, "bar": pos["bar"], "beat": pos["beat"]})
                if "pitch" in item:
                    item["note"] = midi_to_note_name(item["pitch"])
                others.append(item)
    notes.sort(key=lambda n: (n["start_tick"], n["pitch"]))
    return {"format": parsed["format"], "ppq": ppq, "tempo_bpm": tempo, "time_signature": f"{num}/{den}",
            "track_names": names, "note_count": len(notes), "notes": notes, "other_events": others}


# ---------------------------------------------------------------------------
# Real-time message encoding
# ---------------------------------------------------------------------------

def encode_channel_message(kind: str, channel: int = 1, **kw: Any) -> list[int]:
    ch = _channel({"channel": channel})
    if kind == "note_on":
        return [0x90 | ch, note_to_midi(kw["note"], kw.get("middle_c_octave", 4)), _clamp7(kw.get("velocity", 100), "velocity", 1)]
    if kind == "note_off":
        return [0x80 | ch, note_to_midi(kw["note"], kw.get("middle_c_octave", 4)), _clamp7(kw.get("velocity", 0), "velocity")]
    if kind == "cc":
        return [0xB0 | ch, _clamp7(kw["controller"], "controller"), _clamp7(kw["value"], "value")]
    if kind == "program":
        return [0xC0 | ch, _clamp7(kw["program"], "program")]
    if kind == "pitch_bend":
        v = bend_to_14bit(kw)
        return [0xE0 | ch, v & 0x7F, (v >> 7) & 0x7F]
    if kind == "aftertouch":
        if kw.get("note") is not None:
            return [0xA0 | ch, note_to_midi(kw["note"], kw.get("middle_c_octave", 4)), _clamp7(kw["value"], "value")]
        return [0xD0 | ch, _clamp7(kw["value"], "value")]
    raise ValueError(f"Unknown message kind {kind}")


def plan_sequence(events: Sequence[dict[str, Any]], tempo: float = 120.0, time_signature: Any = None,
                  middle_c_octave: int = 4) -> list[dict[str, Any]]:
    """Expand a timed event list into absolute-millisecond MIDI messages (notes get their note-offs)."""
    tempo = float(tempo)
    if tempo <= 0:
        raise ValueError("tempo must be > 0")
    _, den = parse_time_signature(time_signature)
    ms_per_beat = 60_000.0 / tempo * 4.0 / den
    out: list[dict[str, Any]] = []
    for idx, e in enumerate(events):
        kind = str(e.get("type", "note"))
        ch = int(e.get("channel", 1))
        if e.get("time_ms") is not None:
            t = float(e["time_ms"])
        else:
            t = _event_position(e, time_signature) * ms_per_beat
        if kind in ("note", "chord"):
            if kind == "note":
                pitches = [note_to_midi(e.get("pitch", e.get("note")), middle_c_octave)]
            elif e.get("notes"):
                pitches = [note_to_midi(p, middle_c_octave) for p in e["notes"]]
            else:
                c = dict(e)
                if c.get("symbol"):
                    root, quality, bass = parse_chord_symbol(c["symbol"])
                    c.setdefault("root", root)
                    c.setdefault("quality", quality)
                    if bass and c.get("bass") is None:
                        c["bass"] = bass
                pitches = chord_pitches(c["root"], c.get("quality", "major"), int(c.get("octave", 4)),
                                        int(c.get("inversion", 0)), c.get("bass"), middle_c_octave)
            if e.get("duration_ms") is not None:
                dur = float(e["duration_ms"])
            else:
                dur = _length_beats(e, time_signature) * ms_per_beat
            for p in pitches:
                out.append({"t_ms": t, "order": idx * 2 + 1, "msg": encode_channel_message("note_on", ch, note=p, velocity=e.get("velocity", 100))})
                out.append({"t_ms": t + max(dur, 1.0), "order": idx * 2, "msg": encode_channel_message("note_off", ch, note=p)})
        elif kind == "cc":
            out.append({"t_ms": t, "order": idx * 2, "msg": encode_channel_message("cc", ch, controller=e["controller"], value=e["value"])})
        elif kind in ("program", "program_change"):
            out.append({"t_ms": t, "order": idx * 2, "msg": encode_channel_message("program", ch, program=e["program"])})
        elif kind == "pitch_bend":
            out.append({"t_ms": t, "order": idx * 2, "msg": encode_channel_message("pitch_bend", ch, value=e.get("value", 0), unsigned=e.get("unsigned"))})
        elif kind == "aftertouch":
            out.append({"t_ms": t, "order": idx * 2, "msg": encode_channel_message("aftertouch", ch, value=e["value"], note=e.get("note"))})
        elif kind == "sysex":
            out.append({"t_ms": t, "order": idx * 2, "msg": normalize_sysex(e.get("data", e.get("bytes")))})
        else:
            raise ValueError(f"Unknown sequence event type {kind!r}")
    out.sort(key=lambda m: (m["t_ms"], m["order"]))
    return out


# ---------------------------------------------------------------------------
# Logic UI helpers (menu bar, dialogs, regions)
# ---------------------------------------------------------------------------

def _reject_master(track: str | None) -> None:
    if track is not None and str(track).strip().lower() == "master":
        raise ValueError("Master is read-only")


def lane_regions(track: str) -> list[dict[str, Any]]:
    """Regions on a track lane: [{'index', 'description'}]."""
    from .plugins import _get_logic_app
    from .regions import _attr, _lane_regions, _track_lanes
    from . import popup_menu as pm

    _, app = _get_logic_app(activate=False)
    lanes = _track_lanes(app)
    q = pm.norm(track)
    match = [l for l in lanes if pm.norm(l[0]) == q] or [l for l in lanes if q and q in pm.norm(l[0])]
    if not match:
        raise ValueError(f"Track {track!r} not found. Available: {[l[0] for l in lanes]}")
    name, la = match[0]
    return [{"index": i, "description": str(_attr(r, "AXDescription") or "")} for i, r in enumerate(_lane_regions(la))]


def all_lane_counts() -> dict[str, int]:
    try:
        from .plugins import _get_logic_app
        from .regions import _lane_regions, _track_lanes
        _, app = _get_logic_app(activate=False)
        return {name: len(_lane_regions(la)) for name, la in _track_lanes(app)}
    except Exception:
        return {}


def select_track(track: str) -> list[str]:
    from .plugins import _get_logic_app
    from .architecture import _select_headers
    _, app = _get_logic_app(activate=True)
    return _select_headers(app, [track])


def track_names() -> list[str]:
    from .plugins import _get_logic_app
    from .appearance import _header_names
    _, app = _get_logic_app(activate=False)
    return list(_header_names(app))


def save_panel_set_path(b: Any, dlg: Any, path: Path) -> dict[str, Any]:
    """Set the folder (PathTextField) and file name (saveAsNameTextField) in a save panel."""
    from . import file_ops as fo
    from . import popup_menu as pm
    nodes = fo._walk(b, dlg, 12)
    res: dict[str, Any] = {}
    path.parent.mkdir(parents=True, exist_ok=True)
    res.update(fo.navigate_save_panel_dir(b, dlg, path.parent))
    nodes = fo._walk(b, dlg, 12)
    name_field = next((n for n in nodes if b.role(n) == "AXTextField"
                       and str(b.attr(n, "AXIdentifier") or "") == "saveAsNameTextField"), None)
    if name_field is None:
        name_field = next((n for n in nodes if b.role(n) == "AXTextField"
                           and pm.norm(b.attr(n, "AXDescription") or "") in ("save as", "name", "filename")), None)
    if name_field is None:
        raise pm.PopupMenuError("Save-as name field not found in save panel")
    b.set_attr(name_field, "AXValue", path.name)
    b.sleep(0.2)
    res["name_set"] = str(b.attr(name_field, "AXValue") or "")
    return res


def dismiss_follow_ups(b: Any, buttons: Sequence[str], rounds: int = 3,
                       exclude: Sequence[Any] = ()) -> list[str]:
    from . import file_ops as fo
    pressed = []
    seen = list(exclude)
    for r in range(rounds):
        timeout = 2.5 if r == 0 else 1.2
        deadline = time.monotonic() + timeout
        dlg = None
        while time.monotonic() < deadline:
            for cand in fo._dialogs(b):
                if any(cand == e for e in seen):
                    continue
                ident = str(b.attr(cand, "AXIdentifier") or "")
                if ident in ("open-panel", "save-panel"):
                    continue
                dlg = cand
                break
            if dlg is not None:
                break
            b.sleep(0.12)
        if dlg is None:
            break
        p = fo._press_button(b, dlg, buttons)
        if p is None:
            break
        pressed.append(p)
        seen.append(dlg)
        b.sleep(0.35)
    return pressed


def _safe_filename(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._ -]+", "_", str(name)).strip() or "midi"
    return s


# ---------------------------------------------------------------------------
# Tools: write / import MIDI
# ---------------------------------------------------------------------------

def _resolve_out_path(path: str | None, name: str | None) -> Path:
    if path:
        p = Path(str(path)).expanduser()
        if p.suffix.lower() not in MIDI_EXTS:
            p = p.with_suffix(".mid")
    else:
        p = WORK_DIR.expanduser() / f"{_safe_filename(name or 'composition')}-{int(time.time())}.mid"
    return p


def write_midi_file(path: str | None = None, notes: list[dict] | None = None, chords: list[Any] | None = None,
                    cc: list[dict] | None = None, program_changes: list[dict] | None = None,
                    pitch_bends: list[dict] | None = None, aftertouch: list[dict] | None = None,
                    sysex: list[dict] | None = None, tracks: list[dict] | None = None,
                    tempo: float | None = None, time_signature: str | None = None, ppq: int = DEFAULT_PPQ,
                    name: str | None = None, length_bars: float | None = None, middle_c_octave: int = 4,
                    overwrite: bool = False, confirm: bool = False) -> dict[str, Any]:
    """Write a Standard MIDI File from notes, chords, CC, program changes, pitch bends, aftertouch and SysEx.

    Positions are bar/beat relative to the file start (bar 1, beat 1 = start). Does not touch Logic.
    Dry run unless confirm=True. Never overwrites an existing file unless overwrite=True.
    """
    data = build_midi_file(notes=notes, chords=chords, cc=cc, program_changes=program_changes,
                           pitch_bends=pitch_bends, aftertouch=aftertouch, sysex=sysex, tracks=tracks,
                           tempo=tempo, time_signature=time_signature, ppq=ppq, name=name,
                           length_bars=length_bars, middle_c_octave=middle_c_octave)
    out = _resolve_out_path(path, name)
    summary = summarize_midi(parse_midi_file(data), time_signature)
    plan = {"path": str(out), "bytes": len(data), "exists": out.exists(), "format": summary["format"],
            "note_count": summary["note_count"], "other_event_count": len(summary["other_events"])}
    if out.exists() and not overwrite:
        plan["blockers"] = ["file exists; pass overwrite=True to replace it"]
    if not confirm or "blockers" in plan:
        return {"ok": "blockers" not in plan, "dry_run": not confirm, "plan": plan,
                "preview": {"notes": summary["notes"][:64], "other_events": summary["other_events"][:32]},
                "live_verified": LIVE_VERIFIED}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    check = summarize_midi(parse_midi_file(out.read_bytes()), time_signature)
    return {"ok": check["note_count"] == summary["note_count"], "dry_run": False, "path": str(out),
            "verified": check["note_count"] == summary["note_count"], "note_count": check["note_count"],
            "live_verified": LIVE_VERIFIED}


def validate_midi_path(path: str) -> Path:
    p = Path(str(path)).expanduser()
    if p.suffix.lower() not in MIDI_EXTS:
        raise ValueError(f"Not a MIDI file ({sorted(MIDI_EXTS)}): {p.name}")
    if not p.is_file():
        raise FileNotFoundError(f"MIDI file not found: {p}")
    parse_midi_file(p.read_bytes())
    return p.resolve()


def plan_import_midi(path: str, track_name: str | None, bar: int | None, beat: int = 1) -> dict[str, Any]:
    p = validate_midi_path(path)
    _reject_master(track_name)
    if bar is not None and int(bar) < 1:
        raise ValueError("bar must be >= 1")
    if float(beat) < 1:
        raise ValueError("beat must be >= 1")
    parsed = parse_midi_file(p.read_bytes())
    summary = summarize_midi(parsed)
    steps = []
    if track_name:
        steps.append(f"Select track {track_name!r}")
    if bar is not None:
        steps.append(f"Move playhead to bar {int(bar)} beat {beat}")
    steps += ["File > Import > MIDI File...", f"Choose {p.name!r} in the open panel",
              "Answer follow-up dialogs without changing the project tempo",
              "Verify new regions appeared"]
    return {"file": str(p), "track": track_name, "bar": bar, "beat": beat, "format": parsed["format"],
            "midi_tracks": len(parsed["tracks"]), "note_count": summary["note_count"], "steps": steps}


def _import_midi_live(p: Path, track_name: str | None, bar: int | None, beat: float) -> dict[str, Any]:
    from . import file_ops as fo
    from . import popup_menu as pm

    result: dict[str, Any] = {}
    if track_name:
        result["selected"] = select_track(track_name)
    if bar is not None:
        from .regions import set_playhead
        result["playhead"] = set_playhead(int(bar), int(beat))
    from collections import Counter as _Counter
    before_tracks = track_names()
    before_on_target = len(lane_regions(track_name)) if track_name else 0
    before = all_lane_counts()
    b, _ = fo._app()
    from . import regions as _regs_pre
    before_lane_counts = [len(_regs_pre._lane_regions(l[1])) for l in _regs_pre._track_lanes(b.app)]
    menu = fo.find_menu_bar_path(b, [["File", "Import", "MIDI File"], ["File", "Import", "MIDI File..."]])
    if menu is None:
        raise RuntimeError("File > Import > MIDI File... not found")
    result["menu"] = fo.press_menu_bar_path(b, menu)
    dlg = fo._wait_dialog(b)
    if dlg is None:
        raise RuntimeError("MIDI import open panel did not appear")
    result["panel"] = fo.choose_file_in_panel(b, dlg, p, ["Import", "Open", "Choose"])
    # Tempo / track-creation follow-ups: keep the project tempo and accept placement defaults.
    result["follow_ups"] = dismiss_follow_ups(b, ["No", "Keep", "Don't Import", "Don’t Import", "Import", "OK"], exclude=[dlg])
    b.sleep(0.6)
    after_tracks = track_names()
    created_tracks = list((_Counter(after_tracks) - _Counter(before_tracks)).elements())
    after = all_lane_counts()
    new_regions = {t: after.get(t, 0) - before.get(t, 0) for t in set(before) | set(after)
                   if after.get(t, 0) != before.get(t, 0)}
    result["created_tracks"] = created_tracks
    if track_name:
        cur_on_target = lane_regions(track_name)
        if len(cur_on_target) <= before_on_target and created_tracks:
            # Logic's File > Import > MIDI File... creates a new track with the imported region.
            # Locate the exact newly inserted track by index diff so duplicate names (e.g. 'Studio Grand')
            # never touch any pre-existing track.
            from . import region_ops as _ro, project_ui as _pui, appearance as _ap, regions as _regs
            src_track = created_tracks[-1]
            def _sel_hdr(target_idx: int) -> None:
                # Logic Pro's AXSelectedChildren toggles already-selected headers; send the XOR delta!
                for _attempt in range(4):
                    hdrs = _ap._track_headers(b.app)
                    if not (0 <= target_idx < len(hdrs)):
                        return
                    par = b.attr(hdrs[0], "AXParent")
                    if par is None:
                        return
                    sel_indices = [idx for idx, h in enumerate(hdrs) if b.attr(h, "AXSelected")]
                    if sel_indices == [target_idx]:
                        return
                    delta = [hdrs[idx] for idx, h in enumerate(hdrs) if (idx == target_idx) != bool(b.attr(h, "AXSelected"))]
                    if delta:
                        b.set_attr(par, "AXSelectedChildren", delta)
                    b.sleep(0.12)
            try:
                # Find the exact index of the newly inserted track
                new_idx = len(after_tracks) - 1
                for i in range(len(before_tracks)):
                    if i < len(after_tracks) and after_tracks[i] != before_tracks[i]:
                        new_idx = i
                        break
                # Select that exact track header by index, select its region(s), copy, delete that exact track, paste onto track_name
                headers = _ap._track_headers(b.app)
                if 0 <= new_idx < len(headers):
                    _sel_hdr(new_idx)
                    b.sleep(0.15)
                if len(after_tracks) != len(before_tracks) + 1:
                    raise RuntimeError(f"Expected 1 new track from MIDI import, got {len(after_tracks) - len(before_tracks)}")
                # Prove new_idx is the sole newly inserted track (all tracks before and after it match before_tracks exactly)
                if before_tracks[:new_idx] != after_tracks[:new_idx] or before_tracks[new_idx:] != after_tracks[new_idx + 1:]:
                    raise RuntimeError(f"Refusing to delete track {new_idx}: track list diff is not a single insertion")
                lanes = _regs._track_lanes(b.app)
                if not (0 <= new_idx < len(lanes)):
                    raise RuntimeError(f"Newly created track index {new_idx} out of range ({len(lanes)} lanes)")
                lane_regs = _regs._lane_regions(lanes[new_idx][1])
                if len(lane_regs) != 1:
                    raise RuntimeError(f"Refusing to delete track {new_idx}: expected 1 newly imported region, found {len(lane_regs)}")
                _regs._deselect_all_regions(b.app)
                for r_el in lane_regs:
                    b.set_attr(r_el, "AXSelected", True)
                b.sleep(0.12)
                _ro.copy_regions(use_current_selection=True)
                b.sleep(0.15)
                # Re-select the exact newly created track header before Track > Delete Track
                headers = _ap._track_headers(b.app)
                if 0 <= new_idx < len(headers):
                    _sel_hdr(new_idx)
                    b.sleep(0.18)
                    # Safety guard: verify target track_name is NOT selected before deleting
                    sel_descs = [str(b.attr(h, "AXDescription") or "") for h in headers if b.attr(h, "AXSelected")]
                    if any(track_name.lower() in d.lower() for d in sel_descs):
                        raise RuntimeError(f"Refusing Delete Track: target {track_name!r} is still selected ({sel_descs})")
                _pui.press_menu(b, [["Track", "Delete Track"]])
                b.sleep(0.3)
                dismiss_follow_ups(b, ["Delete", "OK"], rounds=1)
                _ro.paste_regions(track=track_name, bar=int(bar or 1), beat=int(beat or 1))
                b.sleep(0.25)
                result["moved_from_created_track"] = src_track
                result["moved_from_index"] = new_idx
            except Exception as e:
                result["move_error"] = str(e)
        elif len(cur_on_target) <= before_on_target and any(v > 0 for v in new_regions.values()):
            # Logic placed the imported MIDI region onto an existing non-target track (e.g. GM Device 1).
            from . import region_ops as _ro, project_ui as _pui, regions as _regs
            try:
                lanes = _regs._track_lanes(b.app)
                src_lane_idx = None
                for li, (_lname, lane_el) in enumerate(lanes):
                    prev_n = before_lane_counts[li] if li < len(before_lane_counts) else 0
                    cur_regs = _regs._lane_regions(lane_el)
                    if len(cur_regs) > prev_n:
                        src_lane_idx = li
                        break
                if src_lane_idx is None:
                    raise RuntimeError("Could not locate lane with newly imported MIDI region")
                src_name, src_lane_el = lanes[src_lane_idx]
                src_regs = _regs._lane_regions(src_lane_el)
                _regs._deselect_all_regions(b.app)
                b.set_attr(src_regs[-1], "AXSelected", True)
                b.sleep(0.15)
                _pui.press_menu(b, [["Edit", "Cut"]])
                b.sleep(0.25)
                _ro.paste_regions(track=track_name, bar=int(bar or 1), beat=int(beat or 1))
                b.sleep(0.25)
                result["moved_from_existing_track"] = src_name
                result["moved_from_lane_index"] = src_lane_idx
            except Exception as e:
                result["move_error"] = str(e)
        try:
            cur_on_target = lane_regions(track_name)
            result["regions_on_track"] = cur_on_target
        except Exception as e:
            cur_on_target = []
            result["regions_on_track_error"] = str(e)
        after = all_lane_counts()
        new_regions = {t: after.get(t, 0) - before.get(t, 0) for t in set(before) | set(after)
                       if after.get(t, 0) != before.get(t, 0)}
        result["region_count_changes"] = new_regions
        final_tracks = track_names()
        result["track_count_before"] = len(before_tracks)
        result["track_count_after"] = len(final_tracks)
        result["verified"] = (
            len(cur_on_target) > before_on_target
            and len(final_tracks) == len(before_tracks)
            and "move_error" not in result
        )
    else:
        result["region_count_changes"] = new_regions
        result["verified"] = any(v > 0 for v in new_regions.values()) or bool(created_tracks)
    return result


def import_midi_file(path: str, track_name: str | None = None, bar: int | None = None, beat: int = 1,
                     confirm: bool = False) -> dict[str, Any]:
    """Import a .mid file onto a track at a bar (select track, set playhead, File > Import > MIDI File...).

    Dry run unless confirm=True. Not yet live-verified.
    """
    plan = plan_import_midi(path, track_name, bar, beat)
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    res = _import_midi_live(Path(plan["file"]), track_name, bar, beat)
    res.update({"dry_run": False, "plan": plan, "ok": res["verified"], "live_verified": LIVE_VERIFIED})
    return res


def create_midi_region(track_name: str, bar: int = 1, beat: int = 1, notes: list[dict] | None = None,
                       chords: list[Any] | None = None, cc: list[dict] | None = None,
                       program_changes: list[dict] | None = None, pitch_bends: list[dict] | None = None,
                       aftertouch: list[dict] | None = None, sysex: list[dict] | None = None,
                       tracks: list[dict] | None = None, tempo: float | None = None,
                       time_signature: str | None = None, length_bars: float | None = None,
                       name: str | None = None, middle_c_octave: int = 4, confirm: bool = False) -> dict[str, Any]:
    """Create MIDI region(s) on a track at a bar from notes/chords/CC/program/pitch bend/aftertouch/SysEx.

    Note positions are relative to the region start (bar 1 beat 1 = the region's start).
    Writes a .mid file under ~/logic-mcp-midi and imports it with File > Import > MIDI File....
    Dry run unless confirm=True. Not yet live-verified.
    """
    _reject_master(track_name)
    if not track_name:
        raise ValueError("track_name is required")
    if int(bar) < 1 or float(beat) < 1:
        raise ValueError("bar and beat must be >= 1")
    data = build_midi_file(notes=notes, chords=chords, cc=cc, program_changes=program_changes,
                           pitch_bends=pitch_bends, aftertouch=aftertouch, sysex=sysex, tracks=tracks,
                           tempo=tempo, time_signature=time_signature, name=name, length_bars=length_bars,
                           middle_c_octave=middle_c_octave)
    summary = summarize_midi(parse_midi_file(data), time_signature)
    out = WORK_DIR.expanduser() / f"{_safe_filename(name or 'region')}-{int(time.time() * 1000)}.mid"
    plan = {"track": track_name, "bar": int(bar), "beat": beat, "midi_file": str(out),
            "format": summary["format"], "note_count": summary["note_count"],
            "other_event_count": len(summary["other_events"]),
            "steps": [f"Write {out}", f"Select track {track_name!r}", f"Move playhead to bar {int(bar)} beat {beat}",
                      "File > Import > MIDI File... and choose the file", "Verify new regions appeared"]}
    preview = {"notes": summary["notes"][:64], "other_events": summary["other_events"][:32]}
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "preview": preview, "live_verified": LIVE_VERIFIED}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    res = _import_midi_live(out, track_name, int(bar), beat)
    res.update({"dry_run": False, "plan": plan, "preview": preview, "ok": res["verified"],
                "live_verified": LIVE_VERIFIED})
    return res


def read_midi_file(path: str, time_signature: str | None = None) -> dict[str, Any]:
    """Parse a .mid file on disk and list its notes (bars/beats) and other events. Read-only."""
    p = validate_midi_path(path)
    s = summarize_midi(parse_midi_file(p.read_bytes()), time_signature)
    s["path"] = str(p)
    return s


# ---------------------------------------------------------------------------
# Tools: read a region's notes
# ---------------------------------------------------------------------------

def plan_export_selection_midi(track_name: str, region_index: int, output_path: str | None,
                              overwrite: bool) -> dict[str, Any]:
    _reject_master(track_name)
    if output_path:
        out = Path(str(output_path)).expanduser()
        if out.suffix.lower() not in MIDI_EXTS:
            out = out.with_suffix(".mid")
    else:
        out = WORK_DIR.expanduser() / "exports" / f"{_safe_filename(track_name)}-region{int(region_index)}-{int(time.time())}.mid"
    plan = {"track": track_name, "region_index": int(region_index), "output_path": str(out),
            "exists": out.exists(),
            "steps": [f"Select region {int(region_index)} on {track_name!r}",
                      "File > Export > Selection as MIDI File...",
                      f"Set folder {out.parent} and name {out.name} in the save panel, press Save",
                      "Parse the exported file and list notes"]}
    if out.exists() and not overwrite:
        plan["blockers"] = ["output file exists; pass overwrite=True to back it up and replace it"]
    return plan


def export_selection_as_midi(track_name: str, region_index: int = 0, output_path: str | None = None,
                             overwrite: bool = False, confirm: bool = False) -> dict[str, Any]:
    """Export one region as a MIDI file (File > Export > Selection as MIDI File...). Dry run unless confirm=True.

    Not yet live-verified.
    """
    plan = plan_export_selection_midi(track_name, region_index, output_path, overwrite)
    if not confirm or "blockers" in plan:
        return {"ok": "blockers" not in plan, "dry_run": not confirm, "plan": plan, "live_verified": LIVE_VERIFIED}
    out = Path(plan["output_path"])
    backups = []
    if out.exists():
        from . import file_ops as fo
        backups = fo.backup_existing([out], "midi-export")
    out.parent.mkdir(parents=True, exist_ok=True)
    from .regions import select_region
    res: dict[str, Any] = {"dry_run": False, "plan": plan, "backups": backups, "live_verified": LIVE_VERIFIED}
    res["selection"] = select_region(track_name, int(region_index))
    from . import file_ops as fo
    b, _ = fo._app()
    menu = fo.find_menu_bar_path(b, [["File", "Export", "Selection as MIDI File"],
                                     ["File", "Export", "Selection as MIDI File..."],
                                     ["File", "Export", "Selection as MIDI File…"]])
    if menu is None:
        raise RuntimeError("File > Export > Selection as MIDI File... not found")
    res["menu"] = fo.press_menu_bar_path(b, menu)
    dlg = fo._wait_dialog(b)
    if dlg is None:
        raise RuntimeError("MIDI export save panel did not appear")
    try:
        res["panel"] = save_panel_set_path(b, dlg, out)
        pressed = fo._press_button(b, dlg, ["Save", "Export", "OK"])
        if pressed is None:
            raise RuntimeError("Save button not found in MIDI export panel")
        res["accept_button"] = pressed
    except Exception:
        fo._cancel_dialog(b, dlg)
        raise
    res["follow_ups"] = dismiss_follow_ups(b, ["Replace", "OK"], rounds=1) if overwrite else []
    deadline = time.monotonic() + 15
    candidates = [out, out.with_suffix(".mid"), out.with_suffix(".midi")]
    while time.monotonic() < deadline and not any(c.is_file() for c in candidates):
        time.sleep(0.3)
    found = next((c for c in candidates if c.is_file()), None)
    res["file"] = str(found) if found else None
    res["verified"] = found is not None
    res["ok"] = found is not None
    return res


def read_region_notes(track_name: str, region_index: int = 0, time_signature: str | None = None,
                      output_path: str | None = None, overwrite: bool = False,
                      confirm: bool = False) -> dict[str, Any]:
    """Read the notes and events of a MIDI region by exporting it as MIDI and parsing the file.

    Exporting writes a .mid file (under ~/logic-mcp-midi/exports by default), so this is a dry run
    unless confirm=True. Not yet live-verified.
    """
    res = export_selection_as_midi(track_name, region_index, output_path, overwrite, confirm)
    if res.get("dry_run") or not res.get("file"):
        return res
    summary = summarize_midi(parse_midi_file(Path(res["file"]).read_bytes()), time_signature)
    summary.update({"ok": True, "dry_run": False, "track": track_name, "region_index": int(region_index),
                    "file": res["file"], "live_verified": LIVE_VERIFIED})
    return summary


# ---------------------------------------------------------------------------
# Tools: Region Inspector MIDI parameters (quantize, transpose, velocity...)
# ---------------------------------------------------------------------------

QUANTIZE_GRIDS: dict[str, list[str]] = {
    "off": ["off"],
    "1/1": ["1/1-note", "1/1 note", "1/1"],
    "1/2": ["1/2-note", "1/2 note", "1/2"],
    "1/4": ["1/4-note", "1/4 note", "1/4"],
    "1/8": ["1/8-note", "1/8 note", "1/8"],
    "1/16": ["1/16-note", "1/16 note", "1/16"],
    "1/32": ["1/32-note", "1/32 note", "1/32"],
    "1/64": ["1/64-note", "1/64 note", "1/64"],
    "1/4t": ["1/4-triplet", "1/4 triplet"],
    "1/8t": ["1/8-triplet", "1/8 triplet"],
    "1/16t": ["1/16-triplet", "1/16 triplet"],
    "1/8s": ["1/8-swing", "1/8 swing"],
    "1/16s": ["1/16-swing", "1/16 swing"],
}

MIDI_REGION_PARAMS = {
    "quantize": "Quantize",
    "transpose": "Transpose",
    "velocity": "Velocity Offset",
    "dynamics": "Dynamics",
    "gate_time": "Gate Time",
    "delay": "Delay",
}


def normalize_quantize(value: str) -> str:
    v = str(value).strip().lower().replace(" ", "").replace("-note", "").replace("note", "")
    v = v.replace("triplet", "t").replace("swing", "s")
    if v in QUANTIZE_GRIDS:
        return v
    raise ValueError(f"Unknown quantize grid {value!r}. Known: {list(QUANTIZE_GRIDS)}")


def plan_region_midi_params(track_name: str, region_index: int, values: dict[str, Any]) -> dict[str, Any]:
    _reject_master(track_name)
    clean: dict[str, Any] = {}
    for k, v in values.items():
        if v is None:
            continue
        if k not in MIDI_REGION_PARAMS:
            raise ValueError(f"Unknown parameter {k!r}. Known: {list(MIDI_REGION_PARAMS)}")
        if k == "quantize":
            clean[k] = normalize_quantize(v)
        elif k == "transpose":
            iv = int(v)
            if not -96 <= iv <= 96:
                raise ValueError("transpose must be -96..96 semitones")
            clean[k] = iv
        elif k == "velocity":
            iv = int(v)
            if not -99 <= iv <= 99:
                raise ValueError("velocity offset must be -99..99")
            clean[k] = iv
        else:
            clean[k] = v
    if not clean:
        raise ValueError("Nothing to change")
    return {"track": track_name, "region_index": int(region_index), "values": clean,
            "steps": [f"Select region {int(region_index)} on {track_name!r}",
                      "Show the Inspector if hidden",
                      "Set each Region Inspector field: " + ", ".join(f"{MIDI_REGION_PARAMS[k]} = {v}" for k, v in clean.items()),
                      "Read the fields back and compare"]}


def _inspector_rows() -> list[tuple[str, str, Any, list[Any]]]:
    """[(label, role, value, elements)] for the Region Inspector."""
    from .plugins import _get_logic_app
    from .regions import _attr, _children, _find_region_inspector_table
    _, app = _get_logic_app(activate=False)
    _, table = _find_region_inspector_table(app)
    rows = []
    for row in _children(table):
        if _attr(row, "AXRole") != "AXRow":
            continue
        elems: list[Any] = []

        def grab(e: Any, d: int = 0) -> None:
            if _attr(e, "AXRole") in ("AXTextField", "AXStaticText", "AXCheckBox", "AXPopUpButton", "AXSlider"):
                elems.append(e)
            if d < 4:
                for k in _children(e):
                    grab(k, d + 1)
        grab(row)
        if len(elems) >= 2:
            label = str(_attr(elems[0], "AXValue") or _attr(elems[0], "AXTitle") or "").strip().rstrip(":")
            rows.append((label, str(_attr(elems[1], "AXRole")), _attr(elems[1], "AXValue"), elems[1:]))
    return rows


def get_region_midi_params(track_name: str | None = None, region_index: int = 0) -> dict[str, Any]:
    """Read MIDI region parameters (Quantize, Transpose, Velocity, Dynamics, Gate Time, Delay) from the Region Inspector.

    Selects the region first when track_name is given. Read-only otherwise. Not yet live-verified.
    """
    sel = None
    if track_name:
        _reject_master(track_name)
        from .regions import select_region
        sel = select_region(track_name, int(region_index))
    rows = _inspector_rows()
    wanted = {v.lower(): k for k, v in MIDI_REGION_PARAMS.items()}
    params = {}
    for label, role, value, _ in rows:
        key = wanted.get(label.lower())
        if key:
            params[key] = {"label": label, "role": role, "value": value}
    return {"selection": sel, "params": params, "all_labels": [r[0] for r in rows], "live_verified": LIVE_VERIFIED}


def _values_match(key: str, want: Any, got: Any) -> bool:
    g = str(got if got is not None else "").strip().lower()
    if key == "quantize":
        cands = QUANTIZE_GRIDS[want]
        return any(c in g for c in cands) or (want == "off" and g in ("", "off", "(off)"))
    try:
        nums = re.findall(r"[-+]?\d+(?:\.\d+)?", g)
        return bool(nums) and float(nums[0]) == float(want)
    except Exception:
        return False


def set_region_midi_params(track_name: str, region_index: int = 0, quantize: str | None = None,
                           transpose: int | None = None, velocity: int | None = None,
                           dynamics: str | int | None = None, gate_time: str | int | None = None,
                           confirm: bool = False) -> dict[str, Any]:
    """Set MIDI region parameters in the Region Inspector: quantize grid, transpose (semitones),
    velocity offset, dynamics, gate time. Dry run unless confirm=True. Not yet live-verified.
    """
    plan = plan_region_midi_params(track_name, region_index, {
        "quantize": quantize, "transpose": transpose, "velocity": velocity, "dynamics": dynamics, "gate_time": gate_time})
    if not confirm:
        return {"ok": True, "dry_run": True, "plan": plan, "live_verified": LIVE_VERIFIED}
    from .regions import select_region
    from . import file_ops as fo
    from . import popup_menu as pm
    res: dict[str, Any] = {"dry_run": False, "plan": plan, "changes": {}, "live_verified": LIVE_VERIFIED}
    res["selection"] = select_region(track_name, int(region_index))
    b, _ = fo._app()
    if any(k in plan["values"] for k in ("velocity", "dynamics", "gate_time")):
        from .regions import _ensure_more
        _ensure_more(b.app, True)
    for key, want in plan["values"].items():
        label = MIDI_REGION_PARAMS[key]
        row = next((r for r in _inspector_rows() if r[0].lower() == label.lower()), None)
        if row is None:
            res["changes"][key] = {"ok": False, "error": f"Region Inspector row {label!r} not found (is this a MIDI region?)"}
            continue
        _, role, before, elems = row
        el = elems[0]
        change: dict[str, Any] = {"before": before, "role": role}
        try:
            if role == "AXPopUpButton" or key == "quantize":
                target = QUANTIZE_GRIDS[want][0] if key == "quantize" else str(want)
                menu, _m = pm.open_popup(b, el)
                items = pm.walk_menu(b, menu)
                titles = [it["title"] for it in items]
                cands = QUANTIZE_GRIDS[want] if key == "quantize" else [str(want)]
                pick = next((it for it in items if any(pm.norm(c) == pm.norm(it["title"]) for c in cands)), None)
                if pick is None:
                    pick = next((it for it in items if any(pm.norm(c) in pm.norm(it["title"]) for c in cands)), None)
                if pick is None:
                    pm.close_menus(b)
                    raise RuntimeError(f"No menu item for {target!r}. Items: {titles}")
                b.perform(pick["_el"], "AXPress")
                b.sleep(0.3)
                pm.close_menus(b)
                change["method"] = "popup"
            elif role == "AXSlider" and isinstance(want, (int, float)):
                # Logic Pro 11.2.2 Region Inspector Transpose/Velocity/Dynamics/Gate are numeric AXSliders.
                b.set_attr(el, "AXValue", int(want) if isinstance(want, int) else float(want))
                b.sleep(0.15)
                cur = b.attr(el, "AXValue")
                try:
                    cur_num = float(cur)
                except Exception:
                    cur_num = None
                if cur_num is None or abs(cur_num - float(want)) > 0.5:
                    # Step via AXIncrement / AXDecrement if direct AXValue is clamped/stepped
                    for _ in range(min(48, int(abs(float(want) - (cur_num or 0.0))) + 4)):
                        cur = b.attr(el, "AXValue")
                        try:
                            cur_num = float(cur)
                        except Exception:
                            break
                        if abs(cur_num - float(want)) <= 0.5:
                            break
                        b.perform(el, "AXIncrement" if float(want) > cur_num else "AXDecrement")
                        b.sleep(0.03)
                change["method"] = "slider"
            else:
                text = f"+{want}" if key in ("transpose", "velocity") and isinstance(want, int) and want > 0 else str(want)
                b.set_attr(el, "AXValue", text)
                try:
                    b.perform(el, "AXConfirm")
                except Exception:
                    pass
                b.sleep(0.3)
                change["method"] = "value"
        except Exception as e:
            change["error"] = str(e)
        after_row = next((r for r in _inspector_rows() if r[0].lower() == label.lower()), None)
        change["after"] = after_row[2] if after_row else None
        change["ok"] = "error" not in change and _values_match(key, want, change["after"])
        res["changes"][key] = change
    res["verified"] = all(c.get("ok") for c in res["changes"].values())
    res["ok"] = res["verified"]
    return res


# ---------------------------------------------------------------------------
# Tools: real-time MIDI on a second virtual port
# ---------------------------------------------------------------------------

def _play_state() -> dict[str, Any]:
    from . import _runtime
    st = getattr(_runtime, "midi_play_port", None)
    if st is None:
        st = {"out": None, "name": None}
        setattr(_runtime, "midi_play_port", st)
    return st


def list_midi_ports() -> dict[str, Any]:
    """List CoreMIDI input and output ports and the state of the real-time play port. Read-only."""
    import rtmidi
    mi, mo = rtmidi.MidiIn(), rtmidi.MidiOut()
    try:
        ins, outs = list(mi.get_ports()), list(mo.get_ports())
    finally:
        del mi, mo
    st = _play_state()
    return {"inputs": ins, "outputs": outs, "play_port_open": st["out"] is not None, "play_port_name": st["name"],
            "live_verified": LIVE_VERIFIED}


def open_midi_play_port(name: str = PLAY_PORT_NAME) -> dict[str, Any]:
    """Create a virtual MIDI source for real-time playing, separate from the MCU port 'LogicMCP'.

    Logic sees it as a MIDI input once it is opened. Not yet live-verified.
    """
    if str(name).strip().lower() == MCU_PORT_NAME.lower():
        raise ValueError(f"{MCU_PORT_NAME!r} is reserved for Mackie Control; choose another port name")
    st = _play_state()
    if st["out"] is not None and st["name"] == name:
        return {"ok": True, "already_open": True, "port": name, "live_verified": LIVE_VERIFIED}
    if st["out"] is not None:
        close_midi_play_port()
    import rtmidi
    out = rtmidi.MidiOut()
    out.open_virtual_port(str(name))
    st["out"], st["name"] = out, str(name)
    ports = list_midi_ports()
    return {"ok": True, "port": str(name), "visible_as_source": any(str(name) in p for p in ports["inputs"]),
            "live_verified": LIVE_VERIFIED}


def close_midi_play_port() -> dict[str, Any]:
    """Close the real-time play port (sends all-notes-off first). The MCU port is not touched."""
    st = _play_state()
    if st["out"] is None:
        return {"ok": True, "closed": False, "reason": "not open"}
    try:
        for ch in range(16):
            st["out"].send_message([0xB0 | ch, 123, 0])
        st["out"].close_port()
    finally:
        st["out"], st["name"] = None, None
    return {"ok": True, "closed": True}


def _send(msgs: Iterable[Sequence[int]], port_name: str = PLAY_PORT_NAME) -> dict[str, Any]:
    st = _play_state()
    if st["out"] is None:
        open_midi_play_port(port_name)
    sent = []
    for m in msgs:
        st["out"].send_message(list(m))
        sent.append(list(m))
    return {"ok": True, "port": st["name"], "sent": sent, "live_verified": LIVE_VERIFIED}


def send_midi(kind: str, channel: int = 1, note: int | str | None = None, velocity: int = 100,
              controller: int | None = None, value: int | None = None, program: int | None = None,
              unsigned: int | None = None, duration_ms: int | None = None,
              notes: list[int | str] | None = None, data: Any = None,
              port_name: str = PLAY_PORT_NAME) -> dict[str, Any]:
    """Send one real-time MIDI message on the play port.

    kind: note (note on, then note off after duration_ms, default 500), note_off, chord (notes list),
    cc, program, pitch_bend (value -8192..8191 or unsigned 0..16383), aftertouch (channel, or poly if note given), sysex.
    Not yet live-verified.
    """
    kind = str(kind).strip().lower()
    if kind == "sysex":
        return _send([normalize_sysex(data)], port_name)
    if kind in ("note", "chord"):
        pitches = notes if kind == "chord" else [note]
        if not pitches or any(p is None for p in pitches):
            raise ValueError("note or notes required")
        ons = [encode_channel_message("note_on", channel, note=p, velocity=velocity) for p in pitches]
        r = _send(ons, port_name)
        time.sleep(max(0, min(int(duration_ms if duration_ms is not None else 500), 30000)) / 1000.0)
        offs = [encode_channel_message("note_off", channel, note=p) for p in pitches]
        r2 = _send(offs, port_name)
        r["sent"] += r2["sent"]
        return r
    kw: dict[str, Any] = {}
    if kind == "note_off":
        kw = {"note": note}
    elif kind == "cc":
        kw = {"controller": controller, "value": value}
    elif kind in ("program", "program_change"):
        kind = "program"
        kw = {"program": program}
    elif kind == "pitch_bend":
        kw = {"value": value if value is not None else 0, "unsigned": unsigned}
    elif kind == "aftertouch":
        kw = {"value": value, "note": note}
    return _send([encode_channel_message(kind, channel, **kw)], port_name)


def play_midi_sequence(events: list[dict], tempo: float = 120.0, time_signature: str | None = None,
                       port_name: str = PLAY_PORT_NAME, max_seconds: float = 600.0,
                       confirm: bool = False) -> dict[str, Any]:
    """Play a timed sequence in real time on the play port (record it in Logic on an armed track).

    events: [{'type': 'note'|'chord'|'cc'|'program'|'pitch_bend'|'aftertouch'|'sysex', 'bar', 'beat' or 'time_ms', ...}].
    Dry run unless confirm=True. Not yet live-verified.
    """
    plan = plan_sequence(events, tempo, time_signature)
    total = max((m["t_ms"] for m in plan), default=0.0) / 1000.0
    info = {"port": port_name, "message_count": len(plan), "duration_seconds": round(total, 3),
            "messages": [{"t_ms": round(m["t_ms"], 2), "msg": m["msg"]} for m in plan[:128]]}
    if total > float(max_seconds):
        info["blockers"] = [f"sequence lasts {total:.1f}s, above max_seconds={max_seconds}"]
    if not confirm or "blockers" in info:
        return {"ok": "blockers" not in info, "dry_run": not confirm, "plan": info, "live_verified": LIVE_VERIFIED}
    st = _play_state()
    if st["out"] is None:
        open_midi_play_port(port_name)
    t0 = time.monotonic()
    sent = 0
    try:
        for m in plan:
            wait = t0 + m["t_ms"] / 1000.0 - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            st["out"].send_message(list(m["msg"]))
            sent += 1
    finally:
        # Safety: release anything still held.
        for ch in range(16):
            st["out"].send_message([0xB0 | ch, 123, 0])
    return {"ok": sent == len(plan), "dry_run": False, "port": st["name"], "sent": sent, "plan": info,
            "live_verified": LIVE_VERIFIED}
