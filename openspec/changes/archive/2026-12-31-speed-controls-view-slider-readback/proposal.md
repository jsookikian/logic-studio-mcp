# Proposal: Fast Controls-View Slider Readback for set_plugin_param

## Why
On the real F Minor bench copy, set_plugin_param on a Bass Channel EQ band (Controls view) took ~9.5-11.7 s, versus a Dec 30 evening median of ~5.2 s for the same Bass slot-1 EQ writes. Profiling showed ~5.2 s inside the display solver: Logic's Channel EQ Controls rows contain two AXSliders, and only the inner one (inside an AXGroup) exposes AXValueDescription. _parse_controls_rows stored the outer slider (sliders[-1]) as _control, so every solver probe's AXValueDescription read returned None and fell back to reparsing the entire 43-row Controls table (~0.4 s per probe, ~12 probes).

## What Changes
- _parse_controls_rows records the slider that carries AXValueDescription as _desc_control alongside _control (writes still go to the existing _control).
- _set_plugin_param_ax's _read_desc reads AXValueDescription from _desc_control first, and only reparses the table if neither slider exposes a description.
- Exact-value behavior is unchanged: the same display strings are read and compared exactly.

## Also: open_plugin toggles an already-open plugin window closed for numeric slots
On the F Minor bench copy, Mixer insert slots are labeled generically ("audio plug-in"). For numeric slot_or_name, _strip_slots_for_lookup keeps those generic labels, so open_plugin cannot recognize that the requested plugin's window is already open (left open by the previous set_plugin_param). It then presses the insert's open button, which closes the window, and fails with "Plugin window for 'audio plug-in' on 'Bass' did not open". Seen live 3 times during the benchmark.

### Additional change
- When the matched slot label is generic and plugin windows are open, resolve the real insert names (cached TouchOSC names, else TouchOSC lookup) before matching already-open windows.
- If pressing the open button leaves no plugin window although plugin windows were open before the press (the press closed the target window), press once more to reopen it and wait for the window.
