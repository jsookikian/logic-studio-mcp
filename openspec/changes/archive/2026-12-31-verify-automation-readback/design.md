# Design: Automation verification by fresh read-back

## Decisions
- Use `automation_ext.read_automation_points(track_name, parameter="volume")` after `write_fader_ride` completes. This reads Logic's Automation Event List directly via AX (zero bounces, zero audio analysis) and closes the window cleanly afterward.
- Filter points to `start_bar - 1 <= bar <= end_bar + 1` so pre-existing automation elsewhere on the track cannot cause a false positive.
- If reading the Event List fails (e.g. a track has no automation lane yet), catch cleanly and set `readback_verified=False` with `readback_warning` rather than crashing after the ride already succeeded and restored the track mode.
- Rejected alternative: bouncing audio before and after the ride to check RMS slope (violates AGENTS.md Rule 3: no extra bounces to verify a write).
