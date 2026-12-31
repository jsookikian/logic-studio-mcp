"""Tempo, time signature, key signature, Smart Tempo and global track tools. Not yet live-verified."""
from __future__ import annotations

import re
import time
from contextlib import contextmanager
from typing import Any, Iterator

from .locale_strings import ui as _L
from . import popup_menu as pm
from . import project_ui as ui

GLOBAL_TRACKS = ("Arrangement", "Marker", "Chord", "Signature", "Tempo", "Beat Mapping", "Movie", "Transposition")
POS = re.compile(r"^\s*(-?\d+)[\s.]+(\d+)[\s.]+(\d+)[\s.]+(\d+)\s*$")
TIME_SIG = re.compile(r"^\s*(\d{1,2})\s*/\s*(\d{1,2})\s*$")
KEY = re.compile(r"^\s*([A-Ga-g])\s*([#♯b♭]?)\s*(.*?)\s*$")


def tempo(value: Any) -> float:
    return ui.number(value, "bpm", 5, 990)


def parse_time_signature(value: Any) -> str:
    m = TIME_SIG.match(str(value or ""))
    if not m:
        raise ValueError("time signature must look like '4/4' or '6/8'")
    n, d = int(m.group(1)), int(m.group(2))
    if not 1 <= n <= 99 or d not in (1, 2, 4, 8, 16, 32, 64):
        raise ValueError("time signature needs 1-99 beats and a denominator of 1, 2, 4, 8, 16, 32 or 64")
    return f"{n}/{d}"


def parse_key(value: Any) -> str:
    m = KEY.match(str(value or ""))
    if not m:
        raise ValueError("key must look like 'C major', 'F# minor' or 'Bb major'")
    root = m.group(1).upper() + {"♯": "#", "♭": "b"}.get(m.group(2), m.group(2))
    rest = m.group(3)
    low = rest.lower()
    if low in ("", "major", "maj", "ma"):
        mode = "major"
    elif low in ("m", "min", "minor", "mi", "-"):
        mode = "minor"
    else:
        raise ValueError(f"Unsupported key {value!r}; use a major or minor key")
    return f"{root} {mode}"


def parse_position(value: Any) -> tuple[int, int, int, int] | None:
    m = POS.match(str(value or ""))
    return tuple(int(x) for x in m.groups()) if m else None  # type: ignore[return-value]


def parse_event(kind: str, cells: list[str]) -> dict[str, Any] | None:
    """Pure parser for the text of one Tempo List or Signature List row."""
    pos = None
    pi = -1
    for i, c in enumerate(cells):
        p = parse_position(c)
        if p is not None:
            pos, pi = p, i
            break
    if pos is None:
        return None
    base = {"bar": pos[0], "beat": pos[1], "div": pos[2], "tick": pos[3],
            "position": " ".join(str(x) for x in pos)}
    rest = [(i, c) for i, c in enumerate(cells) if i != pi and parse_position(c) is None]
    if kind == "tempo":
        start = [(i, c) for i, c in rest if i > pi]
        for i, c in start:
            m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(?:bpm)?\s*", c, re.I)
            if m:
                v = float(m.group(1).replace(",", "."))
                if 5 <= v <= 990:
                    return {**base, "kind": "tempo", "value": v, "_cell": i}
        return None
    joined = " ".join(c.lower() for _, c in rest)
    for i, c in rest:
        if TIME_SIG.match(c):
            try:
                v = parse_time_signature(c)
            except ValueError:
                continue
            return {**base, "kind": "time_signature", "value": v, "_cell": i}
    nums = [(i, c) for i, c in rest if re.fullmatch(r"\d{1,2}", c.strip())]
    if "time" in joined and len(nums) >= 2:
        try:
            v = parse_time_signature(f"{nums[0][1].strip()}/{nums[1][1].strip()}")
            return {**base, "kind": "time_signature", "value": v, "_cell": nums[0][0], "_cell2": nums[1][0]}
        except ValueError:
            pass
    for i, c in rest:
        cleaned = re.sub(r"^key(?: signature)?\s*:\s*", "", c, flags=re.I)
        m = KEY.match(cleaned)
        if not m:
            continue
        explicit = bool(m.group(3))
        if ("key" in joined or explicit) and cleaned[:1].isupper():
            try:
                return {**base, "kind": "key_signature", "value": parse_key(cleaned), "_cell": i}
            except ValueError:
                continue
    return None


def public(e: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in e.items() if not k.startswith("_")}


def event_pos(e: dict[str, Any]) -> tuple[int, int, int, int]:
    return int(e["bar"]), int(e["beat"]), int(e.get("div", 1)), int(e.get("tick", 1))


def same_value(kind: str, a: Any, b: Any) -> bool:
    if a is None or b is None:
        return False
    if kind == "tempo":
        return abs(float(a) - float(b)) < 0.001
    return str(a) == str(b)


def effective(events: list[dict[str, Any]], kind: str, at: tuple[int, int, int, int]) -> dict[str, Any] | None:
    hits = [e for e in events if e["kind"] == kind and event_pos(e) <= at]
    return max(hits, key=event_pos) if hits else None


def plan_event(events: list[dict[str, Any]], kind: str, bar: int, beat: int, value: Any,
               replace: bool = False) -> dict[str, Any]:
    at = ui.position(bar, beat)
    if kind == "time_signature" and beat != 1:
        raise ValueError("Time signature changes must be at the start of a bar (beat 1)")
    if kind == "tempo":
        value = tempo(value)
    elif kind == "time_signature":
        value = parse_time_signature(value)
    elif kind == "key_signature":
        value = parse_key(value)
    else:
        raise ValueError(f"Unknown event kind {kind!r}")
    hits = [e for e in events if e["kind"] == kind and event_pos(e) == at]
    if len(hits) > 1:
        raise ValueError("Several events of this kind exist at that position")
    existing = hits[0] if hits else None
    if existing is not None:
        if same_value(kind, existing["value"], value):
            action = "none"
        elif replace:
            action = "edit"
        else:
            action = "conflict"
    else:
        action = "create"
    return {"action": action, "kind": kind, "bar": at[0], "beat": at[1], "value": value,
            "existing": public(existing) if existing else None}


# ---------------------------------------------------------------------------
# List editor access
# ---------------------------------------------------------------------------

def _table(b: Any, root: Any) -> Any | None:
    for n in ui.walk(b, root, depth=8, skip=ui.SKIP | {"tracks", "mixer", "inspector"}):
        if b.role(n) in ("AXTable", "AXOutline"):
            return n
    return None


def _local_contents(b: Any, kind: str) -> Any | None:
    """Embedded List Editors pane in the main window, identified by its AX label."""
    labels = ("tempo list", "tempo") if kind == "tempo" else ("signature list", "signature")
    skip = ui.SKIP | {"tracks", "mixer", "inspector", "control bar", "library"}
    mw = ui.main_window(b)

    def matches(n: Any) -> bool:
        if b.role(n) != "AXGroup":
            return False
        desc = ui.norm(b.attr(n, "AXDescription"))
        title = ui.norm(b.title(n))
        return (desc in labels or title in labels) and _table(b, n) is not None

    # Logic 11 places the list pane directly under the main window, beside its tabs.
    tabs = _direct_tabs(b, mw)
    if tabs:
        for c in b.children(mw):
            if b.role(c) != "AXGroup":
                continue
            desc = ui.norm(b.attr(c, "AXDescription"))
            if desc in skip or desc in ("session player",):
                continue
            if desc:
                if matches(c):
                    return c
                continue
            for k in b.children(c):
                if matches(k):
                    return k
        target = tabs.get("tempo" if kind == "tempo" else "signature")
        if target is not None and ui.bool_value(b.attr(target, "AXValue")) is True:
            # The selected tab also identifies an unlabeled pane directly following the tabs.
            parent = b.attr(target, "AXParent")
            siblings = b.children(mw)
            idx = next((i for i, x in enumerate(siblings) if ui.same(x, parent)), None)
            if idx is not None and idx + 1 < len(siblings):
                nxt = siblings[idx + 1]
                if b.role(nxt) == "AXGroup" and ui.norm(b.attr(nxt, "AXDescription")) not in skip:
                    tbl = _table(b, nxt)
                    if tbl is not None:
                        names = {ui.norm(b.attr(x, "AXDescription")) for x in [nxt, *b.children(nxt)]}
                        other = {"event", "event list", "marker", "marker list"} | (
                            {"signature", "signature list"} if kind == "tempo" else {"tempo", "tempo list"})
                        cols = {ui.norm(b.attr(c, "AXIdentifier")) for c in b.children(tbl) if b.role(c) == "AXColumn"}
                        if not (names & other) and not (kind == "signature" and "tempo" in cols):
                            if not names - {"", *labels} and (kind == "signature" or "tempo" in cols):
                                return nxt
        return None

    for n in ui.walk(b, mw, depth=7, skip=skip, budget=2500, timeout=2.0):
        if matches(n):
            return n
    return None


def _direct_tabs(b: Any, mw: Any) -> dict[str, Any]:
    """The Event / Marker / Tempo / Signature radio group directly in the main window."""
    for c in b.children(mw):
        if b.role(c) != "AXRadioGroup":
            continue
        tabs: dict[str, Any] = {}
        for k in b.children(c):
            name = ui.norm(b.attr(k, "AXDescription") or b.title(k))
            if name.endswith(" list"):
                name = name[:-5]
            tabs[name] = k
        if "marker" in tabs and ("tempo" in tabs or "signature" in tabs):
            return tabs
    return {}


def _switch_direct_tab(b: Any, kind: str) -> Any | None:
    target = _direct_tabs(b, ui.main_window(b)).get("tempo" if kind == "tempo" else "signature")
    if target is None:
        return None
    ui.press(b, target)
    found = ui.wait_for(b, lambda: _local_contents(b, kind), 0.6)
    if found is not None:
        return found
    # Some tab controls ignore AXPress but accept selection through Accessibility.
    try:
        b.set_attr(target, "AXValue", 1)
    except Exception:
        return None
    return ui.wait_for(b, lambda: _local_contents(b, kind), 0.6)


