# Proposal: Close Occluding Plugin Windows in _remove_plugin_via_ax

## Why
When insert_chromaglow inserted ChromaGlow, Logic left the floating ChromaGlow plugin window open, which occluded the Mixer channel strip slot list button. _remove_plugin_via_ax did not close occluding plugin windows before opening the slot popup menu, causing AX removal to fail and fall back to a slow MCU bank scan that timed out the insert_chromaglow case at 40s.

## What Changes
- Close open plugin windows in plugins._remove_plugin_via_ax before calling _open_insert_slot_menu on the slot list button.
- Live-verify insert_chromaglow on _lsm_verify_scratch.logicx.
