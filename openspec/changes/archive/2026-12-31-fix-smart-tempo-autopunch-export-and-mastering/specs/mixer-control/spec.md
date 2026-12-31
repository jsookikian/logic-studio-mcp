## ADDED Requirements

### Requirement: Non-Intrusive Smart Tempo Reading
`_read_smart` SHALL read popup control values from `AXValue`/`ui.display` first and SHALL only open a popup menu if the displayed value is empty.

#### Scenario: Reading Smart Tempo settings in Logic 11.2.2
- **WHEN** `set_smart_tempo` reads settings before and after an edit
- **THEN** it reads `AXValue` directly without opening unrelated popup menus and completes well within timeout

### Requirement: Single-Attempt Control Bar Customize Panel Open
`control_bar_customize._open_panel` SHALL NOT open the display popup fallback when `View > Customize Control Bar and Display…` has already opened the panel.

#### Scenario: Autopunch reveals hidden punch locators
- **WHEN** `set_autopunch` opens the Customize Control Bar panel via the View menu
- **THEN** it proceeds directly to the opened panel without invoking the display popup fallback

### Requirement: Mastering Assistant AX Compatibility
`mastering._read_control` SHALL parse comma-repeated `Character` values from `AXValue` without opening a popup menu, and `_analysis_state` SHALL recognize `Reanalyze` exposed as an `AXCheckBox`.

#### Scenario: Reading Mastering Assistant settings in Logic 11.2.2
- **WHEN** `get_mastering_assistant` or `set_mastering_assistant` reads `Character` with `AXValue='Transparent, Transparent'`
- **THEN** it returns `'Transparent'` directly without raising `PopupMenuError`