def _click_list_tab(b: Any, kind: str) -> Any | None:
    label = "Tempo" if kind == "tempo" else "Signature"
    mw = ui.main_window(b)
    if _direct_tabs(b, mw):
        return _switch_direct_tab(b, kind)
    nodes = ui.walk(b, mw, depth=7, skip=ui.SKIP | {"tracks", "mixer", "inspector"}, budget=3000, timeout=2.5)
    # Tabs sit together: Event, Marker, Tempo, Signature.
    for n in nodes:
        if b.role(n) not in ("AXRadioButton", "AXTab", "AXButton", "AXCheckBox"):
            continue
        ls = ui.labels(b, n)
        if ui.norm(label) not in ls and ui.norm(label + " List") not in ls:
            continue
        parent = b.attr(n, "AXParent")
        if parent is None:
            continue
        sib = [x for s in b.children(parent) for x in ui.labels(b, s)]
        if "marker" in sib and ("event" in sib or "signature" in sib or "tempo" in sib):
            ui.press(b, n)
            b.sleep(0.25)
            found = _local_contents(b, kind)
            if found is not None:
                return found
            # Climb to the pane that contains both the tabs and one table.
            cur = parent
            for _ in range(6):
                if cur is None or ui.same(cur, mw):
                    break
                if _table(b, cur) is not None:
                    return cur
                cur = b.attr(cur, "AXParent")
    return None


def _separate(b: Any, kind: str) -> Any | None:
    tokens = ("tempo list", "tempo") if kind == "tempo" else ("signature list", "signature")
    for w in b.windows():
        t = ui.norm(b.title(w))
        if " - tracks" in t:
            continue
        if any(tok in t for tok in tokens):
            return w
    return None


def _list_editors_checkbox(b: Any) -> Any | None:
    try:
        mw = ui.main_window(b)
        for grp in b.children(mw):
            if b.role(grp) == "AXGroup" and ui.norm(b.attr(grp, "AXDescription")) == "control bar":
                for c in b.children(grp):
                    if b.role(c) == "AXCheckBox" and ui.norm(b.title(c) or b.attr(c, "AXDescription")) == "list editors":
                        return c
                break
    except Exception:
        return None
    return None


@contextmanager
def editor(b: Any, kind: str) -> Iterator[Any]:
    name = "Tempo" if kind == "tempo" else "Signature"
    label = name + " List"
    win = _separate(b, kind)
    if win is not None:
        yield win
        return
    embedded = _local_contents(b, kind)
    if embedded is not None:
        yield embedded
        return

    tabs = _direct_tabs(b, ui.main_window(b))
    wanted = "tempo" if kind == "tempo" else "signature"
    if wanted in tabs:
        previous = next((t for n, t in tabs.items()
                         if n != wanted and ui.bool_value(b.attr(t, "AXValue")) is True), None)
        try:
            pane = _switch_direct_tab(b, kind)
            if pane is not None:
                yield pane
                return
        finally:
            if previous is not None:
                try:
                    current = _direct_tabs(b, ui.main_window(b))
                    old = next((t for t in current.values()
                                if ui.norm(b.attr(t, "AXDescription") or b.title(t)) ==
                                ui.norm(b.attr(previous, "AXDescription") or b.title(previous))), None)
                    if old is not None and ui.bool_value(b.attr(old, "AXValue")) is not True:
                        ui.press(b, old)
                except Exception:
                    pass

    paths = [["Navigate", "Open " + label], ["Window", "Open " + label]]

    def open_separate() -> Any | None:
        for p in paths:
            st = ui.menu_state(b, [p])
            if st and st["enabled"]:
                ui.press_menu(b, [p])
                opened = ui.wait_for(b, lambda: _separate(b, kind), 2.0)
                if opened is not None:
                    return opened
        return None

    shown = False
    le_checkbox = None

    def open_embedded() -> Any | None:
        nonlocal shown, le_checkbox
        le_checkbox = _list_editors_checkbox(b)
        if le_checkbox is not None and not bool(b.attr(le_checkbox, "AXValue")):
            ui.press(b, le_checkbox)
            shown = True
        elif le_checkbox is None:
            st = ui.menu_state(b, [["View", "Show List Editors"]])
            if st and st["enabled"]:
                ui.press_menu(b, [["View", "Show List Editors"]])
                shown = True
        pane = _local_contents(b, kind)
        if pane is None:
            pane = _click_list_tab(b, kind)
        if pane is None and shown:
            pane = ui.wait_for(b, lambda: _local_contents(b, kind), 0.5)
        return pane

    def close_embedded() -> None:
        nonlocal shown
        if shown:
            shown = False
            try:
                if le_checkbox is not None and bool(b.attr(le_checkbox, "AXValue")):
                    ui.press(b, le_checkbox)
                    b.sleep(0.15)
                else:
                    ui.press_menu(b, [["View", "Hide List Editors"]])
            except Exception:
                pass

    separate = None
    pane = None
    try:
        # Use the embedded pane when its toggle is available. The separate Signature List
        # opened by the Window menu previously exposed no readable events.
        if kind == "signature" or _list_editors_checkbox(b) is not None:
            pane = open_embedded()
            if pane is None:
                close_embedded()
                separate = open_separate()
        else:
            separate = open_separate()
            if separate is None:
                pane = open_embedded()
        if separate is not None:
            yield separate
            return
        if pane is None:
            raise RuntimeError(f"Could not open the {label} (separate window or View > Show List Editors)")
        yield pane
    finally:
        if separate is not None:
            ui.close_aux_window(b, separate)
        close_embedded()


def _cell_fields(b: Any, row: Any) -> list[tuple[str, Any]]:
    """Map visible row text to the element that owns it."""
    fields: list[tuple[str, Any]] = []

    def visit(el: Any, d: int) -> None:
        role = b.role(el)
        if role in ("AXMenu", "AXMenuBar"):
            return
        val = None
        if role in ("AXStaticText", "AXTextField", "AXSlider", "AXPopUpButton", "AXMenuButton", "AXGroup", "AXCell"):
            cands = [b.attr(el, "AXValueDescription"), b.attr(el, "AXValue")]
            if role in ("AXGroup", "AXCell"):
                cands = [b.attr(el, "AXValue"), b.attr(el, "AXDescription")]
            elif role in ("AXPopUpButton", "AXMenuButton"):
                cands.append(b.title(el))
            for c in cands:
                if c is not None and isinstance(c, (str, int, float)) and str(c).strip():
                    val = re.sub(r"\s+", " ", str(ui.plain(c))).strip()
                    break
        if role in ("AXGroup", "AXCell"):
            if val is not None and (parse_position(val) or TIME_SIG.match(val) or role == "AXCell" and d >= 1 and not b.children(el)):
                fields.append((val, el))
                return
            kids = b.children(el)
            segs = {ui.norm(b.attr(k, "AXDescription")): k for k in kids}
            if all(k in segs for k in ("bar", "beat", "division", "tick")):
                vals = [b.attr(segs[k], "AXValue") for k in ("bar", "beat", "division", "tick")]
                if all(v is not None for v in vals):
                    fields.append((" ".join(str(int(float(v))) for v in vals), el))
                    return
            if d < 5:
                for k in kids:
                    visit(k, d + 1)
            return
        if val is not None:
            fields.append((val, el))
            return
        if d < 5:
            for k in b.children(el):
                visit(k, d + 1)

    visit(row, 0)
    # Logic can expose the same value on a parent and child; keep the first only if identical
    # and the element is the same. Duplicate numeric values in different cells remain.
    return fields


