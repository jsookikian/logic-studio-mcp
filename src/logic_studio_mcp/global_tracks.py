"""Tempo, time signature, key signature, Smart Tempo and global track tools. Not yet live-verified."""
from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Any, Iterator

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
    for n in ui.walk(b, ui.main_window(b), depth=7, skip=skip, budget=2500, timeout=2.0):
        if b.role(n) != "AXGroup":
            continue
        desc = ui.norm(b.attr(n, "AXDescription"))
        title = ui.norm(b.title(n))
        if (desc in labels or title in labels) and _table(b, n) is not None:
            return n
    return None


def _click_list_tab(b: Any, kind: str) -> Any | None:
    label = "Tempo" if kind == "tempo" else "Signature"
    mw = ui.main_window(b)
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

    paths = [["Navigate", "Open " + label], ["Window", "Open " + label]]
    opened_separate = False
    for p in paths:
        st = ui.menu_state(b, [p])
        if st and st["enabled"]:
            ui.press_menu(b, [p])
            win = ui.wait_for(b, lambda: _separate(b, kind), 2.0)
            if win is not None:
                opened_separate = True
                break
    if opened_separate:
        try:
            yield win
        finally:
            ui.close_aux_window(b, win)
        return

    shown = False
    le_checkbox = None
    try:
        mw = ui.main_window(b)
        for grp in b.children(mw):
            if b.role(grp) == "AXGroup" and ui.norm(b.attr(grp, "AXDescription")) == "control bar":
                for c in b.children(grp):
                    if b.role(c) == "AXCheckBox" and ui.norm(b.title(c) or b.attr(c, "AXDescription")) == "list editors":
                        le_checkbox = c
                        break
                break
    except Exception:
        le_checkbox = None

    if le_checkbox is not None and not bool(b.attr(le_checkbox, "AXValue")):
        ui.press(b, le_checkbox)
        b.sleep(0.35)
        shown = True
    elif le_checkbox is None:
        st = ui.menu_state(b, [["View", "Show List Editors"]])
        if st and st["enabled"]:
            ui.press_menu(b, [["View", "Show List Editors"]])
            b.sleep(0.35)
            shown = True
    try:
        pane = _local_contents(b, kind) or _click_list_tab(b, kind)
        if pane is None:
            raise RuntimeError(f"Could not open the {label} (separate window or View > Show List Editors)")
        yield pane
    finally:
        if shown:
            try:
                if le_checkbox is not None and bool(b.attr(le_checkbox, "AXValue")):
                    ui.press(b, le_checkbox)
                    b.sleep(0.15)
                else:
                    ui.press_menu(b, [["View", "Hide List Editors"]])
            except Exception:
                pass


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
            if e is not None:
                e["_row"] = row
                e["_table"] = tbl
                e["_value_el"] = fields[e["_cell"]][1]
                if "_cell2" in e:
                    e["_value_el2"] = fields[e["_cell2"]][1]
                for text, el in fields:
                    if parse_position(text) is not None:
                        e["_pos_el"] = el
                        break
                out.append(e)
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
    if "AXShowMenu" in ui_actions(b, row) or "AXShowMenu" in ui_actions(b, e["_value_el"]):
        target = row if "AXShowMenu" in ui_actions(b, row) else e["_value_el"]
        ui.press_context(b, target, [[title]])
    elif "AXOpen" in ui_actions(b, row):
        b.perform(row, "AXOpen")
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


def _signature_selector(b: Any, pane: Any, kind: str) -> tuple[Any, str | None] | None:
    """Select Time or Key in the Signature List's creation pop-up menu; return it for restoring."""
    want = "Time" if kind == "time_signature" else "Key"
    table = _table(b, pane)
    in_table = ui.walk(b, table, depth=4) if table is not None else []
    for n in ui.walk(b, pane, depth=6):
        if b.role(n) not in ("AXPopUpButton", "AXMenuButton") or ui.contains(in_table, n):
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
    names = (["Add Tempo", "Create Tempo", "New Tempo", "Add Tempo Change", "Create", "Add"] if kind == "tempo"
             else ["Add Time Signature" if kind == "time_signature" else "Add Key Signature",
                   "Add Signature", "Create Signature", "Create", "Add"])
    table = _table(b, pane)
    in_table = ui.walk(b, table, depth=4) if table is not None else []
    nodes = [n for n in ui.walk(b, pane, depth=6) if not ui.contains(in_table, n)]
    btn = ui.find_control(b, nodes, names, roles=ui.BUTTONS)
    if btn is None:
        raise RuntimeError(f"The list editor exposes no create button for {kind}")
    return btn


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


