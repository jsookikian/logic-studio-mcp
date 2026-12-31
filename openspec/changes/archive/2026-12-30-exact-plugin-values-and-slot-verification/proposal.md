# Proposal

## Why
Generic plugin parameter checks accept nearby values and can report success when Logic displays a different value. Insertion and bypass checks can report false failures because Mixer slot labels and bypass states are stale, and the fallback reads incomplete window text such as "View:".

## What Changes
- Require exact plugin parameter and fader postconditions.
- Verify plugin insertion and bypass through fresh Inspector slot reads, with a specific-slot fallback for auxiliary strips.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- mixer-control: exact plugin and fader verification, fresh insert and bypass verification.

## Impact
Affects plugin parameters, Channel EQ, plugin insertion, plugin bypass, and fader verification.
