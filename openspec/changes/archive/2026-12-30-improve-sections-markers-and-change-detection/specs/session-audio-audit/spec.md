# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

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
