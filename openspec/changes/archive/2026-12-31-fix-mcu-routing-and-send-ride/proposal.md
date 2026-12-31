# Fix MCU Routing & Send-Ride Verification

## Why
- `set_track_input_mcu` and `set_track_output_mcu` timed out at 60 s when passed AX menu-path strings (e.g. `Input > Input 3-4`, `Bus > Bus 2 → ...`) because `_scan_assignment` spun the V-Pot 90 steps both ways looking for a literal match on the 7-char MCU LCD.
- `write_send_ride` failed verification because `postconditions_core.py` passed `parameter="send 1"` to `read_automation_points`, raising `ValueError` in `automation_parameter`.

## What Changes
- Normalize menu-path strings (`>`, `→`, `←`) in `routing._set_io` and cap `_scan_assignment` to 40 steps.
- Read `write_send_ride` postconditions from `read_automation_points(..., parameter="volume")`'s `other_parameter_points` in the ridden bar window.
