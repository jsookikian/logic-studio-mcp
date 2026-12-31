"""MIDI-triggered Key Commands route (Channel 16 on dedicated virtual port).

Triggers any Logic Pro 11 key command without keystrokes by assigning commands
to MIDI Control Change (CC) messages on Channel 16 of our dedicated virtual
CoreMIDI port ('LogicMCP Keys' by default, never colliding with MCU's
'LogicMCP').

Bindings are learned via Logic Pro > Key Commands > Edit Assignments... driven
through macOS Accessibility (AXSearchField AXValue + AXPress on 'Learn New
Assignment' + transmitting the MIDI CC — zero keystrokes) and stored in
~/.config/logic-studio-mcp/keycmd_bindings.json.

All live Logic-driving tools in this module default to dry run (confirm=False)
and are not yet live-verified against a running Logic Pro.
"""
from __future__ import annotations

from . import log as _log

import datetime as _dt
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from . import _runtime
from .routes import RouteResult, _read_config_file

# ---------------------------------------------------------------------------
# Constants & Curated Logic Pro 11 Command Catalog
# ---------------------------------------------------------------------------

DEFAULT_PORT_NAME = "LogicMCP Keys"
MIDI_CHANNEL = 16  # 1-based; status byte 0xB0 | 15 = 0xBF
CC_STATUS_CH16 = 0xBF
MIN_CC = 20
MAX_CC = 119

CONFIG_DIR = Path("~/.config/logic-studio-mcp")
DEFAULT_CATALOG_PATH = CONFIG_DIR / "keycmd_bindings.json"


@dataclass(frozen=True)
class KeyCommandSpec:
    canonical_id: str
    logic_name: str
    default_cc: int
    category: str
    description: str
    state_hint: str = ""


DEFAULT_KEY_COMMANDS: dict[str, KeyCommandSpec] = {
    "open_automation_event_list": KeyCommandSpec(
        "open_automation_event_list",
        "Track Automation Event List…",
        20,
        "automation",
        "Open the Automation Event List window for editing individual automation points.",
        "window_title:Automation Event List",
    ),
    "toggle_automation": KeyCommandSpec(
        "toggle_automation",
        "Show/Hide Automation",
        21,
        "automation",
        "Toggle track automation lanes in the Tracks area.",
    ),
    "toggle_mixer": KeyCommandSpec(
        "toggle_mixer",
        "Show/Hide Mixer",
        22,
        "view",
        "Show or hide the Mixer pane.",
    ),
    "toggle_inspector": KeyCommandSpec(
        "toggle_inspector",
        "Show/Hide Inspector",
        23,
        "view",
        "Show or hide the Inspector pane.",
    ),
    "go_to_position": KeyCommandSpec(
        "go_to_position",
        "Go to Position…",
        24,
        "navigation",
        "Open the Go to Position dialog.",
    ),
    "pause": KeyCommandSpec(
        "pause",
        "Pause",
        25,
        "transport",
        "Pause or resume playback at the current playhead position.",
    ),
    "select_next_track": KeyCommandSpec(
        "select_next_track",
        "Select Next Track",
        26,
        "navigation",
        "Select the next track in the Tracks area.",
    ),
    "select_previous_track": KeyCommandSpec(
        "select_previous_track",
        "Select Previous Track",
        27,
        "navigation",
        "Select the previous track in the Tracks area.",
    ),
    "toggle_track_zoom": KeyCommandSpec(
        "toggle_track_zoom",
        "Toggle Zoom Focused Track",
        28,
        "view",
        "Toggle zoomed height on the currently focused track.",
    ),
    "join_regions": KeyCommandSpec(
        "join_regions",
        "Join Regions",
        29,
        "editing",
        "Join selected regions into a single region.",
    ),
    "split_at_playhead": KeyCommandSpec(
        "split_at_playhead",
        "Split Regions/Events at Playhead Position",
        30,
        "editing",
        "Split selected regions or events at the playhead.",
    ),
    "nudge_right": KeyCommandSpec(
        "nudge_right",
        "Nudge Region/Event Position Right by Nudge Value",
        31,
        "editing",
        "Nudge selected region or event right by the active nudge value.",
    ),
    "nudge_left": KeyCommandSpec(
        "nudge_left",
        "Nudge Region/Event Position Left by Nudge Value",
        32,
        "editing",
        "Nudge selected region or event left by the active nudge value.",
    ),
    "toggle_smart_controls": KeyCommandSpec(
        "toggle_smart_controls",
        "Show/Hide Smart Controls",
        33,
        "view",
        "Show or hide Smart Controls.",
    ),
    "toggle_library": KeyCommandSpec(
        "toggle_library",
        "Show/Hide Library",
        34,
        "view",
        "Show or hide the Patch Library.",
    ),
    "toggle_plugin_windows": KeyCommandSpec(
        "toggle_plugin_windows",
        "Show/Hide All Plug-in Windows",
        35,
        "view",
        "Show or hide all floating plugin windows.",
    ),
    "capture_recording": KeyCommandSpec(
        "capture_recording",
        "Capture Recording",
        36,
        "recording",
        "Capture the last MIDI performance as a recording.",
    ),
    "bounce_in_place": KeyCommandSpec(
        "bounce_in_place",
        "Bounce Regions in Place…",
        37,
        "editing",
        "Open Bounce Regions in Place for the selected regions.",
    ),
    "toggle_cycle": KeyCommandSpec(
        "toggle_cycle",
        "Toggle Cycle Mode",
        38,
        "transport",
        "Toggle Cycle mode on/off.",
    ),
    "toggle_metronome": KeyCommandSpec(
        "toggle_metronome",
        "Metronome Click",
        39,
        "transport",
        "Toggle Metronome Click on/off.",
    ),
    "toggle_low_latency": KeyCommandSpec(
        "toggle_low_latency",
        "Low Latency Monitoring Mode",
        40,
        "recording",
        "Toggle Low Latency Monitoring Mode.",
    ),
    "show_hide_global_tracks": KeyCommandSpec(
        "show_hide_global_tracks",
        "Show/Hide Global Tracks",
        41,
        "view",
        "Show or hide Global Tracks (Marker, Tempo, Signature, Arrangement).",
    ),
    "delete_visible_automation": KeyCommandSpec(
        "delete_visible_automation",
        "Delete Visible Automation on Selected Track",
        42,
        "automation",
        "Delete the visible automation curve on the selected track.",
    ),
}


