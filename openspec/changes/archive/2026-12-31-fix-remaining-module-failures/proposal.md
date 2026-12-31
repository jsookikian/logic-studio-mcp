# Fix project-save verifier timeout and Key Commands window leak

## Why
Live verification across the remaining 7 modules (`cases_region_ops`, `cases_track_mgmt`, `cases_extract`, `cases_audit_contract`, `cases_project_files`, `cases_midi`, `cases_silent`) showed:
1. `save_project_as` legitimately takes ~46s and hit the 45s `_PROJECT_PREFIXES` verifier timeout.
2. `bind_key_command` leaked the `Key Command Assignments` floating window open when a requested command name was not found.

## What Changes
- Raise `_PROJECT_PREFIXES` timeout ceiling in `verify/runner.py` from 45.0s to 75.0s.
- Close the Key Commands window in `midi_keycmds.py` before raising `RuntimeError` when a command is not found.

## Impact
- `src/logic_studio_mcp/verify/runner.py`
- `src/logic_studio_mcp/midi_keycmds.py`