def _edit_value(b: Any, pane: Any, plan: dict[str, Any], list_kind: str) -> None:
    kind, value = plan["kind"], plan["value"]
    e = _find(read_events(b, pane, list_kind), plan)
    if e is None:
        raise RuntimeError("Target event disappeared or is ambiguous")
    if same_value(kind, e["value"], value):
        return
    _select_event(b, e)
    if kind == "tempo":
        ui.write_value(b, e["_value_el"], float(value))
        return
    # Prefer the documented dialog for signatures.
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
        ui.write_value(b, e["_value_el"], n)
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
        if not before:
            raise RuntimeError("No readable events in the list editor; refusing to edit a list that could not be read")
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
                ui.move_playhead(plan["bar"], plan["beat"])
                if kind != "tempo":
                    selector = _signature_selector(b, pane, kind)
                btn = _create_button(b, pane, kind)
                wins, ds = list(b.windows()), ui.dialogs(b)
                ui.press(b, btn)
                at = ui.position(plan["bar"], plan["beat"])
                if kind != "tempo":
                    d = ui.new_dialog(b, wins, ds, timeout=1.2)
                    if d is not None:
                        fill_signature_dialog(b, d, kind, plan["value"])
                after_create = read_events(b, pane, list_kind)
                new = _new_event(before, after_create, at)
                if new is None:
                    raise RuntimeError("Could not identify exactly one newly created event")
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
        ok = hit is not None and same_value(kind, hit["value"], plan["value"])
        out = ui.result(operation, ok and error is None, plan=plan,
                        after=[public(e) for e in after if e["kind"] == kind])
        if error:
            out["error"] = error
        return out


def set_tempo(bpm: float, confirm: bool = False) -> dict[str, Any]:
    """Set the project's initial tempo (the first Tempo List event). Later tempo changes are preserved. Dry run unless confirm=True."""
    v = tempo(bpm)
    ui.require_bool(confirm, "confirm")
    b = ui.connect()
    with editor(b, "tempo") as pane:
        ev = read_events(b, pane, "tempo")
    if not ev:
        raise RuntimeError("Tempo List exposes no readable tempo events")
    first = ev[0]
    if first["beat"] == 1 and first["div"] == 1 and first["tick"] == 1 and first["bar"] >= 1:
        return _apply("set_tempo", "tempo", first["bar"], 1, v, confirm, True)
    raise RuntimeError("The first tempo event is not at a supported bar position")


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
        ui.press_menu(b, [["Edit", "Delete"]])
        after = [public(x) for x in read_events(b, pane, lk)]
        expected = [public(x) for x in before]
        expected.remove(target)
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
            data = pm.read_popup(b, c)
            ch = data.get("checked_path")
            out[k] = ch[-1] if ch else ui.display(b, c)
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

def _global_state(b: Any) -> dict[str, Any]:
    items = ui.submenu_items(b, ["Track", "Global Tracks"])
    if not items:
        raise RuntimeError("Track > Global Tracks menu was not found")
    titles = {ui.norm(i["title"]): i for i in items}
    if "hide global tracks" in titles:
        visible: bool | None = True
    elif "show global tracks" in titles:
        visible = False
    else:
        toggle = titles.get("show/hide global tracks")
        visible = toggle["checked"] if toggle else None
    tracks = {name: titles[ui.norm(name)]["checked"] for name in GLOBAL_TRACKS if ui.norm(name) in titles}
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
        wins = b.windows()
        d = next((x for x in ui.dialogs(b)), None) or ui.find_window(b, ("Global Tracks", "Global Tracks Configuration", "Configure Global Tracks"))
        if d is None:
            raise RuntimeError(f"Global track options not exposed: {missing}; windows: {[b.title(w) for w in wins]}")
        try:
            for k, v in wanted.items():
                cb = ui.find_control(b, d, (k,), roles=("AXCheckBox",))
                if cb is None or ui.bool_value(b.attr(cb, "AXValue")) is None:
                    raise RuntimeError(f"Global track checkbox {k!r} not exposed")
                if ui.bool_value(b.attr(cb, "AXValue")) != v:
                    ui.press(b, cb)
            dialog_ok = all(ui.bool_value(b.attr(ui.find_control(b, d, (k,), roles=("AXCheckBox",)), "AXValue")) == v
                            for k, v in wanted.items())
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
                ui.press_menu(b, [["Track", "Global Tracks", k]])
    if "visible" in plan:
        now = _global_state(b)["visible"]
        if now is None:
            raise RuntimeError("Global tracks visibility could not be read")
        if now != plan["visible"]:
            ui.press_menu(b, [["Track", "Global Tracks", "Show Global Tracks" if plan["visible"] else "Hide Global Tracks"],
                              ["Track", "Global Tracks", "Show/Hide Global Tracks"]])
    after = _global_state(b)
    ok = "visible" not in plan or after["visible"] == plan["visible"]
    for k, v in wanted.items():
        if k in after["tracks"]:
            ok = ok and after["tracks"][k] == v
        else:
            ok = ok and bool(dialog_ok)
    return ui.result("set_global_tracks", ok, before=before, after=after)
