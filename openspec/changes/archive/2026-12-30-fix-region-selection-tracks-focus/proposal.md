# Proposal: Focus the inner Tracks group before changing region selection

## Why

Changing region delay failed with a bare `StopIteration` when Logic's Mixer had focus, because the Tracks editing commands were missing from the Edit menu. The same problem affected any region operation that had to change the selection.

## What Changes

- Determine Tracks focus from Logic's actual focused element and its ancestors.
- If a Tracks group does not take focus, continue searching nested Tracks groups and verify each attempt.
- Add a regression test for the nested Tracks focus behavior.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- `region-delay`: adds the behavior introduced by this change.

## Impact

Commit `897a619`. Logic exposes nested Accessibility groups both named Tracks. The previous code focused the first one and immediately returned success. The outer group reports success for setting `AXFocused` but leaves focus on the Mixer.
