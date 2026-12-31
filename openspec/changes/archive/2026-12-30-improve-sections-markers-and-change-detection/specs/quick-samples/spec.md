# Spec Delta

## ADDED Requirements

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

## REMOVED Requirements

### Requirement: Compare with previous preview
**Reason**: The six broad frequency bands and the fixed 0.75 dB threshold miss narrow, stereo, phase, and time-varying changes.
**Migration**: Use "Residual comparison with previous preview" and "Warn only for near-no-op previews" on the same pair of preview files.
