# Mixer control Specification

## ADDED Requirements

### Requirement: Name-only channel strip controls
`set_pan`, `set_mute`, and `set_solo` SHALL accept `track_name` without requiring an MCU `channel` number, routing directly through Inspector Accessibility just as `set_fader_db` does, and SHALL refuse `Master` by name or channel 9.

#### Scenario: Mute a track by name alone
- **WHEN** the caller invokes `set_mute(mute=True, track_name="Guitar 1")` without `channel`
- **THEN** the system mutes the named track via Inspector AX, reports route `inspector_ax`, and confirms the state with a fresh read

#### Scenario: Refuse Master mute by name
- **WHEN** the caller invokes `set_mute(mute=True, track_name="Master")`
- **THEN** the system refuses the write without modifying Master

### Requirement: Accurate plugin window naming
`open_plugin` and `get_plugin_params` SHALL report the actual plugin name (such as `Compressor`) rather than plugin window header chrome labels (such as `Side Chain:`), and when reusing an already-open window `get_plugin_params` SHALL read from that matched window.

#### Scenario: Compressor parameters report plugin name
- **WHEN** the caller opens or reads parameters of `Compressor` on a track
- **THEN** `plugin_name` is `Compressor` rather than `Side Chain:`

### Requirement: Track automation mode from any view state
`get_track_automation_mode` and `set_track_automation_mode` SHALL read and set the track's automation mode even when the track header Automation Mode popup is not visible, by falling back to the channel strip automation control without sending keystrokes.

#### Scenario: Read automation mode with Show Automation off
- **WHEN** Show Automation is off and the caller calls `get_track_automation_mode`
- **THEN** the tool falls back to the channel strip and returns the track's current automation mode
