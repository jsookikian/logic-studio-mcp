"""MCP stdio server for Logic Pro 11.2.2 (Phases 1-4: 38 tools — MCU, Bounce, Mix Analysis, Plugins, Sessions, Save, Automation, Regions, Routing, Markers, History)."""
from __future__ import annotations
from .preconditions import Preconditions, with_preconditions

from typing import Any

from mcp.server.mcpserver import Context, MCPServer

from . import _runtime

from .analyze import analyze_mix as _analyze_mix
from .automation import (bind_mcu as _bind_auto_mcu,
    get_automation_mode as _get_automation_mode,
    set_automation_mode as _set_automation_mode,
    write_fader_ride as _write_fader_ride,
)
from .bounce import bounce_section as _bounce_section
from .history import get_undo_status as _get_undo_status, redo as _redo, undo as _undo
from .markers import (
    create_marker_at_playhead as _create_marker_at_playhead,
    jump_to_marker as _jump_to_marker,
    list_markers as _list_markers,
)
from .mcu import LogicMcu
from .plugins import (
    bind_mcu as _bind_plugins_mcu,
    insert_plugin as _insert_plugin,
    remove_plugin as _remove_plugin,
    close_plugin_windows as _close_plugin_windows,
    get_plugin_params as _get_plugin_params,
    list_track_plugins as _list_track_plugins,
    open_plugin as _open_plugin,
    set_plugin_param as _set_plugin_param,
    toggle_plugin_bypass as _toggle_plugin_bypass,
)
from .regions import (
    get_playhead as _get_playhead,
    get_region_inspector as _get_region_inspector,
    list_tracks_and_regions as _list_tracks_and_regions,
    set_cycle_range as _set_cycle_range,
    set_playhead as _set_playhead,
    split_at_playhead as _split_at_playhead,
    toggle_region_mute as _toggle_region_mute,
)
from .routing import (bind_mcu as _bind_mcu, set_track_output as _set_track_output, set_track_input as _set_track_input, rename_track as _rename_track, add_track_send as _add_track_send, remove_track_send as _remove_track_send,
    get_track_io as _get_track_io,
    list_track_sends as _list_track_sends,
    set_send_level as _set_send_level,
    toggle_send_bypass as _toggle_send_bypass,
)
from .save import (
    DEFAULT_TEMPLATE_PATH,
    close_project_without_saving as _close_project_without_saving,
    get_open_project as _get_open_project,
    open_project as _open_project,
    save_project as _save_project,
)
from .track_mapping import track_mapping as _track_mapping
from .sessions import batch_bounce as _batch_bounce, detect_tunes as _detect_tunes
from .appearance import (
    list_track_colors as _list_track_colors,
    set_track_color as _set_track_color,
    list_track_icons as _list_track_icons,
    set_track_icon as _set_track_icon,
    read_track_appearance as _read_track_appearance,
    _header_names as _appearance_header_names_fn,
)
from .automation import write_send_ride as _write_send_ride
from .routing import set_send_position as _set_send_position, get_send_position as _get_send_position
from .phase import check_phase_alignment as _check_phase_alignment
from .mono_ref import mono_check as _mono_check, ab_reference as _ab_reference
from .uad_dsp import analyze_uad_dsp_inventory as _analyze_uad_dsp_inventory, suggest_native_swap as _suggest_native_swap
from .uad_console import get_apollo_status as _get_apollo_status, get_apollo_monitor_state as _get_apollo_monitor_state
from .architecture import (
    set_channel_format as _set_channel_format,
    set_track_group as _set_track_group,
    create_audio_track as _create_audio_track,
    delete_track as _delete_track,
    create_track_stack as _create_track_stack,
    flatten_track_stack as _flatten_track_stack,
    create_aux_track as _create_aux_track,
)
from .advanced import (
    copy_channel_strip_setting as _copy_channel_strip_setting,
    reorder_plugin as _reorder_plugin,
    set_plugin_sidechain as _set_plugin_sidechain,
    set_track_freeze as _set_track_freeze,
    set_track_power as _set_track_power,
    write_plugin_param_ride as _write_plugin_param_ride,
)


def _appearance_header_names() -> list[str]:
    from .appearance import _get_logic_app
    _, app = _get_logic_app(activate=False)
    return _appearance_header_names_fn(app)

mcp = MCPServer("logic-studio-mcp")
_mcu = _runtime.get_mcu(LogicMcu)
_bind_mcu(_mcu)
_bind_auto_mcu(_mcu)
_bind_plugins_mcu(_mcu)


# --- Phase 1: Mackie Control Mixer (7) ---

@mcp.tool()
def get_mixer_state(wait_s: float = 1.8) -> dict[str, Any]:
    """Read live Logic Pro 11.2.2 mixer state over Mackie Control (port 'LogicMCP')."""
    return _mcu.get_mixer_state(wait_s=wait_s)


def _mcu_channel_matches(channel: int, track_name: str) -> bool:
    try:
        st = _mcu.get_mixer_state(wait_s=0.05)
        chs = st.get("channels") or []
        if not 1 <= channel <= len(chs):
            return False
        n = "".join(c for c in str(chs[channel - 1].get("name") or "").lower() if c.isalnum())
        q = "".join(c for c in track_name.lower() if c.isalnum())
        return bool(n and q and (n == q or q.startswith(n) or n.startswith(q[: max(1, len(n))])))
    except Exception:
        return False


def _inspector_fallback_enabled() -> bool:
    import os as _os
    return _os.environ.get("LOGIC_MCP_DISABLE_INSPECTOR_FALLBACK", "").strip().lower() not in ("1", "true", "yes")


@mcp.tool()
def set_fader_db(channel: int | None = None, db: float = 0.0, track_name: str | None = None) -> dict[str, Any]:
    """Set fader level in dB (-inf to +6.0) for channel 1..8 (Master is read-only). MCU primary, Inspector AX fallback.

    `channel` may be omitted when `track_name` is given; the named track is then set through the Inspector.
    """
    if track_name is not None and track_name.strip().lower() == "master":
        raise ValueError("Master fader is strictly read-only")
    if channel is None:
        if not track_name or not track_name.strip():
            raise ValueError("set_fader_db needs track_name, or channel with an optional track_name")
        from .routing import set_inspector_fader_db
        out = set_inspector_fader_db(track_name, db)
        out["route"] = "inspector_ax"
        return out
    if channel == 9:
        raise ValueError("Master fader is strictly read-only")
    fb = _inspector_fallback_enabled()
    if fb and track_name and not _mcu_channel_matches(channel, track_name):
        from .routing import set_inspector_fader_db
        out = set_inspector_fader_db(track_name, db)
        out["route"] = "inspector_ax"
        return out
    try:
        res = _mcu.set_fader_db(channel=channel, db=db, expected_track=track_name)
        res["route"] = "mcu"
        if fb and track_name:
            mcu_db = (res.get("strip") or {}).get("fader_db")
            if mcu_db is None or float(mcu_db) != float(db):
                from .routing import read_inspector_strip_controls, set_inspector_fader_db
                got = read_inspector_strip_controls(track_name).get("fader_db")
                if got is None or float(got) != float(db):
                    out = set_inspector_fader_db(track_name, db)
                    out["route"] = "inspector_ax"
                    return out
        return res
    except Exception as _exc:
        from .mcu import MasterFaderMovedError, MasterWriteRefusedError
        if isinstance(_exc, (MasterFaderMovedError, MasterWriteRefusedError)):
            raise
        if fb and track_name:
            from .routing import set_inspector_fader_db
            out = set_inspector_fader_db(track_name, db)
            out["route"] = "inspector_ax"
            return out
        raise


@mcp.tool()
def set_pan(channel: int | None = None, pan: int = 0, track_name: str | None = None) -> dict[str, Any]:
    """Set pan (-64..+63) for channel 1..8 (Master is read-only). MCU primary, Inspector AX fallback.

    `channel` may be omitted when `track_name` is given; the named track is then set through the Inspector.
    """
    if track_name is not None and track_name.strip().lower() == "master":
        raise ValueError("Master channel is strictly read-only")
    if channel is None:
        if not track_name or not track_name.strip():
            raise ValueError("set_pan needs track_name, or channel with an optional track_name")
        from .routing import set_inspector_pan
        out = set_inspector_pan(track_name, pan)
        out["route"] = "inspector_ax"
        return out
    if channel == 9:
        raise ValueError("Master channel is strictly read-only")
    fb = _inspector_fallback_enabled()
    if fb and track_name and not _mcu_channel_matches(channel, track_name):
        from .routing import set_inspector_pan
        out = set_inspector_pan(track_name, pan)
        out["route"] = "inspector_ax"
        return out
    try:
        res = _mcu.set_pan(channel=channel, pan=pan)
        res["route"] = "mcu"
        if fb and track_name:
            mcu_pan = (res.get("strip") or {}).get("pan")
            if mcu_pan is None or abs(int(mcu_pan) - int(pan)) > 2:
                from .routing import read_inspector_strip_controls, set_inspector_pan
                got = read_inspector_strip_controls(track_name).get("pan")
                if got is None or abs(int(got) - int(pan)) > 2:
                    out = set_inspector_pan(track_name, pan)
                    out["route"] = "inspector_ax"
                    return out
        return res
    except Exception:
        if fb and track_name:
            from .routing import set_inspector_pan
            out = set_inspector_pan(track_name, pan)
            out["route"] = "inspector_ax"
            return out
        raise


@mcp.tool()
def set_mute(channel: int | None = None, mute: bool = True, track_name: str | None = None) -> dict[str, Any]:
    """Set mute state (true/false) for channel 1..8 (Master is read-only). MCU primary, Inspector AX fallback.

    `channel` may be omitted when `track_name` is given; the named track is then set through the Inspector.
    """
    if track_name is not None and track_name.strip().lower() == "master":
        raise ValueError("Master channel is strictly read-only")
    if channel is None:
        if not track_name or not track_name.strip():
            raise ValueError("set_mute needs track_name, or channel with an optional track_name")
        from .routing import set_inspector_mute
        out = set_inspector_mute(track_name, mute)
        out["route"] = "inspector_ax"
        return out
    if channel == 9:
        raise ValueError("Master channel is strictly read-only")
    fb = _inspector_fallback_enabled()
    if fb and track_name and not _mcu_channel_matches(channel, track_name):
        from .routing import set_inspector_mute
        out = set_inspector_mute(track_name, mute)
        out["route"] = "inspector_ax"
        return out
    try:
        res = _mcu.set_mute(channel=channel, mute=mute)
        res["route"] = "mcu"
        if fb and track_name:
            mcu_m = (res.get("strip") or {}).get("mute")
            if mcu_m is not bool(mute):
                from .routing import read_inspector_strip_controls, set_inspector_mute
                got = read_inspector_strip_controls(track_name).get("mute")
                if got is not bool(mute):
                    out = set_inspector_mute(track_name, mute)
                    out["route"] = "inspector_ax"
                    return out
        return res
    except Exception:
        if fb and track_name:
            from .routing import set_inspector_mute
            out = set_inspector_mute(track_name, mute)
            out["route"] = "inspector_ax"
            return out
        raise


@mcp.tool()
def set_solo(channel: int | None = None, solo: bool = True, track_name: str | None = None) -> dict[str, Any]:
    """Set solo state (true/false) for channel 1..8 (Master is read-only). MCU primary, Inspector AX fallback.

    `channel` may be omitted when `track_name` is given; the named track is then set through the Inspector.
    """
    if track_name is not None and track_name.strip().lower() == "master":
        raise ValueError("Master channel is strictly read-only")
    if channel is None:
        if not track_name or not track_name.strip():
            raise ValueError("set_solo needs track_name, or channel with an optional track_name")
        from .routing import set_inspector_solo
        out = set_inspector_solo(track_name, solo)
        out["route"] = "inspector_ax"
        return out
    if channel == 9:
        raise ValueError("Master channel is strictly read-only")
    fb = _inspector_fallback_enabled()
    if fb and track_name and not _mcu_channel_matches(channel, track_name):
        from .routing import set_inspector_solo
        out = set_inspector_solo(track_name, solo)
        out["route"] = "inspector_ax"
        return out
    try:
        res = _mcu.set_solo(channel=channel, solo=solo)
        res["route"] = "mcu"
        if fb and track_name:
            mcu_s = (res.get("strip") or {}).get("solo")
            if mcu_s is not bool(solo):
                from .routing import read_inspector_strip_controls, set_inspector_solo
                got = read_inspector_strip_controls(track_name).get("solo")
                if got is not bool(solo):
                    out = set_inspector_solo(track_name, solo)
                    out["route"] = "inspector_ax"
                    return out
        return res
    except Exception:
        if fb and track_name:
            from .routing import set_inspector_solo
            out = set_inspector_solo(track_name, solo)
            out["route"] = "inspector_ax"
            return out
        raise


@mcp.tool()
def bank_channels(direction: str, step: int = 8) -> dict[str, Any]:
    """Bank visible mixer channels left or right by 1 or 8 channels."""
    return _mcu.bank_channels(direction=direction, step=step)



@mcp.tool()
def repair_control_surfaces(dry_run: bool = False) -> dict[str, Any]:
    """Detect and remove duplicate Mackie Control surfaces in Logic Pro Control Surface Setup (AX, zero keystrokes).

    Keeps one Mackie Control on LogicMCP plus any TouchOSC/OSC surface, disables Automatic Installation,
    and ensures Mackie Control #1 uses LogicMCP for both Output and Input ports.
    """
    from .doctor import repair_control_surfaces as _repair_cs
    return _repair_cs(dry_run=dry_run)


@mcp.tool()
def check_logic_health(timeout_s: float = 3.0) -> dict[str, Any]:
    """Probe Logic Pro PID and AX responsiveness within a hard timeout (healthy, hung, or not_running)."""
    from .health import check_logic_health as _check
    return _check(timeout_s=timeout_s)


@mcp.tool()
def recover_logic_hang(confirm: bool = False, timeout_s: float = 3.0, relaunch: bool = True) -> dict[str, Any]:
    """Safely recover a hung Logic Pro process (dry run unless confirm=True; never kills mcu_daemon or healthy Logic)."""
    from .health import recover_logic_hang as _recover
    return _recover(confirm=confirm, timeout_s=timeout_s, relaunch=relaunch)


