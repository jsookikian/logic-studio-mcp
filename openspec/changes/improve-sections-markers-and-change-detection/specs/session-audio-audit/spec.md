# Spec Delta

## MODIFIED Requirements

### Requirement: Sections from audio
When the song has no markers, the audit SHALL estimate sections from the recorded audio and name them Intro, Verse N, Chorus N, Bridge, Interlude, Jam, Solo, or Outro. Repeated verses and choruses SHALL be numbered in timeline order. Each section SHALL have a start bar and an exclusive end bar.

#### Scenario: No markers
- **WHEN** the audit finds no markers in the song
- **THEN** the section source is `audio` and every estimated section uses the standard vocabulary

#### Scenario: Instrumental jam
- **WHEN** a passage contains sustained playing by the whole band without a lead vocal or a single featured instrument
- **THEN** the audit labels that passage as a Jam

#### Scenario: Existing markers preserved
- **WHEN** the song already contains markers
- **THEN** the audit uses the existing marker names
