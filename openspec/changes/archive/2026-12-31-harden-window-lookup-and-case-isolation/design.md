# Design
- `ensure_tracks_window_main`: up to 4 attempts (0.15s sleep between retries), checking `AXWindows` plus `AXMainWindow`/`AXFocusedWindow` fallback when `AXWindows` is transiently empty.
- `runner.py`: close open popup menus in `_per_case_hygiene`, and run `_recover_after_timeout()` after any failed case (not only timeouts).
- `cases_global_auto.py`: use `slot_or_name="ChromaGlow"` in `remove_plugin`.
