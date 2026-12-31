# Design

> Retrospective record: this change documents work completed before OpenSpec was adopted. Reasons are reconstructed from the commits, code comments, and project retrospective; rejected alternatives describe options not taken.

## Context

Commit `897a619`. Logic exposes nested Accessibility groups both named Tracks. The previous code focused the first one and immediately returned success. The outer group reports success for setting `AXFocused` but leaves focus on the Mixer.

## Decisions

### 1. Verify actual focus by walking up from the focused element.

A successful Accessibility write does not prove that focus moved. Walking at most 12 ancestors finds whether the focused element is a Tracks group or a child, including groups identified by description.

**Alternative rejected:** Trusting the return value of the Accessibility write. That was the previous behavior and hid the failure.

### 2. Continue to nested Tracks groups and poll briefly.

The inner Tracks group takes focus and makes Edit > Select available. Polling every 10 ms for up to 100 ms returns as soon as focus is confirmed.

**Alternative rejected:** Clicking in the Tracks area to focus it. Mouse clicks are a last resort and are slower across repeated edits.

### 3. Fix the shared region-selection helper.

All region parameter tools that change selection use the same helper, so the fix applies to gain, fades, and delay together.

**Alternative rejected:** Adding a special case inside `set_region_delay`. It would leave the other region tools failing.

## Risks / Trade-offs

- If no Tracks group can take focus, the selection step still retries once and then raises an error if the Edit > Select menu is missing. → Check the returned error and Logic's visible state.
