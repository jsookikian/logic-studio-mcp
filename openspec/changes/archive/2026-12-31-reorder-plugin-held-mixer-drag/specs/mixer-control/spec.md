# Spec Delta

## ADDED Requirements

### Requirement: Held Mixer drag is the primary reorder_plugin route
advanced.reorder_plugin SHALL reorder Audio FX plugins with a held left-button drag on the Mixer channel strip, and SHALL verify the result from a fresh plugin listing.

#### Scenario: Move a plugin up or down to a middle slot
- **WHEN** reorder_plugin is called with from_slot and to_slot on a track whose occupied Audio FX slots are contiguous
- **THEN** the held Mixer drag places the plugin at to_slot, the other plugins keep their relative order, and the fresh listing matches that order

#### Scenario: Move a plugin to the last slot
- **WHEN** reorder_plugin moves a plugin downward to the last occupied slot
- **THEN** adjacent held drags move it one slot at a time to the end without leaving an empty source slot

## MODIFIED Requirements

### Requirement: Param-Preserving Remove-and-Reinsert Fallback for reorder_plugin
advanced.reorder_plugin SHALL use remove-and-reinsert only when allow_reinsert is true and the held Mixer drag did not produce the requested order. The default allow_reinsert value SHALL be false, because re-insertion can lose plugin state that is not exposed through Controls view. When the fallback runs, it SHALL snapshot and restore AX-readable parameters and bypass state for affected slots and verify the final slot order.

#### Scenario: Reordering Channel EQ and Compressor on a track in Logic Pro 11.2.2
- **WHEN** reorder_plugin(track, from_slot=1, to_slot=2) is called and the held Mixer drag does not produce the requested order
- **THEN** plugins are removed and re-inserted only if allow_reinsert is true, and otherwise the order is left as the drag left it and the call reports failure

#### Scenario: Drag does not reach the requested order
- **WHEN** the held Mixer drag does not produce the requested order and allow_reinsert is false
- **THEN** reorder_plugin reports failure and does not remove or re-insert plugins

#### Scenario: Caller opts into reinsert
- **WHEN** the held Mixer drag does not produce the requested order and allow_reinsert is true
- **THEN** reorder_plugin removes and re-inserts the affected plugins, restores saved parameters and bypass state, and verifies the final order
