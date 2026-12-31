# Tasks

- [x] Implement `health.py` (`check_logic_health`, `recover_logic_hang`) and register both tools in `server.py` with cases in `verify/cases_core.py`
- [x] Implement `track_ids.py` and attach reorder-invariant `track_id` to every track in `list_tracks_and_regions`
- [x] Add `Name#n` parsing to `postconditions_core.py` (`toggle_plugin_bypass` and `_check_remove_plugin`) and update `plugins.py` ambiguity message
- [x] Live-verify on `_lsm_verify_scratch.logicx`: health check + dry-run recovery, `track_id` stability across track creation/reordering, and `Channel EQ#1`/`Channel EQ#2` across open, get_params, bypass, set_param, and remove