def _signature_fallback(b: Any, row: Any, table: Any) -> tuple[dict[str, Any] | None, list[tuple[str, Any]]]:
    """Read signature rows whose values are stored in descriptions or alternative control roles."""
    nodes = ui.walk(b, row, depth=7, budget=120, timeout=1.0)
    fields: list[tuple[str, Any]] = []

    def add(text: str, el: Any) -> None:
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return
        # Combined descriptions such as "Position: 1 1 1 1, Time Signature: 4/4".
        parts = [x.strip() for x in re.split(r"[,;\n]", text) if x.strip()]
        m = re.fullmatch(r"(?:position\s*:?\s*)?(-?\d+\s+\d+\s+\d+\s+\d+)(?:\s*[:|]\s*|\s+)(.+)", text, re.I)
        if m and parse_position(text) is None and (TIME_SIG.match(m.group(2)) or
                re.match(r"(?i)(time signature|key signature|[A-G][#♯b♭]?\s+(?:maj|major|min|minor))", m.group(2))):
            parts = [m.group(1), m.group(2)]
        elif len(parts) == 1:
            parts = [text]
        else:
            # Keep ordinary labels intact unless the pieces carry position or signature data.
            if not any(parse_position(re.sub(r"(?i)^position\s*:\s*", "", x)) for x in parts):
                parts = [text]
        for part in parts:
            part = re.sub(r"(?i)^position\s*:\s*", "", part).strip()
            labeled = re.fullmatch(r"(?i)(time signature|key signature)\s*:?\s+(.+)", part)
            if labeled and labeled.group(2):
                fields.append((labeled.group(1), el))
                part = labeled.group(2).strip()
            part = re.sub(r"^([A-G][#♯b♭]?)\s*\((major|minor|maj|min)\)$", r"\1 \2", part, flags=re.I)
            if re.fullmatch(r"\d{1,2}\.0", part):
                part = part[:-2]
            fields.append((part, el))

    for n in nodes:
        if b.role(n) in ("AXMenu", "AXMenuBar"):
            continue
        for attr in ("AXValueDescription", "AXValue", "AXDescription", "AXTitle"):
            v = b.attr(n, attr)
            if isinstance(v, bool) or v is None:
                continue
            if isinstance(v, (str, int, float)) and str(v).strip():
                add(str(v), n)

    # Map cell contents to column names when Logic exposes only generic cell text.
    columns = [c for c in b.children(table) if b.role(c) == "AXColumn"]
    cells = [c for c in b.children(row) if b.role(c) == "AXCell"]
    if columns and len(columns) == len(cells):
        for col, cell in zip(columns, cells):
            cn = ui.norm(b.attr(col, "AXIdentifier") or b.attr(col, "AXDescription") or b.title(col))
            hint = {"timesignature": "Time Signature", "time signature": "Time Signature",
                    "keysignature": "Key Signature", "key signature": "Key Signature"}.get(cn)
            if hint:
                fields.append((hint, cell))

    e = parse_event("signature", [f[0] for f in fields])
    if e is not None:
        return e, fields

    # A key may be exposed as separate root and mode values.
    for i in range(len(fields) - 1):
        x, y = fields[i][0], fields[i + 1][0]
        if re.fullmatch(r"[A-G][#♯b♭]?", x) and y.lower() in ("major", "minor", "maj", "min"):
            merged = list(fields)
            merged[i] = (x + " " + y, fields[i][1])
            e = parse_event("signature", [f[0] for f in merged])
            if e is not None:
                return e, merged

    # Logic 11.2.2 Signature List rows can expose AXCell(AXDescription='Time') with
    # AXSlider('4') + AXPopUpButton('/4'), or AXCell(AXDescription='Key') with key controls,
    # while leaving the position AXCell empty in AX.
    pi = next((i for i, f in enumerate(fields) if parse_position(f[0])), None)
    pos = parse_position(fields[pi][0]) if pi is not None else None
    pos_inferred = pos is None
    eff_pos = pos if pos is not None else (1, 1, 1, 1)
    base_pos = {"bar": eff_pos[0], "beat": eff_pos[1], "div": eff_pos[2], "tick": eff_pos[3],
                "position": " ".join(str(x) for x in eff_pos)}
    if pos_inferred:
        base_pos["_position_inferred"] = True

    for cell in cells:
        cdesc = ui.norm(b.attr(cell, "AXDescription"))
        cnodes = [n for n in ui.walk(b, cell, depth=4, budget=30, timeout=0.3) if b.role(n) not in ("AXMenu", "AXMenuBar")]
        if cdesc in ("time", "time signature"):
            num_item = None
            den_item = None
            for n in cnodes:
                if ui.same(n, cell):
                    continue
                role = b.role(n)
                raw = next((str(v).strip() for v in (b.attr(n, "AXValueDescription"), b.attr(n, "AXValue"), b.title(n))
                            if isinstance(v, (str, int, float)) and str(v).strip()), "")
                if not raw:
                    continue
                if raw.startswith("/") and re.fullmatch(r"/\d{1,2}", raw):
                    den_item = (raw.lstrip("/"), n)
                elif re.fullmatch(r"\d{1,2}(?:\.0)?", raw):
                    tok = raw[:-2] if raw.endswith(".0") else raw
                    if num_item is None:
                        num_item = (tok, n)
                    elif den_item is None and not ui.same(n, num_item[1]):
                        den_item = (tok, n)
                elif TIME_SIG.match(raw):
                    try:
                        val = parse_time_signature(raw)
                        idx = len(fields)
                        fields.append((val, n))
                        return {**base_pos, "kind": "time_signature", "value": val, "_cell": idx}, fields
                    except ValueError:
                        pass
            if num_item is not None and den_item is not None:
                try:
                    val = parse_time_signature(f"{num_item[0]}/{den_item[0]}")
                except ValueError:
                    pass
                else:
                    i1 = len(fields)
                    fields.append(num_item)
                    i2 = len(fields)
                    fields.append(den_item)
                    return {**base_pos, "kind": "time_signature", "value": val, "_cell": i1, "_cell2": i2}, fields
        elif cdesc in ("key", "key signature"):
            key_els: list[tuple[str, Any]] = []
            for n in cnodes:
                if ui.same(n, cell):
                    continue
                raw = next((str(v).strip() for v in (b.attr(n, "AXValueDescription"), b.attr(n, "AXValue"), b.title(n))
                            if isinstance(v, (str, int, float)) and str(v).strip()), "")
                if raw:
                    key_els.append((raw, n))
            for txt, el in key_els:
                try:
                    val = parse_key(txt)
                    idx = len(fields)
                    fields.append((txt, el))
                    return {**base_pos, "kind": "key_signature", "value": val, "_cell": idx}, fields
                except ValueError:
                    pass
            if len(key_els) >= 2:
                for i in range(len(key_els) - 1):
                    try:
                        val = parse_key(f"{key_els[i][0]} {key_els[i + 1][0]}")
                        i1 = len(fields)
                        fields.append(key_els[i])
                        i2 = len(fields)
                        fields.append(key_els[i + 1])
                        return {**base_pos, "kind": "key_signature", "value": val, "_cell": i1, "_cell2": i2}, fields
                    except ValueError:
                        pass

    # Time signatures may occupy two numeric controls (with optional leading '/' on denominator).
    hinted = " ".join(f[0].lower() for f in fields)
    search_fields = fields[pi + 1:] if pi is not None else fields
    nums: list[tuple[str, Any]] = []
    for f in search_fields:
        tok = f[0].strip()
        if re.fullmatch(r"/?\d{1,2}", tok):
            clean = tok.lstrip("/")
            if not any(ui.same(f[1], old[1]) or
                       (clean == old[0] and ui.same(b.attr(f[1], "AXParent"), old[1])) for old in nums):
                nums.append((clean, f[1]))
    if len(nums) == 2 and ("signature" in hinted or "time" in hinted):
        try:
            value = parse_time_signature(nums[0][0] + "/" + nums[1][0])
        except ValueError:
            return None, fields
        i1 = len(fields)
        fields.append(nums[0])
        i2 = len(fields)
        fields.append(nums[1])
        return {**base_pos, "kind": "time_signature", "value": value, "_cell": i1, "_cell2": i2}, fields

    # Unpositioned key signature row fallback (e.g. 'C major' or 'Cmaj' without position cell).
    if pos_inferred and ("key" in hinted or "major" in hinted or "minor" in hinted or "maj" in hinted or "min" in hinted):
        for i, (txt, el) in enumerate(fields):
            if ui.norm(txt) in ("key", "key signature", "signature"):
                continue
            cleaned = re.sub(r"^key(?: signature)?\s*:\s*", "", txt, flags=re.I)
            m = KEY.match(cleaned)
            if m and cleaned[:1].isupper() and (m.group(3) or "key" in hinted):
                try:
                    return {**base_pos, "kind": "key_signature", "value": parse_key(cleaned), "_cell": i}, fields
                except ValueError:
                    continue
    return None, fields


def _editor_diagnostics(b: Any, pane: Any) -> list[dict[str, Any]]:
    """Compact accessibility description for a list that could not be read."""
    out: list[dict[str, Any]] = []
    try:
        roots = [pane]
        tbl = _table(b, pane)
        if tbl is not None:
            rows = list(b.attr(tbl, "AXRows") or []) or [r for r in b.children(tbl) if b.role(r) == "AXRow"]
            nodes = [pane, tbl]
            for r in rows[:3]:
                nodes.extend(ui.walk(b, r, depth=5, budget=25, timeout=0.5))
        else:
            nodes = ui.walk(b, roots[0], depth=4, budget=25, timeout=0.5)
        for n in nodes:
            item: dict[str, Any] = {"role": b.role(n)}
            for attr in ("AXTitle", "AXDescription", "AXValue", "AXValueDescription", "AXIdentifier"):
                v = b.attr(n, attr)
                if isinstance(v, (str, int, float)) and str(v).strip():
                    item[attr] = str(v)[:160]
            out.append(item)
    except Exception as exc:
        out.append({"diagnostic_error": str(exc)})
    return out


def read_events(b: Any, pane: Any, list_kind: str) -> list[dict[str, Any]]:
    tbl = _table(b, pane)
    if tbl is None:
        raise RuntimeError("The list editor exposes no table")
    rows = b.attr(tbl, "AXRows")
    if rows is None or len(list(rows)) == 0:
        rows = [r for r in b.children(tbl) if b.role(r) == "AXRow"]
    out = []
    for row in list(rows):
        fields = _cell_fields(b, row)
        kinds = ["tempo"] if list_kind == "tempo" else ["signature"]
        for k in kinds:
            e = parse_event(k, [f[0] for f in fields])
            if e is None and k == "signature":
                e, alternate = _signature_fallback(b, row, tbl)
                if e is not None:
                    fields = alternate
            if e is not None:
                e["_row"] = row
                e["_table"] = tbl
                e["_value_el"] = fields[e["_cell"]][1]
                if list_kind == "signature" and ui.same(e["_value_el"], row):
                    same_fields = [el for text, el in fields if text == fields[e["_cell"]][0] and not ui.same(el, row)]
                    if same_fields:
                        e["_value_el"] = same_fields[-1]
                if "_cell2" in e:
                    e["_value_el2"] = fields[e["_cell2"]][1]
                for text, el in fields:
                    if parse_position(text) is not None:
                        e["_pos_el"] = el
                        break
                out.append(e)
    if list_kind == "signature":
        inferred_counts: dict[str, int] = {}
        for e in out:
            if e.get("_position_inferred"):
                inferred_counts[e["kind"]] = inferred_counts.get(e["kind"], 0) + 1
        out = [e for e in out if not (e.get("_position_inferred") and inferred_counts.get(e["kind"], 0) > 1)]
    out.sort(key=event_pos)
    return out


def _live_position(b: Any) -> tuple[int, int, int, int]:
    from .regions import get_playhead
    p = get_playhead()
    return p["bar"], p["beat"], p["div"], p["tick"]


def _get(list_kind: str, kind: str) -> dict[str, Any]:
    b = ui.connect()
    with editor(b, list_kind) as pane:
        ev = [e for e in read_events(b, pane, list_kind) if e["kind"] == kind]
        cur = effective(ev, kind, _live_position(b))
        return {"ok": bool(ev), "current": public(cur) if cur else None, "events": [public(e) for e in ev],
                "count": len(ev), "live_verified": False}


