# Mixer control Specification

## ADDED Requirements

### Requirement: Timed fader ride read-back verification
After `write_fader_ride` stops playback, restores the track automation mode, and confirms Master did not move, it SHALL perform a fresh read of the track's volume automation points from Logic's Automation Event List and report `readback_verified` and `readback_point_count` within the ridden bar range without creating any audio bounce.

#### Scenario: Fader ride confirmed by read-back
- **WHEN** `write_fader_ride` writes a volume ride across bars 2 to 4 on an audio track
- **THEN** the response includes `readback_verified=True`, `readback_point_count >= 1`, and `readback_source="automation_event_list"`
