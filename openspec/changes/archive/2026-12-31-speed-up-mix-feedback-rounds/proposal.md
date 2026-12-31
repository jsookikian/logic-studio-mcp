# Proposal

## Why
A mix-feedback round (apply a few changes, save, bounce a short sample) takes long enough that Jordan noticed waits. Timing from the quick-sample log shows where the time goes, and the code review looks for redundant reads, fixed sleeps, and repeated plugin-window opens.

## What Changes
- Profile a typical quick round from the quick-sample log and the server log.
- Implement only safe speedups that keep exact read-back verification.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- quick-samples: round timing behavior, if a speedup changes observable behavior.

## Impact
Affects the tools used in quick rounds: plugin parameter writes, Channel EQ, bypass, save, and section bounce.
