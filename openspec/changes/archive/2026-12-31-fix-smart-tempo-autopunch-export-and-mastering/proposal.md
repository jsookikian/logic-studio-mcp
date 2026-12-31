# Proposal: Fix Smart Tempo, Autopunch, Mastering Assistant, and Export Resume

## Why
Live verification on Logic Pro 11.2.2 surfaced four targeted bugs in mixing/session tools:
1. `set_smart_tempo` timed out at 45s because `_read_smart` unconditionally opened popup menus (`pm.read_popup`) on every Smart Tempo dropdown even though `AXValue` already exposes the current selection.
2. `set_autopunch` timed out at 15s because `control_bar_customize._open_panel` lacked `if not opened:` before falling back to opening the LCD display popup, reopening menus even after `View > Customize Control Bar and Display…` succeeded.
3. `set_mastering_assistant` failed with `PopupMenuError` because Logic 11.2.2 exposes Character as an `AXButton` whose `AXValue` is comma-repeated (`'Transparent, Transparent'`), which failed exact-name matching and fell back to opening a non-existent popup. `analyze_mastering_assistant` also missed the `Reanalyze` control because Logic 11.2.2 exposes it as an `AXCheckBox` rather than `AXButton`.
4. `export_resume`'s verifier case checked `region_count == 0` on `LSMV B` and skipped seeding bar 1 when `import_audio_file` had left a region at bar 9, causing bars 1–3 to be legitimately silent.

## What Changes
- `global_tracks.py`: read `ui.display(b, c)` before opening popups in `_read_smart`; skip already-matching controls in `set_smart_tempo`.
- `control_bar_customize.py`: guard fallback popup with `if not opened and display is not None:`.
- `mastering.py`: parse `AXValue` (including comma-repeated tokens) for `character` before falling back to popup reads; include `AXCheckBox` when locating the `Reanalyze` control.
- `verify/cases_audit_contract.py`: ensure `LSMV B` has audio at bar 1 in `c_export_resume`.
