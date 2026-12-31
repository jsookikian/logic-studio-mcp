# Spec Delta

## ADDED Requirements

### Requirement: Residual comparison with previous preview
After rendering, the quick-sample helper SHALL compare the preview with the most recent other sample of the same bar range by aligning both signals and measuring their residual. It SHALL warn that the change may be inaudible only when the residual is below a threshold calibrated against unchanged and changed renders.

#### Scenario: Audible narrow change
- **WHEN** a narrow tonal change creates a residual above the calibrated threshold while broad band levels barely change
- **THEN** the helper reports the residual and does not warn that the change is inaudible

#### Scenario: Unchanged render
- **WHEN** two renders differ only by normal variation between repeated renders
- **THEN** the helper warns that the change may be inaudible

#### Scenario: No previous sample
- **WHEN** no earlier sample exists for the same bar range
- **THEN** the helper reports that there is no earlier sample

## REMOVED Requirements

### Requirement: Compare with previous preview
**Reason**: The six broad frequency bands and the fixed 0.75 dB threshold miss narrow, stereo, phase, and time-varying changes.
**Migration**: Use "Residual comparison with previous preview" on the same pair of preview files.
