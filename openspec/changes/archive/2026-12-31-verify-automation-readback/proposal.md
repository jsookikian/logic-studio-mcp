# Verify timed fader automation writes by fresh read-back

## Why
`add_automation_points` and `delete_automation_points` already confirm their edits against Logic's Automation Event List, but `write_fader_ride` only reported how many MIDI fader updates were sent during playback without reading back whether automation points actually landed on the track.

## What Changes
- After `write_fader_ride` stops transport, restores the automation mode, and confirms Master did not move, perform a fresh read-back via `automation_ext.read_automation_points(track_name, parameter="volume")`.
- Return `readback_verified`, `readback_point_count`, `readback_points` (bounded to the first 20 points in range), and `readback_source="automation_event_list"` without adding any extra audio bounces.
- Bump `write_fader_ride` verifier case `timeout_s` from 18.0s to 30.0s to cover the post-ride Event List read-back.

## Impact
- `src/logic_studio_mcp/automation.py`
- `src/logic_studio_mcp/verify/cases_routing_files.py`
