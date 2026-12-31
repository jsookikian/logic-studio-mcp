# Spec Delta

## ADDED Requirements

### Requirement: UAD plugin processing state
Plugin read and insert results SHALL report when a UAD plugin is in demo, unauthorized, or DSP-disabled state, using a non-screenshot source when one exists. A plugin that is not authorized to process audio SHALL be flagged so the caller does not treat it as working.

#### Scenario: Demo UAD plugin inserted
- **WHEN** a UAD plugin that is not authorized is inserted or listed
- **THEN** the result flags it as demo or unauthorized

#### Scenario: Authorized UAD plugin
- **WHEN** an authorized UAD plugin is listed
- **THEN** the result does not flag it

### Requirement: Fader by track name
`set_fader_db` SHALL accept `track_name` without `channel`. It SHALL resolve the named track and set its fader, refuse Master, and fail clearly when neither `channel` nor `track_name` is given or the name is ambiguous.

#### Scenario: Track name only
- **WHEN** the caller sets a fader with only `track_name` and `db`
- **THEN** the system sets that track's fader and verifies the exact displayed value

#### Scenario: No target
- **WHEN** the caller gives neither `channel` nor `track_name`
- **THEN** the system fails with a message naming the missing arguments

### Requirement: Plugin addressing after slot shifts
Plugin tools SHALL accept a plugin name, optionally with an occurrence such as `Name#2`, so a plugin can be addressed after slot numbers shift. When a numeric slot does not exist, the error SHALL list the current slots with their names.

#### Scenario: Slot out of range
- **WHEN** the caller addresses slot 8 on a track with 7 inserts
- **THEN** the system fails and lists the current slots and plugin names

#### Scenario: Duplicate plugin names
- **WHEN** the caller addresses `Name#2` and the track has two inserts named Name
- **THEN** the system targets the second one

### Requirement: Fresh slot verification for removal
`remove_plugin` SHALL read the target channel's actual plugin slots before and after removal with the same fresh reader. If a required plugin identity cannot be read, the system SHALL report the removal as unverified rather than confirmed.

#### Scenario: Plugin removed
- **WHEN** the fresh remaining slots equal the previous chain without the requested plugin
- **THEN** the removal is confirmed

#### Scenario: Wrong plugin removed
- **WHEN** the fresh remaining slots differ from the previous chain without the requested plugin
- **THEN** the system reports a mismatch