def get_tempo() -> dict[str, Any]:
    """Read the live tempo at the playhead and every tempo event from the Tempo List."""
    return _get("tempo", "tempo")


def get_time_signature() -> dict[str, Any]:
    """Read the time signature at the playhead and all time signature events from the Signature List."""
    return _get("signature", "time_signature")


def get_key_signature() -> dict[str, Any]:
    """Read the key signature at the playhead and all key signature events from the Signature List."""
    return _get("signature", "key_signature")


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------

def _select_event(b: Any, e: dict[str, Any]) -> None:
    row, tbl = e["_row"], e["_table"]
    try:
        b.set_attr(tbl, "AXSelectedRows", [row])
    except Exception:
        pass
    if ui.bool_value(b.attr(row, "AXSelected")) is not True:
        b.set_attr(row, "AXSelected", True)
    b.sleep(0.1)
    b.set_attr(tbl, "AXFocused", True)


def _dialog_ok(b: Any, d: Any, titles: tuple[str, ...] = ("OK", "Apply", "Create", "Change")) -> None:
    btn = ui.find_control(b, d, titles, roles=("AXButton",))
    if btn is None:
        raise RuntimeError("Dialog has no confirmation button")
    ui.press(b, btn)


def _cancel(b: Any, d: Any) -> None:
    try:
        btn = ui.find_control(b, d, ("Cancel",), roles=("AXButton",))
        if btn is not None:
            b.perform(btn, "AXPress")
        else:
            b.perform(d, "AXCancel")
    except Exception:
        pass


DENOMINATOR_NAMES = {
    1: ("1", "1/1", "Whole", "Whole Note"),
    2: ("2", "1/2", "Half", "Half Note"),
    4: ("4", "1/4", "Quarter", "Quarter Note"),
    8: ("8", "1/8", "Eighth", "Eighth Note"),
    16: ("16", "1/16", "Sixteenth", "Sixteenth Note"),
    32: ("32", "1/32", "32nd", "Thirty-second"),
    64: ("64", "1/64", "64th", "Sixty-fourth"),
}


def _choose_any(b: Any, control: Any, options: list[str]) -> None:
    data = pm.read_popup(b, control)
    leaves = [i for i in data["items"] if not i.get("has_submenu")]
    for o in options:
        for i in leaves:
            if ui.norm(i["title"]) == ui.norm(o):
                ui.press_popup_item(b, control, i["path"])
                return
    raise RuntimeError(f"None of {options} found in popup: {[i['title'] for i in leaves]}")


def fill_signature_dialog(b: Any, d: Any, kind: str, value: str) -> None:
    """Fill and accept Logic's Time Signature or Key Signature dialog; cancel on any failure."""
    try:
        nodes = ui.walk(b, d, depth=10)
        if kind == "time_signature":
            n, den = (int(x) for x in value.split("/"))
            num = ui.find_control(b, nodes, ("Number of Beats", "Numerator", "Beats", "Time Signature Numerator"),
                                  roles=("AXTextField", "AXSlider", "AXComboBox"), adjacent=True)
            if num is None:
                fields = [x for x in nodes if b.role(x) in ("AXTextField", "AXSlider")]
                numeric = [x for x in fields if re.fullmatch(r"\d{1,2}", ui.fmt(ui.display(b, x) or "").replace(".0", ""))]
                # The numerator is the first numeric field in the Time Signature dialog.
                num = numeric[0] if numeric and len(fields) <= 3 else None
            if num is None:
                num = ui.find_control(b, nodes, (_L("Number of Beats"), "nominator"),
                                      roles=("AXIncrementor", "AXUnknown", "AXGroup", "AXValueIndicator"), adjacent=True)
            if num is None:
                raise RuntimeError("Time Signature dialog numerator was not exposed")
            pops = [x for x in nodes if b.role(x) in ("AXPopUpButton", "AXMenuButton", "AXComboBox")]
            den_ctl = ui.find_control(b, nodes, ("Note Value", "Denominator", "Note Values"),
                                      roles=("AXPopUpButton", "AXMenuButton", "AXComboBox", "AXTextField"), adjacent=True)
            if den_ctl is None and len(pops) == 1:
                den_ctl = pops[0]
            if den_ctl is None:
                raise RuntimeError("Time Signature dialog denominator was not exposed")
            if not ui.write_value(b, num, str(n)):
                raise RuntimeError("Could not write the time signature numerator")
            if b.role(den_ctl) == "AXTextField":
                if not ui.write_value(b, den_ctl, str(den)):
                    raise RuntimeError("Could not write the time signature denominator")
            else:
                _choose_any(b, den_ctl, list(DENOMINATOR_NAMES[den]))
        elif kind == "key_signature":
            root, mode = value.split(" ", 1)
            key_ctl = ui.find_control(b, nodes, ("Key", "Key Signature", "Root", "Root Note"),
                                      roles=("AXPopUpButton", "AXMenuButton", "AXTextField", "AXComboBox"), adjacent=True)
            if key_ctl is None:
                pops = [x for x in nodes if b.role(x) in ("AXPopUpButton", "AXMenuButton")]
                if len(pops) == 1:
                    key_ctl = pops[0]
            if key_ctl is None:
                raise RuntimeError("Key Signature dialog key control was not exposed")
            shown = root.replace("#", "♯") if "#" in root else (root[0] + "♭" if len(root) > 1 else root)
            if b.role(key_ctl) == "AXTextField":
                if not ui.write_value(b, key_ctl, value):
                    raise RuntimeError("Could not write the key")
            else:
                names = [value, f"{shown} {mode}", f"{root} {mode[:3]}"]
                mode_ctl = ui.find_control(b, nodes, (mode.title(),), roles=("AXRadioButton", "AXCheckBox", "AXButton"))
                mode_pop = ui.find_control(b, nodes, ("Mode", "Scale", "Major/Minor"),
                                           roles=("AXPopUpButton", "AXMenuButton"), adjacent=True)
                data = pm.read_popup(b, key_ctl)
                leaves = [i for i in data["items"] if not i.get("has_submenu")]
                chosen = None
                for candidate in names + [root, shown]:
                    # Match case-sensitively so sharps/flats and roots cannot be confused.
                    matches = [i for i in leaves if i["title"].strip() == candidate]
                    if matches:
                        chosen = matches[0]
                        full = candidate in names
                        break
                if chosen is None:
                    raise RuntimeError(f"Key {value!r} not found in the Key menu")
                ui.press_popup_item(b, key_ctl, chosen["path"])
                if not full:
                    if mode_ctl is not None:
                        is_checked = ui.bool_value(b.attr(mode_ctl, "AXValue"))
                        if is_checked is not True:
                            ui.press(b, mode_ctl)
                    elif mode_pop is not None:
                        ui.press_popup_item(b, mode_pop, [mode.title()])
                    else:
                        raise RuntimeError("Key Signature dialog major/minor control was not exposed")
        else:
            raise ValueError(kind)
        _dialog_ok(b, d)
    except Exception:
        _cancel(b, d)
        raise


def _open_edit_dialog(b: Any, e: dict[str, Any]) -> Any | None:
    wins, ds = list(b.windows()), ui.dialogs(b)
    row = e["_row"]
    title = "Edit Time Signature" if e["kind"] == "time_signature" else "Edit Key Signature"
    custom = _custom_action(
        b, [row, e["_value_el"], *b.children(row)],
        [title, _L("Edit"), _L("Open"), title + "…", title + "..."])
    if custom is not None:
        b.perform(custom[0], custom[1])
        d = ui.new_dialog(b, wins, ds, timeout=1.5)
        if d is not None:
            return d
        return None
    if "AXShowMenu" in ui_actions(b, row) or "AXShowMenu" in ui_actions(b, e["_value_el"]):
        target = row if "AXShowMenu" in ui_actions(b, row) else e["_value_el"]
        ui.press_context(b, target, [[title]])
    elif "AXOpen" in ui_actions(b, row):
        b.perform(row, "AXOpen")
    else:
        opener = next((n for n in ui.walk(b, row, depth=4, budget=60, timeout=0.5)
                       if "AXOpen" in ui_actions(b, n)), None)
        menu_edit = ui.menu_state(b, [[_L("Edit"), title]])
        if opener is not None:
            b.perform(opener, "AXOpen")
        elif menu_edit and menu_edit["enabled"]:
            ui.press_menu(b, [[_L("Edit"), title]])
        else:
            ui.double_click(b, e["_value_el"])
    d = ui.new_dialog(b, wins, ds, timeout=1.5)
    return d


def ui_actions(b: Any, el: Any) -> list[str]:
    return b.actions(el) if el is not None else []


def _write_position(b: Any, e: dict[str, Any], bar: int, beat: int) -> None:
    el = e.get("_pos_el")
    if el is None:
        raise RuntimeError("Event position field was not exposed")
    kids = b.children(el)
    segs = {ui.norm(b.attr(k, "AXDescription")): k for k in kids}
    if all(k in segs for k in ("bar", "beat")):
        from .regions import _set_lcd_locator
        _set_lcd_locator(el, bar, beat)
        return
    if not ui.write_value(b, el, f"{bar} {beat} 1 1"):
        raise RuntimeError("Logic did not accept the event position through Accessibility")


def _find(events: list[dict[str, Any]], plan: dict[str, Any]) -> dict[str, Any] | None:
    at = ui.position(plan["bar"], plan["beat"])
    hits = [e for e in events if e["kind"] == plan["kind"] and event_pos(e) == at]
    return hits[0] if len(hits) == 1 else None


