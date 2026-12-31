## ADDED Requirements

### Requirement: Region Inspector Velocity Offset Label Matching
midi_compose SHALL match Logic Pro 11.2.2's "Velocity Offset" Region Inspector row label for velocity parameter reads and writes (set_region_velocity / get_region_midi_params / set_region_midi_params).

#### Scenario: Setting MIDI region velocity offset in Logic Pro 11.2.2
- **WHEN** set_region_velocity(track_name, offset=10, confirm=True) is called on a MIDI region
- **THEN** the "Velocity Offset" row in the Region Inspector is updated and read back as 10
