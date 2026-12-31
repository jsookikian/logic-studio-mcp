## ADDED Requirements

### Requirement: Param-Preserving Remove-and-Reinsert Fallback for reorder_plugin
advanced.reorder_plugin SHALL fall back to a param-preserving remove-and-reinsert route when Quartz slot dragging leaves Audio FX plugin order unchanged in Logic Pro 11.2.2, saving and restoring AX-readable parameters and bypass state for affected slots and verifying the final slot order.

#### Scenario: Reordering Channel EQ and Compressor on a track in Logic Pro 11.2.2
- **WHEN** reorder_plugin(track, from_slot=1, to_slot=2) is called and Quartz drag leaves slot order unchanged
- **THEN** the affected slots' parameters and bypass states are snapshotted, plugins are removed and re-inserted in target order, non-default parameters and bypass states are restored and verified, and the final plugin order matches the requested reorder