def _pane_controls(b: Any, pane: Any) -> list[Any]:
    """Controls belonging to a list editor, excluding table contents and other window panes."""
    out: list[Any] = []
    root = pane
    # Creation controls can sit in a wrapper above the group that contains the table.
    cur = pane
    for _ in range(4):
        if b.role(cur) in ("AXWindow", "AXApplication"):
            break
        parent = b.attr(cur, "AXParent")
        if parent is None or b.role(parent) in ("AXWindow", "AXApplication", ""):
            break
        desc = ui.norm(b.attr(parent, "AXDescription"))
        if desc in ("tracks", "mixer", "inspector", "control bar", "library"):
            break
        # Do not climb into a container holding several different lists.
        tables = 0
        queue = [(parent, 0)]
        seen = 0
        while queue and seen < 150:
            n, d = queue.pop(0)
            seen += 1
            role = b.role(n)
            if role in ("AXTable", "AXOutline"):
                tables += 1
                continue
            if role in ("AXMenu", "AXMenuBar") or d >= 4:
                continue
            queue.extend((c, d + 1) for c in b.children(n))
        if tables > 1:
            break
        root = cur = parent

    queue = [(root, 0)]
    while queue and len(out) < 200:
        n, d = queue.pop(0)
        role = b.role(n)
        if role in ("AXTable", "AXOutline", "AXMenu", "AXMenuBar", "AXRow"):
            continue
        out.append(n)
        if d < 8:
            queue.extend((c, d + 1) for c in b.children(n))
    return out


def _signature_candidates(b: Any, pane: Any) -> list[Any]:
    nodes = _pane_controls(b, pane)
    preferred: list[Any] = []
    others: list[Any] = []
    for n in nodes:
        if b.role(n) not in ("AXPopUpButton", "AXMenuButton"):
            continue
        ls = ui.labels(b, n)
        shown = ui.norm(ui.display(b, n))
        if any(x in ("edit", "options", "view", "functions") or "set" in x.split() or "alternative" in x
               for x in ls):
            continue
        if shown in ("time", "key", "time signature", "key signature") or "signature" in ls:
            preferred.append(n)
        else:
            others.append(n)
    return preferred + others


def _signature_selector(b: Any, pane: Any, kind: str) -> tuple[Any, str | None] | None:
    """Select Time or Key in the Signature List's creation pop-up menu; return it for restoring."""
    want = "Time" if kind == "time_signature" else "Key"
    for n in _signature_candidates(b, pane):
        if b.role(n) not in ("AXPopUpButton", "AXMenuButton"):
            continue
        ls = ui.labels(b, n)
        if any("signature set" in x or "signature alternative" in x for x in ls):
            continue
        data = pm.read_popup(b, n)
        options = [i for i in data["items"] if not i.get("has_submenu")]
        titles = [ui.norm(i["title"]) for i in options]
        has_time = any(t in ("time", "time signature", "time signatures") for t in titles)
        has_key = any(t in ("key", "key signature", "key signatures") for t in titles)
        if has_time and has_key:
            checked = data.get("checked_path")
            target = next(i for i in options if ui.norm(i["title"]).startswith(want.lower()))
            ui.press_popup_item(b, n, target["path"])
            return n, (checked[-1] if checked else None)
    return None


def _create_button(b: Any, pane: Any, kind: str) -> Any:
    names = ([_L("Create new Tempo Event"), "Add Tempo", "Create Tempo", "New Tempo", "Add Tempo Change",
              _L("Create Tempo Change"), "Create", "Add"] if kind == "tempo"
             else [_L("Create new Time/Key Signature Change"), _L("Create new Key/Time Signature Change"),
                   "Add Time Signature" if kind == "time_signature" else "Add Key Signature",
                   _L("Create Time Signature Change") if kind == "time_signature" else _L("Create Key Signature Change"),
                   "Add Signature", "Create Signature", "Create", "Add"])
    nodes = _pane_controls(b, pane)
    btn = ui.find_control(b, nodes, names, roles=ui.BUTTONS)
    if btn is not None:
        return btn

    help_names = (("creates a new tempo event", "creates a tempo event", "creates a tempo point at the playhead position",
                   "creates a new tempo event at the playhead position") if kind == "tempo"
                  else ("click to create a new signature event", "creates a new signature event",
                        "add a time or key signature event"))
    candidates = [n for n in nodes if b.role(n) in ui.BUTTONS and b.role(n) not in ("AXRadioButton", "AXCheckBox")]
    for n in candidates:
        h = ui.norm(b.attr(n, "AXHelp"))
        if any(h.startswith(x) for x in help_names):
            return n

    # The create control is displayed as a plus sign in the Tempo and Signature lists.
    plus: list[Any] = []
    for n in candidates:
        if b.role(n) != "AXButton":
            continue
        vals = ui.labels(b, n) + [ui.norm(b.attr(n, "AXValue"))]
        if any(v in ("+", "＋", "plus") for v in vals):
            plus.append(n)
    if len(plus) == 1:
        return plus[0]

    custom = _custom_action(b, [pane, _table(b, pane)],
                            [_L("Create new Tempo Event"), _L("Create Tempo Change")] if kind == "tempo" else
                            [_L("Create new Time/Key Signature Change"), _L("Create new Key/Time Signature Change")])
    if custom is not None:
        return custom
    details = [{"role": b.role(n), "labels": ui.labels(b, n), "help": str(b.attr(n, "AXHelp") or "")[:160]}
               for n in candidates[:30]]
    raise RuntimeError(f"The list editor exposes no create button for {kind}; controls: {details}")


def _action_name(action: Any) -> str:
    text = str(action or "").splitlines()[0] if str(action or "") else ""
    if text.lower().startswith("name:"):
        text = text[5:]
    return ui.norm(text)


def _custom_action(b: Any, elements: list[Any], names: list[str]) -> tuple[Any, str] | None:
    wanted = {ui.norm(n) for n in names}
    for el in elements:
        if el is None:
            continue
        for action in b.actions(el) or []:
            text = str(action)
            if text.lower().startswith("name:") and _action_name(text) in wanted:
                return el, text
    return None


def _press_create(b: Any, btn: Any) -> None:
    if isinstance(btn, tuple):
        err = b.perform(btn[0], btn[1])
        if err not in (0, None):
            raise RuntimeError(f"Logic did not perform the create action (error {err})")
        b.sleep(0.25)
    else:
        ui.press(b, btn)


def _new_event(before: list[dict[str, Any]], after: list[dict[str, Any]], at: tuple[int, int, int, int]) -> dict[str, Any] | None:
    remaining = [public(e) for e in before]
    added = []
    for e in after:
        p = public(e)
        if p in remaining:
            remaining.remove(p)
        else:
            added.append(e)
    if len(added) == 1:
        return added[0]
    hits = [e for e in added if event_pos(e) == at]
    return hits[0] if len(hits) == 1 else None


def _slider_number(b: Any, el: Any) -> float | None:
    for attr in ("AXValueDescription", "AXValue"):
        v = b.attr(el, attr)
        n = ui.parse_number(v)
        if n is not None:
            return float(n)
    return None


def _set_slider_number(b: Any, el: Any, target: float, tolerance: float = 0.001, refetch: Any = None) -> bool:
    """Set a Logic AXSlider to target using pure AX (direct write, then +/-10 AXIncrement/AXDecrement, then +/-1 AXValue)."""
    def _read(cur_el: Any) -> tuple[Any, float | None]:
        v = _slider_number(b, cur_el)
        if v is None and refetch is not None:
            fresh = refetch()
            if fresh is not None:
                cur_el = fresh
                v = _slider_number(b, cur_el)
        return cur_el, v

    el, cur = _read(el)
    if cur is None:
        return ui.write_value(b, el, float(target))
    if abs(cur - target) <= tolerance:
        return True

    # Try one direct AXValue write first (works for direct sliders, steps +/-1 for Logic scrubbers).
    b.set_attr(el, "AXValue", float(target))
    el, after = _read(el)
    if after is not None and abs(after - target) <= tolerance:
        b.sleep(0.1)
        return True
    if after is not None:
        cur = after

    # Coarse stepping via AXIncrement / AXDecrement (measures actual step size to avoid overshoot).
    coarse_step: float | None = None
    for _ in range(120):
        diff = target - cur
        if abs(diff) < (coarse_step if coarse_step is not None else 10.0):
            break
        action = "AXIncrement" if diff > 0 else "AXDecrement"
        b.perform(el, action)
        el, nxt = _read(el)
        if nxt is None:
            break
        delta = abs(nxt - cur)
        if delta < 1e-6:
            break
        if coarse_step is None:
            coarse_step = delta
        prev = cur
        cur = nxt
        if (target - prev) * (target - cur) <= 0:
            break

    # Fine stepping via AXValue (steps +/-1 toward target on Logic scrubbers).
    for _ in range(200):
        diff = target - cur
        if abs(diff) < 0.5 or abs(diff) <= tolerance:
            break
        prev = cur
        b.set_attr(el, "AXValue", float(target))
        el, nxt = _read(el)
        if nxt is None or abs(nxt - prev) < 1e-6:
            break
        cur = nxt
        if (target - prev) * (target - cur) < 0 and abs(cur - target) >= abs(prev - target):
            break

    b.sleep(0.15)
    return abs(cur - target) <= max(tolerance, 0.01)


def _stop_if_playing(b: Any) -> bool:
    """Stop Logic transport via Control Bar Stop button if currently playing, so playhead stays stationary."""
    try:
        mw = ui.main_window(b)
    except Exception:
        return False
    bar = next((c for c in b.children(mw) if ui.norm(b.attr(c, "AXDescription")) == "control bar"), None)
    if bar is None:
        return False
    kids = b.children(bar)
    play_cb = next((c for c in kids if b.role(c) == "AXCheckBox" and ui.norm(b.title(c) or b.attr(c, "AXDescription")) == ui.norm(_L("Play"))), None)
    if play_cb is None or ui.bool_value(b.attr(play_cb, "AXValue")) is not True:
        return False
    stop_btn = next((c for c in kids if b.role(c) == "AXButton" and ui.norm(b.title(c) or b.attr(c, "AXDescription")) == ui.norm(_L("Stop"))), None)
    if stop_btn is None:
        return False
    b.perform(stop_btn, "AXPress")
    ui.wait_for(b, lambda: ui.bool_value(b.attr(play_cb, "AXValue")) is False, 0.6)
    return True


