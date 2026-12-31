## ADDED Requirements

### Requirement: Non-Occluded Plugin Slot Removal
_remove_plugin_via_ax SHALL close open floating plugin windows before opening the target slot's list menu so newly inserted plugins can be removed reliably via AX without falling back to MCU.

#### Scenario: Removing a plugin whose floating window is open
- **WHEN** remove_plugin is called immediately after insert_chromaglow leaves the ChromaGlow window open
- **THEN** _remove_plugin_via_ax closes the floating window, opens the slot list menu, selects No Plug-in, and verifies removal via AX
