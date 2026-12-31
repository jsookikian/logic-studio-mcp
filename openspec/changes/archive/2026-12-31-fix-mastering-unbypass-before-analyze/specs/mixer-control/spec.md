## ADDED Requirements

### Requirement: Automatic Unbypass Before Mastering Assistant Analysis
mastering.analyze_mastering_assistant SHALL detect when Mastering Assistant is bypassed (Plug-in On/Off AXCheckBox value 0) and enable it via AXPress before attempting to press Reanalyze when confirm=True.

#### Scenario: Running analyze_mastering_assistant while Mastering Assistant is bypassed
- **WHEN** analyze_mastering_assistant(confirm=True) is called while Mastering Assistant is bypassed on Output
- **THEN** the tool enables the plugin via its header Plug-in On/Off AXCheckBox, Reanalyze becomes enabled, analysis runs to completion, and updated parameters are read back
