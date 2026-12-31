# Spec Delta

## ADDED Requirements

### Requirement: Exact Inspector fader values
The Inspector fader route SHALL continue fine adjustment until the displayed fader value equals the requested dB value, and SHALL report failure if the final reading is different. When a named track is used and the MCU reading differs from the requested value, the system SHALL check the Inspector and use it to correct any difference.

#### Scenario: One tenth of a decibel low
- **WHEN** a fader requested at -3.0 dB reads -3.1 dB
- **THEN** the Inspector route continues adjusting and confirms success only when the display reads -3.0 dB

#### Scenario: Exact value unreachable
- **WHEN** the Inspector cannot reach the requested fader value
- **THEN** the system reports a failure with the final reading
