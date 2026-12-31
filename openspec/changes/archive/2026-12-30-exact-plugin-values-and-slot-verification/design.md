# Design

## Decisions
- Compare plugin values exactly after normalizing equivalent units, such as 1 kHz and 1000 Hz. Keep searching until the displayed value is exact. Handle boolean plugin values as exact boolean states.
- Enable exact solving only for plugin calls to shared solvers, leaving unrelated callers unchanged.
- Prefer Inspector slots because Mixer slots can show generic labels and stale bypass states. Temporarily select an arrange track when the Inspector shows another track, and restore the previous selection afterward.
- Auxiliary strips without an arrange track are not available in the Inspector. Read the specific auxiliary slot by opening that slot's window, wait for its actual plugin details, ignore header labels, and close windows opened for the read.
- Do not use the write tool's returned state as verification evidence.

## Alternatives considered
- Only ignore the "View:" label: rejected because Inspector slots directly provide the actual state for most tracks.
- Trust the insertion tool's success flag: rejected because it is not an independent fresh read.
- Repeat insertion after a false failure: rejected because it could add a duplicate plugin.

## Risks
Temporary selection changes the UI, so restore it in a finally block. Auxiliary reads take longer, so open only the slots needed for verification.

## Deferred
Channel EQ cut-slope selection is deferred. Logic exposes only the current slope in the Slope popup's Accessibility menu (for example, "24" and "24 dB/Oct"), so selecting 12 dB/Oct needs another control route.
