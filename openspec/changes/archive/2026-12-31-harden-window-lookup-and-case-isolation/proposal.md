# Proposal: Harden Main Window Lookup and Verifier Case Isolation

## Why
During the overnight rerun of failing verification cases, `set_tempo` and `insert_chromaglow` failed with `RuntimeError: Logic Pro main window not found` even though Logic's Tracks window (`_lsm_verify_scratch.logicx - Tracks`) was open. `ensure_tracks_window_main` queries `AXWindows` only once with no retry or fallback to `AXMainWindow`/`AXFocusedWindow`, so any transient AX timeout while Logic is busy aborts the call. Additionally, `verify/runner.py` only runs `_recover_after_timeout()` after timeouts—not after regular failures—and `cases_global_auto.py` passed the wrong keyword argument (`plugin_name=` instead of `slot_or_name=`) to `remove_plugin` during `insert_chromaglow` cleanup.

## What Changes
- Retry `AXWindows` lookup in `plugins.ensure_tracks_window_main` with short backoff and fallback to `AXMainWindow` / `AXFocusedWindow`.
- Run popup-menu closure and post-failure cleanup in `verify/runner.py` so a failing case cannot cascade stale UI state to subsequent cases.
- Fix `cases_global_auto.py` `insert_chromaglow` cleanup to pass `slot_or_name="ChromaGlow"`.
