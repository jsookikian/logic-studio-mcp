# Proposal: Implement move_region and trim_region via Pure-AX Event List (Region Level)

## Why
Logic Pro 11.2.2 does not expose Position or Length fields in the Region Inspector, so move_region and trim_region always failed with "Region Inspector Position/Length field not found". However, Window > Open Event List (stepping up via Leave Folder to the Region level) exposes every region's Position (cell 2) and Length (cell 5) as 4-segment AXSliders (Bar, Beat, Division, Tick), automatically synchronized with the selected region in Tracks.

## What Changes
- Add a pure-AX Event List region-level helper in region_ops.py that opens Window > Open Event List, presses Leave Folder until disabled, locates the selected row's Position/Length AXSliders (with fresh handle refetch across table re-sorts), sets exact values via global_tracks._set_slider_number, and closes the Event List window afterward.
- Wire _read_position_field, _write_position_field, and _write_length_field in region_ops.py to fall back to the Event List route when Region Inspector fields are absent.
- Live-verify move_region and trim_region on _lsm_verify_scratch.logicx.