def resolve_port_name(config_dir: Path | None = None) -> str:
    """Resolve the virtual CoreMIDI port name for key commands (never 'LogicMCP')."""
    env = (os.environ.get("LOGIC_MCP_KEYCMD_PORT") or "").strip()
    if env:
        if env == "LogicMCP":
            raise ValueError("Key command port must not collide with MCU port 'LogicMCP'")
        return env
    cfg = _read_config_file(config_dir)
    sc = cfg.get("silent_control") if isinstance(cfg.get("silent_control"), dict) else {}
    kc = cfg.get("keycmds") if isinstance(cfg.get("keycmds"), dict) else {}
    name = str(kc.get("port") or sc.get("keycmd_port") or DEFAULT_PORT_NAME).strip()
    if not name or name == "LogicMCP":
        return DEFAULT_PORT_NAME
    return name


def resolve_command_spec(command: str) -> tuple[str, str, int | None]:
    """Resolve a canonical id or Logic command name -> (canonical_id, logic_name, default_cc)."""
    q = command.strip()
    if not q:
        raise ValueError("Command name must not be empty")
    ql = q.lower()
    if ql in ("open automation event list", "automation event list"):
        ql = "open_automation_event_list"
    elif ql in ("cycle mode", "toggle cycle", "cycle"):
        ql = "toggle_cycle"
    if ql in DEFAULT_KEY_COMMANDS:
        spec = DEFAULT_KEY_COMMANDS[ql]
        return spec.canonical_id, spec.logic_name, spec.default_cc
    for spec in DEFAULT_KEY_COMMANDS.values():
        if spec.logic_name.lower() == ql or spec.logic_name.rstrip("…").lower() == ql.rstrip("…."):
            return spec.canonical_id, spec.logic_name, spec.default_cc
    slug = "".join(ch if ch.isalnum() else "_" for ch in ql).strip("_")
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug or "custom_command", q, None


