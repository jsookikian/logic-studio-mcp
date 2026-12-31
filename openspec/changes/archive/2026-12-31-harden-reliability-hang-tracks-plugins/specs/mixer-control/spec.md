# Mixer control Specification

## ADDED Requirements

### Requirement: Logic health check and hang recovery
`check_logic_health` SHALL probe Logic Pro's Accessibility responsiveness within a bounded timeout and report `healthy`, `hung`, or `not_running` along with any blocking dialogs. `recover_logic_hang` SHALL default to dry run (`confirm=False`), refuse to kill a healthy Logic process, never affect `mcu_daemon`, and terminate only a confirmed-hung Logic process when `confirm=True`.

#### Scenario: Health check on responsive Logic
- **WHEN** Logic Pro is running and responsive and the caller invokes `check_logic_health`
- **THEN** the system returns `status="healthy"` with `pid` and `ax_elapsed_ms`

#### Scenario: Recovery dry run on healthy Logic
- **WHEN** Logic Pro is healthy and the caller invokes `recover_logic_hang(confirm=False)`
- **THEN** the system reports no action needed and does not terminate Logic

### Requirement: Reorder-invariant track IDs
`list_tracks_and_regions` SHALL include a deterministic `track_id` on every returned track that does not depend on the track's 1-based list index and therefore remains unchanged when tracks are reordered.

#### Scenario: Track ID survives reordering
- **WHEN** tracks are listed, a new track is inserted or tracks are reordered, and tracks are listed again
- **THEN** existing tracks keep their exact `track_id` values even when their `index` changes

### Requirement: Occurrence-addressed plugin verification
Plugin postconditions for `toggle_plugin_bypass` and `remove_plugin` SHALL support `Name#n` occurrence addressing (1-based) so duplicate plugins on the same strip verify the requested instance after slot shifts.

#### Scenario: Remove second duplicate plugin by Name#2
- **WHEN** two `Channel EQ` inserts exist on a track and the caller calls `remove_plugin` with `slot_or_name="Channel EQ#2"`
- **THEN** the second instance is removed and the fresh postcondition confirms removal of that exact instance
