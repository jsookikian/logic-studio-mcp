# marker-editing Specification

## Purpose

Renames individual timeline markers reliably and repairs section markers whose names were written incorrectly.

## Requirements

### Requirement: Rename only the requested marker
When renaming a marker, the system SHALL identify the target by its timeline position, confirm that the marker editor is showing that marker, and then write the new name. The caller SHALL be able to address the marker by bar and beat, index, or name. The system SHALL restore the previous playhead position afterwards. It SHALL read all markers back and report success only if the target has the new name and every other marker is unchanged.

#### Scenario: Rename one marker
- **WHEN** the caller renames the marker at a given bar
- **THEN** only that marker changes and the result is verified

#### Scenario: Editor shows another marker
- **WHEN** the marker editor shows a different marker before writing
- **THEN** the system does not write the new name and reports a failure

#### Scenario: Another marker changed
- **WHEN** the read-back shows that a different marker changed
- **THEN** the system reports a failure listing the unexpected change

### Requirement: Repair incorrect section markers
Existing incorrect section markers SHALL be repaired by renaming the markers whose positions remain correct. If section boundaries change, only affected markers from the original generated set SHALL be removed or created. All unrelated markers SHALL remain unchanged. The repaired markers SHALL be read back before the project is saved, and the project SHALL be saved only with confirmation.

#### Scenario: Repair markers
- **WHEN** some section markers have incorrect names
- **THEN** those markers are corrected, other markers remain unchanged, and the result is read back
