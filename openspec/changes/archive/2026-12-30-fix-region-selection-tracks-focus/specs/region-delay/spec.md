# Spec Delta

## MODIFIED Requirements

### Requirement: Focus the Tracks area
Before deselecting regions to change the selection, the system SHALL focus the Tracks area through Accessibility. It SHALL accept focus only when Logic's actual focused element is a Tracks group or inside one, trying nested Tracks groups when an outer one does not take focus.

#### Scenario: Mixer currently focused
- **WHEN** the Mixer has focus and the caller selects a different region
- **THEN** the system tries each Tracks group, continues past an outer group that leaves focus unchanged, and stops at the inner Tracks group that actually takes focus

#### Scenario: Already focused
- **WHEN** a child of the Tracks group already has focus
- **THEN** the system keeps the current focus
