# Bouncing Specification

## Purpose
Renders a bar range or an entire song from Logic Pro to audio files and checks the resulting files, including the full song's ending.

## Requirements

### Requirement: Bounce a bar range
`bounce_section` SHALL render a range from the open project through Logic's Bounce dialog and save panel using Accessibility. The end position is exclusive. Supported formats are WAV, AIFF, CAF, and MP3; defaults are WAV, Offline mode, normalization Off, and no included audio tail. The system MUST reject an end that is not after the start.

#### Scenario: Bounce eight bars
- **WHEN** the caller bounces from bar 1 to bar 9
- **THEN** the system configures the Bounce dialog from bar 1 to bar 9, covering eight bars

#### Scenario: Invalid range
- **WHEN** the caller gives an end that is not after the start
- **THEN** the system raises an error before opening the dialog

#### Scenario: Dialog failure
- **WHEN** an error occurs during bouncing
- **THEN** the system cancels open modal dialogs and raises the error

### Requirement: Verify bounced file
After `bounce_section`, the system SHALL inspect the file it wrote and confirm the bounce only if the file exists, is larger than 1 KB, has a positive duration, and has a peak above -120 dBFS.

#### Scenario: Silent bounce
- **WHEN** the written bounce is silent
- **THEN** the bounce postcondition reports a mismatch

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

### Requirement: Optional compressed delivery copy
`bounce_section` SHALL accept `delivery_copy` (`False`, `True`/`"always"`, or `"auto"`). When `True`/`"always"`, or when `"auto"` and the rendered WAV exceeds 100 MiB, the system SHALL convert the rendered WAV to a 320 kbps AAC `.m4a` alongside the WAV using macOS `afconvert -f m4af -d aac -b 320000`, keeping the WAV intact and returning the `.m4a` path and size in `delivery_copy`.

#### Scenario: Explicit delivery copy on WAV bounce
- **WHEN** the caller runs `bounce_section(..., file_format="wav", delivery_copy=True)`
- **THEN** both the WAV and a companion 320 kbps AAC `.m4a` are written and reported in the result

#### Scenario: Auto delivery copy under 100 MiB
- **WHEN** the caller runs `bounce_section(..., file_format="wav", delivery_copy="auto")` and the WAV is under 100 MiB
- **THEN** no `.m4a` is generated and `exceeds_100mb` is `False`

### Requirement: WAV Bounce Completion Is Detected From the File Header
bounce_section SHALL treat a .wav bounce as complete only when the file size equals the RIFF chunk size + 8 and the file extends past the end of the data chunk, and SHALL NOT rely on a short stable-size interval that can fire during Logic's initial header pause. When that header check proves completion, bounce_section SHALL NOT wait on Accessibility dialog queries before moving the finished file.

#### Scenario: 10-bar WAV quick sample
- **WHEN** bounce_section bounces bars 136-146 to a .wav
- **THEN** the returned file has the same format, duration, and trailing metadata chunks as before, and the call does not spend the post-render Accessibility confirmation time

#### Scenario: Include Audio Tail
- **WHEN** bounce_section bounces with include_audio_tail=true
- **THEN** the completion check waits until the tail and trailing metadata are written, and the bounced duration still includes the tail

### Requirement: Bounce Reports the Real File Path
`bounce_section` SHALL save to the requested folder and confirm it, or return the path where Logic really saved the file. It SHALL NOT report a missing file when Logic wrote it to another folder.

#### Scenario: Save panel keeps the last-used folder
- **WHEN** Logic's save panel stays on a different folder from `output_path`
- **THEN** the system corrects the folder or returns the path of the file that was written

### Requirement: Stray Solos Are Reported Before a Bounce
Before bouncing, the system SHALL report any soloed track, and SHALL NOT bounce unless the caller has allowed the solo.

#### Scenario: One track is soloed
- **WHEN** a track is soloed and the caller requests a bounce without allowing solos
- **THEN** the system names the soloed track and does not bounce
