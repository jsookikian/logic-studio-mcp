# Design: Project-save verifier ceiling and Key Commands cleanup

## Decisions
- Raise `_PROJECT_PREFIXES` to 75.0s so `save_project_as` completes without false timeout.
- Close the Key Commands window before raising on missing command in `midi_keycmds.py`, honoring AGENTS.md Rule 2 (no leaked UI).
- Tested and reverted two non-improving attempts (`tracks_mgmt.move_track` left-edge drag coordinates and `file_ops.py` leaf-click override) per AGENTS.md Rule 11.
