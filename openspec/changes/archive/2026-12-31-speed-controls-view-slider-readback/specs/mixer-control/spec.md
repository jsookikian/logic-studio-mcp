## ADDED Requirements

### Requirement: Fast Exact Readback of Controls-View Slider Displays
plugins.set_plugin_param SHALL read a Controls-view slider's display string from the row slider that exposes AXValueDescription instead of reparsing the whole Controls table on every solver probe, while keeping exact display matching and writing AXValue to the same control as before.

#### Scenario: Setting a Channel EQ band gain by display value
- **WHEN** set_plugin_param is called for a Channel EQ band parameter with value_display
- **THEN** the solver reads each probe's display from the description slider, the final display equals the requested value exactly, and the call completes substantially faster than reparsing the table per probe

### Requirement: open_plugin Does Not Close an Already-Open Window on Generic Slot Labels
plugins.open_plugin SHALL recognize an already-open plugin window when the Mixer slot label is the generic "audio plug-in" and a numeric slot is requested, and SHALL reopen the window if pressing the insert's open button closed it.

#### Scenario: Consecutive set_plugin_param calls on the same numeric slot
- **WHEN** set_plugin_param is called twice in a row on Bass slot 1 while the Channel EQ window from the first call is still open
- **THEN** the second call reuses or reopens the Channel EQ window and completes instead of failing with "Plugin window ... did not open"
