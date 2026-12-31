# Mixer control Specification

## ADDED Requirements

### Requirement: Key Commands window cleanup on lookup failure
`bind_key_command` SHALL close the Key Command Assignments window before raising an error when a requested command name is not found.

#### Scenario: Missing key command closes window
- **WHEN** `bind_key_command` is called with a command name not present in Logic's Key Commands window
- **THEN** the Key Command Assignments window is closed before the error is raised
