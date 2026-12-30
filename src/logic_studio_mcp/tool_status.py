"""Tool-status registry: which tools have been verified against a running Logic Pro.

Update an entry after a live check: set live_verified True, last_verified date
(YYYY-MM-DD) and logic_version. Tools not listed are treated as live-verified
for the baseline release unless they are offline-only.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

BASELINE_VERSION = "11.2.2"

# Tools implemented but not yet checked against a running Logic Pro.
UNVERIFIED: dict[str, str] = {
    "create_template_from_project": "Template creation from a project.",
    "organize_session": "Session organizing.",
    "mix_to_template": "Organize, mix, then save template.",
    "create_marker": "Marker creation at a bar.",
    "rename_marker": "Marker rename.",
    "edit_marker": "Marker move/resize.",
    "delete_marker": "Marker delete.",
    "delete_markers": "Bulk marker delete.",
    "create_markers_from_map": "Bulk marker create.",
    "get_track_io": "Menu-based input/output read.",
    "list_track_io_options": "Menu-based input/output choices.",
    "set_track_input": "Menu-based input selection.",
    "set_track_output": "Menu-based output selection.",
    "set_send_destination": "Send destination menu.",
    "import_audio_file": "Audio import.",
    "export_all_tracks": "Export all tracks.",
    "list_channel_strip_settings": "Channel strip settings list.",
    "load_channel_strip_setting": "Channel strip setting load.",
    "save_channel_strip_setting": "Channel strip setting save.",
    "list_undo_history": "Undo history window.",
    "inspect_session": "Stable target refs.",
    "add_automation_points": "Added by a parity branch; not yet live-verified.",
    "add_tempo_change": "Added by a parity branch; not yet live-verified.",
    "analyze_mastering_assistant": "Added by a parity branch; not yet live-verified.",
    "apply_session_cleanup": "Added by a parity branch; not yet live-verified.",
    "assign_tracks_to_group": "Added by a parity branch; not yet live-verified.",
    "audit_session": "Added by a parity branch; not yet live-verified.",
    "bounce_regions_in_place": "Added by a parity branch; not yet live-verified.",
    "close_midi_play_port": "Added by a parity branch; not yet live-verified.",
    "close_project": "Added by a parity branch; not yet live-verified.",
    "copy_regions": "Added by a parity branch; not yet live-verified.",
    "create_midi_region": "Added by a parity branch; not yet live-verified.",
    "create_session_player_track": "Added by a parity branch; not yet live-verified.",
    "create_software_instrument_track": "Added by a parity branch; not yet live-verified.",
    "create_stack": "Added by a parity branch; not yet live-verified.",
    "create_tracks": "Added by a parity branch; not yet live-verified.",
    "delete_all_track_automation": "Added by a parity branch; not yet live-verified.",
    "delete_automation_points": "Added by a parity branch; not yet live-verified.",
    "delete_global_event": "Added by a parity branch; not yet live-verified.",
    "delete_regions": "Added by a parity branch; not yet live-verified.",
    "delete_tracks": "Added by a parity branch; not yet live-verified.",
    "duplicate_regions": "Added by a parity branch; not yet live-verified.",
    "duplicate_track": "Added by a parity branch; not yet live-verified.",
    "export_plan": "Added by a parity branch; not yet live-verified.",
    "export_resume": "Added by a parity branch; not yet live-verified.",
    "export_run": "Added by a parity branch; not yet live-verified.",
    "export_selection_as_midi": "Added by a parity branch; not yet live-verified.",
    "extract_take_audio": "Added by a parity branch; not yet live-verified.",
    "extract_take_to_new_project": "Added by a parity branch; not yet live-verified.",
    "flatten_stack": "Added by a parity branch; not yet live-verified.",
    "get_cycle_recording": "Added by a parity branch; not yet live-verified.",
    "get_global_tracks": "Added by a parity branch; not yet live-verified.",
    "get_instrument_slot": "Added by a parity branch; not yet live-verified.",
    "get_key_signature": "Added by a parity branch; not yet live-verified.",
    "get_mastering_assistant": "Added by a parity branch; not yet live-verified.",
    "get_metronome_settings": "Added by a parity branch; not yet live-verified.",
    "get_monitoring_settings": "Added by a parity branch; not yet live-verified.",
    "get_project_settings": "Added by a parity branch; not yet live-verified.",
    "get_recording_settings": "Added by a parity branch; not yet live-verified.",
    "get_region_midi_params": "Added by a parity branch; not yet live-verified.",
    "get_session_player_params": "Added by a parity branch; not yet live-verified.",
    "get_smart_tempo": "Added by a parity branch; not yet live-verified.",
    "get_tempo": "Added by a parity branch; not yet live-verified.",
    "get_time_signature": "Added by a parity branch; not yet live-verified.",
    "get_track_automation_mode": "Added by a parity branch; not yet live-verified.",
    "get_track_group": "Added by a parity branch; not yet live-verified.",
    "import_midi_file": "Added by a parity branch; not yet live-verified.",
    "insert_chromaglow": "Added by a parity branch; not yet live-verified.",
    "insert_instrument_plugin": "Added by a parity branch; not yet live-verified.",
    "join_regions": "Added by a parity branch; not yet live-verified.",
    "list_hidden_tracks": "Added by a parity branch; not yet live-verified.",
    "list_library_patches": "Added by a parity branch; not yet live-verified.",
    "list_midi_ports": "Added by a parity branch; not yet live-verified.",
    "list_recent_projects": "Added by a parity branch; not yet live-verified.",
    "list_regions": "Added by a parity branch; not yet live-verified.",
    "list_session_player_styles": "Added by a parity branch; not yet live-verified.",
    "load_library_patch": "Added by a parity branch; not yet live-verified.",
    "move_region": "Added by a parity branch; not yet live-verified.",
    "move_track": "Added by a parity branch; not yet live-verified.",
    "new_empty_project": "Added by a parity branch; not yet live-verified.",
    "new_from_template": "Added by a parity branch; not yet live-verified.",
    "normalize_region_gain": "Added by a parity branch; not yet live-verified.",
    "open_midi_play_port": "Added by a parity branch; not yet live-verified.",
    "open_recent_project": "Added by a parity branch; not yet live-verified.",
    "paste_regions": "Added by a parity branch; not yet live-verified.",
    "plan_session_cleanup": "Added by a parity branch; not yet live-verified.",
    "play_midi_sequence": "Added by a parity branch; not yet live-verified.",
    "quantize_region": "Added by a parity branch; not yet live-verified.",
    "read_automation_points": "Added by a parity branch; not yet live-verified.",
    "read_loudness_meter": "Added by a parity branch; not yet live-verified.",
    "read_midi_file": "Added by a parity branch; not yet live-verified.",
    "read_region_notes": "Added by a parity branch; not yet live-verified.",
    "save_copy_as": "Added by a parity branch; not yet live-verified.",
    "save_project_as": "Added by a parity branch; not yet live-verified.",
    "select_regions": "Added by a parity branch; not yet live-verified.",
    "select_tracks": "Added by a parity branch; not yet live-verified.",
    "send_midi": "Added by a parity branch; not yet live-verified.",
    "set_autopunch": "Added by a parity branch; not yet live-verified.",
    "set_count_in": "Added by a parity branch; not yet live-verified.",
    "set_cycle_recording": "Added by a parity branch; not yet live-verified.",
    "set_global_tracks": "Added by a parity branch; not yet live-verified.",
    "set_input_monitoring": "Added by a parity branch; not yet live-verified.",
    "set_key_signature": "Added by a parity branch; not yet live-verified.",
    "set_low_latency_mode": "Added by a parity branch; not yet live-verified.",
    "set_mastering_assistant": "Added by a parity branch; not yet live-verified.",
    "set_mastering_assistant_enabled": "Added by a parity branch; not yet live-verified.",
    "set_metronome": "Added by a parity branch; not yet live-verified.",
    "set_monitoring_settings": "Added by a parity branch; not yet live-verified.",
    "set_project_sample_rate": "Added by a parity branch; not yet live-verified.",
    "set_record_enable": "Added by a parity branch; not yet live-verified.",
    "set_region_loop": "Added by a parity branch; not yet live-verified.",
    "set_region_midi_params": "Added by a parity branch; not yet live-verified.",
    "set_region_mute": "Added by a parity branch; not yet live-verified.",
    "set_region_velocity": "Added by a parity branch; not yet live-verified.",
    "set_session_player_params": "Added by a parity branch; not yet live-verified.",
    "set_smart_tempo": "Added by a parity branch; not yet live-verified.",
    "set_stack_collapsed": "Added by a parity branch; not yet live-verified.",
    "set_tempo": "Added by a parity branch; not yet live-verified.",
    "set_time_signature": "Added by a parity branch; not yet live-verified.",
    "set_track_automation_mode": "Added by a parity branch; not yet live-verified.",
    "set_track_hidden": "Added by a parity branch; not yet live-verified.",
    "show_automation_lane": "Added by a parity branch; not yet live-verified.",
    "split_region_at_bar": "Added by a parity branch; not yet live-verified.",
    "split_stems": "Added by a parity branch; not yet live-verified.",
    "strip_silence": "Added by a parity branch; not yet live-verified.",
    "support_bundle": "Added by a parity branch; not yet live-verified.",
    "get_recent_logs": "Reads local logs; not yet live-verified.",
    "transpose_region": "Added by a parity branch; not yet live-verified.",
    "trim_region": "Added by a parity branch; not yet live-verified.",
    "undo_session_cleanup": "Added by a parity branch; not yet live-verified.",
    "write_midi_file": "Added by a parity branch; not yet live-verified.",
}

# Tools that never touch Logic.
OFFLINE_ONLY = {
    "analyze_mix", "detect_tunes", "check_phase_alignment", "mono_check", "ab_reference",
    "list_uad_dsp_usage", "suggest_native_swap", "offline_read_project", "doctor", "reload_server",
    "track_mapping", "write_midi_file", "read_midi_file", "list_midi_ports",
}

# Optional explicit overrides: name -> {live_verified, last_verified, logic_version}
OVERRIDES: dict[str, dict[str, Any]] = {}


LIVE_RESULTS = Path("verify") / "status.json"


def live_results() -> dict[str, dict[str, Any]]:
    """Per-tool results recorded by the live verifier (verify/status.json), if that file exists."""
    root = Path(__file__).resolve().parents[2]
    path = root / LIVE_RESULTS
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text())
    except Exception:
        return {}
    tools = data.get("tools") if isinstance(data, dict) else None
    return tools if isinstance(tools, dict) else {}


def status_for(name: str) -> dict[str, Any]:
    live = live_results().get(name)
    if isinstance(live, dict) and live.get("status") in ("pass", "fail", "skip"):
        return {
            "live_verified": live.get("status") == "pass",
            "last_verified": live.get("date") if live.get("status") == "pass" else None,
            "logic_version": live.get("logic_version"),
            "live_status": live.get("status"),
            "note": live.get("reason") or f"Live verifier result: {live.get('status')}.",
        }
    if name in OVERRIDES:
        e = dict(OVERRIDES[name])
        e.setdefault("last_verified", None)
        e.setdefault("logic_version", BASELINE_VERSION if e.get("live_verified") else None)
        return e
    if name in OFFLINE_ONLY:
        return {"live_verified": None, "offline_only": True, "last_verified": None, "logic_version": None}
    if name in UNVERIFIED:
        return {"live_verified": False, "last_verified": None, "logic_version": None, "note": UNVERIFIED[name]}
    return {"live_verified": True, "last_verified": None, "logic_version": BASELINE_VERSION,
            "note": "Baseline tool; exact verification date not recorded."}


def registry(tool_names: list[str]) -> list[dict[str, Any]]:
    out = []
    for n in sorted(tool_names):
        row = {"tool": n}
        row.update(status_for(n))
        out.append(row)
    return out