# ---------------------------------------------------------------------------
# MIDI Transport Abstraction
# ---------------------------------------------------------------------------

class KeyCmdMIDITransport(Protocol):
    port_name: str
    def ensure_open(self) -> None: ...
    def send_cc(self, cc: int, value: int = 127, release: bool = True) -> list[list[int]]: ...
    def close(self) -> None: ...


class RtMidiKeyCmdTransport:
    """Send-only virtual CoreMIDI output port on Channel 16."""

    def __init__(self, port_name: str = DEFAULT_PORT_NAME) -> None:
        if port_name == "LogicMCP":
            raise ValueError("Key command port must not collide with MCU port 'LogicMCP'")
        self.port_name = port_name
        self._lock = threading.RLock()
        self._midi_out: Any = None

    def ensure_open(self) -> None:
        with self._lock:
            if self._midi_out is not None:
                return
            import rtmidi

            out = rtmidi.MidiOut()
            out.open_virtual_port(self.port_name)
            self._midi_out = out
            # Give CoreMIDI time to attach Logic Pro to the newly created virtual port
            # before transmitting the very first CC message.
            time.sleep(0.35)

    @_log.traced("keycmd", "keycmd.send", args=(0, 1), method=True, preferred=True)
    def send_cc(self, cc: int, value: int = 127, release: bool = True) -> list[list[int]]:
        if not (0 <= cc <= 127):
            raise ValueError(f"MIDI CC must be 0..127, got {cc}")
        val = max(0, min(127, int(value)))
        self.ensure_open()
        sent: list[list[int]] = []
        with self._lock:
            press = [CC_STATUS_CH16, int(cc), val]
            self._midi_out.send_message(press)
            sent.append(press)
            if release:
                time.sleep(0.03)
                rel = [CC_STATUS_CH16, int(cc), 0]
                self._midi_out.send_message(rel)
                sent.append(rel)
        return sent

    def close(self) -> None:
        with self._lock:
            if self._midi_out is not None:
                try:
                    self._midi_out.close_port()
                except Exception:
                    pass
                self._midi_out = None


def get_live_transport() -> RtMidiKeyCmdTransport:
    port = resolve_port_name()
    return _runtime.get_midi_keycmds(lambda: RtMidiKeyCmdTransport(port_name=port))


# ---------------------------------------------------------------------------
# Persistent Binding Catalog
# ---------------------------------------------------------------------------

