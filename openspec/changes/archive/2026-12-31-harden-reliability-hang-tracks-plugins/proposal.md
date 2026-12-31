# Harden reliability: hang detection/recovery, stable track IDs, and Name#n plugin addressing

## Why
Long mixing sessions expose three structural reliability risks:
1. Logic Pro can occasionally hang or stall behind a modal dialog, leaving MCP calls without a clean health probe or safe recovery path (and never touching `mcu_daemon`).
2. Track indices shift whenever tracks are reordered, inserted, or deleted, so callers referencing a track by numeric index can target the wrong strip.
3. Duplicate plugins on a strip (e.g. two `Channel EQ` instances) can be addressed via `Name#n` in `plugins.py`, but `postconditions_core.py` did not parse `Name#n` when verifying `toggle_plugin_bypass` and `remove_plugin`.

## What Changes
- Add `src/logic_studio_mcp/health.py` with `check_logic_health(timeout_s=3.0)` and `recover_logic_hang(confirm=False)` (dry-run by default; probes AX responsiveness under a hard thread+AX timeout, detects blocking dialogs, never kills `mcu_daemon`, and only sends SIGTERM to Logic Pro when confirmed hung and `confirm=True`), registered in `server.py` with live-verification cases in `verify/cases_core.py`.
- Add `src/logic_studio_mcp/track_ids.py` generating deterministic, reorder-invariant `track_id` values for every channel strip, exposed on every entry returned by `list_tracks_and_regions`, plus `resolve_track_id` lookup.
- Support `Name#n` occurrence syntax in `postconditions_core.py` for `toggle_plugin_bypass` and `remove_plugin`, and update `plugins.py` ambiguity hints to suggest `Name#1` / `Name#2`.

## Impact
- `src/logic_studio_mcp/health.py` (new)
- `src/logic_studio_mcp/track_ids.py` (new)
- `src/logic_studio_mcp/regions.py`
- `src/logic_studio_mcp/plugins.py`
- `src/logic_studio_mcp/postconditions_core.py`
- `src/logic_studio_mcp/server.py`
- `src/logic_studio_mcp/verify/cases_core.py`