@mcp.tool()
def recover_connections(auto_fix: bool = True) -> dict[str, Any]:
    """Start-cautiously preflight and safe auto-recovery for MCU daemon, control surfaces, and OSC."""
    from .mcu_daemon import recover_connections as _recover
    return _recover(auto_fix=auto_fix)

@mcp.tool()
def transport(action: str) -> dict[str, Any]:
    """Control Logic Pro transport: 'play', 'stop', 'cycle', or 'record'."""
    return _mcu.transport(action=action)


# --- Phase 1: Bounce & Mix Analysis (2) ---

@mcp.tool()
@with_preconditions(Preconditions(transport_stopped=True, focus_main_window=True, preserve_windows=True))
def bounce_section(
    start_bar: int,
    end_bar: int,
    output_path: str | None = None,
    file_format: str = "wav",
    mode: str = "Offline",
    normalize: str = "Off",
    include_audio_tail: bool = False,
    start_beat: int = 1,
    end_beat: int = 1,
    bit_depth: str | None = None,
    sample_rate: str | None = None,
    timeout_s: float = 120.0,
    delivery_copy: bool | str = False,
    allow_solo: bool = False,
) -> dict[str, Any]:
    """Bounce a bar section of the open Logic Pro 11.2.2 project with zero keystrokes. Set delivery_copy=True (or 'auto' for >100 MB WAVs) to also write a 320 kbps AAC .m4a via afconvert."""
    return _bounce_section(
        start_bar=start_bar,
        end_bar=end_bar,
        output_path=output_path,
        file_format=file_format,
        mode=mode,
        normalize=normalize,
        include_audio_tail=include_audio_tail,
        start_beat=start_beat,
        end_beat=end_beat,
        bit_depth=bit_depth,
        sample_rate=sample_rate,
        timeout_s=timeout_s,
        delivery_copy=delivery_copy,
        allow_solo=allow_solo,
    )


@mcp.tool()
def analyze_mix(path: str, compare_to: str | None = None) -> dict[str, Any]:
    """Analyze a bounced WAV mix: BS.1770-4 LUFS, 4x true peak, crest factor, stereo image, 7-band tonal balance, generic mix diagnostics, and optional A/B diff."""
    return _analyze_mix(path=path, compare_to=compare_to)


# --- Phase 2: Full Plugin Control (6) ---

@mcp.tool()
def list_track_plugins(track_name: str) -> dict[str, Any]:
    """List all Audio FX insert plugins (slot, name, bypassed) on a Logic Pro channel strip (including Stereo Out & Auxes)."""
    return _list_track_plugins(track_name=track_name)


@mcp.tool()
def open_plugin(track_name: str, slot_or_name: str | int, controls_view: bool = True) -> dict[str, Any]:
    """Open a plugin window via Mixer AX (zero keystrokes) and optionally switch it to Controls view."""
    return _open_plugin(track_name=track_name, slot_or_name=slot_or_name, controls_view=controls_view)


@mcp.tool()
def get_plugin_params(track_name: str | None = None, slot_or_name: str | int | None = None) -> dict[str, Any]:
    """Read all live parameters (name, role, value, value_description, min/max) of a plugin in Controls view."""
    return _get_plugin_params(track_name=track_name, slot_or_name=slot_or_name)


@mcp.tool()
def set_plugin_param(
    param_name: str,
    value: str | float | bool | None = None,
    track_name: str | None = None,
    slot_or_name: str | int | None = None,
    value_display: str | float | None = None,
) -> dict[str, Any]:
    """Set a plugin parameter in Controls view via native AX (zero keystrokes) and return verified before/after readback.

    Supports raw numeric value, value_display (e.g. '3.5', '-18.2 dB', '8 kHz' for 0-10000 UAD sliders),
    and AXPopUpButton menu parameters (e.g. SSL G Bus Attack '10 ms', Pultec Low Freq '60 Hz').
    """
    return _set_plugin_param(
        param_name=param_name,
        value=value,
        track_name=track_name,
        slot_or_name=slot_or_name,
        value_display=value_display,
    )


@mcp.tool()
def toggle_plugin_bypass(track_name: str, slot_or_name: str | int, bypassed: bool | None = None) -> dict[str, Any]:
    """Set or toggle bypass on a track's Audio FX insert slot via Mixer AX (zero keystrokes)."""
    return _toggle_plugin_bypass(track_name=track_name, slot_or_name=slot_or_name, bypassed=bypassed)


@mcp.tool()
def close_plugin_windows() -> dict[str, Any]:
    """Close all open floating Logic Pro plugin windows cleanly via AXCloseButton."""
    return _close_plugin_windows()


# --- Phase 2: Multi-Tune Detection & Batch Bounce (2) ---

@mcp.tool()
def detect_tunes(
    project_path: str | None = None,
    silence_thresh_db: float = -45.0,
    min_silence_sec: float = 8.0,
    min_tune_sec: float = 45.0,
    bpm: float | None = None,
    reference_stems: list[str] | None = None,
    max_stems: int = 3,
) -> dict[str, Any]:
    """Detect distinct tunes/takes separated by silence in a Logic Pro .logicx project. reference_stems optionally names the audio files to use; otherwise picks up to max_stems non-silent files per take, preferring the longest, then the loudest, regardless of instrument."""
    return _detect_tunes(
        project_path=project_path,
        silence_thresh_db=silence_thresh_db,
        min_silence_sec=min_silence_sec,
        min_tune_sec=min_tune_sec,
        bpm=bpm,
        reference_stems=reference_stems,
        max_stems=max_stems,
    )


@mcp.tool()
def batch_bounce(
    tunes: list[dict[str, Any]],
    output_dir: str,
    format: str = "wav",
    mp3: bool = False,
    normalize: str = "off",
    include_tail: bool = False,
    analyze: bool = True,
    allow_solo: bool = False,
) -> dict[str, Any]:
    """Sequentially bounce multiple bar ranges and optionally run post-FX mix analysis + side-by-side mix comparison."""
    return _batch_bounce(
        tunes=tunes,
        output_dir=output_dir,
        format=format,
        mp3=mp3,
        normalize=normalize,
        include_tail=include_tail,
        analyze=analyze,
        allow_solo=allow_solo,
    )


# --- Phase 2: Safe Project & Template Save (1) ---

@mcp.tool()
def save_project(
    sync_template: bool = False,
    template_path: str | None = None,
) -> dict[str, Any]:
    """Save the open Logic Pro project via File > Save (zero keystrokes) and optionally rsync a template copy without Audio Files. template_path defaults to the configured default template (LOGIC_MCP_DEFAULT_TEMPLATE, ~/.config/logic-studio-mcp/config.toml, or 'Rehearsal Mix.logicx')."""
    return _save_project(sync_template=sync_template, template_path=template_path)


# --- Phase 3: Track Automation Mode & Timed Fader Rides (3) ---

@mcp.tool()
def get_automation_mode(track_name: str) -> dict[str, Any]:
    """Read live automation mode (Off, Read, Touch, Latch, Write, etc.) for any track or Aux."""
    return _get_automation_mode(track_name=track_name)


@mcp.tool()
def set_automation_mode(track_name: str, mode: str) -> dict[str, Any]:
    """Set automation mode (Off, Read, Touch, Latch, Write, Trim, Relative) via native AX (Master is read-only)."""
    return _set_automation_mode(track_name=track_name, mode=mode)


@mcp.tool()
def write_fader_ride(
    track_name: str,
    start_bar: int,
    end_bar: int,
    points: list[dict[str, float]],
    mode: str = "Touch",
    restore_mode: str = "Read",
) -> dict[str, Any]:
    """Write a smooth interpolated fader ride via MCU during playback (Master blocked; always stops & restores restore_mode)."""
    return _write_fader_ride(
        mcu=_mcu,
        track_name=track_name,
        start_bar=start_bar,
        end_bar=end_bar,
        points=points,
        mode=mode,
        restore_mode=restore_mode,
    )


# --- Phase 3: Playhead, Cycle Locators, Tracks & Regions (7) ---

@mcp.tool()
def get_playhead() -> dict[str, Any]:
    """Read live playhead bar/beat/div/tick from Logic Pro's Control Bar LCD via AX (zero keystrokes)."""
    return _get_playhead()


@mcp.tool()
def set_playhead(bar: int, beat: int = 1) -> dict[str, Any]:
    """Move playhead to exact bar & beat via Navigate > Go To > Position... (zero keystrokes)."""
    return _set_playhead(bar=bar, beat=beat)


@mcp.tool()
def set_cycle_range(start_bar: int, end_bar: int, enabled: bool = True) -> dict[str, Any]:
    """Set Cycle Left/Right locators and Cycle ON/OFF cleanly via Custom LCD AX, restoring LCD display mode."""
    return _set_cycle_range(start_bar=start_bar, end_bar=end_bar, enabled=enabled, mcu=_mcu)


@mcp.tool()
def list_tracks_and_regions() -> dict[str, Any]:
    """List all Mixer tracks (levels, mute/solo, automation mode, plugins) plus active project metadata & playhead."""
    return _list_tracks_and_regions()


@mcp.tool()
def get_region_inspector() -> dict[str, Any]:
    """Read currently selected region(s) and exposed parameters from Logic Pro's Region Inspector via AX."""
    return _get_region_inspector()


@mcp.tool()
def toggle_region_mute(muted: bool | None = None) -> dict[str, Any]:
    """Toggle or set Mute on selected region(s) via Region Inspector Mute checkbox (zero keystrokes)."""
    return _toggle_region_mute(muted=muted)


@mcp.tool()
def split_at_playhead() -> dict[str, Any]:
    """Split selected region(s) at playhead via Edit > Split > Regions at Playhead menu bar AX (zero keystrokes)."""
    return _split_at_playhead()


# --- Phase 4: Sends & Bus Routing (4) ---

@mcp.tool()
def list_track_sends(track_name: str) -> dict[str, Any]:
    """List all active send slots on a track (index, bus target, level in dB, raw value, bypassed state)."""
    return _list_track_sends(track_name=track_name)


@mcp.tool()
def set_send_level(track_name: str, send_index_or_bus: int | str, db: float) -> dict[str, Any]:
    """Set a track send level in dB via MCU Send view plus Flip faders (about 0.1 dB), verified by AX readback. Always restores MCU out of Flip/Send mode."""
    return _set_send_level(track_name=track_name, send_index_or_bus=send_index_or_bus, db=db)


@mcp.tool()
def toggle_send_bypass(track_name: str, send_index_or_bus: int | str, bypassed: bool | None = None) -> dict[str, Any]:
    """Toggle or set bypass on a track's send slot via Mixer AX (zero keystrokes) and verify readback."""
    return _toggle_send_bypass(track_name=track_name, send_index_or_bus=send_index_or_bus, bypassed=bypassed)


@mcp.tool()
def get_track_io(track_name: str, include_choices: bool = False) -> dict[str, Any]:
    """Read a track's Input, Output and channel format by opening the channel-strip Input/Output slot popup menus and reading the checked menu item (AXMenuItemMarkChar), then closing the menus with AXCancel. Logic often hides the assignment from the slot button's accessibility description, but the popup menu exposes it. Also returns the slot descriptions and, with include_choices=True, every available choice. Zero keystrokes. Not yet live-verified."""
    from .track_io import get_track_io as _get_track_io_menu
    return _get_track_io_menu(track_name=track_name, include_choices=include_choices)


@mcp.tool()
def list_track_io_options(track_name: str, which: str = "both") -> dict[str, Any]:
    """List every Input and/or Output choice (which='both'|'input'|'output') in a track's slot popup menus, with the current checked choice. Read-only, zero keystrokes. Not yet live-verified."""
    from .track_io import list_track_io_options as _f
    return _f(track_name=track_name, which=which)


# --- Phase 4: Multi-Tune Rehearsal Markers (3) ---

@mcp.tool()
def list_markers() -> dict[str, Any]:
    """List all markers in the project (index, name, bar/beat/div/tick position, length) via Marker List AX."""
    return _list_markers()


@mcp.tool()
def create_marker_at_playhead(name: str | None = None) -> dict[str, Any]:
    """Create a marker at the current playhead via Navigate > Create Marker (zero keystrokes)."""
    return _create_marker_at_playhead(name=name)


@mcp.tool()
def jump_to_marker(index_or_name: int | str) -> dict[str, Any]:
    """Jump playhead directly to a marker's exact bar/beat position by 1-based index or name."""
    return _jump_to_marker(index_or_name=index_or_name)


# --- Phase 4: Zero-Keystroke Undo / Redo (3) ---

@mcp.tool()
def get_undo_status() -> dict[str, Any]:
    """Read live Edit > Undo and Edit > Redo menu item titles and enabled states via menu bar AX."""
    return _get_undo_status()


@mcp.tool()
def undo() -> dict[str, Any]:
    """Trigger Edit > Undo via menu bar AX (zero keystrokes) and return what was undone + updated stack."""
    return _undo()


@mcp.tool()
def redo() -> dict[str, Any]:
    """Trigger Edit > Redo via menu bar AX (zero keystrokes) and return what was redone + updated stack."""
    return _redo()



# --- Phase 7: Track Appearance, Rename, Multi-Send Slots, Send Position & Send Rides ---

@mcp.tool()
def list_track_colors() -> dict[str, Any]:
    """List named track colors and the Logic track Color palette grid layout (4 rows x 24 columns)."""
    return _list_track_colors()


@mcp.tool()
def set_track_color(track_name: str, color: str, row: int | None = None, col: int | None = None) -> dict[str, Any]:
    """Set a track color via Track > Assign Track Color and a mouse click on the AX-located swatch; closes the Color window."""
    return _set_track_color(track_name, color, row=row, col=col)


@mcp.tool()
def list_track_icons(category: str | None = None) -> dict[str, Any]:
    """Open the Track > Assign Track Icon popover, list categories and icon names, then close it."""
    return _list_track_icons(category=category)


@mcp.tool()
def set_track_icon(track_name: str, icon: str, category: str | None = None) -> dict[str, Any]:
    """Set a track icon via Track > Assign Track Icon (category AXSelected + double mouse click on the icon cell)."""
    return _set_track_icon(track_name, icon, category=category)


