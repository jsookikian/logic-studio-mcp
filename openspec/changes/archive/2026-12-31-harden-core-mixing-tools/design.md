# Design: Harden core mixing tools and live verifier

## Decisions

### 1. Name-only `set_pan`, `set_mute`, `set_solo`
- Mirror `set_fader_db`: make `channel: int | None = None`, validate `Master` refusal for both `track_name` and `channel == 9`, and when `channel is None`, require non-empty `track_name` and dispatch directly to `routing.set_inspector_{pan,mute,solo}` with `route="inspector_ax"`.
- Rejected alternative: forcing callers to bank MCU first and pass `channel=1..8`, which fails for aux strips and requires extra round-trips.

### 2. Plugin window name resolution
- Logic's floating plugin windows (notably Compressor) place `AXStaticText` header chrome such as `"Side Chain:"` before or instead of the plugin name.
- `_plugin_window_meta` filters out chrome labels (strings ending with `:` or matching known header labels like `side chain`, `controls`, `editor`, `compare`, `settings`, `view`, `link`).
- `open_plugin` and `get_plugin_params` pass the known insert slot name (`target["name"]`) as fallback when the window exposes no clean plugin title, and `get_plugin_params` reads from the matched window `_reuse` when reusing an already-open window instead of `p_wins[0]`.
- Rejected alternative: parsing the window screenshot with OCR, which is slow and brittle.

### 3. Track automation mode fallback
- `get_track_automation_mode` and `set_track_automation_mode` try the track header Automation Mode popup first; if Logic's track header does not expose it (Show Automation off or narrow header), fall back to `automation.get_automation_mode` / `automation.set_automation_mode` (channel strip AX + MCU), which works from any starting view without forcing keyboard shortcuts.
- Rejected alternative: pressing the `A` keystroke to toggle Show Automation, which violates the no-keyboard-first rule and mutates user view state.

### 4. Realistic live-verifier per-case ceilings
- Multi-step verification cases (e.g. insert plugin -> open -> read params -> remove plugin) legitimately take 6–25 seconds across 3–5 AX operations.
- Update `case_timeout_s` ceilings to: reads 20s, simple writes 25s, dialogs/menus 35s, project ops 45s, heavy ops 120s, bounded by `default_timeout`. Still tight enough to catch real Logic hangs quickly.
