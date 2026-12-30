"""Tool-status registry: which tools have been verified against a running Logic Pro.

Update an entry after a live check: set live_verified True, last_verified date
(YYYY-MM-DD) and logic_version. Tools not listed are treated as live-verified
for the baseline release unless they are offline-only.
"""
from __future__ import annotations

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
}

# Tools that never touch Logic.
OFFLINE_ONLY = {
    "analyze_mix", "detect_tunes", "check_phase_alignment", "mono_check", "ab_reference",
    "list_uad_dsp_usage", "suggest_native_swap", "offline_read_project", "doctor", "reload_server",
    "track_mapping",
}

# Optional explicit overrides: name -> {live_verified, last_verified, logic_version}
OVERRIDES: dict[str, dict[str, Any]] = {}


def status_for(name: str) -> dict[str, Any]:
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