class KeyCommandCatalog:
    """JSON-backed catalog of Logic key command -> MIDI CC (Channel 16) bindings."""

    def __init__(self, path: Path | None = None, port_name: str | None = None) -> None:
        self.path = (path or DEFAULT_CATALOG_PATH).expanduser()
        self.port_name = port_name or resolve_port_name()

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {
                "version": 1,
                "port": self.port_name,
                "channel": MIDI_CHANNEL,
                "bindings": {},
            }
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("invalid catalog root")
            data.setdefault("version", 1)
            data.setdefault("port", self.port_name)
            data.setdefault("channel", MIDI_CHANNEL)
            if not isinstance(data.get("bindings"), dict):
                data["bindings"] = {}
            return data
        except Exception:
            return {
                "version": 1,
                "port": self.port_name,
                "channel": MIDI_CHANNEL,
                "bindings": {},
            }

    def save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    def allocate_cc(self, data: dict[str, Any], preferred: int | None = None) -> int:
        used = {
            int(entry["cc"])
            for entry in data.get("bindings", {}).values()
            if isinstance(entry, dict) and isinstance(entry.get("cc"), int)
        }
        if preferred is not None:
            if not (MIN_CC <= preferred <= MAX_CC):
                raise ValueError(f"CC must be in {MIN_CC}..{MAX_CC}, got {preferred}")
            if preferred in used:
                raise ValueError(f"CC {preferred} is already assigned in binding catalog")
            return preferred
        reserved_defaults = {spec.default_cc for spec in DEFAULT_KEY_COMMANDS.values()}
        for cc in range(MIN_CC, MAX_CC + 1):
            if cc not in used and cc not in reserved_defaults:
                return cc
        for cc in range(MIN_CC, MAX_CC + 1):
            if cc not in used:
                return cc
        raise RuntimeError("No free MIDI CCs remaining in channel 16 range 20..119")

    def get_binding(self, command: str) -> dict[str, Any] | None:
        cid, logic_name, _ = resolve_command_spec(command)
        data = self.load()
        bindings = data.get("bindings", {})
        if cid in bindings:
            return dict(bindings[cid])
        for entry in bindings.values():
            if isinstance(entry, dict) and str(entry.get("command", "")).lower() == logic_name.lower():
                return dict(entry)
        return None

    def upsert_binding(
        self,
        command: str,
        *,
        cc: int | None = None,
        verified: bool = False,
        ax_assignment: str | None = None,
    ) -> dict[str, Any]:
        cid, logic_name, default_cc = resolve_command_spec(command)
        data = self.load()
        existing = data["bindings"].get(cid)
        if cc is None:
            if isinstance(existing, dict) and isinstance(existing.get("cc"), int):
                use_cc = int(existing["cc"])
            else:
                use_cc = self.allocate_cc(data, preferred=default_cc)
        else:
            if isinstance(existing, dict) and existing.get("cc") == cc:
                use_cc = int(cc)
            else:
                use_cc = self.allocate_cc(data, preferred=int(cc))

        now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat()
        entry = {
            "id": cid,
            "command": logic_name,
            "cc": use_cc,
            "channel": MIDI_CHANNEL,
            "port": self.port_name,
            "verified": bool(verified),
            "verified_at": now_iso if verified else (existing.get("verified_at") if isinstance(existing, dict) else None),
            "ax_assignment": ax_assignment,
        }
        data["port"] = self.port_name
        data["bindings"][cid] = entry
        self.save(data)
        return entry

    def remove_binding(self, command: str) -> dict[str, Any] | None:
        cid, logic_name, _ = resolve_command_spec(command)
        data = self.load()
        bindings = data.get("bindings", {})
        removed = bindings.pop(cid, None)
        if removed is None:
            for k, entry in list(bindings.items()):
                if isinstance(entry, dict) and str(entry.get("command", "")).lower() == logic_name.lower():
                    removed = bindings.pop(k)
                    break
        if removed is not None:
            self.save(data)
        return removed


# ---------------------------------------------------------------------------
# AX-driven Key Commands > Edit Assignments... Learning & Verification
# ---------------------------------------------------------------------------

def _open_key_commands_window() -> tuple[Any, Any]:
    """Open Logic Pro > Key Commands > Edit Assignments... via menu AX (zero keystrokes)."""
    from . import popup_menu as pm
    from .file_ops import press_menu_bar_path
    from .plugins import _attr, _children, _get_logic_app

    _, app_el = _get_logic_app(activate=True)
    path = ["Logic Pro", "Key Commands", "Edit Assignments…"]
    result = press_menu_bar_path(pm.AXBackend(app_el), path)
    if not result.get("pressed"):
        raise RuntimeError(f"Menu item {' > '.join(path)} is disabled; Key Commands window was not opened")
    for _ in range(25):
        windows = list(_attr(app_el, "AXWindows") or []) + list(_children(app_el))
        for win in windows:
            title = str(_attr(win, "AXTitle") or "")
            if "key command" in title.lower():
                return app_el, win
        time.sleep(0.12)
    raise RuntimeError("Key Commands window did not open via Logic Pro > Key Commands > Edit Assignments…")


