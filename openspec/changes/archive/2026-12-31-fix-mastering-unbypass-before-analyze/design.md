# Design
- Pure-AX: locates the plugin header AXCheckBox whose AXHelp mentions "Plug-in On/Off" and whose AXValue == 0, performs AXPress, waits briefly, and re-reads _analysis_state.
- Never alters plugin state on dry runs (confirm=False).
