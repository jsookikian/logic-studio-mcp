# Design: Hang detection/recovery, stable track IDs, and Name#n verification

## Decisions

### 1. Hang detection and recovery (`health.py`)
- `check_logic_health(timeout_s=3.0)` checks whether Logic Pro is running, runs a bounded AX probe (`AXUIElementSetMessagingTimeout` + worker thread join) for windows and modal sheets/dialogs, and returns `status` in `{"healthy", "hung", "not_running"}` with `pid`, `ax_elapsed_ms`, `blocking_dialogs`, and `open_project`.
- `recover_logic_hang(confirm=False)` defaults to dry-run (Rule 6), refuses to terminate a healthy Logic process, never touches `mcu_daemon`, and when `confirm=True` on a hung process attempts graceful quit before `SIGTERM` on Logic's PID only, then relaunches Logic Pro and verifies health.
- Rejected alternative: unconditionally `killall Logic Pro` on any error, which risks losing unsaved user work and violates safety rules.

### 2. Reorder-invariant track IDs (`track_ids.py`)
- Logic's Mixer AX strips do not expose a native `AXIdentifier`. Instead, `make_track_id(name, occurrence=1)` computes a deterministic, index-independent ID (`trk_<10-hex>`) from the normalized strip name and duplicate-name occurrence counter.
- Reordering tracks changes `index` but preserves `track_id` identically. `list_tracks_and_regions` attaches `track_id` to every track entry.

### 3. `Name#n` plugin addressing in postconditions
- Add `_parse_name_occurrence(raw)` in `postconditions_core.py` mirroring `plugins._match_plugin_slot`: `"Channel EQ#2"` parses to `("Channel EQ", 2)` and selects the 2nd matching slot in both `toggle_plugin_bypass` and `_check_remove_plugin`.
