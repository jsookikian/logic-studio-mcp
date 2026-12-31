# Proposal: Match Logic 11.2.2 Key Command Title for Toggle Cycle Mode

## Why
run_key_command failed because DEFAULT_KEY_COMMANDS mapped toggle_cycle to "Cycle Mode", whereas Logic Pro 11.2.2 titles that command "Toggle Cycle Mode" in Key Command Assignments.

## What Changes
- Update DEFAULT_KEY_COMMANDS["toggle_cycle"].logic_name to "Toggle Cycle Mode" in midi_keycmds.py.
- Map the legacy alias "Cycle Mode" to toggle_cycle in resolve_command_spec so callers using either title resolve to "Toggle Cycle Mode".
- Live-verify run_key_command on _lsm_verify_scratch.logicx.
