# Proposal: Improve section names, marker renaming, and preview change detection

## Why

The initial section estimates use imprecise labels, marker renaming has renamed different markers than requested, and the six-band preview comparison often misses changes that are audible or flags meaningful edits as possibly inaudible. These problems reduce trust in the audit and in quick previews.

## What Changes

- Name estimated sections using a standard musical vocabulary: Intro, Verse 1, Verse 2, Chorus 1, Chorus 2, Bridge, Interlude, Jam, Solo, and Outro.
- Fix marker renaming so that only the requested marker changes, and verify this by reading all markers back.
- Repair the existing incorrect section markers and save the repaired project, with the user's confirmation for saving.
- Make the Inspector fader fallback stop only at the exact requested value.
- Replace the coarse band check with a calibrated comparison of the residual signal between two previews of the same range.

## Capabilities

### New Capabilities
- `marker-editing`: Renaming individual timeline markers and repairing incorrectly named section markers.

### Modified Capabilities
- `session-audio-audit`: changes how audio-estimated sections are named.
- `quick-samples`: replaces the band-based warning with a calibrated residual-signal check.
- `mixer-control`: makes the Inspector fader fallback land on the exact requested value.

## Impact

`src/logic_studio_mcp/audio_audit.py`, `src/logic_studio_mcp/marker_edit.py`, the local quick-sample helper `~/lsm-quick/quick_sample.py`, and the corresponding notes in `AGENTS.md`. Implemented in commit `0f71819` and integrated with OpenSpec on `live-fixes`.
