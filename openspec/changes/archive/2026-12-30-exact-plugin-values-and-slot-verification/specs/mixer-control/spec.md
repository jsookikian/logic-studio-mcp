# Spec Delta

## ADDED Requirements

### Requirement: Exact generic plugin parameters
Generic plugin parameter writes and their postconditions SHALL succeed only when the read-back exactly equals the requested value. Displayed numeric values SHALL be compared after normalizing equivalent units. Missing readings SHALL not be confirmed.

#### Scenario: Nearby value
- **WHEN** the caller requests 100 Hz and Logic displays 102 Hz
- **THEN** the write and its postcondition report failure

#### Scenario: Equivalent unit
- **WHEN** the caller requests 1 kHz and Logic displays 1000 Hz
- **THEN** the system confirms the value

#### Scenario: Raw value differs
- **WHEN** the caller requests a raw plugin value and the fresh read differs
- **THEN** the system reports a mismatch

#### Scenario: Boolean value
- **WHEN** the caller requests a boolean plugin state and Logic reports that same state
- **THEN** the system confirms the state

### Requirement: Fresh slot verification for inserts and bypass
`insert_plugin` and `toggle_plugin_bypass` SHALL verify their result from a fresh read of the target channel's slots. They SHALL prefer Inspector slots, temporarily selecting an arrange track and restoring the previous selection when needed.

#### Scenario: Track not shown in Inspector
- **WHEN** a plugin is inserted on an arrange track that the Inspector is not showing
- **THEN** the system reads that track's Inspector slots and restores the previous selection

#### Scenario: Bypass differs
- **WHEN** the fresh slot read shows a bypass state different from the requested state
- **THEN** the system does not report success

### Requirement: Auxiliary slot verification
For auxiliary strips without an arrange track, verification SHALL freshly read the specific slot. If its label is generic, the system SHALL read that slot's own plugin details, ignoring window header labels, and wait for the details to load.

#### Scenario: Plugin window still loading
- **WHEN** ChromaVerb is inserted on an auxiliary strip and the first window reading contains only a header label
- **THEN** the system waits for the actual plugin name and confirms insertion if the slot contains ChromaVerb

#### Scenario: Unreadable slot
- **WHEN** the target slot's actual plugin state cannot be read
- **THEN** the system does not confirm the result

## MODIFIED Requirements

### Requirement: Channel strip comparison tolerances
Fresh verification SHALL confirm a fader only when the reading equals the requested value clamped to -96 to +6 dB. Both the minimum clamped value and negative infinity SHALL count as the minimum fader level. It SHALL confirm pan within 1 unit and mute and solo only on exact boolean equality.

#### Scenario: Fader outside tolerance
- **WHEN** a fader requested at -6 dB reads back as -5 dB or -6.1 dB
- **THEN** the system reports a mismatch

#### Scenario: Pan within tolerance
- **WHEN** a pan requested at 10 reads back as 11
- **THEN** the system reports `confirmed`
