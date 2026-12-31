# Quick samples Specification

## Purpose
Applies a small set of mix changes and renders a short preview of one passage in a single process, comparing that preview with the previous preview of the same passage.

## Requirements

### Requirement: Render a short preview
The quick-sample helper SHALL stop if the open project does not match or any track is soloed. Otherwise it SHALL apply the requested tool calls in order, stopping at the first failure, and bounce the requested range to a timestamped, unnormalized WAV. It SHALL save the project after successful calls unless saving is disabled.

#### Scenario: Change and preview
- **WHEN** the caller gives a valid range and some mix changes
- **THEN** the helper applies the changes and renders that range

#### Scenario: Tool failure
- **WHEN** one requested change fails
- **THEN** the helper stops and does not bounce

### Requirement: Preview output and silence
The quick-sample helper SHALL stop if the rendered sample is below -60 dBFS RMS. Otherwise it SHALL write a 256 kbps AAC `.m4a` with `afconvert` and record the sample and its bar range in the sample index.

#### Scenario: Audible sample
- **WHEN** the rendered sample is above the silence threshold
- **THEN** the helper produces an `.m4a` and indexes the sample

#### Scenario: Silent sample
- **WHEN** the rendered sample is below -60 dBFS RMS
- **THEN** the helper stops with a silent-sample error

### Requirement: Select a preview by section name
The quick-sample helper SHALL accept a section name instead of start and end bars. It SHALL resolve names case-insensitively, preferring an exact match over the first partial match. In-song markers SHALL take precedence; audio-estimated sections SHALL be used only when the song has no markers. A section ends at the next section, or at its own end or the song end if it is last.

#### Scenario: Named marker
- **WHEN** the caller requests `chorus` and a marker is named Chorus 2
- **THEN** the helper bounces from that marker to the following marker

#### Scenario: Unknown section
- **WHEN** the requested section matches nothing
- **THEN** the helper stops before applying changes and lists the available sections

### Requirement: Residual comparison with previous preview
After rendering, the quick-sample helper SHALL align the preview with the most recent other sample of the same bar range and report the difference signal relative to the samples in dB. It SHALL also print total and broad-band differences and the largest 1/3-octave moves. If comparison fails, the helper SHALL say that the change was not checked.

#### Scenario: No previous sample
- **WHEN** no earlier sample exists for the same bar range
- **THEN** the helper reports that there is no earlier sample

### Requirement: Warn only for near-no-op previews
The helper SHALL report a change when total level moves by at least 0.5 dB, a broad band by at least 0.75 dB, or a relevant 1/3-octave band by at least 1.0 dB. Otherwise it SHALL warn below -35 dB residual or for widespread small fluctuations, and report all other residuals as changes.

#### Scenario: Audible narrow change
- **WHEN** a narrow tonal change creates a residual above -35 dB while broad band levels barely change
- **THEN** the helper reports the residual and does not warn that the change is inaudible

#### Scenario: Unchanged render
- **WHEN** two renders differ only by normal variation between repeated renders
- **THEN** the helper warns that the change may be inaudible

#### Scenario: Processing cancels out
- **WHEN** residual is below -10 dB, at least 65% of core bands have residual changes above -22 dB, median local envelope change is at least 0.2 dB, and broad bands move less than 0.5 dB
- **THEN** the helper warns that the change may be inaudible because processing may have cancelled out

### Requirement: Verification stays exact after speedups
Speed improvements to the tools used in a quick round SHALL NOT weaken exact read-back verification. Fixed waits MAY be replaced by polling that stops as soon as the expected state appears, provided the same timeout and failure behavior are kept.

#### Scenario: Polled wait
- **WHEN** a tool waits for a Logic window or value that appears before the previous fixed delay
- **THEN** the tool continues as soon as the state appears and still verifies the final value exactly
