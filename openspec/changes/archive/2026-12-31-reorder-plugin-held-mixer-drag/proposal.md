# Proposal: Held Mixer drag for reorder_plugin

## Why
reorder_plugin tried one short Quartz drag and then removed and re-inserted plugins. That fallback can lose UAD internal state that Controls view does not expose. A held mouse-down drag on the Mixer Audio FX slots is accepted by Logic Pro 11.2.2 and keeps plugin parameters.

## What Changes
- Make a held Mixer drag the primary reorder_plugin route: HID event source, mouseDown with clickState 1, hold about 600 ms, 30 left-mouse-dragged steps with the button down, pause about 600 ms over the drop point, then mouseUp.
- Drop on insertion boundaries: moving up uses the top edge of the target slot; moving down to a slot that is not last uses the bottom edge of the target slot.
- Moving down to the last occupied slot uses adjacent lower-half swaps, because dropping on or just below the last slot swaps the ends or leaves the source slot empty.
- Keep remove-and-reinsert only when allow_reinsert=True and the drag did not produce the requested order.
- Verify the final order with a fresh plugin listing.
