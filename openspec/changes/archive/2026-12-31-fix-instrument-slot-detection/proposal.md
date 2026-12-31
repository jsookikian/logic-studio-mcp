# Proposal: Detect Loaded Instrument Slots in instruments.find_instrument_slot

## Why
When a new Software Instrument track is created in Logic Pro 11.2.2, Logic loads a default instrument (e.g. "E-Piano") whose AXGroup AXDescription is the loaded plugin name rather than "Instrument". find_instrument_slot only matched "instrument" or explicit instrument_names, causing get_instrument_slot and insert_instrument_plugin to fail with "Instrument slot not identified on this channel strip".

## What Changes
- Extend find_instrument_slot in instruments.py to fall back to the topmost non-automation/non-send/non-I/O AXGroup slot (by y coordinate when rect is present) when no slot is literally titled "instrument".
- Live-verify insert_instrument_plugin on _lsm_verify_scratch.logicx.
