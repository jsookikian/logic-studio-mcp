## ADDED Requirements

### Requirement: Direct AXMenu Selection for Project Sample Rate
set_project_sample_rate SHALL read and select the target sample rate from the Sample Rate AXPopUpButton's direct AXMenu child when available, avoiding app-wide AX walks.

#### Scenario: Changing project sample rate in Logic 11.2.2
- **WHEN** set_project_sample_rate is called with a supported rate such as 48000
- **THEN** it opens the Sample Rate popup, selects the matching menu item directly, verifies the new AXValue, and closes Project Settings within a few seconds

### Requirement: Control Bar Popover Discovery for Customize Control Bar
control_bar_customize._panels SHALL inspect direct children of the Control Bar AXGroup for AXPopover and AXSheet elements.

#### Scenario: Revealing Autopunch locators via Customize Control Bar
- **WHEN** View > Customize Control Bar and Display opens an AXPopover attached to the Control Bar AXGroup
- **THEN** find_panel locates the popover and toggles the requested checkbox via pure AX
