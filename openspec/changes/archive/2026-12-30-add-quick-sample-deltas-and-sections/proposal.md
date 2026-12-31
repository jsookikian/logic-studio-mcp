# Proposal: Compare quick samples and select them by section name

## Why

Short previews are the main way to iterate on a mix, but some preview changes were too small to hear, and finding the bar range of a section by hand slowed each iteration.

## What Changes

- Let the local quick-sample helper `~/lsm-quick/quick_sample.py` accept a section name.
- Add `section_resolve.py` to resolve marker names, or audio-estimated sections, to bar ranges.
- Print differences in six frequency bands and overall level against the previous sample of the same range, with a warning below 0.75 dB.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- `quick-samples`: adds the behavior introduced by this change.

## Impact

Commit `cc858ab` added section resolution and documented the local helper. The helper lives outside the repository in `~/lsm-quick` and already applied changes and bounced one short sample in a single process.
