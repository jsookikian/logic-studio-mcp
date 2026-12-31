# Tasks

## 1. UAD state
- [x] 1.1 Report UAD demo/unauthorized state in plugin read and insert results.
- [x] 1.2 Check whether a DSP-disabled instance state is exposed without screenshots.
- [x] 1.3 Check for a per-SHARC DSP readout; add it or document why not.

## 2. Addressing
- [x] 2.1 Allow `set_fader_db` with `track_name` alone.
- [x] 2.2 Make plugin addressing robust to slot shifts, with clear errors.

## 3. Previous branch
- [x] 3.1 Finish and merge the `remove_plugin` fresh-read verification from the unmerged change.
- [x] 3.2 Fix Channel EQ slopes only if a working no-keyboard route exists.

## 4. Verification
- [x] 4.1 Live-verify on temporary plugins on a spare track and restore the project exactly.
- [x] 4.2 Run tests and `openspec validate --all --strict`, archive this change.
