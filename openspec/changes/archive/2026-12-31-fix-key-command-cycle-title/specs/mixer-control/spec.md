## ADDED Requirements

### Requirement: Logic 11.2.2 Cycle Key Command Title Matching
midi_keycmds.resolve_command_spec SHALL resolve "toggle_cycle", "Cycle Mode", and "Toggle Cycle Mode" to Logic Pro 11.2.2's "Toggle Cycle Mode" command title.

#### Scenario: Binding and running Cycle Mode key command
- **WHEN** bind_key_command or run_key_command is called with "Cycle Mode" or "Toggle Cycle Mode"
- **THEN** it resolves to "Toggle Cycle Mode", binds/fires via MIDI CC on Channel 16, and toggles Cycle state in Logic Pro 11.2.2
