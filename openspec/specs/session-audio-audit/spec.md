# session-audio-audit Specification

## Purpose

Audits a session's recorded audio before mixing to find missing, silent, clipped, or misaligned sources, and identifies the song's sections and ending.

## Requirements

### Requirement: Locate and read session audio
`audit_session_audio` SHALL analyze WAV and AIFF files from an explicit audio directory or, failing that, from the project bundle or the files referenced by its metadata. It SHALL return an error when no audio files are found. Tempo and meter SHALL come from caller arguments, then project metadata, then defaults of 120 BPM and 4 beats per bar.

#### Scenario: External audio
- **WHEN** the caller passes an audio directory outside the project
- **THEN** the system analyzes the files in that directory

#### Scenario: No audio found
- **WHEN** no supported audio files are found
- **THEN** the system returns `ok` false with an error

### Requirement: Audit safety
The audit SHALL never change the mix. By default it SHALL read tracks, regions, and markers from Logic, and `use_logic=false` SHALL analyze disk files only. A Logic read that fails SHALL be recorded as a note.

#### Scenario: Default audit
- **WHEN** the caller runs the audit with default arguments
- **THEN** the system returns its report without changing Logic

### Requirement: Missing and silent audio
The audit SHALL report each file's peak, RMS, and first and last active audio. A file with peak below -60 dBFS SHALL be silent. When Logic tracks are available, it SHALL report tracks with no audio region, no matching file, or a silent file, excluding Master, outputs, and buses, and listing empty muted tracks separately.

#### Scenario: Track without regions
- **WHEN** a source track has no audio region
- **THEN** the audit lists that track with the issue `no audio region`

### Requirement: Clipped sources
The audit SHALL report files whose sample peak is at or above -0.1 dBFS, with the peak and the counts of clipped samples and consecutive clipped runs.

#### Scenario: Clipped file
- **WHEN** a file reaches -0.1 dBFS or higher
- **THEN** the audit lists the file as clipped

### Requirement: Paired microphone alignment
The audit SHALL compare caller-specified pairs, or pairs inferred from complementary file names, using 40-150 Hz cross-correlation within 30 ms. It SHALL report which microphone arrives later and whether polarity is inverted, and recommend a delay in ticks and a polarity change for the second microphone without applying them.

#### Scenario: Second microphone early
- **WHEN** the second microphone leads the first
- **THEN** the audit recommends a positive delay for the second microphone

#### Scenario: Inverted polarity
- **WHEN** the strongest correlation between the pair is negative
- **THEN** the audit reports inverted polarity and recommends inverting the second microphone

### Requirement: Sections from audio
When the song has no markers, the audit SHALL estimate sections from the recorded audio and name them Intro, Verse, Chorus, Bridge, Interlude, Jam, Solo, or Outro. Verses and choruses SHALL always be numbered in timeline order; Bridge, Interlude, Jam, and Solo SHALL be numbered when repeated. Each section SHALL have a start bar, an exclusive end bar, `confidence`, `low_confidence`, and `reason`.

#### Scenario: No markers
- **WHEN** the audit finds no markers in the song
- **THEN** the section source is `audio` and every estimated section uses the standard vocabulary

#### Scenario: Uncertain vocal sections
- **WHEN** vocal sections have similar energy and cannot be reliably distinguished
- **THEN** those sections are marked `low_confidence` and listed in `low_confidence_sections`

#### Scenario: Existing markers preserved
- **WHEN** the song already contains markers
- **THEN** the audit uses the existing marker names

### Requirement: Sections from markers
When the song has markers, the audit SHALL use them, in timeline order, as the section map, ending each section at the next marker. It MUST ignore markers more than one bar past the end of the audio for the section map and the recommended end, and note them in the report.

#### Scenario: Existing markers
- **WHEN** the song contains markers
- **THEN** the section source is `markers` and each marker starts a section

#### Scenario: Marker beyond audio
- **WHEN** a marker is far beyond the last audio
- **THEN** the audit reports that marker as outside the song and ignores it

### Requirement: Recommended end bar
The audit SHALL report the time of the last 100 ms block above -60 dBFS RMS across the files and recommend an exclusive end bar after adding the requested tail, 4 seconds by default. An in-song marker at or after that bar SHALL extend the recommendation to include that marker's bar.

#### Scenario: Default tail
- **WHEN** the caller does not specify a tail
- **THEN** the recommended end covers the last audio plus 4 seconds

### Requirement: Optional section marker writing
Only when `write_markers=true`, and only when Logic reports no markers inside the song, the audit SHALL create markers for the estimated sections. It MUST NOT delete or overwrite existing markers. If markers cannot be read, it MUST NOT write any.

#### Scenario: Song already has markers
- **WHEN** the caller requests marker writing and the song has markers
- **THEN** the audit leaves the markers unchanged and reports why

#### Scenario: Markers unreadable
- **WHEN** the caller requests marker writing but existing markers cannot be read
- **THEN** the audit writes no markers

### Requirement: Verify written markers
After creating markers, the audit SHALL read all markers back, retry renaming a misnamed marker at most twice, and report success only if every requested name is on its requested bar, no requested name is on another bar, and all preexisting markers remain.

#### Scenario: Name on wrong bar
- **WHEN** a created marker name appears on a different bar
- **THEN** the audit reports the marker write as unsuccessful and lists the mismatch

### Requirement: Distinguish vocal and instrumental sections
The audit SHALL split sustained changes in vocal intensity within a sung passage and distinguish verses from choruses using vocal and band energy and repeated vocal energy contours. A long instrumental passage SHALL be a Jam, a short instrumental link between vocal sections SHALL be an Interlude, a distinct later vocal section matching neither verse nor chorus SHALL be a Bridge, and an instrumental passage SHALL be a Solo only when one melodic instrument clearly leads.

#### Scenario: Instrumental jam
- **WHEN** a long passage contains sustained playing by the whole band without vocals
- **THEN** the audit labels that passage as a Jam

#### Scenario: Short instrumental link
- **WHEN** a short instrumental passage with no clearly leading instrument connects two vocal sections
- **THEN** the audit labels it as an Interlude

#### Scenario: Leading instrument
- **WHEN** one melodic instrument clearly leads in a moderate-length instrumental passage between vocal sections
- **THEN** the audit labels that passage as a Solo