def _edit_value(b: Any, pane: Any, plan: dict[str, Any], list_kind: str) -> None:
    kind, value = plan["kind"], plan["value"]
    e = _find(read_events(b, pane, list_kind), plan)
    if e is None:
        raise RuntimeError("Target event disappeared or is ambiguous")
    if same_value(kind, e["value"], value):
        return
    _select_event(b, e)
    if kind == "tempo":
        if b.role(e["_value_el"]) == "AXSlider":
            def _refetch_tempo() -> Any:
                hit = _find(read_events(b, pane, list_kind), plan)
                return hit["_value_el"] if hit is not None else None
            _set_slider_number(b, e["_value_el"], float(value), refetch=_refetch_tempo)
        else:
            ui.write_value(b, e["_value_el"], float(value))
        return
    # Logic 11.2.2 Signature List exposes inline AXSlider + AXPopUpButton directly on the Time row.
    if kind == "time_signature" and "_value_el2" in e:
        r1, r2 = b.role(e["_value_el"]), b.role(e["_value_el2"])
        if r1 == "AXSlider" and r2 in ("AXPopUpButton", "AXMenuButton"):
            n, den = value.split("/")
            _set_slider_number(b, e["_value_el"], float(int(n)))
            cur_den = str(b.attr(e["_value_el2"], "AXValue") or b.title(e["_value_el2"]) or "").strip().lstrip("/")
            if cur_den != den:
                _choose_any(b, e["_value_el2"], [f"/{den}", den])
            return
    if kind == "key_signature" and b.role(e["_value_el"]) in ("AXPopUpButton", "AXMenuButton"):
        root, mode = value.split()
        if "_value_el2" in e and b.role(e["_value_el2"]) in ("AXPopUpButton", "AXMenuButton"):
            _choose_any(b, e["_value_el"], [root, root.replace("#", "♯").replace("b", "♭")])
            _choose_any(b, e["_value_el2"], [mode, mode.title(), mode[:3], mode[:3].title()])
            return
        _choose_any(b, e["_value_el"], [
            value, f"{root} {mode.title()}", f"{root} {mode[:3]}", f"{root}{mode[:3]}",
            f"{root}m" if mode == "minor" else root,
        ])
        return
    # Prefer the documented dialog for signatures when inline controls are not exposed.
    d = _open_edit_dialog(b, e)
    if d is not None:
        fill_signature_dialog(b, d, kind, value)
        return
    # Some Logic versions open an inline editor instead of a dialog.
    fields = [n for n in ui.walk(b, e["_row"], depth=4) if b.role(n) == "AXTextField"]
    if len(fields) == 1:
        ui.write_value(b, fields[0], value)
        return
    if kind == "time_signature" and "_value_el2" in e:
        n, den = value.split("/")
        if b.role(e["_value_el"]) == "AXSlider":
            _set_slider_number(b, e["_value_el"], float(int(n)))
        else:
            ui.write_value(b, e["_value_el"], n)
        if b.role(e["_value_el2"]) in ("AXPopUpButton", "AXMenuButton"):
            _choose_any(b, e["_value_el2"], [f"/{den}", den])
        else:
            ui.write_value(b, e["_value_el2"], den)
        return
    if kind == "key_signature" or kind == "time_signature":
        if b.role(e["_value_el"]) in ("AXTextField", "AXSlider", "AXStaticText"):
            ui.write_value(b, e["_value_el"], value)
            return
    raise RuntimeError("Neither a signature dialog nor an editable signature field was exposed")


def _apply(operation: str, kind: str, bar: int, beat: int, value: Any, confirm: bool, replace: bool) -> dict[str, Any]:
    ui.require_bool(confirm, "confirm")
    initial = plan_event([], kind, bar, beat, value, replace=replace)
    list_kind = "tempo" if kind == "tempo" else "signature"
    b = ui.connect()
    with editor(b, list_kind) as pane:
        before = read_events(b, pane, list_kind)
        if not before and kind != "tempo":
            # A newly selected list can take a moment to expose its rows.
            before = ui.wait_for(b, lambda: read_events(b, pane, list_kind), 0.6) or []
        if not before:
            raise RuntimeError("No readable events in the list editor; refusing to edit a list that could not be read; "
                               f"accessibility: {_editor_diagnostics(b, pane)}")
        if operation == "set_tempo":
            first = before[0]
            if not (first["beat"] == 1 and first["div"] == 1 and first["tick"] == 1 and first["bar"] >= 1):
                raise RuntimeError("The first tempo event is not at a supported bar position")
            bar, beat = first["bar"], 1
        plan = plan_event(before, kind, bar, beat, initial["value"], replace=replace)
        pubs = [public(e) for e in before if e["kind"] == kind]
        if not confirm:
            out = ui.preview(operation, plan, pubs)
            if plan["action"] == "conflict":
                out["ok"] = False
                out["error"] = "An event already exists at this position. Pass replace=True to change it."
            return out
        if plan["action"] == "conflict":
            raise ValueError("An event already exists at this position. Pass replace=True to change it.")
        if plan["action"] == "none":
            return ui.result(operation, True, changed=False, after=plan["existing"])
        error = None
        from .regions import get_playhead
        original = get_playhead() if plan["action"] == "create" else None
        selector = None
        try:
            if plan["action"] == "create":
                _stop_if_playing(b)
                ui.move_playhead(plan["bar"], plan["beat"])
                if kind != "tempo":
                    selector = _signature_selector(b, pane, kind)
                btn = _create_button(b, pane, kind)
                wins, ds = list(b.windows()), ui.dialogs(b)
                _press_create(b, btn)
                at = ui.position(plan["bar"], plan["beat"])
                if kind != "tempo":
                    d = ui.new_dialog(b, wins, ds, timeout=1.2)
                    if d is not None:
                        fill_signature_dialog(b, d, kind, plan["value"])
                after_create = read_events(b, pane, list_kind)
                new = _new_event(before, after_create, at)
                if new is None:
                    new = ui.wait_for(b, lambda: _new_event(before, read_events(b, pane, list_kind), at), 0.6)
                if new is None:
                    raise RuntimeError(
                        "Could not identify exactly one newly created event; "
                        f"before={len(before)} after={len(after_create)} accessibility={_editor_diagnostics(b, pane)}"
                    )
                if new["kind"] != kind:
                    raise RuntimeError(f"Logic created a {new['kind']} event instead of {kind}; inspect the list editor")
                if event_pos(new) != at:
                    _select_event(b, new)
                    _write_position(b, new, plan["bar"], plan["beat"])
            _edit_value(b, pane, plan, list_kind)
        except Exception as exc:
            error = str(exc)
        finally:
            if selector and selector[1]:
                try:
                    ui.press_popup_item(b, selector[0], [selector[1]])
                except Exception:
                    pass
            if original is not None:
                try:
                    ui.restore_playhead(original)
                except Exception as exc:
                    error = (error + "; " if error else "") + f"Playhead restore failed: {exc}"
        after = read_events(b, pane, list_kind)
        hit = _find(after, plan)
        before_hit = _find(before, plan)
        changed = (
            hit is not None
            and same_value(kind, hit["value"], plan["value"])
            and (
                (plan["action"] == "create" and before_hit is None)
                or (
                    plan["action"] in ("edit", "replace")
                    and (before_hit is None or not same_value(kind, before_hit["value"], plan["value"]))
                )
            )
        )
        ok = changed and (error is None or "Playhead restore failed" in error or hit is not None)
        out = ui.result(operation, ok, plan=plan,
                        after=[public(e) for e in after if e["kind"] == kind])
        if error:
            out["warning" if ok else "error"] = error
        return out


def set_tempo(bpm: float, confirm: bool = False) -> dict[str, Any]:
    """Set the project's initial tempo (the first Tempo List event). Later tempo changes are preserved. Dry run unless confirm=True."""
    v = tempo(bpm)
    ui.require_bool(confirm, "confirm")
    # Read the first event and apply the change in the same editor session.
    return _apply("set_tempo", "tempo", 1, 1, v, confirm, True)


def add_tempo_change(bar: int, bpm: float, beat: int = 1, replace: bool = False, confirm: bool = False) -> dict[str, Any]:
    """Add a tempo change at a bar and beat in the Tempo List. replace=True edits an existing tempo event there. Dry run unless confirm=True."""
    return _apply("add_tempo_change", "tempo", bar, beat, bpm, confirm, replace)


def set_time_signature(time_signature: str, bar: int = 1, confirm: bool = False) -> dict[str, Any]:
    """Set the time signature (for example '3/4') at a bar, creating or editing that bar's event. Dry run unless confirm=True."""
    return _apply("set_time_signature", "time_signature", bar, 1, time_signature, confirm, True)


def set_key_signature(key: str, bar: int = 1, beat: int = 1, confirm: bool = False) -> dict[str, Any]:
    """Set the key signature (for example 'F minor') at a bar and beat, creating or editing that position's event. Dry run unless confirm=True."""
    return _apply("set_key_signature", "key_signature", bar, beat, key, confirm, True)


def plan_delete(events: list[dict[str, Any]], kind: str, bar: int, beat: int = 1) -> dict[str, Any]:
    if kind not in ("tempo", "time_signature", "key_signature"):
        raise ValueError("kind must be tempo, time_signature or key_signature")
    at = ui.position(bar, beat)
    own = sorted([e for e in events if e["kind"] == kind], key=event_pos)
    hits = [e for e in own if event_pos(e) == at]
    if len(hits) != 1:
        raise ValueError(f"Expected one {kind} event at {bar} {beat}, found {len(hits)}")
    if hits[0] is own[0]:
        raise ValueError("The initial event cannot be deleted; change its value instead")
    return public(hits[0])


