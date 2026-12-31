# Mixer control Specification

## Purpose
Controls Logic Pro channel strips and their inserts, and verifies each write against a fresh reading of Logic's actual state.

## Requirements

### Requirement: Mixer state
`get_mixer_state` SHALL return the live mixer state received over the Mackie Control virtual MIDI port `LogicMCP`.

#### Scenario: Read mixer
- **WHEN** the caller requests the mixer state
- **THEN** the system returns the current channel strips and the read-only Master state

### Requirement: Channel strip routing
`set_fader_db`, `set_pan`, `set_mute`, and `set_solo` SHALL control channels 1 to 8 of the current MCU bank, using MCU as the primary route. When a track name is given and the MCU channel does not match it, or MCU fails or reads back differently, the system SHALL use the Inspector Accessibility route and report the route used, unless that fallback is disabled.

#### Scenario: Matching MCU channel
- **WHEN** the caller sets a fader on the MCU channel that matches the named track
- **THEN** the system writes through MCU and reports route `mcu`

#### Scenario: Track on another bank
- **WHEN** the named track is not on the given MCU channel
- **THEN** the system writes the named track through the Inspector and reports route `inspector_ax`

### Requirement: Channel strip values
Faders SHALL be expressed in dB from negative infinity to +6.0, and pan from -64 to +63. The MCU pan route MUST reject values outside that range. Mute and solo SHALL set an absolute state and toggle the MCU button only when the current state differs.

#### Scenario: Mute an already muted channel
- **WHEN** the caller mutes a channel whose MCU state is already muted
- **THEN** the system sends no mute toggle and leaves the channel muted

#### Scenario: Invalid pan
- **WHEN** the MCU pan route receives a pan value outside -64 to +63
- **THEN** the system raises an error without changing pan

### Requirement: Master protection
The system SHALL refuse to change the Master channel. After an MCU fader write, it SHALL check that the Master fader did not move and MUST fail without silently moving Master back if it did.

#### Scenario: Explicit Master write
- **WHEN** the caller sets the fader of channel 9 or of a track named Master
- **THEN** the system refuses the write

#### Scenario: Master moved
- **WHEN** an MCU fader write is followed by a reading showing a different Master position
- **THEN** the system raises an error reporting the change

### Requirement: Fresh read-back verification
After a core mixing write, the system SHALL read the target afresh from Logic and compare it with the requested value, without treating the tool's own returned value as evidence. It SHALL report `confirmed`, `mismatch`, or `unverified`. A mismatch MUST fail the call, and a missing reading MUST be `unverified`. This verification MUST NOT create additional bounces.

#### Scenario: Matching value
- **WHEN** a fresh read shows the requested value
- **THEN** the postcondition is `confirmed`

#### Scenario: Different value
- **WHEN** a fresh read shows a value that does not match
- **THEN** the postcondition is `mismatch` and the call reports failure

#### Scenario: No reading
- **WHEN** the target cannot be read
- **THEN** the postcondition is `unverified`

### Requirement: Channel strip comparison tolerances
Fresh verification SHALL confirm a fader within 0.35 dB of the requested value, clamped to -96 to +6 dB, or when both the target and the reading are at or below -90 dB. It SHALL confirm pan within 1 unit and mute and solo only on exact boolean equality.

#### Scenario: Fader outside tolerance
- **WHEN** a fader requested at -6 dB reads back as -5 dB
- **THEN** the system reports a mismatch

#### Scenario: Pan within tolerance
- **WHEN** a pan requested at 10 reads back as 11
- **THEN** the system reports `confirmed`

### Requirement: Channel strip inserts
The system SHALL list, insert, remove, and bypass Audio FX inserts on a named channel strip. Plugin insertion MUST refuse Master. Insert, removal, and bypass SHALL be verified by a fresh read of the strip's plugins, resolving generic plugin labels when needed.

#### Scenario: Insert a plugin
- **WHEN** the caller inserts a plugin and the fresh plugin list contains it with one additional insert
- **THEN** the insertion is confirmed

#### Scenario: Remove a numbered slot
- **WHEN** the caller removes the plugin in a numbered slot
- **THEN** removal is confirmed only if the fresh list equals the previous list without that slot

#### Scenario: Insert on Master
- **WHEN** the caller inserts a plugin on Master
- **THEN** the system refuses the insertion

### Requirement: Plugin and EQ parameters
The system SHALL set Channel EQ and other plugin parameters and verify them with a fresh read. A numeric Channel EQ `value_display` SHALL be confirmed only when the displayed value equals the requested value after unit normalization, using the Controls view if no fresh OSC echo arrives.

#### Scenario: Equivalent units
- **WHEN** the caller requests 1 kHz on a Channel EQ band and Logic displays 1000 Hz
- **THEN** the change is confirmed

#### Scenario: EQ near miss
- **WHEN** the caller requests 100 Hz on a Channel EQ band and Logic displays 102 Hz
- **THEN** the system reports a mismatch

### Requirement: Exact Inspector fader values
The Inspector fader route SHALL continue fine adjustment until the displayed fader value equals the requested dB value, and SHALL report failure if the final reading is different. When a named track is used and the MCU reading differs from the requested value, the system SHALL check the Inspector and use it to correct any difference.

#### Scenario: One tenth of a decibel low
- **WHEN** a fader requested at -3.0 dB reads -3.1 dB
- **THEN** the Inspector route continues adjusting and confirms success only when the display reads -3.0 dB

#### Scenario: Exact value unreachable
- **WHEN** the Inspector cannot reach the requested fader value
- **THEN** the system reports a failure with the final reading
