# Fix save_project stale menu state, extract_take_to_new_project package browsing, and 3 tight verifier ceilings

## Why
The full 237-tool live-verification run (190 pass, 28 fail, 8 skip) exposed three high-impact root causes:
1. `save_project` read `AXEnabled` on `File > Save` without first opening the `File` menu via `AXPress`, so macOS `menuNeedsUpdate:` never ran, `AXEnabled` stayed stale, and the project was not saved (`dirty=True`).
2. `extract_take_to_new_project` wrote sliced take WAVs inside `<new_project>.logicx/Media/Audio Files`, causing `NSOpenPanel` ColumnView to fail browsing inside the `.logicx` package (`err=-25205`, `segment 'Media' not found`) and spend ~200s retrying before failing.
3. Three multi-step verifier cases hit hardcoded ceilings just below their normal runtimes: `reorder_plugin` (14s ceiling, 15.8s actual), `write_plugin_param_ride` (18s ceiling, 21.2s actual), and `set_smart_tempo` (30s ceiling, 30.3s actual).

## What Changes
- Open `File` menu with `AXPress` in `save.py:save_project` before reading `Save`'s `AXEnabled` state (and cancel the menu if already clean), then wait for both mtime update and `dirty=False`.
- Write extracted take WAVs to a sibling non-bundle directory (`<new_project_stem>_extracted_audio`) in `extract_take.py:plan_extract_take` so `import_audio_file` can select them cleanly in `NSOpenPanel`.
- Bump `timeout_s` on `reorder_plugin` (30s), `write_plugin_param_ride` (35s), and `set_smart_tempo` (45s).

## Impact
- `src/logic_studio_mcp/save.py`
- `src/logic_studio_mcp/extract_take.py`
- `src/logic_studio_mcp/verify/cases_regions_plugins.py`
- `src/logic_studio_mcp/verify/cases_global_auto.py`