def delete_global_event(kind: str, bar: int, beat: int = 1, confirm: bool = False) -> dict[str, Any]:
    """Delete one tempo, time_signature or key_signature change. The initial event is protected. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    if kind not in ("tempo", "time_signature", "key_signature"):
        raise ValueError("kind must be tempo, time_signature or key_signature")
    ui.position(bar, beat)
    lk = "tempo" if kind == "tempo" else "signature"
    b = ui.connect()
    with editor(b, lk) as pane:
        before = read_events(b, pane, lk)
        target = plan_delete(before, kind, bar, beat)
        if not confirm:
            return ui.preview("delete_global_event", {"delete": target})
        e = next(x for x in before if public(x) == target)
        _select_event(b, e)
        rows = b.attr(e["_table"], "AXSelectedRows")
        selected = list(rows) if rows is not None else [x["_row"] for x in before if b.attr(x["_row"], "AXSelected")]
        if len(selected) != 1 or not ui.same(selected[0], e["_row"]):
            raise RuntimeError("Could not verify that only the target event is selected; nothing was deleted")
        original = [public(x) for x in before]
        expected = list(original)
        expected.remove(target)
        delete = _custom_action(b, [e["_row"], *b.children(e["_row"])], [_L("Delete")])
        if delete is not None:
            b.perform(delete[0], delete[1])
        else:
            ui.press_menu(b, [["Edit", "Delete"]])

        def deleted() -> bool:
            return [public(x) for x in read_events(b, pane, lk)] == expected

        ui.wait_for(b, deleted, 0.6)
        after = [public(x) for x in read_events(b, pane, lk)]
        if delete is not None and after == original:
            # Use the menu only when the custom action left the list completely unchanged.
            selected = b.attr(e["_table"], "AXSelectedRows")
            if selected is not None and len(list(selected)) == 1 and ui.same(list(selected)[0], e["_row"]):
                ui.press_menu(b, [["Edit", "Delete"]])
                ui.wait_for(b, deleted, 0.6)
                after = [public(x) for x in read_events(b, pane, lk)]
        return ui.result("delete_global_event", after == expected, deleted=target, after=after)


# ---------------------------------------------------------------------------
# Smart Tempo
# ---------------------------------------------------------------------------

SMART_MODES = ("Keep", "Adapt", "Automatic")
SMART_DEFAULTS = {
    "off": "Flex Off",
    "flex_only": "Flex On, Smart Tempo Off",
    "on": "Flex On, Smart Tempo On",
    "align_bars": "Flex On, ST On + Align Bars",
    "align_bars_and_beats": "Flex On, ST On + Align Bars and Beats",
}


def smart_mode(value: Any) -> str | None:
    n = ui.norm(value)
    if n in ("keep", "keep project tempo", "keep tempo"):
        return "Keep"
    if n in ("adapt", "adapt project tempo", "adapt tempo"):
        return "Adapt"
    if n in ("automatic", "automatic mode", "auto"):
        return "Automatic"
    return None


def _smart_controls(b: Any, w: Any) -> dict[str, Any]:
    nodes = ui.walk(b, w)
    return {
        "mode": ui.find_control(b, nodes, ("Project Tempo Mode", "Project Tempo", "Tempo Mode"),
                                roles=("AXPopUpButton", "AXMenuButton"), adjacent=True),
        "new_recordings": ui.find_control(b, nodes, ("Set New Recordings To",),
                                          roles=("AXPopUpButton", "AXMenuButton"), adjacent=True),
        "imported_files": ui.find_control(b, nodes, ("Set Imported Files To",),
                                          roles=("AXPopUpButton", "AXMenuButton"), adjacent=True),
        "trim_new_regions": ui.find_control(b, nodes, ("Trim start of new regions",), roles=("AXCheckBox",)),
    }


def _read_smart(b: Any, w: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, c in _smart_controls(b, w).items():
        if c is None:
            out[k] = None
        elif k == "trim_new_regions":
            out[k] = ui.bool_value(b.attr(c, "AXValue"))
        elif k == "mode":
            v = ui.popup_value(b, c, ["Keep", "Keep Project Tempo", "Adapt", "Adapt Project Tempo", "Automatic", "Automatic Mode", "Auto"])
            out[k] = smart_mode(v)
        else:
            disp = ui.display(b, c)
            if disp:
                out[k] = disp
            else:
                data = pm.read_popup(b, c)
                ch = data.get("checked_path")
                out[k] = ch[-1] if ch else disp
    return out


def _smart_window(b: Any) -> Any:
    return ui.settings_window(b, ("Smart Tempo", "Project Settings", "Project Settings - Smart Tempo", "Project Settings: Smart Tempo"),
                              [["File", "Project Settings", "Smart Tempo"]])


def get_smart_tempo() -> dict[str, Any]:
    """Read File > Project Settings > Smart Tempo: project tempo mode and defaults for new recordings and imports."""
    b = ui.connect()
    with _smart_window(b) as w:
        data = _read_smart(b, w)
    return {"ok": data["mode"] is not None, "settings": data, "live_verified": False}


def plan_smart(mode: str | None, new_recordings: str | None, imported_files: str | None,
               trim_new_regions: bool | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if mode is not None:
        m = smart_mode(mode)
        if m is None:
            raise ValueError("mode must be Keep, Adapt or Automatic")
        out["mode"] = m
    for k, v in (("new_recordings", new_recordings), ("imported_files", imported_files)):
        if v is not None:
            out[k] = SMART_DEFAULTS[ui.choice(v, list(SMART_DEFAULTS), k)]
    if trim_new_regions is not None:
        out["trim_new_regions"] = ui.require_bool(trim_new_regions, "trim_new_regions")
    if not out:
        raise ValueError("Pass at least one Smart Tempo setting")
    return out


def match_smart_default(title: str, wanted: str) -> bool:
    def canon(s: str) -> str:
        return ui.norm(s).replace("smart tempo", "st")
    return canon(title) == canon(wanted)


def set_smart_tempo(mode: str | None = None, new_recordings: str | None = None,
                    imported_files: str | None = None, trim_new_regions: bool | None = None,
                    confirm: bool = False) -> dict[str, Any]:
    """Set Smart Tempo. mode: Keep, Adapt or Automatic. new_recordings/imported_files: off, flex_only, on, align_bars or align_bars_and_beats. Adapt mode can turn Cycle off and changes project tempo. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    plan = plan_smart(mode, new_recordings, imported_files, trim_new_regions)
    b = ui.connect()
    with _smart_window(b) as w:
        before = _read_smart(b, w)
        if not confirm:
            return ui.preview("set_smart_tempo", plan, before)
        controls = _smart_controls(b, w)
        missing = [k for k in plan if controls[k] is None]
        if missing:
            raise RuntimeError(f"Smart Tempo controls not exposed: {missing}")
        for k, v in plan.items():
            c = controls[k]
            if k == "trim_new_regions":
                if ui.bool_value(b.attr(c, "AXValue")) != v:
                    ui.press(b, c)
                continue
            cur_val = before.get(k)
            if cur_val is not None:
                already = match_smart_default(str(cur_val), str(v)) if k in ("new_recordings", "imported_files") else (cur_val == v)
                if already:
                    continue
            data = pm.read_popup(b, c)
            leaves = [i for i in data["items"] if not i.get("has_submenu")]
            if k == "mode":
                hits = [i for i in leaves if smart_mode(i["title"]) == v]
            else:
                hits = [i for i in leaves if match_smart_default(i["title"], v)]
            if len(hits) != 1:
                raise RuntimeError(f"Could not find {v!r} for {k}: {[i['title'] for i in leaves]}")
            ui.press_popup_item(b, c, hits[0]["path"])
        after = _read_smart(b, w)
        ok = all(
            match_smart_default(str(after[k]), str(v)) if k in ("new_recordings", "imported_files") else after[k] == v
            for k, v in plan.items())
        return ui.result("set_smart_tempo", ok, before=before, after=after)


# ---------------------------------------------------------------------------
# Global track visibility
# ---------------------------------------------------------------------------

def _tracks_top_split(b: Any, tracks_roots: list[Any]) -> Any | None:
    """Locate the top AXSplitGroup inside Tracks (holds Global Tracks toggle, ruler, and visible global track lanes)."""
    for root in tracks_roots:
        for ch in b.children(root):
            if b.role(ch) == "AXGroup":
                for sub in b.children(ch):
                    if b.role(sub) == "AXSplitGroup":
                        splits = [x for x in b.children(sub) if b.role(x) == "AXSplitGroup"]
                        if len(splits) >= 2:
                            return splits[0]
            elif b.role(ch) == "AXSplitGroup":
                splits = [x for x in b.children(ch) if b.role(x) == "AXSplitGroup"]
                if len(splits) >= 2:
                    return splits[0]
    return None


