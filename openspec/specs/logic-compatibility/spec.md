# logic-compatibility Specification

## Purpose

TBD - created by archiving change logic-13-live-session-retro. Update Purpose after archive.

## Requirements

### Requirement: Logic App Is Resolved in One Place
The system SHALL identify Logic Pro through a single resolver that supports both the `com.apple.logic10` and `com.apple.mobilelogic` bundle IDs, and SHALL NOT hard-code an app name or bundle ID elsewhere.

#### Scenario: Creator Studio edition is running
- **WHEN** Logic Pro Creator Studio is running and a tool is called
- **THEN** the tool controls that app and `doctor` reports its edition and version

### Requirement: Track Selection Is Confirmed and Bounded
Track selection SHALL confirm the selected tracks with a fresh read, SHALL stop after a fixed number of attempts, and SHALL NOT send a click unless Logic is frontmost and owns the element under the pointer.

#### Scenario: Accessibility selection has no effect
- **WHEN** writing the selected tracks through Accessibility changes nothing
- **THEN** the system tries a guarded click and returns an error if the requested tracks are still not selected

### Requirement: Blocking Dialogs Are Described
When a dialog blocks a tool, the system SHALL report its text, its buttons and the app that owns it, and SHALL NOT accept a request to lower security settings.

#### Scenario: A plugin asks to lower security settings
- **WHEN** macOS asks to lower Logic's security settings to load a plugin
- **THEN** the system cancels, reports the plugin, and leaves the settings unchanged

### Requirement: Audio Import Works Without a Filename Field
`import_audio_file` SHALL select a file in an open panel that has no filename field, and SHALL return manual instructions after two failed attempts at the same file.

#### Scenario: Open panel shows another folder
- **WHEN** the open panel does not show the requested file
- **THEN** the system goes to the file by path, confirms it is selected, and presses the accept button
