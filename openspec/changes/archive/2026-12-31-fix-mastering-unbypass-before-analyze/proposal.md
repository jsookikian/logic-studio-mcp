# Proposal: Unbypass Mastering Assistant Before Pressing Reanalyze

## Why
In Logic Pro 11.2.2, when the Mastering Assistant plugin on Stereo Out / Output is bypassed (Plug-in On/Off button = 0), Logic disables the Reanalyze AXCheckBox (AXEnabled = False), causing analyze_mastering_assistant to fail with "Mastering Assistant analysis button is unavailable".

## What Changes
- In mastering.analyze_mastering_assistant (when confirm=True and Reanalyze is disabled), inspect the Mastering Assistant window header's Plug-in On/Off AXCheckBox (AXHelp containing "Plug-in On/Off") and press it to enable the plugin before re-checking _analysis_state.
- Live-verify analyze_mastering_assistant on _lsm_verify_scratch.logicx.
