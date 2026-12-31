# Proposal: Match Logic 11.2.2 Region Inspector 'Velocity Offset' Label

## Why
Logic Pro 11.2.2 labels the MIDI Region Inspector velocity row "Velocity Offset" rather than "Velocity", causing get_region_midi_params and set_region_velocity to miss the row.

## What Changes
- Support "Velocity Offset" (with fallback to "Velocity") in midi_compose.MIDI_REGION_PARAMS / row lookup.
- Live-verify set_region_velocity on _lsm_verify_scratch.logicx.
