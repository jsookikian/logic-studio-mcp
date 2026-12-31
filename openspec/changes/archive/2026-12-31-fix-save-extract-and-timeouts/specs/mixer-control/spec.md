# Mixer control Specification

## ADDED Requirements

### Requirement: Reliable project save via refreshed File menu
`save_project` SHALL open Logic's `File` menu via `AXPress` before inspecting `Save`'s `AXEnabled` state so macOS `menuNeedsUpdate:` refreshes dirty state, and SHALL confirm the project is saved.

#### Scenario: Save a dirty scratch project
- **WHEN** the open project has unsaved edits and `save_project` is called
- **THEN** `File > Save` is pressed and the project's dirty flag clears
