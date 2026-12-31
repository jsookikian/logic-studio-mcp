# Tasks

- [x] Allow `set_pan`, `set_mute`, and `set_solo` to accept `track_name` without `channel` and reject Master
- [x] Fix `_plugin_window_meta`, `open_plugin`, and `get_plugin_params` so Compressor and other sidechain plugins report their real plugin name and read from the matched window
- [x] Add channel-strip fallback to `get_track_automation_mode` and `set_track_automation_mode`
- [x] Adjust `case_timeout_s` ceilings in `verify/runner.py` for multi-step verification cases
- [x] Live-verify all fixes on `_lsm_verify_scratch.logicx` (including `set_mute`/`set_pan`/`set_solo` by `track_name`, Aux fader/pan, Compressor name + Auto Gain Off, `insert_plugin` Gain, automation mode/points, and the core verify modules)
