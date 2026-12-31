# Proposal

## Why
Several tool gaps cost time during the mix session:
- A UAD Ampeg SVT-3 Pro was in demo and passed audio through unprocessed, and no tool reported it.
- `get_apollo_status` reports only total DSP load, not per-SHARC load.
- `set_fader_db` and `set_mute` fail when called with `track_name` alone because `channel` is required.
- Plugin slot numbers shift after a removal, so a later call with the old slot number failed.
- An earlier unmerged change tried to fix false failures from `remove_plugin` and Channel EQ cut slopes.

## What Changes
- Report UAD demo, unauthorized, or DSP-disabled state in plugin read and insert results.
- Add a per-SHARC DSP readout if Apollo or UAD exposes one; otherwise document why not.
- Let `set_fader_db` work with `track_name` alone.
- Make plugin addressing robust to slot shifts, with clear errors.
- Finish the `remove_plugin` fresh-read verification; fix EQ slopes only if a working route exists.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- mixer-control: UAD plugin state reporting, fader addressing by track name, plugin addressing, removal verification.

## Impact
Affects plugin reads and inserts, Apollo status, fader writes, and plugin slot addressing.