@mcp.tool()
def read_track_appearance(track_name: str) -> dict[str, Any]:
    """Read a track header color-bar and icon colors from a screenshot (verification helper)."""
    return _read_track_appearance(track_name)


@mcp.tool()
def set_send_position(track_name: str, slot: int, position: str) -> dict[str, Any]:
    """Set a send slot (1..8) position to pre_fader, post_fader, or post_pan via the Inspector send menu; verified by checkmark."""
    return _set_send_position(track_name, slot, position)


@mcp.tool()
def get_send_position(track_name: str, slot: int = 1) -> dict[str, Any]:
    """Read a send slot position (pre_fader / post_fader / post_pan) from its Inspector send menu checkmark."""
    return _get_send_position(track_name, slot)


@mcp.tool()
def write_send_ride(
    track_name: str,
    slot: int,
    points: list[dict[str, float]],
    start_bar: int | None = None,
    restore_read: bool = True,
) -> dict[str, Any]:
    """Write a timed send-level automation ride via MCU Send + Flip + fader touch during playback; restores Read and Pan view. Undo afterwards if unwanted."""
    return _write_send_ride(track_name, slot, points, start_bar=start_bar, restore_read=restore_read)


# --- Phase 8/9 offline analysis: phase, mono, reference A/B, UAD DSP inventory ---

@mcp.tool()
def check_phase_alignment(
    file_a: str,
    file_b: str,
    max_delay_ms: float = 25.0,
    start_sec: float | None = None,
    end_sec: float | None = None,
    lowpass_hz: float | None = None,
) -> dict[str, Any]:
    """Check polarity and time alignment between two audio files via cross-correlation (offline)."""
    return _check_phase_alignment(file_a, file_b, max_delay_ms=max_delay_ms, start_sec=start_sec, end_sec=end_sec, lowpass_hz=lowpass_hz)


@mcp.tool()
def mono_check(audio_path: str, start_sec: float | None = None, end_sec: float | None = None) -> dict[str, Any]:
    """Analyze mono compatibility of a stereo file across 7 bands (offline)."""
    return _mono_check(audio_path, start_sec=start_sec, end_sec=end_sec)


@mcp.tool()
def ab_reference(
    mix_path: str,
    reference_path: str,
    match_lufs: bool = True,
    mix_start_sec: float | None = None,
    mix_end_sec: float | None = None,
    ref_start_sec: float | None = None,
    ref_end_sec: float | None = None,
) -> dict[str, Any]:
    """Compare a mix bounce against a reference track, optionally LUFS-matched (offline)."""
    return _ab_reference(mix_path, reference_path, match_lufs=match_lufs, mix_start_sec=mix_start_sec, mix_end_sec=mix_end_sec, ref_start_sec=ref_start_sec, ref_end_sec=ref_end_sec)


@mcp.tool()
def list_uad_dsp_usage(
    tracks_plugins: dict[str, Any] | None = None,
    sharc_cores: int = 6,
    master_tracks: list[str] | None = None,
    stereo_tracks: list[str] | None = None,
) -> dict[str, Any]:
    """Estimate UAD-2 DSP load per track. Pass tracks_plugins ({track: [plugins]}), or omit it to scan every track live via list_track_plugins."""
    scanned = None
    if tracks_plugins is None:
        tracks_plugins = {}
        scanned = []
        try:
            names = [n for n in _appearance_header_names()]
        except Exception:
            names = []
        for n in names:
            try:
                tracks_plugins[n] = _list_track_plugins(n)
                scanned.append(n)
            except Exception as exc:
                tracks_plugins[n] = {"error": str(exc)}
    out = _analyze_uad_dsp_inventory(tracks_plugins, sharc_cores=sharc_cores, master_tracks=master_tracks, stereo_tracks=stereo_tracks)
    if scanned is not None and isinstance(out, dict):
        out["live_scanned_tracks"] = scanned
    return out


@mcp.tool()
def suggest_native_swap(
    plugin_name: str,
    track_name: str | None = None,
    is_master_bus: bool = False,
    is_stereo: bool | None = None,
) -> dict[str, Any]:
    """Suggest whether a UAD-2 DSP plug-in should move to Logic stock or UADx Native."""
    return _suggest_native_swap(plugin_name, track_name=track_name, is_master_bus=is_master_bus, is_stereo=is_stereo)


# --- Phase 9: read-only Apollo / UA Mixer Engine telemetry ---

@mcp.tool()
def get_apollo_status() -> dict[str, Any]:
    """Read-only snapshot of UA Mixer Engine and connected Apollo interfaces (SHARC DSP load, clock, sample rate)."""
    return _get_apollo_status()


@mcp.tool()
def get_apollo_monitor_state(device: int = 0) -> dict[str, Any]:
    """Read-only Apollo control-room monitor state (level, mono, dim, mute)."""
    return _get_apollo_monitor_state(device=device)





@mcp.tool()
def add_track_send(track_name: str, bus: str, db: float | None = None, slot: int | None = None) -> dict[str, Any]:
    """Add a bus send on a track (slot 1..8, default next free slot) via the Inspector send-slot menu, zero keystrokes."""
    return _add_track_send(track_name=track_name, bus=bus, db=db, slot=slot)


@mcp.tool()
def remove_track_send(track_name: str, send_index_or_bus: int | str = 1) -> dict[str, Any]:
    """Remove a track send by confirming MCU destination '--' with V-Pot push."""
    return _remove_track_send(track_name=track_name, send_index_or_bus=send_index_or_bus)


@mcp.tool()
def insert_plugin(
    track_name: str,
    plugin_name: str,
    slot: int | None = None,
    channel_format: str | None = None,
) -> dict[str, Any]:
    """Insert an Audio FX plugin (including vendor submenu paths like 'Audio Units > Universal Audio > UAD Pultec EQP-1A > Mono') with robust AX menu opening, Inspector fallback, and plugin-count verification (zero keystrokes; rejects Master)."""
    return _insert_plugin(track_name=track_name, plugin_name=plugin_name, slot=slot, channel_format=channel_format)


@mcp.tool()
def remove_plugin(track_name: str, slot_or_name: str | int) -> dict[str, Any]:
    """Remove a plugin by confirming no-plugin on its MCU insert slot, verified by Inspector AX."""
    return _remove_plugin(track_name=track_name, slot_or_name=slot_or_name)


@mcp.tool()
def set_track_output(track_name: str, path: str | list[str] | None = None, confirm: bool = True, output: str | None = None) -> dict[str, Any]:
    """Set a track output by choosing it in the Output slot popup menu (e.g. 'Stereo Output', 'Bus > Bus 12', 'Output 3-4', 'No Output'), zero keystrokes. confirm=False returns a dry-run plan. Verifies by reopening the menu and reading the checked item. Rejects Master. Not yet live-verified."""
    from .track_io import set_track_output as _f
    return _f(track_name=track_name, path=path, confirm=confirm, output=output)


@mcp.tool()
def set_track_input(track_name: str, path: str | list[str] | None = None, confirm: bool = True, input_source: str | None = None) -> dict[str, Any]:
    """Set a track input by choosing it in the Input slot popup menu (e.g. 'Input 3', 'Input 3-4', 'Bus > Bus 5'), zero keystrokes. confirm=False returns a dry-run plan. Verifies by reopening the menu and reading the checked item. Rejects Master. Not yet live-verified."""
    from .track_io import set_track_input as _f
    return _f(track_name=track_name, path=path, confirm=confirm, input_source=input_source)


@mcp.tool()
def set_track_output_mcu(track_name: str, output: str) -> dict[str, Any]:
    """Legacy: set a track output via MCU Track shortcut and V-Pot push, verified by Inspector AX. Prefer set_track_output."""
    return _set_track_output(track_name=track_name, output=output)


@mcp.tool()
def set_track_input_mcu(track_name: str, input_source: str) -> dict[str, Any]:
    """Legacy: set a track input via MCU Track shortcut and V-Pot push, verified by Inspector AX. Prefer set_track_input."""
    return _set_track_input(track_name=track_name, input_source=input_source)


@mcp.tool()
def set_send_destination(track_name: str, slot: int, bus: str | int, confirm: bool = False) -> dict[str, Any]:
    """Change the bus an existing send slot (1..8) points to, via the Inspector send-slot popup menu. Dry run unless confirm=True. Verifies the slot's bus afterwards. Rejects Master. Not yet live-verified."""
    from .track_io import set_send_destination as _f
    return _f(track_name=track_name, slot=slot, bus=bus, confirm=confirm)


@mcp.tool()
def import_audio_file(path: str, track_name: str | None = None, bar: int | None = None, beat: int = 1, confirm: bool = False, sample_rate_mismatch: str = "ask") -> dict[str, Any]:
    """Import an audio file onto a track (optionally selecting track_name and moving the playhead to bar/beat first) via File > Import > Audio File... and the open panel. Dry run unless confirm=True. Never chooses 'Convert File' on sample rate mismatch unless sample_rate_mismatch='convert'."""
    from .file_ops import import_audio_file as _f
    return _f(path=path, track_name=track_name, bar=bar, beat=beat, confirm=confirm, sample_rate_mismatch=sample_rate_mismatch)


@mcp.tool()
def import_audio_files(paths: list[str], bar: int | None = None, beat: int = 1, track_name: str | None = None, confirm: bool = False, sample_rate_mismatch: str = "ask") -> dict[str, Any]:
    """Import several audio files at one bar position in one step. Warns on split-stereo pairs and when 'Copy audio files into project' is off."""
    from .file_ops import import_audio_files as _f
    return _f(paths=paths, bar=bar, beat=beat, track_name=track_name, confirm=confirm, sample_rate_mismatch=sample_rate_mismatch)