def _find_keycmd_controls(win: Any) -> dict[str, Any]:
    """Locate the search field, outline/table, and Learn New Assignment / Delete buttons via AX."""
    from .plugins import _attr, _children

    search_field = None
    learn_btn = None
    delete_btn = None
    outlines: list[Any] = []

    stack = [(win, 0)]
    visited = 0
    while stack and visited < 3000:
        el, depth = stack.pop()
        visited += 1
        role = str(_attr(el, "AXRole") or "")
        subrole = str(_attr(el, "AXSubrole") or "")
        title = str(_attr(el, "AXTitle") or "").strip()
        desc = str(_attr(el, "AXDescription") or "").strip()

        if search_field is None and (role == "AXSearchField" or subrole == "AXSearchField"):
            search_field = el
        elif role in ("AXOutline", "AXTable"):
            outlines.append(el)
        elif role in ("AXButton", "AXCheckBox"):
            tl = title.lower()
            dl = desc.lower()
            if "learn new assignment" in tl or "learn new assignment" in dl:
                learn_btn = el
            elif "delete assignment" in tl or "delete assignment" in dl:
                delete_btn = el
            elif tl == "delete" and delete_btn is None:
                delete_btn = el

        if depth < 10:
            stack.extend((c, depth + 1) for c in _children(el))

    outline = None
    best_key = (-1, -1)
    for cand in outlines:
        is_outline = 1 if str(_attr(cand, "AXRole") or "") == "AXOutline" else 0
        n_rows = len(_attr(cand, "AXRows") or _attr(cand, "AXVisibleRows") or [])
        key = (is_outline, n_rows)
        if key > best_key:
            best_key = key
            outline = cand
    return {
        "search_field": search_field,
        "outline": outline,
        "learn_button": learn_btn,
        "delete_button": delete_btn,
    }


def _is_midi_assignment(text: str | None) -> bool:
    """Return True only if assignment text represents a MIDI assignment (not a keyboard shortcut like '⌃⌘E')."""
    if not text or not isinstance(text, str):
        return False
    t = text.strip()
    if not t:
        return False
    low = t.lower()
    if any(tok in low for tok in ("cc ", "cc	", "midi", "ch.", "ch ", "control", "note ", "pitch", "sysex", "logicmcp")):
        return True
    if low.startswith("cc") and len(low) > 2 and low[2:].strip().isdigit():
        return True
    # Raw hex status bytes e.g. 'BF 14' or 'B0 14'
    parts = low.split()
    if len(parts) >= 2 and len(parts[0]) == 2 and parts[0][0] in ("8", "9", "a", "b", "c", "d", "e"):
        try:
            int(parts[0], 16)
            int(parts[1], 16)
            return True
        except ValueError:
            pass
    return False


def _find_command_row_in_outline(outline: Any, logic_name: str) -> tuple[Any | None, str | None]:
    """Search rows in the Key Commands AXOutline/AXTable for logic_name and read its assignment text."""
    from .plugins import _attr, _children

    want = logic_name.strip().lower()
    want_alt = want.rstrip("…. *")
    rows = [c for c in _children(outline) if str(_attr(c, "AXRole") or "") == "AXRow"]
    for row in rows:
        cells = _children(row)
        texts: list[str] = []
        for cell in cells:
            val = _attr(cell, "AXValue")
            if isinstance(val, str) and val.strip():
                texts.append(val.strip())
                continue
            for sub in _children(cell):
                sv = _attr(sub, "AXValue") or _attr(sub, "AXTitle")
                if isinstance(sv, str) and sv.strip():
                    texts.append(sv.strip())
                    break
        if any(t.lower() == want or t.rstrip("…. *").lower() == want_alt for t in texts):
            others = [t for t in texts if t.lower() != want and t.rstrip("…. *").lower() != want_alt]
            midi_assign = next((t for t in reversed(others) if _is_midi_assignment(t)), None)
            assign = midi_assign if midi_assign is not None else (others[-1] if others else None)
            return row, assign
    return None, None


def _confirm_search(sf: Any) -> None:
    """Trigger NSSearchField filter update via AXConfirm (zero keystrokes)."""
    import ApplicationServices as AS
    AS.AXUIElementPerformAction(sf, "AXConfirm")