def _global_ui(b: Any) -> dict[str, Any]:
    """Read global-track visibility from the Tracks area when the menu does not report it."""
    button = None
    button_state = None
    lanes: set[str] = set()
    complete = True
    try:
        mw = ui.main_window(b)
    except Exception:
        return {"button": None, "state": None, "visible": None, "tracks": {}}
    tracks_roots = [c for c in b.children(mw)
                    if ui.norm(b.attr(c, "AXDescription")) in ("tracks", "global tracks")]
    other = ("control bar", "inspector", "library", "mixer", "editors", "session player")
    extra_roots = [c for c in b.children(mw)
                   if b.role(c) in ("AXGroup", "AXSplitGroup") and not b.attr(c, "AXDescription")
                   and ui.norm(b.title(c)) not in other]

    lane_names: dict[str, str] = {}
    exact_lane_names: dict[str, str] = {}
    for name in GLOBAL_TRACKS:
        n = ui.norm(name)
        exact_lane_names[n] = name
        lane_names[ui.norm(name + " Track")] = name
        lane_names[ui.norm("Global " + name)] = name
        lane_names[ui.norm("Global " + name + " Track")] = name

    def check_button(n: Any, role: str, desc: str, title: str) -> bool:
        nonlocal button, button_state
        if role not in ("AXCheckBox", "AXRadioButton", "AXButton", "AXDisclosureTriangle", "AXPopUpButton"):
            return False
        labels = (desc, title, ui.norm(b.attr(n, "AXIdentifier")))
        help_text = ui.norm(b.attr(n, "AXHelp"))
        is_button = any(x in ("global tracks", "show/hide global tracks", "show global tracks",
                              "hide global tracks", "showhideglobaltracksbutton") for x in labels)
        is_button = is_button or "global track" in help_text
        if is_button and button is None:
            button = n
            if role in ("AXCheckBox", "AXRadioButton", "AXDisclosureTriangle"):
                button_state = ui.bool_value(b.attr(n, "AXValue"))
            if button_state is None:
                vd = ui.norm(b.attr(n, "AXValueDescription"))
                if vd in ("shown", "visible", "expanded", "on"):
                    button_state = True
                elif vd in ("hidden", "collapsed", "off", "not displayed"):
                    button_state = False
            return True
        return False

    # Inspect the top AXSplitGroup of Tracks first (small subtree: Global Tracks button + ruler + global lanes).
    top_split = _tracks_top_split(b, tracks_roots)
    top_split_complete = False
    top_split_height: float | None = None
    if top_split is not None:
        r = b.rect(top_split)
        if r and len(r) >= 4 and r[3] > 0:
            top_split_height = float(r[3])
        tq = [(top_split, 0)]
        tseen = 0
        top_split_complete = True
        while tq:
            if tseen >= 250:
                top_split_complete = False
                break
            n, d = tq.pop(0)
            tseen += 1
            role = b.role(n)
            if role in ("AXMenu", "AXMenuBar"):
                continue
            desc = ui.norm(b.attr(n, "AXDescription"))
            title = ui.norm(b.title(n))
            val = ui.norm(b.attr(n, "AXValue")) if role == "AXStaticText" else ""
            if check_button(n, role, desc, title):
                continue
            for x in (desc, title, val):
                if x in lane_names:
                    lanes.add(lane_names[x])
                elif x in exact_lane_names:
                    lanes.add(exact_lane_names[x])
            if d < 8:
                tq.extend((c, d + 1) for c in b.children(n))

    if button is None and not lanes:
        queue = [(r, 0) for r in (tracks_roots + extra_roots)]
        seen = 0
        end = time.monotonic() + 1.5
        while queue:
            if seen >= 700 or time.monotonic() >= end:
                complete = False
                break
            n, d = queue.pop(0)
            seen += 1
            role = b.role(n)
            if role in ("AXMenu", "AXMenuBar", "AXRow", "AXLayoutItem"):
                continue
            desc = ui.norm(b.attr(n, "AXDescription"))
            title = ui.norm(b.title(n))
            if desc in ("tempo", "tempo list", "signature", "signature list", "event", "event list",
                        "marker", "marker list", "library", "inspector", "mixer", "control bar"):
                continue
            if check_button(n, role, desc, title):
                continue
            for x in (desc, title):
                if x in lane_names and role not in ("AXStaticText",):
                    lanes.add(lane_names[x])
            if desc == "global tracks" and role in ("AXGroup", "AXList", "AXLayoutArea", "AXScrollArea"):
                for k in b.children(n):
                    for x in (ui.norm(b.attr(k, "AXDescription")), ui.norm(b.title(k))):
                        if x in exact_lane_names:
                            lanes.add(exact_lane_names[x])
            if d < 8:
                queue.extend((c, d + 1) for c in b.children(n))
            elif b.children(n):
                complete = False

    visible = button_state
    if visible is None and lanes:
        visible = True
    if visible is None and top_split_complete and top_split_height is not None:
        # Ruler-only top split is ~26-34px tall; any open global track lane expands it to >= 55px.
        if top_split_height >= 55.0:
            visible = True
        elif top_split_height <= 40.0:
            visible = False
    return {"button": button, "state": button_state, "visible": visible,
            "tracks": {name: True for name in GLOBAL_TRACKS if name in lanes}, "complete": complete}


def _individual_global_item(items: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    n = ui.norm(name)
    for i in items:
        t = ui.norm(i["title"])
        if t in (n, n + " track", "show/hide " + n + " track", "show/hide " + n):
            return i
        if t in ("show " + n, "show " + n + " track", "hide " + n, "hide " + n + " track"):
            return {**i, "checked": t.startswith("hide ")}
    return None


def _global_state(b: Any) -> dict[str, Any]:
    items = ui.submenu_items(b, ["Track", "Global Tracks"])
    visible: bool | None = None
    titles = {ui.norm(i["title"]): i for i in items}
    if "hide global tracks" in titles:
        visible = True
    elif "show global tracks" in titles:
        visible = False
    else:
        toggle = titles.get("show/hide global tracks")
        visible = toggle["checked"] if toggle else None
        if visible is False:
            # An unmarked generic toggle does not reliably mean hidden.
            visible = None
    tracks: dict[str, Any] = {}
    for name in GLOBAL_TRACKS:
        item = _individual_global_item(items, name)
        if item is not None:
            tracks[name] = item["checked"]

    if visible is None or not items:
        state = _global_ui(b)
        if state["visible"] is not None:
            visible = state["visible"]
        for name, shown in (state.get("tracks") or {}).items():
            if shown:
                tracks[name] = True
    if not items and visible is None:
        raise RuntimeError("Track > Global Tracks menu was not found")
    return {"visible": visible, "tracks": tracks}


def get_global_tracks() -> dict[str, Any]:
    """Read whether global tracks are shown and which individual global tracks are enabled."""
    b = ui.connect()
    st = _global_state(b)
    return {"ok": st["visible"] is not None, **st, "live_verified": False}


def plan_global_visibility(visible: bool | None, tracks: dict[str, bool] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if visible is not None:
        out["visible"] = ui.require_bool(visible, "visible")
    if tracks is not None:
        if not isinstance(tracks, dict) or not tracks:
            raise ValueError("tracks must be a non-empty mapping of global track names to booleans")
        out["tracks"] = {ui.choice(k, GLOBAL_TRACKS, "global track"): ui.require_bool(v, k) for k, v in tracks.items()}
    if not out:
        raise ValueError("Pass visible and/or tracks")
    return out


def set_global_tracks(visible: bool | None = None, tracks: dict[str, bool] | None = None,
                      confirm: bool = False) -> dict[str, Any]:
    """Show or hide global tracks and/or individual ones such as {'Tempo': True, 'Marker': False}. Dry run unless confirm=True."""
    ui.require_bool(confirm, "confirm")
    plan = plan_global_visibility(visible, tracks)
    b = ui.connect()
    before = _global_state(b)
    if not confirm:
        return ui.preview("set_global_tracks", plan, before)
    wanted = plan.get("tracks", {})
    missing = [k for k in wanted if k not in before["tracks"]]
    if missing:
        # Fall back to Track > Global Tracks > Configure Global Tracks.
        ui.press_menu(b, [["Track", "Global Tracks", "Configure Global Tracks"]])

        def config_window() -> Any | None:
            return next((x for x in ui.dialogs(b)), None) or ui.find_window(
                b, ("Global Tracks", "Global Tracks Configuration", "Configure Global Tracks"))

        d = ui.wait_for(b, config_window, 1.5)

        def checkbox(k: str) -> Any | None:
            return ui.find_control(b, d, (k, _L(k + " Track")), roles=("AXCheckBox",))

        if d is None:
            raise RuntimeError(f"Global track options not exposed: {missing}; windows: {[b.title(w) for w in b.windows()]}")
        try:
            for k, v in wanted.items():
                cb = checkbox(k)
                if cb is None or ui.bool_value(b.attr(cb, "AXValue")) is None:
                    raise RuntimeError(f"Global track checkbox {k!r} not exposed")
                if ui.bool_value(b.attr(cb, "AXValue")) != v:
                    ui.press(b, cb)
            dialog_ok = all(ui.bool_value(b.attr(checkbox(k), "AXValue")) == v for k, v in wanted.items())
            ok_btn = ui.find_control(b, d, ("OK", "Done", "Apply"), roles=("AXButton",))
            if ok_btn is not None:
                ui.press(b, ok_btn)
            else:
                ui.close_aux_window(b, d)
        except Exception:
            _cancel(b, d)
            raise
    else:
        dialog_ok = None
        for k, v in wanted.items():
            if before["tracks"][k] != v:
                items = ui.submenu_items(b, ["Track", "Global Tracks"])
                item = _individual_global_item(items, k)
                if item is None:
                    raise RuntimeError(f"Global track menu item for {k!r} was not found")
                ui.press_menu(b, [["Track", "Global Tracks", item["title"]]])
    if "visible" in plan:
        now = _global_state(b)["visible"]
        if now is None:
            raise RuntimeError("Global tracks visibility could not be read")
        desired = plan["visible"]
        if now != desired:
            items = ui.submenu_items(b, ["Track", "Global Tracks"])
            names = ((["Show Global Tracks", _L("Show/Hide Global Tracks"), "Global Tracks"]) if desired else
                     (["Hide Global Tracks", _L("Show/Hide Global Tracks"), "Global Tracks"]))
            enabled = {ui.norm(i["title"]): i for i in items if i["enabled"]}
            chosen = next((enabled[ui.norm(n)] for n in names if ui.norm(n) in enabled), None)
            if chosen is not None:
                ui.press_menu(b, [["Track", "Global Tracks", chosen["title"]]])
            else:
                state = _global_ui(b)
                if state["button"] is not None:
                    ui.press(b, state["button"])
                else:
                    extra = _L("Show All Global Tracks") if desired else _L("Hide All Global Tracks")
                    item = enabled.get(ui.norm(extra))
                    if item is None:
                        raise RuntimeError("No enabled control for showing or hiding global tracks was found; "
                                           f"menu: {[i['title'] for i in items]}")
                    ui.press_menu(b, [["Track", "Global Tracks", item["title"]]])
            ui.wait_for(b, lambda: _global_state(b)["visible"] == desired, 1.0)
    after = _global_state(b)
    ok = "visible" not in plan or after["visible"] == plan["visible"]
    for k, v in wanted.items():
        if k in after["tracks"]:
            ok = ok and after["tracks"][k] == v
        else:
            ok = ok and bool(dialog_ok)
    return ui.result("set_global_tracks", ok, before=before, after=after)
