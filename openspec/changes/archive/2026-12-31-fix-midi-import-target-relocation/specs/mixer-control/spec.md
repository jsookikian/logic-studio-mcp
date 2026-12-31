## ADDED Requirements

### Requirement: Relocate Imported MIDI Regions Landed on Existing Non-Target Tracks
midi_compose._import_midi_live SHALL detect when Logic Pro places an imported MIDI region onto an existing non-target track (e.g. GM Device 1) without creating a new track, cut the newly added region from that lane via AX, and paste it onto the requested target track at the requested bar/beat.

#### Scenario: Importing or creating a MIDI region on a software instrument track when GM Device tracks exist
- **WHEN** import_midi_file or create_midi_region is called with track_name and confirm=True
- **THEN** the imported region ends up on track_name at the requested position with no net region count change on any other track
