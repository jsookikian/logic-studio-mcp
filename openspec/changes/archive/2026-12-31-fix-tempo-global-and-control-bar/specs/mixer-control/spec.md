## ADDED Requirements

### Requirement: Reliable Tempo List Stepping, Global Tracks Toggle, and Control Bar Customization
Tempo List slider writes SHALL re-fetch stale AXSlider handles across steps; `set_global_tracks` SHALL recognize Logic 11.2.2's `Track > Global Tracks > Global Tracks` menu item; and `control_bar_customize` SHALL support `View > Customize Control Bar and Display…`.

#### Scenario: Tempo, global tracks, and control bar tools live verification
- **WHEN** `set_tempo`, `add_tempo_change`, `set_global_tracks`, `set_count_in`, and `set_autopunch` run on the scratch project
- **THEN** each change lands and confirms via fresh AX read-back.
