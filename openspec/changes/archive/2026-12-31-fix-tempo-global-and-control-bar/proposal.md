# Fix Tempo Stepping, Global Tracks Visibility, and Control Bar Customization

## Why
- `set_tempo` and `add_tempo_change` stopped after a single +1 BPM step (96.0 -> 97.0) because Logic 11.2.2 rebuilds the Tempo List row's `AXSlider` after each write, leaving the held AX element stale.
- `set_global_tracks` looked for `Show/Hide Global Tracks` instead of Logic 11.2.2's `Track > Global Tracks > Global Tracks` menu item.
- `set_autopunch` and `set_count_in` failed to open Customize Control Bar and Display reliably via control-bar shortcut menus.

## What Changes
- Add a `refetch` callback to `global_tracks._set_slider_number` and pass it from `_edit_value` for tempo edits.
- Include `Global Tracks` in `set_global_tracks` menu item matching.
- Try `View > Customize Control Bar and Display…` first in `control_bar_customize._open_panel`.
