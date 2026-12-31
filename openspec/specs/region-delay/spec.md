# Region delay Specification

## Purpose
Sets the Region Inspector delay of a single audio region, in Logic ticks, and verifies the resulting region selection and delay.

## Requirements

### Requirement: Target a single region
Before changing a region's parameters, the system SHALL select the region identified by track and region index. Without a track, it SHALL use an explicit region index on the single selected track or, if no index is given, the current selection. It MUST refuse to write unless exactly one region is selected.

#### Scenario: Named track
- **WHEN** the caller names a track and region index
- **THEN** that region is selected and the returned selection shows whether only that region is selected

#### Scenario: Ambiguous selection
- **WHEN** several regions remain selected
- **THEN** the system raises an error and does not change any region

### Requirement: Focus the Tracks area
Before deselecting regions to change the selection, the system SHALL focus the Tracks area through Accessibility. It SHALL accept focus only when Logic's actual focused element is a Tracks group or inside one, trying nested Tracks groups when an outer one does not take focus.

#### Scenario: Mixer currently focused
- **WHEN** the Mixer has focus and the caller selects a different region
- **THEN** the system tries each Tracks group, continues past an outer group that leaves focus unchanged, and stops at the inner Tracks group that actually takes focus

#### Scenario: Already focused
- **WHEN** a child of the Tracks group already has focus
- **THEN** the system keeps the current focus

### Requirement: Exclusive region selection
When the target region is not already the only selected region, the system SHALL clear any existing selection with Edit > Select > Deselect All and then select the target. When the target is already the only selection, the system SHALL leave it selected. If the first selection leaves nothing selected, it SHALL try once more.

#### Scenario: Target already selected
- **WHEN** the requested region is already the only selected region
- **THEN** the system does not toggle its selection

#### Scenario: Multiple regions selected
- **WHEN** several regions are selected and the caller requests one region
- **THEN** the system deselects all regions, selects the requested one, and reads back the selection

### Requirement: Set delay in ticks
`set_region_delay` SHALL set the Region Inspector Delay to the requested number of ticks, rounding to an integer and accepting a string containing a number. Positive values delay the region and negative values advance it. It MUST reject unparseable values and values outside the control's range.

#### Scenario: Negative delay
- **WHEN** the caller sets the delay to -4
- **THEN** the Region Inspector Delay is set to -4 ticks

#### Scenario: Out of range
- **WHEN** the requested delay is outside the control's minimum or maximum
- **THEN** the system raises an error without writing the value

### Requirement: Verify delay and restore Inspector
After writing a delay, the system SHALL read the Region Inspector again and report the requested ticks, the before and after state, and `verified` as true only when the read-back equals the requested ticks. If it expanded the Inspector's additional parameters, it SHALL collapse them again.

#### Scenario: Delay applied
- **WHEN** the caller sets a valid delay while the additional Inspector parameters are collapsed
- **THEN** the system reads back the new delay, collapses the additional parameters, and reports whether the value matches
