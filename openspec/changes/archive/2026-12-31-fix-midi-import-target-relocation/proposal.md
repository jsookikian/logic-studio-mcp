# Proposal: Relocate MIDI Import Regions When Logic Lands Them on an Existing Track

## Why
In Logic Pro 11.2.2, File > Import > MIDI File... may drop the imported MIDI region onto an existing MIDI/GM Device track rather than creating a new track or placing it on the selected software instrument track. midi_compose._import_midi_live only relocated regions when created_tracks was non-empty, leaving the imported region on GM Device 1 and failing import_midi_file and create_midi_region.

## What Changes
- Snapshot per-lane region counts by lane index before File > Import > MIDI File... in midi_compose._import_midi_live.
- When no new track was created and the target track did not receive the region, locate the exact lane index whose region count increased, select the newly added region on that lane, cut it via pure-AX Edit > Cut, and paste it onto track_name at the requested bar/beat via region_ops.paste_regions.
- Live-verify import_midi_file and create_midi_region on _lsm_verify_scratch.logicx.
