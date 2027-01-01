## ADDED Requirements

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
