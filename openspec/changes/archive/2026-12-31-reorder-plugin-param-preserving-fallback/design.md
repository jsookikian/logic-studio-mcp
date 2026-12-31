# Design
- Tradeoff documented: reinsert_with_params preserves all AX-readable Controls-view parameters and bypass state with exact read-back verification, at the cost of briefly unloading/reloading the affected suffix plugins (do not use during live playback; custom sidechain/non-parameter internal state should be re-applied if present).
- Only touches slots from min(from_slot, to_slot) onward, leaving earlier slots untouched.
