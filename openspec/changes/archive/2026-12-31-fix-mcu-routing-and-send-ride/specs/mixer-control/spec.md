## ADDED Requirements

### Requirement: MCU Track I/O Menu-Path Normalization and Send-Ride AEL Read-Back
`set_track_input_mcu` and `set_track_output_mcu` SHALL accept both bare labels (`Input 3-4`, `Bus 2`) and AX menu-path strings (`Input > Input 3-4`, `Bus > Bus 2 → ...`), and `write_send_ride` SHALL verify written points via fresh Automation Event List read-back.

#### Scenario: MCU routing and send ride live verification
- **WHEN** `set_track_input_mcu`, `set_track_output_mcu`, and `write_send_ride` run on scratch tracks
- **THEN** all three complete without timing out and confirm via independent read-back.
