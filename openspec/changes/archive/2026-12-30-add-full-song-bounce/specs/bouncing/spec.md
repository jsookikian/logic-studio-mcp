# Spec Delta

## ADDED Requirements

### Requirement: Full-song bounce preconditions
The full-song bounce helper SHALL stop before bouncing if the open project does not match the requested project or if any track is soloed. It SHALL also stop if a called tool fails or no bounce file is produced.

#### Scenario: Wrong project
- **WHEN** the open project differs from the requested project
- **THEN** the helper stops without bouncing

#### Scenario: Solo active
- **WHEN** at least one track is soloed
- **THEN** the helper stops and names the soloed tracks

### Requirement: Automatic full-song end
The full-song bounce SHALL start at bar 1 and, unless the caller gives an exclusive end bar, end at the later of the bar covering the last audio plus a tail (default 4 seconds) and the bar after the last in-song marker. Markers more than one bar past the end of the audio MUST be ignored. An explicit end bar SHALL override the automatic end.

#### Scenario: Automatic ending
- **WHEN** the caller requests a full bounce without an end bar
- **THEN** the helper computes the end from the last audio plus 4 seconds and the in-song markers

#### Scenario: Stale marker after the song
- **WHEN** a marker lies well after the last audio
- **THEN** that marker does not extend the bounce

#### Scenario: Explicit end
- **WHEN** the caller gives an end bar
- **THEN** the helper uses that end bar for the first bounce

### Requirement: Tail silence check
The full-song bounce SHALL measure the RMS of the last 2 seconds of the rendered WAV. If it is above -50 dBFS, the helper SHALL extend the end once by the greater of 2 bars and 4 seconds, bounce again, and warn if the new ending is still above -50 dBFS.

#### Scenario: Silent tail
- **WHEN** the last 2 seconds are at or below -50 dBFS RMS
- **THEN** the helper keeps the bounce without rendering again

#### Scenario: Tail still audible
- **WHEN** the last 2 seconds are above -50 dBFS RMS
- **THEN** the helper extends and re-bounces once, and reports `tail_silent`

### Requirement: Full-song delivery files
The full-song bounce SHALL write a WAV with normalization Off and a 320 kbps AAC `.m4a` converted from it with macOS `afconvert`. It SHALL report file paths, end bar, duration, tail measurements, integrated LUFS, true peak, and clipped samples. It MUST NOT upload the files itself. Reusing a name replaces that name's existing WAV.

#### Scenario: Completed full bounce
- **WHEN** a full bounce finishes
- **THEN** the helper returns the WAV and `.m4a` paths and the analysis of the rendered WAV