def _learn_binding_in_logic(
    logic_name: str,
    cc: int,
    transport: KeyCmdMIDITransport,
) -> dict[str, Any]:
    """Drive Key Commands > Edit Assignments... via AX and send CC on Channel 16 to learn it."""
    from .plugins import _press, _set_attr

    _app_el, win = _open_key_commands_window()
    ctrls = _find_keycmd_controls(win)
    if ctrls["search_field"] is None or ctrls["outline"] is None or ctrls["learn_button"] is None:
        raise RuntimeError(
            "Key Commands window controls not all found via AX: "
            + str({k: (v is not None) for k, v in ctrls.items()})
        )

    _set_attr(ctrls["search_field"], "AXValue", logic_name.rstrip("…. *")); _confirm_search(ctrls["search_field"])
    time.sleep(0.35)

    row, before_assign = _find_command_row_in_outline(ctrls["outline"], logic_name)
    if row is None:
        try:
            _close_window(win)
        except Exception:
            pass
        raise RuntimeError(f"Command {logic_name!r} not found in Key Commands window")

    _set_attr(row, "AXSelected", True)
    time.sleep(0.15)

    sent: list[list[int]] = []
    after_assign = before_assign
    verified = False
    for attempt in range(2):
        _press(ctrls["learn_button"])
        time.sleep(0.3 if attempt == 0 else 0.45)
        sent = transport.send_cc(cc, value=127, release=True)
        time.sleep(0.35)
        _press(ctrls["learn_button"])
        time.sleep(0.25)
        _row_after, after_assign = _find_command_row_in_outline(ctrls["outline"], logic_name)
        verified = _is_midi_assignment(after_assign)
        if verified:
            break
    return {
        "command": logic_name,
        "cc": cc,
        "sent_bytes": sent,
        "before_assignment": before_assign,
        "after_assignment": after_assign,
        "verified": verified,
    }


def verify_binding_ax(command: str) -> dict[str, Any]:
    """Verify via AX that a command currently has a MIDI assignment in Logic's Key Commands window."""
    from .plugins import _set_attr

    cid, logic_name, _ = resolve_command_spec(command)
    _app_el, win = _open_key_commands_window()
    ctrls = _find_keycmd_controls(win)
    if ctrls["search_field"] is None or ctrls["outline"] is None:
        raise RuntimeError("Key Commands search field or outline not found via AX")
    _set_attr(ctrls["search_field"], "AXValue", logic_name.rstrip("…. *")); _confirm_search(ctrls["search_field"])
    time.sleep(0.3)
    row, assign = _find_command_row_in_outline(ctrls["outline"], logic_name)
    return {
        "id": cid,
        "command": logic_name,
        "row_found": row is not None,
        "ax_assignment": assign,
        "verified": row is not None and _is_midi_assignment(assign),
    }


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------

def list_key_command_bindings(
    include_defaults: bool = True,
    *,
    catalog_path: Path | None = None,
) -> dict[str, Any]:
    """List saved MIDI key command bindings and optionally the curated Logic 11 default commands.

    Read-only. Not yet live-verified.
    """
    cat = KeyCommandCatalog(path=catalog_path)
    data = cat.load()
    out: dict[str, Any] = {
        "catalog_path": str(cat.path),
        "port": data.get("port", cat.port_name),
        "channel": data.get("channel", MIDI_CHANNEL),
        "bound_count": len(data.get("bindings", {})),
        "bindings": data.get("bindings", {}),
    }
    if include_defaults:
        out["defaults"] = {
            cid: {
                "command": spec.logic_name,
                "default_cc": spec.default_cc,
                "category": spec.category,
                "description": spec.description,
                "bound": cid in data.get("bindings", {}),
            }
            for cid, spec in DEFAULT_KEY_COMMANDS.items()
        }
    return out