@mcp.tool()
def export_all_tracks(output_dir: str, start_bar: int | None = None, end_bar: int | None = None, start_beat: int = 1, end_beat: int = 1, confirm: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Export every track as an audio file via File > Export > All Tracks as Audio Files..., optionally limiting to a bar range (cycle range + 'Export Cycle Range Only'). Dry run unless confirm=True. Refuses a folder that already has audio files unless overwrite=True (then backs them up). Verifies new files appeared. Not yet live-verified."""
    from .file_ops import export_all_tracks as _f
    return _f(output_dir=output_dir, start_bar=start_bar, end_bar=end_bar, start_beat=start_beat, end_beat=end_beat, confirm=confirm, overwrite=overwrite)


@mcp.tool()
def list_channel_strip_settings(track_name: str) -> dict[str, Any]:
    """List the channel strip Setting menu for a track (commands and saved settings). Read-only. Not yet live-verified."""
    from .file_ops import list_channel_strip_settings as _f
    return _f(track_name=track_name)


@mcp.tool()
def load_channel_strip_setting(track_name: str, setting: str | list[str], confirm: bool = False) -> dict[str, Any]:
    """Load a saved Channel Strip Setting by its path in the strip's Setting menu. Dry run unless confirm=True. Reads the insert chain before and after. Rejects Master. Not yet live-verified."""
    from .file_ops import load_channel_strip_setting as _f
    return _f(track_name=track_name, setting=setting, confirm=confirm)


@mcp.tool()
def save_channel_strip_setting(track_name: str, name: str, confirm: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Save a track's channel strip as a Channel Strip Setting named `name` (Setting menu > Save Channel Strip Setting As...). Dry run unless confirm=True. An existing setting is only replaced with overwrite=True. Verifies the setting appears in the menu. Not yet live-verified."""
    from .file_ops import save_channel_strip_setting as _f
    return _f(track_name=track_name, name=name, confirm=confirm, overwrite=overwrite)


@mcp.tool()
def list_undo_history(close: bool = True) -> dict[str, Any]:
    """Open Edit > Undo History, read the listed undo steps, and close the window. Read-only. Not yet live-verified."""
    from .file_ops import list_undo_history as _f
    return _f(close=close)


@mcp.tool()
def rename_track(track_name: str, new_name: str) -> dict[str, Any]:
    """Rename a track with zero keystrokes: Track > Rename Track, set the focused name field AXValue, then AXConfirm."""
    return _rename_track(track_name=track_name, new_name=new_name)


from .polarity import set_polarity as _set_polarity, toggle_mono_out as _toggle_mono_out
from .regions import (
    set_region_gain as _set_region_gain,
    set_region_fades as _set_region_fades,
    set_region_delay as _set_region_delay,
)


@mcp.tool()
def set_region_gain(gain_db: float, track: str | None = None, region_index: int | None = None) -> dict[str, Any]:
    """Set Region Inspector Gain (-30.0..+30.0 dB) on one region (optionally select track + 0-based region_index first), zero keystrokes, verified by read-back."""
    return _set_region_gain(gain_db=gain_db, track=track, region_index=region_index)


@mcp.tool()
def set_region_fades(
    fade_in_ms: int | None = None,
    fade_out_ms: int | None = None,
    fade_out_type: str | None = None,
    fade_in_curve: int | None = None,
    fade_out_curve: int | None = None,
    track: str | None = None,
    region_index: int | None = None,
) -> dict[str, Any]:
    """Set Region Inspector Fade In/Out (ms), curves (-99..99), and fade-out mode/type ('Fade Out', 'Slow Down', 'Out', 'X', 'EqP', 'X S'), zero keystrokes, verified."""
    return _set_region_fades(
        fade_in_ms=fade_in_ms,
        fade_out_ms=fade_out_ms,
        fade_out_type=fade_out_type,
        fade_in_curve=fade_in_curve,
        fade_out_curve=fade_out_curve,
        track=track,
        region_index=region_index,
    )


@mcp.tool()
def set_region_delay(delay_value: str | float, track: str | None = None, region_index: int | None = None) -> dict[str, Any]:
    """Set Region Inspector Delay in ticks (e.g. -50, '+120 ticks'), zero keystrokes, verified by read-back."""
    return _set_region_delay(delay_value=delay_value, track=track, region_index=region_index)


@mcp.tool()
def set_polarity(track: str, inverted: bool, channel: str = "both", remove_if_neutral: bool = False) -> dict[str, Any]:
    """Invert/restore track polarity using the stock Gain plugin phase controls (channel: both/left/right). Master rejected."""
    return _set_polarity(track=track, inverted=inverted, channel=channel, remove_if_neutral=remove_if_neutral)


@mcp.tool()
def toggle_mono_out(enabled: bool, remove_when_off: bool = False) -> dict[str, Any]:
    """Mono-check the mix: stock Gain on Stereo Out with 'Make Mono' on/off (never Master)."""
    return _toggle_mono_out(enabled=enabled, remove_when_off=remove_when_off)


# --- Phase 10: Track & Mixer Architecture (7) ---

@mcp.tool()
def set_channel_format(track: str, channel_format: str) -> dict[str, Any]:
    """Switch a track's channel format ('Mono', 'Stereo', 'Left', 'Right', 'Surround') via AX, zero keystrokes, verified. Master rejected."""
    return _set_channel_format(track=track, channel_format=channel_format)


@mcp.tool()
def set_track_group(track: str, group: str | int | None) -> dict[str, Any]:
    """Assign a track to a Mixer Group (1..32 or name) or clear group (None/0/'off') via AX, zero keystrokes, verified. Master rejected."""
    return _set_track_group(track=track, group=group)


@mcp.tool()
def create_audio_track(name: str | None = None, channel_format: str | None = None) -> dict[str, Any]:
    """Create a new audio track via Track > New Audio Track (zero dialog, zero keystrokes), with optional rename and channel format."""
    return _create_audio_track(name=name, channel_format=channel_format)


@mcp.tool()
def delete_track(track: str, force: bool = False) -> dict[str, Any]:
    """Delete an arrange track or Mixer-only Aux strip. Rejects Master and Stereo Out; refuses tracks with regions unless force=True."""
    return _delete_track(track=track, force=force)


@mcp.tool()
def create_track_stack(
    tracks: list[str],
    stack_type: str = "summing",
    name: str | None = None,
) -> dict[str, Any]:
    """Create a Summing or Folder Track Stack from >=2 tracks using zero-keystroke AX multi-track selection."""
    return _create_track_stack(tracks=tracks, stack_type=stack_type, name=name)


@mcp.tool()
def flatten_track_stack(stack_track: str) -> dict[str, Any]:
    """Flatten an existing Track Stack via Track > Flatten Stack (zero keystrokes)."""
    return _flatten_track_stack(stack_track=stack_track)


@mcp.tool()
def create_aux_track(
    bus: int | str,
    name: str | None = None,
    output: str | None = None,
) -> dict[str, Any]:
    """Create a new Auxiliary channel strip in the Mixer, assign its Bus input, and optionally set output & zero-keystroke rename."""
    return _create_aux_track(bus=bus, name=name, output=output)



# --- Phase 11: Advanced Mix Tools (6) ---

@mcp.tool()
def set_plugin_sidechain(track: str, slot_or_name: str | int, source: str) -> dict[str, Any]:
    """Route a plugin's Side Chain source (e.g. 'None'/'Internal', 'Bus 3', 'Track 1', 'Audio > Track 1') via AX, zero keystrokes. Master rejected."""
    return _set_plugin_sidechain(track=track, slot_or_name=slot_or_name, source=source)


@mcp.tool()
def copy_channel_strip_setting(from_track: str, to_track: str) -> dict[str, Any]:
    """Copy Channel Strip Setting from from_track to to_track via AX 'setting' menu (zero keystrokes). Rejects Master and Stereo Out destination."""
    return _copy_channel_strip_setting(from_track=from_track, to_track=to_track)


@mcp.tool()
def set_track_power(track: str, enabled: bool, restore_header_config: bool = False) -> dict[str, Any]:
    """Toggle Track Power (On/Off) on the Arrange Track Header via AX (zero keystrokes). Rejects Master and Stereo Out."""
    return _set_track_power(track=track, enabled=enabled, restore_header_config=restore_header_config)


@mcp.tool()
def set_track_freeze(track: str, frozen: bool, restore_header_config: bool = False) -> dict[str, Any]:
    """Toggle Track Freeze on the Arrange Track Header via AX (zero keystrokes). Rejects Master and Stereo Out."""
    return _set_track_freeze(track=track, frozen=frozen, restore_header_config=restore_header_config)


@mcp.tool()
def write_plugin_param_ride(
    track: str,
    slot_or_name: str | int,
    param_name: str,
    start_bar: int,
    end_bar: int,
    start_value: float,
    end_value: float,
    steps: int = 24,
) -> dict[str, Any]:
    """Write a smooth Latch-mode plugin parameter automation ride in Controls view during playback (zero keystrokes). Master rejected."""
    return _write_plugin_param_ride(
        track=track,
        slot_or_name=slot_or_name,
        param_name=param_name,
        start_bar=start_bar,
        end_bar=end_bar,
        start_value=start_value,
        end_value=end_value,
        steps=steps,
    )


@mcp.tool()
def reorder_plugin(track: str, from_slot: int, to_slot: int, allow_reinsert: bool = False) -> dict[str, Any]:
    """Move an Audio FX plugin to another insert slot with a held Mixer drag (1-based slots). Master rejected.

    Remove-and-reinsert runs only when allow_reinsert=True and the drag did not produce the requested order.
    """
    return _reorder_plugin(track=track, from_slot=from_slot, to_slot=to_slot, allow_reinsert=allow_reinsert)



@mcp.tool()
def get_open_project(timeout_s: float = 3.0) -> dict[str, Any]:
    """Safely query the currently open Logic Pro project via AX with a hard timeout (never hangs, never uses osascript)."""
    return _get_open_project(timeout_s=timeout_s)


@mcp.tool()
def close_project_without_saving(timeout_s: float = 10.0) -> dict[str, Any]:
    """Close the currently open Logic Pro project via File > Close Project and click 'Don't Save' via AX (zero keystrokes)."""
    return _close_project_without_saving(timeout_s=timeout_s)


@mcp.tool()
def open_project(
    project_path: str,
    close_current_without_saving: bool = False,
    timeout_s: float = 25.0,
    autosave_choice: str = "auto-saved",
    missing_audio: str = "skip_all",
) -> dict[str, Any]:
    """Open a .logicx project bundle in Logic Pro, optionally closing the current project without saving first.

    autosave_choice: "auto-saved" (default, keeps unsaved work) or "saved".
    missing_audio: "skip_all" (default, leaves missing files missing) or "skip".
    Unknown dialogs fail promptly with the dialog text and buttons.
    """
    return _open_project(
        project_path=project_path,
        close_current_without_saving=close_current_without_saving,
        timeout_s=timeout_s,
        autosave_choice=autosave_choice,
        missing_audio=missing_audio,
    )


@mcp.tool()
def track_mapping(
    project_path: str | None = None,
    reference_track: str | None = None,
    bpm: float | None = None,
    active_thresh_db: float = -36.0,
    min_active_sec: float = 8.0,
    drum_low_margin_db: float | None = None,
    create_markers: bool = False,
    level_margin_db: float = 12.0,
    level_margins: dict[str, float] | None = None,
    absent_thresh_db: float = -42.0,
    analysis_groups: list[str] | None = None,
) -> dict[str, Any]:
    """Map takes in a multitrack Logic Pro session and report the level of every instrument group.

    Take boundaries come from one reference track (chosen by the caller, or the track with the
    most regions), falling back to recorded WAV files. For each take, the tool combines all
    present instrument groups (or the groups listed in analysis_groups) into one loudness
    envelope and finds the active playing span: the stretch where that envelope stays above
    active_thresh_db (default -36 dBFS) for at least min_active_sec (default 8 s). Quiet
    count-ins, short tuning bursts and dead air at either end are left out.

    Over that same span it measures the average RMS level of each group (drums, bass, guitars,
    keys, vocals, other), using the loudest recorded file in each group. Each group is:
    - "absent": below absent_thresh_db (default -42 dBFS), i.e. silence or mostly bleed.
    - "low": level_margin_db (default 12 dB) or more below the loudest other present group.
      level_margins sets a different margin per group, e.g. {"bass": 8}.
    - "ok": neither of the above.
    This shows before mixing which takes need an instrument pushed up or rebuilt from other mics.

    Each take returns levels {group: {rms_db, gap_db, status}}, where gap_db is how many dB the
    group is below the loudest group, plus low_groups, absent_groups and nearby markers.
    drum_low_margin_db is a deprecated alias for the drums margin (level_margins["drums"] wins
    if both are set). drum_low is kept for compatibility and is true when drums are low or absent.
    create_markers=True also creates markers at the active starts; by default it is read-only."""
    return _track_mapping(
        project_path=project_path,
        reference_track=reference_track,
        bpm=bpm,
        active_thresh_db=active_thresh_db,
        min_active_sec=min_active_sec,
        drum_low_margin_db=drum_low_margin_db,
        create_markers=create_markers,
        level_margin_db=level_margin_db,
        level_margins=level_margins,
        absent_thresh_db=absent_thresh_db,
        analysis_groups=analysis_groups,
    )


# --- Templates, session organization, marker management (not yet live-verified) ---

@mcp.tool()
def create_template_from_project(
    template_name: str,
    source_project_path: str | None = None,
    confirm: bool = False,
    overwrite: bool = False,
    reopen_source: bool = True,
    allow_unsaved_changes: bool = False,
) -> dict[str, Any]:
    """Turn a mixed project into a Logic Project Template with all regions removed, working on a copy so the source is never modified or saved. confirm=False returns a dry-run plan. Not yet live-verified."""
    from .templates import create_template_from_project as _f

    return _f(
        template_name=template_name,
        source_project_path=source_project_path,
        confirm=confirm,
        overwrite=overwrite,
        reopen_source=reopen_source,
        allow_unsaved_changes=allow_unsaved_changes,
    )


@mcp.tool()
def organize_session(
    confirm: bool = False,
    color_mode: str = "respect",
    apply_icons: bool = True,
    apply_stacks: bool = True,
    apply_plugins: bool = True,
    stack_groups: list[str] | None = None,
) -> dict[str, Any]:
    """Classify tracks (drums/bass/guitars/keys/vocals/fx/other) and plan or apply calm per-group colors (never red), icons, summing stacks for each group with two or more tracks, and starter plugin chains. stack_groups optionally limits which groups are stacked; by default every classified instrument group is stacked. color_mode: 'respect' (default, keep good existing colors), 'fill_missing', or 'recolor_all'. confirm=False returns the plan. Not yet live-verified."""
    from .organize import organize_session as _f

    return _f(confirm=confirm, color_mode=color_mode, apply_icons=apply_icons, apply_stacks=apply_stacks, apply_plugins=apply_plugins, stack_groups=stack_groups)


@mcp.tool()
def mix_to_template(
    template_name: str,
    confirm_organize: bool = False,
    confirm_template: bool = False,
    color_mode: str = "respect",
    source_project_path: str | None = None,
    overwrite: bool = False,
    stack_groups: list[str] | None = None,
    allow_unsaved_changes: bool = False,
) -> dict[str, Any]:
    """Workflow helper: organize_session -> (mix the session) -> create_template_from_project. Returns plans unless confirm_organize / confirm_template are True; the template is only saved with confirm_template=True. Not yet live-verified."""
    from .organize import mix_to_template as _f

    return _f(
        template_name=template_name,
        confirm_organize=confirm_organize,
        confirm_template=confirm_template,
        color_mode=color_mode,
        source_project_path=source_project_path,
        overwrite=overwrite,
        stack_groups=stack_groups,
        allow_unsaved_changes=allow_unsaved_changes,
    )


@mcp.tool()
def create_marker(bar: int, beat: int = 1, name: str | None = None, length_bars: int | None = None) -> dict[str, Any]:
    """Create a marker at an explicit bar/beat (moves the playhead, Navigate > Create Marker, then renames/resizes). Not yet live-verified."""
    from .marker_edit import create_marker as _f

    return _f(bar=bar, beat=beat, name=name, length_bars=length_bars)


@mcp.tool()
def rename_marker(index_or_name: int | str | None, new_name: str, bar: int | None = None,
                  beat: int = 1) -> dict[str, Any]:
    """Rename a marker via the Marker List, by bar (and beat), or by 1-based index or name. Moves the playhead to that marker, edits only if the editor shows its current name, restores the playhead, and verifies by bar."""
    from .marker_edit import rename_marker as _f

    return _f(index_or_name=index_or_name, new_name=new_name, bar=bar, beat=beat)


@mcp.tool()
def edit_marker(
    index_or_name: int | str,
    new_bar: int | None = None,
    new_beat: int | None = None,
    new_length: int | None = None,
    new_name: str | None = None,
) -> dict[str, Any]:
    """Move (new_bar/new_beat), resize (new_length in bars) and/or rename a marker. Not yet live-verified."""
    from .marker_edit import edit_marker as _f

    return _f(index_or_name=index_or_name, new_bar=new_bar, new_beat=new_beat, new_length=new_length, new_name=new_name)


@mcp.tool()
def delete_marker(index_or_name: int | str) -> dict[str, Any]:
    """Delete one marker by 1-based index or name. Not yet live-verified."""
    from .marker_edit import delete_marker as _f

    return _f(index_or_name=index_or_name)


@mcp.tool()
def delete_markers(
    indices_or_names: list[int | str] | None = None,
    start_bar: int | None = None,
    end_bar: int | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Bulk-delete markers by indices/names and/or inclusive bar range. confirm=False returns the plan only. Not yet live-verified."""
    from .marker_edit import delete_markers as _f

    return _f(indices_or_names=indices_or_names, start_bar=start_bar, end_bar=end_bar, confirm=confirm)


@mcp.tool()
def create_markers_from_map(items: list[dict[str, Any]], confirm: bool = True) -> dict[str, Any]:
    """Bulk-create markers from [{'bar': int, 'beat': int?, 'name': str?}], e.g. from track_mapping takes. Skips bars that already have a marker. confirm=False returns the plan. Not yet live-verified."""
    from .marker_edit import create_markers_from_map as _f

    return _f(items=items, confirm=confirm)


# --- take extraction tools ---
@mcp.tool()
def extract_take_audio(
    start_bar: int,
    end_bar: int,
    output_dir: str,
    source_project_path: str | None = None,
    pre_roll_bars: int = 1,
    post_roll_bars: int = 1,
    tracks: list[str] | None = None,
    method: str = "auto",
    exported_dir: str | None = None,
    exported_start_bar: int = 1,
    bpm: float | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Write one WAV per track for a take's bar range plus pre/post-roll (phase 1 of extract_take_to_new_project).

    start_bar is inclusive, end_bar is exclusive (cycle end). All outputs start at the same sample, have the
    same length, and keep the source sample rate, bit depth and channel count. method: auto | files | slice |
    export. auto uses exported_dir when given, else slices the source files when each track has exactly one
    file starting at bar 1, else plans Logic's export of the cycle range (export_all_tracks), which drives the
    open project. Reports per-track RMS, silence and an alignment check. Dry run unless confirm=True.
    Not yet live-verified.
    """
    from .extract_take import extract_take_audio as _f

    return _f(start_bar=start_bar, end_bar=end_bar, output_dir=output_dir, source_project_path=source_project_path,
              pre_roll_bars=pre_roll_bars, post_roll_bars=post_roll_bars, tracks=tracks, method=method,
              exported_dir=exported_dir, exported_start_bar=exported_start_bar, bpm=bpm, confirm=confirm)


@mcp.tool()
def extract_take_to_new_project(
    start_bar: int,
    end_bar: int,
    new_project_path: str,
    template: str | None = None,
    pre_roll_bars: int = 1,
    post_roll_bars: int = 1,
    source_project_path: str | None = None,
    tracks: list[str] | None = None,
    keep_inputs: bool = True,
    confirm: bool = False,
    method: str = "auto",
    exported_dir: str | None = None,
    exported_start_bar: int = 1,
    bpm: float | None = None,
    name_map: dict[str, str] | None = None,
    target_track_names: list[str] | None = None,
    save_new: bool = False,
    allow_closing_dirty: bool = False,
) -> dict[str, Any]:
    """Move one take (bar range plus pre/post-roll) into a new project made from a copy of a template.

    Copies the template (default from local config) to new_project_path, never modifying the template;
    writes the per-track WAVs into the new project's Media/Extracted Take folder; opens the new project;
    imports each WAV at bar 1 onto the matching track (alias table, exact, compact, fuzzy; creates a track
    only if nothing matches); records inputs with get_track_io before and after and restores any that
    changed when keep_inputs=True. The source project is never saved; it is closed without saving only if
    it has no unsaved changes or allow_closing_dirty=True. Saves the new project only if save_new=True.
    Dry run unless confirm=True. Not yet live-verified.
    """
    from .extract_take import extract_take_to_new_project as _f

    return _f(start_bar=start_bar, end_bar=end_bar, new_project_path=new_project_path, template=template,
              pre_roll_bars=pre_roll_bars, post_roll_bars=post_roll_bars, source_project_path=source_project_path,
              tracks=tracks, keep_inputs=keep_inputs, confirm=confirm, method=method, exported_dir=exported_dir,
              exported_start_bar=exported_start_bar, bpm=bpm, name_map=name_map,
              target_track_names=target_track_names, save_new=save_new, allow_closing_dirty=allow_closing_dirty)
# --- end take extraction tools ---

# --- tracks & project-file tools ---
# Track management and project file operations. All not yet live-verified.

@mcp.tool()
def select_tracks(tracks: list[str] | str) -> dict[str, Any]:
    """Select one or more arrange tracks by name and verify the selection. Not yet live-verified."""
    from .tracks_mgmt import select_tracks as _f

    return _f(tracks)


@mcp.tool()
def duplicate_track(track: str, mode: str = "settings", new_name: str | None = None, confirm: bool = False) -> dict[str, Any]:
    """Duplicate a track directly below itself. mode: 'settings' (empty copy with the same settings, Track > Other > New Track with Duplicate Settings), 'settings_and_content' (also copies regions) or 'same_instrument' (same channel strip). Optionally rename the copy. confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import duplicate_track as _f

    return _f(track, mode=mode, new_name=new_name, confirm=confirm)


@mcp.tool()
def delete_tracks(tracks: list[str] | str, confirm: bool = False, force: bool = False) -> dict[str, Any]:
    """Delete one or more tracks. confirm=False returns the plan only. Tracks containing regions are refused unless force=True. Master and Stereo Out are rejected. Not yet live-verified."""
    from .tracks_mgmt import delete_tracks as _f

    return _f(tracks, confirm=confirm, force=force)


@mcp.tool()
def move_track(track: str, to_index: int | None = None, before: str | None = None, after: str | None = None, confirm: bool = False) -> dict[str, Any]:
    """Reorder a track by dragging its header. Give exactly one of to_index (1-based position in the final order), before or after (another track name). confirm=False returns the plan with the expected order. Not yet live-verified."""
    from .tracks_mgmt import move_track as _f

    return _f(track, to_index=to_index, before=before, after=after, confirm=confirm)


@mcp.tool()
def set_track_hidden(tracks: list[str] | str, hidden: bool = True, confirm: bool = False) -> dict[str, Any]:
    """Hide or unhide tracks and read back the track headers. Hides with Track > Hide Selected Track(s), or falls back to the track header shortcut menu or Hide buttons. Unhides by turning off each track Hide button in Hide View. confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import set_track_hidden as _f

    return _f(tracks, hidden=hidden, confirm=confirm)


@mcp.tool()
def list_hidden_tracks() -> dict[str, Any]:
    """List hidden tracks, briefly toggling Hide View and restoring it. Not yet live-verified."""
    from .tracks_mgmt import list_hidden_tracks as _f

    return _f()


@mcp.tool()
def set_record_enable(track: str, enabled: bool, confirm: bool = False) -> dict[str, Any]:
    """Turn a track's Record Enable button on or off and read it back. confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import set_record_enable as _f

    return _f(track, enabled, confirm=confirm)


@mcp.tool()
def set_input_monitoring(track: str, enabled: bool, confirm: bool = False) -> dict[str, Any]:
    """Turn a track's Input Monitoring button on or off and read it back. confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import set_input_monitoring as _f

    return _f(track, enabled, confirm=confirm)


@mcp.tool()
def create_tracks(track_type: str, count: int = 1, channel_format: str | None = None, input: str | int | None = None, output: str | None = None, names: list[str] | None = None, bus: int | str | None = None, ascending_inputs: bool = False, confirm: bool = False) -> dict[str, Any]:
    """Create tracks of type 'audio', 'software_instrument' or 'external_midi' via the New Tracks dialog, or 'aux'/'bus' channel strips via the Mixer. Options: count, channel_format, input, output, names (one per new track), bus, ascending_inputs. confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import create_tracks as _f

    return _f(track_type, count=count, channel_format=channel_format, input=input, output=output, names=names, bus=bus, ascending_inputs=ascending_inputs, confirm=confirm)


@mcp.tool()
def create_stack(tracks: list[str], stack_type: str = "summing", name: str | None = None, confirm: bool = False) -> dict[str, Any]:
    """Create a 'summing' or 'folder' track stack from the given tracks, optionally named. confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import create_stack as _f

    return _f(tracks, stack_type=stack_type, name=name, confirm=confirm)


@mcp.tool()
def flatten_stack(stack_track: str, confirm: bool = False) -> dict[str, Any]:
    """Flatten (unpack) a track stack so its subtracks become normal tracks (Track > Flatten Stack). confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import flatten_stack as _f

    return _f(stack_track, confirm=confirm)


@mcp.tool()
def set_stack_collapsed(stack_track: str, collapsed: bool = True, confirm: bool = False) -> dict[str, Any]:
    """Collapse or expand a track stack's subtracks. confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import set_stack_collapsed as _f

    return _f(stack_track, collapsed=collapsed, confirm=confirm)


@mcp.tool()
def get_track_group(track: str) -> dict[str, Any]:
    """Read the Mixer group assigned to a track. Read-only. Not yet live-verified."""
    from .tracks_mgmt import get_track_group as _f

    return _f(track)


@mcp.tool()
def assign_tracks_to_group(tracks: list[str] | str, group: str | int | None, confirm: bool = False) -> dict[str, Any]:
    """Assign several tracks to a Mixer group (1..32) or clear it (None/0/'off'). confirm=False returns the plan only. Not yet live-verified."""
    from .tracks_mgmt import assign_tracks_to_group as _f

    return _f(tracks, group, confirm=confirm)


@mcp.tool()
def new_empty_project(confirm: bool = False, close_current_without_saving: bool = False) -> dict[str, Any]:
    """Create a new empty project (File > New, then Create). confirm=False returns the plan only. An open project is closed only with close_current_without_saving=True. Not yet live-verified."""
    from .project_files import new_empty_project as _f

    return _f(confirm=confirm, close_current_without_saving=close_current_without_saving)


@mcp.tool()
def new_from_template(template: str, destination_path: str | None = None, confirm: bool = False, close_current_without_saving: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Create a new project from a template (name or path). With destination_path the template is copied there and the copy opened; otherwise File > New from Template is used. The template is never modified. confirm=False returns the plan only. Not yet live-verified."""
    from .project_files import new_from_template as _f

    return _f(template, destination_path=destination_path, confirm=confirm, close_current_without_saving=close_current_without_saving, overwrite=overwrite)


@mcp.tool()
def save_project_as(path: str, confirm: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Save the open project under a new name/location (File > Save As...). Existing destinations are refused unless overwrite=True (backed up first). confirm=False returns the plan only. Not yet live-verified."""
    from .project_files import save_project_as as _f

    return _f(path, confirm=confirm, overwrite=overwrite)


@mcp.tool()
def save_copy_as(path: str, confirm: bool = False, overwrite: bool = False) -> dict[str, Any]:
    """Save a copy of the open project with its assets to path (File > Save a Copy As...); the open project stays the original. confirm=False returns the plan only. Not yet live-verified."""
    from .project_files import save_copy_as as _f

    return _f(path, confirm=confirm, overwrite=overwrite)


@mcp.tool()
def list_recent_projects() -> dict[str, Any]:
    """List File > Open Recent entries. Read-only. Not yet live-verified."""
    from .project_files import list_recent_projects as _f

    return _f()


@mcp.tool()
def open_recent_project(name_or_index: str | int, confirm: bool = False, close_current_without_saving: bool = False) -> dict[str, Any]:
    """Open a project from File > Open Recent by name or 1-based index. confirm=False returns the plan only. Not yet live-verified."""
    from .project_files import open_recent_project as _f

    return _f(name_or_index, confirm=confirm, close_current_without_saving=close_current_without_saving)


@mcp.tool()
def close_project(confirm: bool = False, discard_unsaved: bool = False) -> dict[str, Any]:
    """Close the open project without saving. confirm=False returns the plan only. If it has unsaved changes, discard_unsaved=True is also required. Not yet live-verified."""
    from .project_files import close_project as _f

    return _f(confirm=confirm, discard_unsaved=discard_unsaved)


@mcp.tool()
def get_project_settings() -> dict[str, Any]:
    """Read project sample rate, tempo and recording bit depth (saved metadata plus File > Project Settings > Audio/Recording). Read-only. Not yet live-verified."""
    from .project_files import get_project_settings as _f

    return _f()


@mcp.tool()
def set_project_sample_rate(sample_rate: int | float | str, confirm: bool = False) -> dict[str, Any]:
    """Set the project sample rate (File > Project Settings > Audio). Accepts 48000, '48 kHz' or 48. confirm=False returns the plan only. Not yet live-verified."""
    from .project_files import set_project_sample_rate as _f

    return _f(sample_rate, confirm=confirm)

# --- end tracks & project-file tools ---

# --- global/automation/mastering/recording tools ---

@mcp.tool()
def get_tempo() -> dict[str, Any]:
    """Read the live tempo at the playhead and every tempo event from the Tempo List. Not yet live-verified."""
    from .global_tracks import get_tempo as _f

    return _f()


@mcp.tool()
def get_time_signature() -> dict[str, Any]:
    """Read the time signature at the playhead and all time signature events from the Signature List. Not yet live-verified."""
    from .global_tracks import get_time_signature as _f

    return _f()


@mcp.tool()
def get_key_signature() -> dict[str, Any]:
    """Read the key signature at the playhead and all key signature events from the Signature List. Not yet live-verified."""
    from .global_tracks import get_key_signature as _f

    return _f()


@mcp.tool()
def set_tempo(bpm: float, confirm: bool=False) -> dict[str, Any]:
    """Set the project's initial tempo (the first Tempo List event). Later tempo changes are preserved. Dry run unless confirm=True. Not yet live-verified."""
    from .global_tracks import set_tempo as _f

    return _f(bpm=bpm, confirm=confirm)


@mcp.tool()
def add_tempo_change(bar: int, bpm: float, beat: int=1, replace: bool=False, confirm: bool=False) -> dict[str, Any]:
    """Add a tempo change at a bar and beat in the Tempo List. replace=True edits an existing tempo event there. Dry run unless confirm=True. Not yet live-verified."""
    from .global_tracks import add_tempo_change as _f

    return _f(bar=bar, bpm=bpm, beat=beat, replace=replace, confirm=confirm)


@mcp.tool()
def set_time_signature(time_signature: str, bar: int=1, confirm: bool=False) -> dict[str, Any]:
    """Set the time signature (for example '3/4') at a bar, creating or editing that bar's event. Dry run unless confirm=True. Not yet live-verified."""
    from .global_tracks import set_time_signature as _f

    return _f(time_signature=time_signature, bar=bar, confirm=confirm)


@mcp.tool()
def set_key_signature(key: str, bar: int=1, beat: int=1, confirm: bool=False) -> dict[str, Any]:
    """Set the key signature (for example 'F minor') at a bar and beat, creating or editing that position's event. Dry run unless confirm=True. Not yet live-verified."""
    from .global_tracks import set_key_signature as _f

    return _f(key=key, bar=bar, beat=beat, confirm=confirm)


@mcp.tool()
def delete_global_event(kind: str, bar: int, beat: int=1, confirm: bool=False) -> dict[str, Any]:
    """Delete one tempo, time_signature or key_signature change. The initial event is protected. Dry run unless confirm=True. Not yet live-verified."""
    from .global_tracks import delete_global_event as _f

    return _f(kind=kind, bar=bar, beat=beat, confirm=confirm)


@mcp.tool()
def get_smart_tempo() -> dict[str, Any]:
    """Read File > Project Settings > Smart Tempo: project tempo mode and defaults for new recordings and imports. Not yet live-verified."""
    from .global_tracks import get_smart_tempo as _f

    return _f()


@mcp.tool()
def set_smart_tempo(mode: str | None=None, new_recordings: str | None=None, imported_files: str | None=None, trim_new_regions: bool | None=None, confirm: bool=False) -> dict[str, Any]:
    """Set Smart Tempo. mode: Keep, Adapt or Automatic. new_recordings/imported_files: off, flex_only, on, align_bars or align_bars_and_beats. Adapt mode can turn Cycle off and changes project tempo. Dry run unless confirm=True. Not yet live-verified."""
    from .global_tracks import set_smart_tempo as _f

    return _f(mode=mode, new_recordings=new_recordings, imported_files=imported_files, trim_new_regions=trim_new_regions, confirm=confirm)


@mcp.tool()
def get_global_tracks() -> dict[str, Any]:
    """Read whether global tracks are shown and which individual global tracks are enabled. Not yet live-verified."""
    from .global_tracks import get_global_tracks as _f

    return _f()


@mcp.tool()
def set_global_tracks(visible: bool | None=None, tracks: dict[str, bool] | None=None, confirm: bool=False) -> dict[str, Any]:
    """Show or hide global tracks and/or individual ones such as {'Tempo': True, 'Marker': False}. Dry run unless confirm=True. Not yet live-verified."""
    from .global_tracks import set_global_tracks as _f

    return _f(visible=visible, tracks=tracks, confirm=confirm)


@mcp.tool()
def get_track_automation_mode(track_name: str) -> dict[str, Any]:
    """Read a track's automation mode from its channel strip automation popup. Not yet live-verified."""
    from .automation_ext import get_track_automation_mode as _f

    return _f(track_name=track_name)


@mcp.tool()
def set_track_automation_mode(track_name: str, mode: str, confirm: bool=False) -> dict[str, Any]:
    """Set Off, Read, Touch, Latch, Write or Trim through the channel strip's automation popup. Trim uses Touch when the track is not already in Touch or Latch. Write erases existing automation during playback. Master is blocked. Dry run unless confirm=True. Not yet live-verified."""
    from .automation_ext import set_track_automation_mode as _f

    return _f(track_name=track_name, mode=mode, confirm=confirm)


@mcp.tool()
def show_automation_lane(track_name: str, parameter: str='volume', plugin: str | None=None, visible: bool=True, confirm: bool=False) -> dict[str, Any]:
    """Show a track's automation for volume, pan, or a plugin parameter (parameter + plugin), via Mix > Show Automation. visible=False hides automation on all tracks. Dry run unless confirm=True. Not yet live-verified."""
    from .automation_ext import show_automation_lane as _f

    return _f(track_name=track_name, parameter=parameter, plugin=plugin, visible=visible, confirm=confirm)


@mcp.tool()
def read_automation_points(track_name: str, parameter: str='volume', plugin: str | None=None, start_bar: int | None=None, end_bar: int | None=None) -> dict[str, Any]:
    """Read automation points for volume, pan or a plugin parameter. Selects the track and shows that automation lane. If Logic exposes no points, reports that and does not claim the lane is empty. Not yet live-verified."""
    from .automation_ext import read_automation_points as _f

    return _f(track_name=track_name, parameter=parameter, plugin=plugin, start_bar=start_bar, end_bar=end_bar)


@mcp.tool()
def add_automation_points(track_name: str, points: list[dict[str, Any]], parameter: str='volume', plugin: str | None=None, replace: bool=False, confirm: bool=False) -> dict[str, Any]:
    """Add automation points [{'bar': 5, 'beat': 1, 'value': -6}] for volume (dB), pan (-64 to 63) or a plugin parameter. replace=True edits existing points at the same positions. Dry run unless confirm=True; reads select the track and show its automation. Not yet live-verified."""
    from .automation_ext import add_automation_points as _f

    return _f(track_name=track_name, points=points, parameter=parameter, plugin=plugin, replace=replace, confirm=confirm)


@mcp.tool()
def delete_automation_points(track_name: str, parameter: str='volume', plugin: str | None=None, bar: int | None=None, beat: int=1, start_bar: int | None=None, end_bar: int | None=None, confirm: bool=False) -> dict[str, Any]:
    """Delete automation points of one parameter at a bar/beat or within an inclusive bar range. Dry run unless confirm=True. Not yet live-verified."""
    from .automation_ext import delete_automation_points as _f

    return _f(track_name=track_name, parameter=parameter, plugin=plugin, bar=bar, beat=beat, start_bar=start_bar, end_bar=end_bar, confirm=confirm)


@mcp.tool()
def delete_all_track_automation(track_name: str, confirm: bool=False) -> dict[str, Any]:
    """Delete all automation on exactly one track with Mix > Delete Automation > Delete All Automation on Selected Track. Never uses the all-tracks command. Master is blocked. Dry run unless confirm=True. Not yet live-verified."""
    from .automation_ext import delete_all_track_automation as _f

    return _f(track_name=track_name, confirm=confirm)


@mcp.tool()
def get_mastering_assistant() -> dict[str, Any]:
    """Read Mastering Assistant state and settings on Stereo Out. Does not create it if absent. Not yet live-verified."""
    from .mastering import get_mastering_assistant as _f

    return _f()


@mcp.tool()
def set_mastering_assistant_enabled(enabled: bool, confirm: bool=False) -> dict[str, Any]:
    """Enable or bypass Mastering Assistant on Stereo Out. Enabling adds it through Mix > Mastering Assistant if absent, which starts analysis. Disabling bypasses it without removing it. Dry run unless confirm=True. Not yet live-verified."""
    from .mastering import set_mastering_assistant_enabled as _f

    return _f(enabled=enabled, confirm=confirm)


@mcp.tool()
def set_mastering_assistant(character: str | None=None, loudness: float | None=None, eq: bool | None=None, excite: bool | float | None=None, width: float | None=None, auto_eq: float | None=None, loudness_compensation: bool | None=None, low_freq: float | None=None, low_gain: float | None=None, mid_freq: float | None=None, mid_gain: float | None=None, high_freq: float | None=None, high_gain: float | None=None, confirm: bool=False) -> dict[str, Any]:
    """Change Mastering Assistant on Stereo Out. character: Clean, Valve, Punch or Transparent. loudness and width use the values Logic displays. eq toggles Custom EQ; auto_eq is a percentage. Dry run unless confirm=True. Not yet live-verified."""
    from .mastering import set_mastering_assistant as _f

    return _f(character=character, loudness=loudness, eq=eq, excite=excite, width=width, auto_eq=auto_eq, loudness_compensation=loudness_compensation, low_freq=low_freq, low_gain=low_gain, mid_freq=mid_freq, mid_gain=mid_gain, high_freq=high_freq, high_gain=high_gain, confirm=confirm)


@mcp.tool()
def analyze_mastering_assistant(timeout_seconds: float=120, confirm: bool=False) -> dict[str, Any]:
    """Analyze or reanalyze the project with Mastering Assistant on Stereo Out. Uses the cycle range if Logic has one set. This recalculates mastering settings. Dry run unless confirm=True. Not yet live-verified."""
    from .mastering import analyze_mastering_assistant as _f

    return _f(timeout_seconds=timeout_seconds, confirm=confirm)


@mcp.tool()
def read_loudness_meter(open_mastering_assistant: bool=False) -> dict[str, Any]:
    """Read loudness values exposed by an open Loudness Meter or Mastering Assistant window. Set open_mastering_assistant=True to open the existing Mastering Assistant. Does not start playback or create plugins. Not yet live-verified."""
    from .mastering import read_loudness_meter as _f

    return _f(open_mastering_assistant=open_mastering_assistant)


@mcp.tool()
def insert_chromaglow(track_name: str, parameters: dict[str, str | float | bool] | None=None, allow_duplicate: bool=False, confirm: bool=False) -> dict[str, Any]:
    """Insert the stock ChromaGlow saturation plugin into an empty Audio FX slot on any track, reusing an existing instance unless allow_duplicate=True, and optionally set its parameters. Master is blocked. Dry run unless confirm=True. Not yet live-verified."""
    from .mastering import insert_chromaglow as _f

    return _f(track_name=track_name, parameters=parameters, allow_duplicate=allow_duplicate, confirm=confirm)


@mcp.tool()
def split_stems(stems: list[str], track_name: str | None=None, region_index: int | None=None, submix: bool | None=None, timeout_seconds: float=300, confirm: bool=False) -> dict[str, Any]:
    """Run Stem Splitter on one audio region. stems: Vocals, Drums, Bass, Other, and Guitar/Piano in Logic 11.2. Uses the single selected region unless track_name and zero-based region_index are given. Creates a summing stack and mutes the original region. Dry run unless confirm=True. Not yet live-verified."""
    from .stem_splitter import split_stems as _f

    return _f(stems=stems, track_name=track_name, region_index=region_index, submix=submix, timeout_seconds=timeout_seconds, confirm=confirm)


@mcp.tool()
def get_recording_settings() -> dict[str, Any]:
    """Read control-bar and Record menu states: count-in, metronome, cycle, replace, autopunch, quick punch, low latency and monitoring, plus autopunch locators. None means the control is hidden or unreadable. Not yet live-verified."""
    from .recording import get_recording_settings as _f

    return _f()


@mcp.tool()
def explain_last_failure(case_name: str | None = None, runs_dir: str | None = None) -> dict[str, Any]:
    """Read the latest auto failure bundle (trace, AX snapshot, windows, MCU state, and 5-line summary) for self-diagnosis."""
    from .verify.diagnose import explain_last_failure as _f
    return _f(case_name=case_name, runs_dir=runs_dir)


@mcp.tool()
def set_count_in(enabled: bool | None=None, duration: str | None=None, confirm: bool=False) -> dict[str, Any]:
    """Turn count-in on/off using the control bar's Count In button and/or set its duration ('1 Bar' to '6 Bars', or beats like '2/4', or 'None') via Record > Count-in. If the button is hidden, a confirmed call shows it through Customize Control Bar and Display. Dry run unless confirm=True. Not yet live-verified."""
    from .recording import set_count_in as _f

    return _f(enabled=enabled, duration=duration, confirm=confirm)


@mcp.tool()
def get_metronome_settings() -> dict[str, Any]:
    """Read the metronome button and File > Project Settings > Metronome. Not yet live-verified."""
    from .recording import get_metronome_settings as _f

    return _f()


@mcp.tool()
def set_metronome(enabled: bool | None=None, settings: dict[str, bool | float] | None=None, confirm: bool=False) -> dict[str, Any]:
    """Turn the metronome on/off and/or change metronome settings: simple_mode, click_while_recording, only_during_count_in, click_while_playing, polyphonic, audio_click, bar, group, beat, division, tone, volume. Dry run unless confirm=True. Not yet live-verified."""
    from .recording import set_metronome as _f

    return _f(enabled=enabled, settings=settings, confirm=confirm)


@mcp.tool()
def get_cycle_recording() -> dict[str, Any]:
    """Read Cycle and Replace states and the overlapping-recording modes in Logic Pro > Settings > Recording. Not yet live-verified."""
    from .recording import get_cycle_recording as _f

    return _f()


@mcp.tool()
def set_cycle_recording(enabled: bool | None=None, start_bar: int | None=None, end_bar: int | None=None, audio_mode: str | None=None, midi_mode: str | None=None, replace: bool | None=None, confirm: bool=False) -> dict[str, Any]:
    """Set Cycle, its bar range, audio and MIDI behavior for overlapping cycle recordings, and Replace mode. Does not start recording. Dry run unless confirm=True. Not yet live-verified."""
    from .recording import set_cycle_recording as _f

    return _f(enabled=enabled, start_bar=start_bar, end_bar=end_bar, audio_mode=audio_mode, midi_mode=midi_mode, replace=replace, confirm=confirm)


@mcp.tool()
def set_autopunch(enabled: bool | None=None, start_bar: int | None=None, end_bar: int | None=None, start_beat: int=1, end_beat: int=1, quick_punch: bool | None=None, confirm: bool=False) -> dict[str, Any]:
    """Set Autopunch mode and its punch-in/punch-out locators, and optionally Allow Quick Punch-In. Hidden punch locators are shown through Customize Control Bar and Display > Locators or Punch Locators on a confirmed call. Does not start recording. Dry run unless confirm=True. Not yet live-verified."""
    from .recording import set_autopunch as _f

    return _f(enabled=enabled, start_bar=start_bar, end_bar=end_bar, start_beat=start_beat, end_beat=end_beat, quick_punch=quick_punch, confirm=confirm)


@mcp.tool()
def get_monitoring_settings() -> dict[str, Any]:
    """Read low-latency and input-monitoring defaults from Logic Pro > Settings > Audio > General and Record > Auto Input Monitoring. Not yet live-verified."""
    from .recording import get_monitoring_settings as _f

    return _f()


@mcp.tool()
def set_monitoring_settings(software_monitoring: bool | None=None, auto_input_monitoring: bool | None=None, input_monitoring_focused_track_only: bool | None=None, independent_monitoring_level: bool | None=None, low_latency: bool | None=None, low_latency_limit_ms: float | None=None, confirm: bool=False) -> dict[str, Any]:
    """Set default input monitoring and Low Latency Monitoring mode (Logic Pro > Settings > Audio > General). These software preferences apply beyond the current project. Dry run unless confirm=True. Not yet live-verified."""
    from .recording import set_monitoring_settings as _f

    return _f(software_monitoring=software_monitoring, auto_input_monitoring=auto_input_monitoring, input_monitoring_focused_track_only=input_monitoring_focused_track_only, independent_monitoring_level=independent_monitoring_level, low_latency=low_latency, low_latency_limit_ms=low_latency_limit_ms, confirm=confirm)


@mcp.tool()
def set_low_latency_mode(enabled: bool, confirm: bool=False) -> dict[str, Any]:
    """Turn Low Latency Monitoring mode on or off. Dry run unless confirm=True. Not yet live-verified."""
    from .recording import set_low_latency_mode as _f

    return _f(enabled=enabled, confirm=confirm)

# --- end global/automation/mastering/recording tools ---

# --- midi / instruments / session players tools ---
# All tools in this block are not yet live-verified.


@mcp.tool()
def write_midi_file(
    path: str | None = None,
    notes: list[dict[str, Any]] | None = None,
    chords: list[Any] | None = None,
    cc: list[dict[str, Any]] | None = None,
    program_changes: list[dict[str, Any]] | None = None,
    pitch_bends: list[dict[str, Any]] | None = None,
    aftertouch: list[dict[str, Any]] | None = None,
    sysex: list[dict[str, Any]] | None = None,
    tracks: list[dict[str, Any]] | None = None,
    tempo: float | None = None,
    time_signature: str | None = None,
    ppq: int = 960,
    name: str | None = None,
    length_bars: float | None = None,
    middle_c_octave: int = 4,
    overwrite: bool = False,
    confirm: bool = False,
) -> dict[str, Any]:
    """Write a Standard MIDI File (.mid) from notes, chords, CC, program changes, pitch bends, aftertouch and SysEx. Positions are bar/beat from the file start. Does not touch Logic. Dry run unless confirm=True; never overwrites unless overwrite=True. Not yet live-verified."""
    from .midi_compose import write_midi_file as _f

    return _f(path=path, notes=notes, chords=chords, cc=cc, program_changes=program_changes,
              pitch_bends=pitch_bends, aftertouch=aftertouch, sysex=sysex, tracks=tracks, tempo=tempo,
              time_signature=time_signature, ppq=ppq, name=name, length_bars=length_bars,
              middle_c_octave=middle_c_octave, overwrite=overwrite, confirm=confirm)


@mcp.tool()
def read_midi_file(path: str, time_signature: str | None = None) -> dict[str, Any]:
    """Parse a .mid file on disk and list its notes (bar/beat/length) and other events. Read-only."""
    from .midi_compose import read_midi_file as _f

    return _f(path=path, time_signature=time_signature)


@mcp.tool()
def import_midi_file(path: str, track_name: str | None = None, bar: int | None = None, beat: int = 1,
                    confirm: bool = False) -> dict[str, Any]:
    """Import a .mid file onto a track at a bar via File > Import > MIDI File.... Dry run unless confirm=True. Not yet live-verified."""
    from .midi_compose import import_midi_file as _f

    return _f(path=path, track_name=track_name, bar=bar, beat=beat, confirm=confirm)


@mcp.tool()
def create_midi_region(
    track_name: str,
    bar: int = 1,
    beat: int = 1,
    notes: list[dict[str, Any]] | None = None,
    chords: list[Any] | None = None,
    cc: list[dict[str, Any]] | None = None,
    program_changes: list[dict[str, Any]] | None = None,
    pitch_bends: list[dict[str, Any]] | None = None,
    aftertouch: list[dict[str, Any]] | None = None,
    sysex: list[dict[str, Any]] | None = None,
    tracks: list[dict[str, Any]] | None = None,
    tempo: float | None = None,
    time_signature: str | None = None,
    length_bars: float | None = None,
    name: str | None = None,
    middle_c_octave: int = 4,
    confirm: bool = False,
) -> dict[str, Any]:
    """Create MIDI region(s) on a track at a bar from notes/chords/CC/program changes/pitch bends/aftertouch/SysEx (writes a .mid file, imports it with File > Import > MIDI File...). Note positions are relative to the region start. Dry run unless confirm=True. Not yet live-verified."""
    from .midi_compose import create_midi_region as _f

    return _f(track_name=track_name, bar=bar, beat=beat, notes=notes, chords=chords, cc=cc,
              program_changes=program_changes, pitch_bends=pitch_bends, aftertouch=aftertouch, sysex=sysex,
              tracks=tracks, tempo=tempo, time_signature=time_signature, length_bars=length_bars, name=name,
              middle_c_octave=middle_c_octave, confirm=confirm)


@mcp.tool()
def export_selection_as_midi(track_name: str, region_index: int = 0, output_path: str | None = None,
                            overwrite: bool = False, confirm: bool = False) -> dict[str, Any]:
    """Export one region as a MIDI file via File > Export > Selection as MIDI File.... Dry run unless confirm=True; existing files are backed up only with overwrite=True. Not yet live-verified."""
    from .midi_compose import export_selection_as_midi as _f

    return _f(track_name=track_name, region_index=region_index, output_path=output_path, overwrite=overwrite,
              confirm=confirm)


@mcp.tool()
def read_region_notes(track_name: str, region_index: int = 0, time_signature: str | None = None,
                      output_path: str | None = None, overwrite: bool = False,
                      confirm: bool = False) -> dict[str, Any]:
    """Read a MIDI region's notes and events by exporting the region as MIDI and parsing the file. Writes a .mid file, so dry run unless confirm=True. Not yet live-verified."""
    from .midi_compose import read_region_notes as _f

    return _f(track_name=track_name, region_index=region_index, time_signature=time_signature,
              output_path=output_path, overwrite=overwrite, confirm=confirm)


@mcp.tool()
def get_region_midi_params(track_name: str | None = None, region_index: int = 0) -> dict[str, Any]:
    """Read MIDI region parameters (Quantize, Transpose, Velocity, Dynamics, Gate Time, Delay) from the Region Inspector. Not yet live-verified."""
    from .midi_compose import get_region_midi_params as _f

    return _f(track_name=track_name, region_index=region_index)


@mcp.tool()
def set_region_midi_params(track_name: str, region_index: int = 0, quantize: str | None = None,
                          transpose: int | None = None, velocity: int | None = None,
                          dynamics: str | int | None = None, gate_time: str | int | None = None,
                          confirm: bool = False) -> dict[str, Any]:
    """Set MIDI region parameters in the Region Inspector: quantize grid (e.g. '1/16', '1/8T', 'off'), transpose in semitones, velocity offset, dynamics, gate time. Dry run unless confirm=True. Not yet live-verified."""
    from .midi_compose import set_region_midi_params as _f

    return _f(track_name=track_name, region_index=region_index, quantize=quantize, transpose=transpose,
              velocity=velocity, dynamics=dynamics, gate_time=gate_time, confirm=confirm)


@mcp.tool()
def quantize_region(track_name: str, grid: str, region_index: int = 0, confirm: bool = False) -> dict[str, Any]:
    """Quantize a MIDI region by setting its Region Inspector Quantize value (e.g. '1/16', '1/8T', 'off'). Dry run unless confirm=True. Not yet live-verified."""
    from .midi_compose import set_region_midi_params as _f

    return _f(track_name=track_name, region_index=region_index, quantize=grid, confirm=confirm)


@mcp.tool()
def transpose_region(track_name: str, semitones: int, region_index: int = 0, confirm: bool = False) -> dict[str, Any]:
    """Transpose a MIDI region by setting its Region Inspector Transpose value (semitones). Dry run unless confirm=True. Not yet live-verified."""
    from .midi_compose import set_region_midi_params as _f

    return _f(track_name=track_name, region_index=region_index, transpose=semitones, confirm=confirm)


@mcp.tool()
def set_region_velocity(track_name: str, offset: int, region_index: int = 0, confirm: bool = False) -> dict[str, Any]:
    """Offset note velocities of a MIDI region via its Region Inspector Velocity value (-99..99). Dry run unless confirm=True. Not yet live-verified."""
    from .midi_compose import set_region_midi_params as _f

    return _f(track_name=track_name, region_index=region_index, velocity=offset, confirm=confirm)


@mcp.tool()
def list_midi_ports() -> dict[str, Any]:
    """List CoreMIDI input/output ports and the state of the real-time play port. Read-only."""
    from .midi_compose import list_midi_ports as _f

    return _f()


@mcp.tool()
def open_midi_play_port(name: str = "LogicMCP Notes") -> dict[str, Any]:
    """Create a virtual MIDI source for real-time playing, separate from the MCU port 'LogicMCP'. Not yet live-verified."""
    from .midi_compose import open_midi_play_port as _f

    return _f(name=name)


@mcp.tool()
def close_midi_play_port() -> dict[str, Any]:
    """Close the real-time play port (all-notes-off first). The MCU port is not touched."""
    from .midi_compose import close_midi_play_port as _f

    return _f()


@mcp.tool()
def send_midi(kind: str, channel: int = 1, note: int | str | None = None, velocity: int = 100,
              controller: int | None = None, value: int | None = None, program: int | None = None,
              unsigned: int | None = None, duration_ms: int | None = None,
              notes: list[int | str] | None = None, data: Any = None,
              port_name: str = "LogicMCP Notes") -> dict[str, Any]:
    """Send one real-time MIDI message on the play port. kind: note, note_off, chord, cc, program, pitch_bend, aftertouch, sysex. Logic plays/records it only if it listens to that port. Not yet live-verified."""
    from .midi_compose import send_midi as _f

    return _f(kind=kind, channel=channel, note=note, velocity=velocity, controller=controller, value=value,
              program=program, unsigned=unsigned, duration_ms=duration_ms, notes=notes, data=data,
              port_name=port_name)


@mcp.tool()
def play_midi_sequence(events: list[dict[str, Any]], tempo: float = 120.0, time_signature: str | None = None,
                       port_name: str = "LogicMCP Notes", max_seconds: float = 600.0,
                       confirm: bool = False) -> dict[str, Any]:
    """Play a timed sequence (notes, chords, CC, program, pitch bend, aftertouch, SysEx) in real time on the play port. Dry run unless confirm=True. Not yet live-verified."""
    from .midi_compose import play_midi_sequence as _f

    return _f(events=events, tempo=tempo, time_signature=time_signature, port_name=port_name,
              max_seconds=max_seconds, confirm=confirm)


@mcp.tool()
def create_software_instrument_track(name: str | None = None, patch: str | None = None,
                                    instrument: str | None = None, kind: str = "software_instrument",
                                    confirm: bool = False) -> dict[str, Any]:
    """Create a software instrument track (kind='external_midi' for an external MIDI track), optionally rename it, load a Library patch and/or insert an instrument plugin. Dry run unless confirm=True. Not yet live-verified."""
    from .instruments import create_software_instrument_track as _f

    return _f(name=name, patch=patch, instrument=instrument, kind=kind, confirm=confirm)


@mcp.tool()
def list_library_patches(query: str | None = None, max_items: int = 500) -> dict[str, Any]:
    """Open the Library (or Browser) pane if needed and list visible patch rows, optionally filtered by text. Not yet live-verified."""
    from .instruments import list_library_patches as _f

    return _f(query=query, max_items=max_items)


@mcp.tool()
def load_library_patch(track_name: str, patch: str, confirm: bool = False) -> dict[str, Any]:
    """Load a Library/Browser patch by name onto a track. Refuses ambiguous names. Dry run unless confirm=True. Not yet live-verified."""
    from .instruments import load_library_patch as _f

    return _f(track_name=track_name, patch=patch, confirm=confirm)


@mcp.tool()
def get_instrument_slot(track_name: str) -> dict[str, Any]:
    """Read the Instrument slot of a software instrument track's channel strip. Read-only. Not yet live-verified."""
    from .instruments import get_instrument_slot as _f

    return _f(track_name=track_name)


@mcp.tool()
def insert_instrument_plugin(track_name: str, instrument: str, confirm: bool = False) -> dict[str, Any]:
    """Insert or replace the instrument plugin in a software instrument track's Instrument slot (slot popup menu). Dry run unless confirm=True. Not yet live-verified."""
    from .instruments import insert_instrument_plugin as _f

    return _f(track_name=track_name, instrument=instrument, confirm=confirm)


@mcp.tool()
def create_session_player_track(player: str = "drummer", name: str | None = None, style: str | None = None,
                               use_default_chord_progression: bool | None = None,
                               confirm: bool = False) -> dict[str, Any]:
    """Create a Session Player track (player: 'drummer', 'bass_player' or 'keyboard_player') via Track > New Tracks..., optionally with a style and name. Dry run unless confirm=True. Not yet live-verified."""
    from .session_players import create_session_player_track as _f

    return _f(player=player, name=name, style=style, use_default_chord_progression=use_default_chord_progression,
              confirm=confirm)


@mcp.tool()
def list_session_player_styles(player: str | None = None) -> dict[str, Any]:
    """List Session Player types and styles from the New Tracks dialog Details area, then cancel the dialog. Creates nothing. Not yet live-verified."""
    from .session_players import list_session_player_styles as _f

    return _f(player=player)


@mcp.tool()
def get_session_player_params(track_name: str | None = None, region_index: int = 0) -> dict[str, Any]:
    """Read Session Player Editor controls (complexity, intensity, fills, swing, feel, dynamics, humanize, pattern, style) for a Session Player region. Not yet live-verified."""
    from .session_players import get_session_player_params as _f

    return _f(track_name=track_name, region_index=region_index)


@mcp.tool()
def set_session_player_params(
    track_name: str | None = None,
    region_index: int = 0,
    complexity: float | None = None,
    intensity: float | None = None,
    fill_amount: float | None = None,
    fill_complexity: float | None = None,
    swing: float | None = None,
    feel: float | None = None,
    dynamics: float | None = None,
    humanize: float | None = None,
    pattern: str | None = None,
    style: str | None = None,
    preset: str | None = None,
    follow_chords: bool | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Set Session Player Editor parameters; slider values are 0..1. Dry run unless confirm=True. Not yet live-verified."""
    from .session_players import set_session_player_params as _f

    return _f(track_name=track_name, region_index=region_index, complexity=complexity, intensity=intensity,
              fill_amount=fill_amount, fill_complexity=fill_complexity, swing=swing, feel=feel, dynamics=dynamics,
              humanize=humanize, pattern=pattern, style=style, preset=preset, follow_chords=follow_chords,
              confirm=confirm)


# --- end midi / instruments / session players tools ---

# --- silent control (OSC / MIDI key commands) ---

@mcp.tool()
def osc_surface_status() -> dict[str, Any]:
    """Report TouchOSC silent control-surface configuration, Bonjour advert state, and recent Logic echoes (read-only; not yet live-verified)."""
    from .osc_surface import osc_surface_status as _osc_surface_status
    return _osc_surface_status()


@mcp.tool()
def setup_osc_surface(
    confirm: bool = False,
    port: int | None = None,
    service_name: str | None = None,
    auto_accept_connect_alert: bool = False,
) -> dict[str, Any]:
    """Set up and enable Logic Pro's TouchOSC silent control surface over Bonjour/UDP in the persistent MCU daemon. Reuses a healthy existing surface with matching settings and keeps its Bonjour advertisement. Dry run by default (confirm=False); pass confirm=True to advertise and start. Not yet live-verified."""
    from .osc_surface import setup_osc_surface as _setup_osc_surface
    return _setup_osc_surface(
        confirm=confirm,
        port=port,
        service_name=service_name,
        auto_accept_connect_alert=auto_accept_connect_alert,
    )


@mcp.tool()
def teardown_osc_surface(confirm: bool = False, force_stop_advert: bool = False) -> dict[str, Any]:
    """Disable and stop the local TouchOSC control surface. Dry run by default (confirm=False). Keeps Bonjour advert supervised while Logic is running to prevent a Logic crash. Not yet live-verified."""
    from .osc_surface import teardown_osc_surface as _teardown_osc_surface
    return _teardown_osc_surface(confirm=confirm, force_stop_advert=force_stop_advert)


@mcp.tool()
def list_key_command_bindings(include_defaults: bool = True) -> dict[str, Any]:
    """List saved MIDI key command bindings (Channel 16 on LogicMCP Keys) and the curated Logic 11 default command catalog (read-only; not yet live-verified)."""
    from .midi_keycmds import list_key_command_bindings as _list_bindings
    return _list_bindings(include_defaults=include_defaults)


@mcp.tool()
def bind_key_command(command: str, cc: int | None = None, confirm: bool = False) -> dict[str, Any]:
    """Bind a Logic Pro key command to a MIDI CC on Channel 16 via AX 'Learn New Assignment' (zero keystrokes). Dry run by default (confirm=False). Not yet live-verified."""
    from .midi_keycmds import bind_key_command as _bind_key_command
    return _bind_key_command(command=command, cc=cc, confirm=confirm)


@mcp.tool()
def bind_default_key_commands(commands: list[str] | None = None, confirm: bool = False) -> dict[str, Any]:
    """Bind the curated Logic Pro 11 key commands to MIDI CCs on Channel 16 via AX (zero keystrokes). Dry run by default (confirm=False). Not yet live-verified."""
    from .midi_keycmds import bind_default_key_commands as _bind_defaults
    return _bind_defaults(commands=commands, confirm=confirm)


@mcp.tool()
def run_key_command(command: str, confirm: bool = False, verify: bool = True) -> dict[str, Any]:
    """Trigger a bound Logic Pro key command via MIDI CC on Channel 16 (zero keystrokes). Dry run by default (confirm=False). Not yet live-verified."""
    from .midi_keycmds import run_key_command as _run_key_command
    return _run_key_command(command=command, confirm=confirm, verify=verify)


@mcp.tool()
def unbind_key_command(command: str, confirm: bool = False, remove_in_logic: bool = False) -> dict[str, Any]:
    """Remove a MIDI key command binding from the catalog (and optionally from Logic via AX). Dry run by default (confirm=False). Not yet live-verified."""
    from .midi_keycmds import unbind_key_command as _unbind_key_command
    return _unbind_key_command(command=command, confirm=confirm, remove_in_logic=remove_in_logic)


@mcp.tool()
def get_routing_config() -> dict[str, Any]:
    """Return the active silent-control route priority table (osc / keycmd / mcu / ax) and env flags (read-only; not yet live-verified)."""
    from .routes import get_routing_config as _get_routing_config
    return _get_routing_config()


@mcp.tool()
def get_channel_eq_band(track_name: str, band: str) -> dict[str, Any]:
    """Read a Channel EQ band's Frequency, Q, and Gain (TouchOSC page 4 silently when connected, else AX Controls view). Accepts band names such as 'Peak 1' and aliases ignoring case and spaces, underscores or hyphens, such as 'peak1' or 'peak_1'. Not yet live-verified."""
    from .plugins import get_channel_eq_band as _get_eq
    return _get_eq(track_name=track_name, band=band)


@mcp.tool()
def set_channel_eq_band(
    track_name: str,
    band: str,
    parameter: str,
    value: float | None = None,
    value_display: str | float | None = None,
) -> dict[str, Any]:
    """Set a Channel EQ band parameter (Frequency, Q, or Gain) silently via TouchOSC page 4 or AX fallback. Accepts band names such as 'Peak 1' and aliases ignoring case and spaces, underscores or hyphens, such as 'peak1' or 'peak_1'. Use value_display for a displayed value such as '+3.0 dB'; value is a normalized 0..1 control value on TouchOSC. Refuses Master. Not yet live-verified."""
    from .plugins import set_channel_eq_band as _set_eq
    return _set_eq(
        track_name=track_name,
        band=band,
        parameter=parameter,
        value=value,
        value_display=value_display,
    )


@mcp.tool()
def select_track(track_name: str) -> dict[str, Any]:
    """Select a track in Logic Pro (TouchOSC silently when connected, else Tracks header AX). Not yet live-verified."""
    from .regions import select_track as _select_track
    return _select_track(track_name=track_name)


@mcp.tool()
def open_automation_event_list() -> dict[str, Any]:
    """Open Logic Pro's Automation Event List via MIDI key command (when bound) or Window menu AX. Not yet live-verified."""
    from .automation import open_automation_event_list as _open_ael
    return _open_ael()

# --- end silent control (OSC / MIDI key commands) ---

@mcp.tool()
async def reload_server(ctx: Context = None) -> dict[str, Any]:
    """Reload the server's Python code without restarting the server or reconnecting MIDI. Call after editing code. If an edit is broken, the previous tools remain active and the errors are returned."""
    import sys
    import anyio

    hr = sys.modules[__package__ + ".hot_reload"]
    result = await anyio.to_thread.run_sync(hr.reload_all)
    hr = sys.modules[__package__ + ".hot_reload"]
    if result["ok"]:
        result["clients_notified"] = await hr.notify_clients(ctx)
    else:
        result["clients_notified"] = False
    return result


# --- regions tools ---
# Region editing tools (region_ops.py). All not yet live-verified.
from . import region_ops as _region_ops

for _region_tool_name, _region_tool_fn in _region_ops.TOOLS.items():
    mcp.tool(name=_region_tool_name)(_region_tool_fn)
del _region_tool_name, _region_tool_fn
# --- end regions tools ---

# --- audit / export / support tools ---
@mcp.tool()
def audit_session(deep_io: bool = True, inspect_hidden: bool = False, max_plugins: int = 6,
                  fader_ceiling_db: float = 0.0, categories: list[str] | None = None) -> dict[str, Any]:
    """Read-only report of the open project: empty tracks, unused auxes and buses, muted/hidden tracks, orphan sends, bypassed plugins, clipping, missing audio, duplicate names, missing inputs, heavy chains and unsaved changes. deep_io opens and closes input/output menus without choosing anything. inspect_hidden temporarily shows hidden tracks and restores the view. Checks that cannot be read are listed as unavailable. Not yet live-verified."""
    from .session_audit import audit_session as _f
    return _f(deep_io=deep_io, inspect_hidden=inspect_hidden, max_plugins=max_plugins,
              fader_ceiling_db=fader_ceiling_db, categories=categories)


@mcp.tool()
def plan_session_cleanup(categories: list[str] | None = None, inputs: dict[str, str] | None = None,
                         search_dirs: list[str] | None = None, include_deletions: bool = False,
                         select_reversible: bool = False, deep_io: bool = True,
                         inspect_hidden: bool = False) -> dict[str, Any]:
    """Create a stored cleanup plan without changing the project. Each fix is individually selectable. No fix is selected unless select_reversible=True. Deletions are offered only with include_deletions=True and are never preselected. inputs gives explicit input assignments for tracks without one. Master is never changed. Not yet live-verified."""
    from .session_cleanup import plan_session_cleanup as _f
    return _f(categories=categories, inputs=inputs, search_dirs=search_dirs,
              include_deletions=include_deletions, select_reversible=select_reversible,
              deep_io=deep_io, inspect_hidden=inspect_hidden)


@mcp.tool()
def apply_session_cleanup(plan_id: str, confirm: bool = False, fix_ids: list[str] | None = None) -> dict[str, Any]:
    """Apply selected fixes from a cleanup plan to the same project, checking and verifying each fix. Dry run unless confirm=True. fix_ids selects individual fixes. Never saves or closes the project. Not yet live-verified."""
    from .session_cleanup import apply_session_cleanup as _f
    return _f(plan_id=plan_id, confirm=confirm, fix_ids=fix_ids)


@mcp.tool()
def undo_session_cleanup(plan_id: str, confirm: bool = False, fix_ids: list[str] | None = None) -> dict[str, Any]:
    """Reverse applied cleanup fixes, newest first, if the affected state has not changed since. Dry run unless confirm=True. Deletions require manual use of Logic Undo. Not yet live-verified."""
    from .session_cleanup import undo_session_cleanup as _f
    return _f(plan_id=plan_id, confirm=confirm, fix_ids=fix_ids)


@mcp.tool()
def export_plan(range: dict[str, Any] | list[int] | None = None, tracks: list[str] | None = None,
                format: str = "wav", folder: str = "", sample_rate: int | None = None,
                bit_depth: int | None = None, allow_silent: list[str] | bool = False,
                overwrite: bool = False, include_audio_tail: bool = False,
                bypass_effects: bool | None = None, expected_duration_s: float | None = None,
                duration_tolerance_s: float = 0.15, mode: str = "per_track",
                timeout_s: float = 300.0) -> dict[str, Any]:
    """Plan a verified stem export without exporting. range is {start_bar, end_bar} or null for the full project; tracks is null for all tracks. Existing files block the plan unless overwrite=True, which backs them up before replacement. Silent files fail verification unless allow_silent names the track or is true. Not yet live-verified."""
    from .stem_export import export_plan as _f
    return _f(range=range, tracks=tracks, format=format, folder=folder, sample_rate=sample_rate,
              bit_depth=bit_depth, allow_silent=allow_silent, overwrite=overwrite,
              include_audio_tail=include_audio_tail, bypass_effects=bypass_effects,
              expected_duration_s=expected_duration_s, duration_tolerance_s=duration_tolerance_s,
              mode=mode, timeout_s=timeout_s)


@mcp.tool()
def export_run(plan_id: str, confirm: bool = False) -> dict[str, Any]:
    """Run a stored stem export, verifying each file's existence, duration, signal and sample rate, and write export-manifest.json mapping files to tracks. Dry run unless confirm=True. Restores the previous selection and cycle. Not yet live-verified."""
    from .stem_export import export_run as _f
    return _f(plan_id=plan_id, confirm=confirm)


@mcp.tool()
def export_resume(plan_id: str, confirm: bool = False, allow_changed_project: bool = False) -> dict[str, Any]:
    """Continue an interrupted stem export. Re-verifies completed files, keeps those that are intact and exports the rest. Refuses if a different project is open or the project changed, unless allow_changed_project=True for changes within the same project. Dry run unless confirm=True. Not yet live-verified."""
    from .stem_export import export_resume as _f
    return _f(plan_id=plan_id, confirm=confirm, allow_changed_project=allow_changed_project)


@mcp.tool()
def support_bundle(output_path: str | None = None, confirm: bool = True,
                   include_crash_reports: bool = False) -> dict[str, Any]:
    """Write a local zip with versions, the tool registry, recent logs and traces, and diagnostic checks. Redacts home paths, usernames, hostnames and secrets. Does not upload anything or overwrite existing files. Not yet live-verified."""
    from .support import support_bundle as _f
    return _f(output_path=output_path, confirm=confirm, include_crash_reports=include_crash_reports)
# --- end audit / export / support tools ---


def _install_hot_reload() -> None:
    import importlib
    from . import hot_reload

    if _runtime.mcp is not None:
        return
    # Load extension modules that register their own tools.
    for name, path in hot_reload._discover().items():
        if name in (hot_reload.PACKAGE, __name__):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if "def register_mcp_tools" in text:
            mod = importlib.import_module(name)
            hook = mod.__dict__.get("register_mcp_tools")
            if callable(hook):
                hook(mcp)
    hot_reload.install(mcp)



@mcp.tool()
def get_ui_state() -> dict[str, Any]:
    """Inspect Logic Pro live UI state: open windows, plugin windows, dialogs, menus, panes (incl. Automation), transport_playing, and selected_tracks."""
    from .preconditions import get_ui_state as _get_ui_state
    return _get_ui_state()


@mcp.tool()
def prepare_ui_state(
    transport_stopped: bool = False,
    dismiss_blocking_ui: bool = True,
    focus_main_window: bool = False,
    focus_tracks_area: bool = False,
    selected_tracks: list[str] | str | None = None,
    panes: dict[str, bool] | None = None,
    automation_view: bool | None = None,
) -> dict[str, Any]:
    """Bring Logic Pro into the declared UI entry state, verify it, and return a snapshot_id for restore_ui_state."""
    from .preconditions import prepare_ui_state as _prepare_ui_state
    return _prepare_ui_state(
        transport_stopped=transport_stopped,
        dismiss_blocking_ui=dismiss_blocking_ui,
        focus_main_window=focus_main_window,
        focus_tracks_area=focus_tracks_area,
        selected_tracks=selected_tracks,
        panes=panes,
        automation_view=automation_view,
    )


@mcp.tool()
def restore_ui_state(
    snapshot_id: str,
    restore_transport: bool = True,
    restore_selection: bool = True,
) -> dict[str, Any]:
    """Restore only the UI state changes made by a prior prepare_ui_state call."""
    from .preconditions import restore_ui_state as _restore_ui_state
    return _restore_ui_state(
        snapshot_id=snapshot_id,
        restore_transport=restore_transport,
        restore_selection=restore_selection,
    )

_install_hot_reload()


# --- contract / resources / doctor tools ---
def _install_contract() -> None:
    from . import contract

    contract.register_mcp_tools(mcp)


_install_contract()
# --- end contract / resources / doctor tools ---


def main() -> None:
    from . import hot_reload

    hot_reload.start_watcher_from_env()
    _runtime.mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
