# Design

## Live findings on scratch project "Reorder drag scratch"
- A held HID drag on the Mixer shows a floating plugin-name image. Holds of 300 ms, 600 ms, and 1 s all started a drag that Logic accepted.
- Dropping on the centre of another slot highlights that slot and swaps the two plugins.
- Dropping on the boundary between occupied slots shows an insertion line and inserts the dragged plugin there.
- Dropping on the top edge of slot 1 inserts at the top.
- Dropping on the bottom edge of the last slot highlights that slot and swaps. Dropping about 2 px below the last slot drops into the empty slot underneath and leaves the source slot empty.
- The Inspector strip did not reorder in the tested held drag.
- UAD Pultec EQP-1A kept LF Boost 4.50, LF Atten 2.00, and HF Boost 3.00 across upward, downward, adjacent, and top moves. Channel EQ, Gain, Compressor, and Limiter parameters were also unchanged.

## Decisions
- Grab the centre of the slot, which is the plugin name area.
- Re-read the Mixer strip before each drag, because the strip element can briefly report no Audio FX slots after a drag.
- Refuse the drag route when occupied slots are not contiguous, rather than guessing slot geometry around a gap.
