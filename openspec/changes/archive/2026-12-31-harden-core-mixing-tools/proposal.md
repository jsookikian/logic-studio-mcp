# Harden core mixing tools and live verifier

## Why
Live verification on Logic Pro 11.2.2 surfaced several concrete gaps in core mixing tools:
1. `set_pan`, `set_mute`, and `set_solo` still required an MCU `channel` integer even when `track_name` was provided (unlike `set_fader_db`), blocking direct name-only calls on tracks outside the active MCU bank or aux strips.
2. `open_plugin` and `get_plugin_params` reported plugin window header chrome text (such as `"Side Chain:"` on Logic's Compressor) as `plugin_name` instead of the actual plugin name, and `get_plugin_params` could read the first open plugin window instead of the matched window when multiple plugin windows were open.
3. `get_track_automation_mode` and `set_track_automation_mode` failed when the track header's Automation Mode popup was hidden (e.g. when Show Automation is off), instead of falling back to the channel strip automation mode control.
4. Multi-step live verification cases (which perform setup, write, independent read-back, and cleanup) hit artificially low per-case timeouts (5–15s) in `verify/runner.py`, tripping the timeout circuit breaker on passing tools.

## What Changes
- Allow `set_pan`, `set_mute`, and `set_solo` to omit `channel` when `track_name` is provided (routing directly via Inspector AX) and explicitly refuse Master on all three.
- Filter plugin window header chrome labels (such as `"Side Chain:"`, `"View:"`, `"Compare"`) in `_plugin_window_meta` and fall back to the matched insert slot's plugin name in `open_plugin` and `get_plugin_params`; read from the matched window rather than `p_wins[0]`.
- Add channel-strip fallback in `get_track_automation_mode` and `set_track_automation_mode` when the track header does not expose an Automation Mode control.
- Raise `case_timeout_s` category ceilings in `verify/runner.py` so multi-step verification cases do not time out while still catching real hangs.

## Impact
- `src/logic_studio_mcp/server.py`
- `src/logic_studio_mcp/plugins.py`
- `src/logic_studio_mcp/automation_ext.py`
- `src/logic_studio_mcp/verify/runner.py`
- Live verification cases on `_lsm_verify_scratch.logicx`
