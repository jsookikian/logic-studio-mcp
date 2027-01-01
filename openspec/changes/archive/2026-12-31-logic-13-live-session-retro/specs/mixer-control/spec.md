## ADDED Requirements

### Requirement: Hidden Insert Names Are Unknown
When an insert's name cannot be read, the system SHALL treat it as unknown rather than absent, and SHALL NOT insert a plugin until the names are readable.

#### Scenario: Mixer pane is too short
- **WHEN** inserts are described only as "audio plug-in" and the caller asks for a plugin that may already be there
- **THEN** the system makes the names readable or refuses, and adds no duplicate

### Requirement: Plugin Removal Never Acts on Another Channel
`remove_plugin` SHALL confirm that the addressed channel is the requested track immediately before writing, and MUST fail without writing if it is not.

#### Scenario: Fallback finds a different channel
- **WHEN** the Accessibility route fails and the fallback's current channel is not the requested track
- **THEN** the system returns an error and no channel changes

### Requirement: Plugin Parameters Are Not Swept During Playback
The system SHALL stop playback before a parameter write that steps through intermediate values.

#### Scenario: User presses play during an EQ change
- **WHEN** Logic is playing and the caller sets an EQ gain by displayed value
- **THEN** the system stops playback before it moves the control and reports that it did

### Requirement: Stock Plugin Names Match Exactly First
`insert_plugin` SHALL prefer an exact stock plugin name over a partial match from another vendor.

#### Scenario: Insert Limiter
- **WHEN** the caller inserts "Limiter" and a third-party plugin's name also contains "Limiter"
- **THEN** the system inserts Logic's own Limiter
