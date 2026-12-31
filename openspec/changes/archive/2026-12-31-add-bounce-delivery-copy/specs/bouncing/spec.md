# Bouncing Specification

## ADDED Requirements

### Requirement: Optional compressed delivery copy
`bounce_section` SHALL accept `delivery_copy` (`False`, `True`/`"always"`, or `"auto"`). When `True`/`"always"`, or when `"auto"` and the rendered WAV exceeds 100 MiB, the system SHALL convert the rendered WAV to a 320 kbps AAC `.m4a` alongside the WAV using macOS `afconvert -f m4af -d aac -b 320000`, keeping the WAV intact and returning the `.m4a` path and size in `delivery_copy`.

#### Scenario: Explicit delivery copy on WAV bounce
- **WHEN** the caller runs `bounce_section(..., file_format="wav", delivery_copy=True)`
- **THEN** both the WAV and a companion 320 kbps AAC `.m4a` are written and reported in the result

#### Scenario: Auto delivery copy under 100 MiB
- **WHEN** the caller runs `bounce_section(..., file_format="wav", delivery_copy="auto")` and the WAV is under 100 MiB
- **THEN** no `.m4a` is generated and `exceeds_100mb` is `False`
