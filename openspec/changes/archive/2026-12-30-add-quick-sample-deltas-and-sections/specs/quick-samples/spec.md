# Spec Delta

## ADDED Requirements

### Requirement: Select a preview by section name
The quick-sample helper SHALL accept a section name instead of start and end bars. It SHALL resolve names case-insensitively, preferring an exact match over the first partial match. In-song markers SHALL take precedence; audio-estimated sections SHALL be used only when the song has no markers. A section ends at the next section, or at its own end or the song end if it is last.

#### Scenario: Named marker
- **WHEN** the caller requests `chorus` and a marker is named Chorus 2
- **THEN** the helper bounces from that marker to the following marker

#### Scenario: Unknown section
- **WHEN** the requested section matches nothing
- **THEN** the helper stops before applying changes and lists the available sections

### Requirement: Compare with previous preview
After rendering, the quick-sample helper SHALL print level differences against the most recent other sample of the same bar range, for the whole signal and for six bands: 20-60, 60-150, 150-400, 400-2000, 2000-6000, and 6000-16000 Hz. If no band differs by at least 0.75 dB, it SHALL warn that the change may be inaudible.

#### Scenario: Small change
- **WHEN** every band differs from the previous sample by less than 0.75 dB
- **THEN** the helper prints the differences and a warning

#### Scenario: No previous sample
- **WHEN** no earlier sample exists for the same bar range
- **THEN** the helper reports that there is no earlier sample
