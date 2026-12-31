# Proposal: Bounce the full song through its ending and produce a shareable file

## Why

An earlier full bounce cut off the ending of the song because its end was chosen manually. The full-length WAV was also too large to upload for sharing.

## What Changes

- Add the local full-song bounce helper `~/lsm-quick/full_bounce.py`, documented in `AGENTS.md`.
- Compute the end automatically from the last audio and in-song markers.
- Check the rendered tail and extend the bounce once if it is not silent.
- Write a 320 kbps `.m4a` beside the WAV and report loudness, true peak, and clipping.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- `bouncing`: adds the behavior introduced by this change.

## Impact

Commit `cc858ab` documented the helper. The helper itself lives outside the repository in the local `~/lsm-quick` directory and calls the repository's audit and bounce tools. `bounce_section` uses an exclusive end bar.