def bind_key_command(
    command: str,
    cc: int | None = None,
    confirm: bool = False,
    *,
    catalog_path: Path | None = None,
    transport: KeyCmdMIDITransport | None = None,
    learn_fn: Callable[[str, int, KeyCmdMIDITransport], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Bind a Logic Pro key command to a MIDI CC on Channel 16 via AX 'Learn New Assignment' (zero keystrokes).

    Defaults to dry run (confirm=False). Pass confirm=True to open Logic's Key
    Commands window, learn the CC, verify the assignment via AX, and persist it
    to ~/.config/logic-studio-mcp/keycmd_bindings.json.

    Not yet live-verified.
    """
    cid, logic_name, default_cc = resolve_command_spec(command)
    cat = KeyCommandCatalog(path=catalog_path)
    data = cat.load()
    existing = data.get("bindings", {}).get(cid)
    if cc is not None:
        planned_cc = int(cc)
    elif isinstance(existing, dict) and isinstance(existing.get("cc"), int):
        planned_cc = int(existing["cc"])
    else:
        planned_cc = cat.allocate_cc(data, preferred=default_cc)

    plan = {
        "dry_run": not confirm,
        "id": cid,
        "command": logic_name,
        "cc": planned_cc,
        "channel": MIDI_CHANNEL,
        "port": cat.port_name,
        "catalog_path": str(cat.path),
        "already_bound": existing is not None,
    }
    if not confirm:
        return plan

    tr = transport or get_live_transport()
    learner = learn_fn or _learn_binding_in_logic
    learn_res = learner(logic_name, planned_cc, tr)
    entry = cat.upsert_binding(
        cid,
        cc=planned_cc,
        verified=bool(learn_res.get("verified")),
        ax_assignment=learn_res.get("after_assignment"),
    )
    return {
        **plan,
        "dry_run": False,
        "learn": learn_res,
        "binding": entry,
        "verified": bool(entry["verified"]),
    }


def bind_default_key_commands(
    commands: list[str] | None = None,
    confirm: bool = False,
    *,
    catalog_path: Path | None = None,
    transport: KeyCmdMIDITransport | None = None,
    learn_fn: Callable[[str, int, KeyCmdMIDITransport], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Bind the curated list of Logic Pro 11 key commands to MIDI CCs on Channel 16.

    Defaults to dry run (confirm=False). Pass commands=[...] to bind a subset,
    or omit to bind all curated commands that are not yet verified.

    Not yet live-verified.
    """
    target_ids = list(DEFAULT_KEY_COMMANDS.keys()) if commands is None else [resolve_command_spec(c)[0] for c in commands]
    cat = KeyCommandCatalog(path=catalog_path)
    data = cat.load()
    plan_items: list[dict[str, Any]] = []
    for cid in target_ids:
        spec = DEFAULT_KEY_COMMANDS.get(cid)
        logic_name = spec.logic_name if spec else cid
        existing = data.get("bindings", {}).get(cid)
        planned_cc = (
            int(existing["cc"])
            if isinstance(existing, dict) and isinstance(existing.get("cc"), int)
            else (spec.default_cc if spec else cat.allocate_cc(data))
        )
        plan_items.append(
            {
                "id": cid,
                "command": logic_name,
                "cc": planned_cc,
                "already_verified": bool(isinstance(existing, dict) and existing.get("verified")),
            }
        )
    if not confirm:
        return {
            "dry_run": True,
            "port": cat.port_name,
            "channel": MIDI_CHANNEL,
            "count": len(plan_items),
            "items": plan_items,
        }

    results: list[dict[str, Any]] = []
    for item in plan_items:
        if item["already_verified"]:
            results.append({**item, "skipped": True, "verified": True})
            continue
        res = bind_key_command(
            item["id"],
            cc=item["cc"],
            confirm=True,
            catalog_path=catalog_path,
            transport=transport,
            learn_fn=learn_fn,
        )
        results.append(res)

    return {
        "dry_run": False,
        "port": cat.port_name,
        "channel": MIDI_CHANNEL,
        "count": len(results),
        "verified_count": sum(1 for r in results if r.get("verified")),
        "results": results,
    }


def run_key_command(
    command: str,
    confirm: bool = False,
    verify: bool = True,
    *,
    catalog_path: Path | None = None,
    transport: KeyCmdMIDITransport | None = None,
    verifier: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Trigger a bound Logic Pro key command by sending its MIDI CC on Channel 16.

    Defaults to dry run (confirm=False). Pass confirm=True to transmit the CC
    and run any available post-state verifier.

    Not yet live-verified.
    """
    cid, logic_name, _ = resolve_command_spec(command)
    cat = KeyCommandCatalog(path=catalog_path)
    binding = cat.get_binding(cid)
    if binding is None:
        return {
            "dry_run": not confirm,
            "id": cid,
            "command": logic_name,
            "bound": False,
            "sent": False,
            "verified": False,
            "error": f"Command {logic_name!r} is not bound in {cat.path}. Call bind_key_command first.",
        }
    plan = {
        "dry_run": not confirm,
        "id": cid,
        "command": binding["command"],
        "cc": binding["cc"],
        "channel": binding.get("channel", MIDI_CHANNEL),
        "port": binding.get("port", cat.port_name),
        "bound": True,
        "binding_verified": bool(binding.get("verified")) and (
            binding.get("ax_assignment") is None or _is_midi_assignment(binding.get("ax_assignment"))
        ),
    }
    if not confirm:
        return plan

    tr = transport or get_live_transport()
    sent_bytes = tr.send_cc(int(binding["cc"]), value=127, release=True)
    verify_res: dict[str, Any] | None = None
    verified = False
    if verify and verifier is not None:
        verify_res = verifier()
        verified = bool(verify_res.get("verified", False))
    return {
        **plan,
        "dry_run": False,
        "sent": True,
        "sent_bytes": sent_bytes,
        "verification": verify_res,
        "verified": verified,
        "route": "keycmd",
    }


def unbind_key_command(
    command: str,
    confirm: bool = False,
    remove_in_logic: bool = False,
    *,
    catalog_path: Path | None = None,
) -> dict[str, Any]:
    """Remove a MIDI key command binding from the local catalog (and optionally from Logic via AX).

    Defaults to dry run (confirm=False). Not yet live-verified.
    """
    cid, logic_name, _ = resolve_command_spec(command)
    cat = KeyCommandCatalog(path=catalog_path)
    existing = cat.get_binding(cid)
    plan = {
        "dry_run": not confirm,
        "id": cid,
        "command": logic_name,
        "found_in_catalog": existing is not None,
        "remove_in_logic": remove_in_logic,
        "catalog_path": str(cat.path),
    }
    if not confirm:
        return plan

    removed = cat.remove_binding(cid)
    logic_removed = False
    logic_error: str | None = None
    if remove_in_logic:
        try:
            from .plugins import _press, _set_attr

            _app_el, win = _open_key_commands_window()
            ctrls = _find_keycmd_controls(win)
            if ctrls["search_field"] is not None and ctrls["outline"] is not None and ctrls["delete_button"] is not None:
                _set_attr(ctrls["search_field"], "AXValue", logic_name.rstrip("…. *")); _confirm_search(ctrls["search_field"])
                time.sleep(0.3)
                row, _assign = _find_command_row_in_outline(ctrls["outline"], logic_name)
                if row is not None:
                    _set_attr(row, "AXSelected", True)
                    time.sleep(0.15)
                    _press(ctrls["delete_button"])
                    logic_removed = True
        except Exception as exc:
            logic_error = str(exc)

    out = {
        **plan,
        "dry_run": False,
        "removed": removed,
        "removed_in_logic": logic_removed,
    }
    if logic_error:
        out["logic_error"] = logic_error
    return out


# ---------------------------------------------------------------------------
# Route-layer helper
# ---------------------------------------------------------------------------

def try_run_key_command_route(
    command: str,
    *,
    verifier: Callable[[], dict[str, Any]] | None = None,
    catalog_path: Path | None = None,
    transport: KeyCmdMIDITransport | None = None,
) -> RouteResult:
    """Attempt to execute command via the MIDI keycmd route.

    Returns not_applicable (with sent=False) if the command is not bound
    in the catalog so the router falls back cleanly without double-triggering.
    """
    cid, logic_name, _ = resolve_command_spec(command)
    cat = KeyCommandCatalog(path=catalog_path)
    binding = cat.get_binding(cid)
    if binding is None:
        return RouteResult(
            route="keycmd",
            status="not_applicable",
            sent=False,
            detail=f"Key command {logic_name!r} is not bound in catalog",
        )
    res = run_key_command(
        cid,
        confirm=True,
        verify=verifier is not None,
        catalog_path=catalog_path,
        transport=transport,
        verifier=verifier,
    )
    status = "confirmed" if res.get("verified") else "unverified"
    return RouteResult(
        route="keycmd",
        status=status,
        sent=True,
        data=res,
        detail="verified" if status == "confirmed" else "cc_sent_no_post_verifier_or_unverified",
    )
