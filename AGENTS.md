# AGENTS.md

Guide for coding agents working on this repository. `CLAUDE.md` points here.

## What this project is

`logic-studio-mcp` is a Python MCP (Model Context Protocol) server that controls Logic Pro 11 on macOS for mixing work. It drives Logic via Mackie Control Universal (MCU) MIDI, TouchOSC, the macOS Accessibility API (PyObjC), and—only when needed per [Hard rules for agents](#hard-rules-for-agents)—keyboard shortcuts or mouse events. It talks to MCP clients over stdio. It was developed and tested with Logic Pro 11.2.2.

## Architecture map

All modules live in `src/logic_studio_mcp/`.

| Module | Responsibility |
| --- | --- |
| `server.py` | FastMCP server. Registers every MCP tool and is the stdio entry point (`logic-studio-mcp`). |
| `mcu.py` | MCU engine. Creates the virtual MIDI port `LogicMCP` and sends fader, pan, mute, solo, bank and V-Pot messages. Also holds the raw-to-dB fader table (`fader_db.json`). |
| `plugins.py` | Plugin insert, remove, bypass, parameters and plugin windows through Mixer/Inspector AX. Shared helpers `_get_logic_app` and `_get_main_window`. |
| `routing.py` | Inputs, outputs, sends, send levels and send bypass. Rejects Master. |
| `regions.py` | Playhead, cycle range, track/region listing, region selection, and Region Inspector gain, fades and delay. |
| `markers.py` | `list_markers`, `create_marker_at_playhead`, `jump_to_marker` through the Marker List. |
| `marker_edit.py` | Marker management: create at a position, rename, move/resize, delete, bulk delete, bulk create from a map. Not yet live-verified. |
| `history.py` | Undo/redo status and Edit > Undo/Redo through menu AX. |
| `appearance.py` | Track colors, track icons and track renaming. Uses Quartz mouse clicks where AX cannot apply a choice, and screenshots to verify colors. |
| `architecture.py` | Channel format, groups, creating and deleting tracks, summing/folder track stacks, aux tracks. Menu AX helpers such as `_press_app_menu_item`. |
| `advanced.py` | Plugin sidechains, copy/paste channel strip settings, track power and freeze, plugin parameter rides, plugin reordering by Quartz drag. |
| `automation.py` | Automation modes and timed fader/send rides. |
| `bounce.py` | Bouncing a section through the Bounce dialog and save panel (AX). |
| `sessions.py` | Project path resolution, tune detection by silence, batch bouncing, comparing bounced sections. |
| `track_mapping.py` | Fast mapping of multitrack takes: finds each take's active playing span from the combined loudness envelope, measures every instrument group's average RMS over that span, and marks groups as ok, low (12+ dB below the loudest other group, adjustable) or absent (below -42 dBFS, mostly bleed). Also returns nearby markers. |
| `analyze.py`, `mono_ref.py`, `phase.py` | Offline audio analysis: loudness, true peak, stereo image, tonal balance, mono compatibility, reference A/B, phase/polarity alignment. |
| `polarity.py` | Track polarity through the stock Gain plugin, and the Stereo Out mono check. |
| `uad_dsp.py` | Offline UAD DSP inventory and native-plugin swap advice. |
| `uad_console.py` | Strictly read-only client for Universal Audio's local mixer engine (Apollo status and monitoring). |
| `save.py` | `get_open_project`, `open_project`, `close_project_without_saving`, `save_project`, and default-template resolution from local config. |
| `global_tracks.py` | Tempo, time and key signatures, Smart Tempo and global track visibility. Not yet live-verified. |
| `automation_ext.py` | Popup-based automation modes, automation lanes and automation points. Not yet live-verified. |
| `mastering.py`, `stem_splitter.py` | Mastering Assistant, loudness meter, ChromaGlow and Stem Splitter. Not yet live-verified. |
| `recording.py`, `project_ui.py` | Count-in, metronome, cycle, autopunch and monitoring settings; shared bounded AX helpers. Not yet live-verified. |
| `hot_reload.py`, `_runtime.py` | Transactional hot reload, automatic file watching, and process-lifetime state (the running server and MIDI connection) that survives reloads. |
| `templates.py` | `create_template_from_project`: makes a Logic Project Template from a mixed project, working on a copy. Not yet live-verified. |
| `session_audit.py`, `session_cleanup.py`, `plan_store.py` | Read-only session audit, stored plans, and individually selectable, mostly reversible cleanup fixes. Not yet live-verified. |
| `stem_export.py`, `audio_verify.py` | Planned, verified and resumable stem exports with a file-to-track manifest. Not yet live-verified. |
| `support.py`, `cli.py` | Redacted support bundles and the `logic-studio-mcp` console command (`serve`, `doctor`, `support-bundle`). |
| `locale_strings.py` | Central table of Logic Pro interface strings and language detection. See `docs/LOCALIZATION.md`. |

| `osc_surface.py` | Pure-Python OSC 1.0 codec, supervised Bonjour `_osc._udp` TouchOSC surface client, echo-proof silent plugin/EQ/send/track control, and setup/status/teardown tools. Not yet live-verified. |
| `midi_keycmds.py` | Channel-16 MIDI-triggered key commands on dedicated virtual port `LogicMCP Keys`, AX-driven `Learn New Assignment`, and `~/.config/logic-studio-mcp/keycmd_bindings.json` catalog. Not yet live-verified. |
| `routes.py` | Ordered route-selection layer (`osc` -> `ax_window`, `keycmd` -> `menu`/`mcu`) enforcing the no-double-action fallback invariant. Configurable via `config.toml` and env. |
| `organize.py` | `organize_session` (classify tracks, plan colors/icons/stacks/starter chains) and `mix_to_template`. Not yet live-verified. |

Control paths:
- **MCU over the `LogicMCP` virtual MIDI port**: mixer faders, pans, mutes, solos and banking.
- **Accessibility (PyObjC `ApplicationServices`/`AppKit`)**: menus (`AXPress`), reading UI state, setting values (`AXValue`), confirming text fields (`AXConfirm`).
- **Quartz mouse events**: only where AX cannot apply an action, such as color swatches, icon cells, some popups and plugin drags.

## Tool registration and direct calls

Tools are functions in `server.py` decorated with ``mcp.tool()`. Each one usually delegates to a function in a feature module.

To call a tool directly from Python without an MCP client:

```python
import logic_studio_mcp.server as srv
T = lambda n, **k: srv.mcp._tool_manager._tools[n].fn(**k)
print(sorted(srv.mcp._tool_manager._tools))
print(T("get_open_project"))
```

Calling a tool this way controls the running Logic Pro just as an MCP client would. Only do it when live control is intended and safe.

## Reloading after edits

After editing code in this repository, call the `reload_server` tool instead of restarting the client or server. It reloads all modules in dependency order, with `server.py` last, and atomically replaces the tools in the existing MCP server. On failure it restores the previous modules and tools and returns the errors. `LOGIC_MCP_AUTORELOAD=1` enables a debounced background watcher.

Put any new long-lived connection or other state that must survive a reload in `_runtime.py`, which is never reloaded. Do not open connections or register exit handlers repeatedly at import time. A submodule can add tools by defining `register_mcp_tools(mcp)`; these are registered at startup and on reload.

## Setup

- macOS with Logic Pro 11.2.x.
- Python 3.11 or newer, and `uv`.
- Install with `uv sync`, which creates `.venv`. End users can install with `uv tool install` or `pipx install`; see `docs/CLIENTS.md`. Run `uv lock` after changing dependencies. CI runs the offline tests on macOS through `.github/workflows/tests.yml`.
- Give the app that launches the server **Accessibility** permission (System Settings > Privacy & Security > Accessibility). Color and icon verification also needs **Screen Recording** permission.
- Logic Pro must be running. Its Mackie Control surface connects to the virtual `LogicMCP` MIDI port, which the server creates when mixer control is first needed. Run only one server instance at a time, because they share that port name.
- Run the server with `uv run logic-studio-mcp`.
- Optional local settings live outside the repo in `~/.config/logic-studio-mcp/config.toml` (or `config.json`). See the README section "Local configuration".

## Tests

The unit tests are offline and do not control Logic:

```bash
.venv/bin/python -m unittest discover -s tests
```

Offline tests are a bonus and do not block merges; see [Hard rules for agents](#hard-rules-for-agents).

When the package is imported by unittest or pytest, it automatically installs an offline guard
(`src/logic_studio_mcp/_offline_guard.py`). The guard blocks access to Logic, input events, MIDI, OSC,
and the live daemon, including in child processes. Blocked attempts are listed when the test process exits,
even if the code under test caught the error. Mock these calls in the test; do not disable the guard.

## Hard rules for agents

This section is the single source of truth for tool and development rules in this repository. Mixing preferences live only in the mixing skill, not here.

1. **Control route order (no-keyboard first, shortcut when too slow, mouse last).** Try to get a no-keyboard route (MCU, OSC, Accessibility) working wherever possible. Use a keyboard shortcut when the no-keyboard route is too slow or cannot reasonably be made to work; do not chain known-failing routes ahead of it. Treat mouse clicks and mouse movement as extremely expensive, used only after every other control route has been exhausted.
2. **Self-contained preconditions and UI cleanup.** Every tool must work from any reasonable starting state in Logic by establishing its own preconditions, close any windows, panels, or other UI it opens afterward, and be verified in sequence with other tools rather than only in isolation.
3. **Fresh read-back postconditions.** Core write tools must declare their expected result and confirm it with a fresh read of Logic's actual state before reporting success. Missing data is unverified, never confirmed. Do not add extra bounces or audio analysis just to verify a write (checking an already-made bounce file is fine).
   - **Exact requested values.** A numeric `value_display` succeeds only when Logic's displayed value equals the requested value exactly (unit-normalized, for example 1 kHz equals 1000 Hz). A nearby value such as 102 Hz for a requested 100 Hz is a failure. Do not widen a tolerance to make a miss pass. If Logic itself cannot represent the requested value, report the neighbouring reachable values and do not report success.
4. **Never touch the Master fader or Master channel.** Master is strictly read-only. Trim overall bus level on Stereo Out rather than Master.
5. **Never save, close, or revert a user's project without explicit confirmation.** Tools that close a project must close it without saving, and only when explicitly asked. Leave a mixed project unsaved until the user approves. Back up before overwriting any project or template file.
6. **Destructive or state-changing bulk tools default to dry run.** Return a plan unless `confirm=True` is passed.
7. **Build capabilities into the MCP.** Anything a person can do in Logic by clicking around should be doable through the MCP. Build needed capabilities into the MCP itself, using clear agent directives only if something truly cannot be done in the MCP. Keep adding workflow-speed tools whenever a repetitive mixing or session task can be automated or made faster.
8. **Generic by default; accurate descriptions.** Tools, checks, and descriptions must apply generically across instruments and groups unless the task is genuinely instrument-specific (such as per-instrument processing chains, colors, or icons). Tool, README, and skill descriptions must explain what a tool actually does and measures, not vague labels.
9. **Live verification required; offline tests do not block merges.** Every tool must be verified live in Logic Pro against its real resulting state before it counts as done. Offline unit tests are a bonus—do not block merges on offline tests or spend time fixing them when live mixing behavior is the priority; a quick syntax/undefined-name check is sufficient.
10. **Prioritize mixing tools and root causes.** Fix actual mixing tools (levels, EQ, plugins, routing, automation, bounces) before peripheral tools (MIDI composition, key commands, Session Players). Prioritize making tools actually work in Logic over test-runner infrastructure. Leave working code alone; for failing tools, trace down and fix the underlying building blocks.
11. **Compare with earlier results and revert regressions.** Check every fix against earlier results to confirm it actually made things better, and revert regressions and workarounds that are no longer needed.
12. **Visibility, diagnostics, and parallel triage.** Stream live per-step logs while tests or tools run, keep built-in diagnostics so errors can be self-diagnosed, and track failures in detail rather than as one-line errors. Diagnose live-verification failures while a suite is still running.
13. **Efficient runners and parallelism.** Batch work in long-lived processes, share fixtures, poll for state instead of fixed sleeps, and parallelize non-Logic work. Split independent code work into parallel git worktrees/branches and merge them, while serializing anything that drives Logic Pro live (only one job can drive Logic at a time).
14. **Keep personal info and secrets out of the repo.** No personal names, band or song names, project names or dates, email addresses, machine names, absolute home paths, or secrets. Put user-specific paths in the local config file instead.

## Known Logic quirks and gotchas

- Logic abbreviates names on the MCU LCD (for example a long vocal track name becomes a short form, and "Guitar 2" becomes "Gtr2"). Match names loosely and confirm against AX.
- Color swatches: `AXPress` on a swatch reports success but does not change the color. A Quartz mouse click on the swatch center works. Icon cells likewise need a double mouse click. Colors and icons are not exposed as AX attributes, so verification reads pixels from a screenshot.
- Regions: `AXPress` on a region deselects everything. Setting `AXSelected = True` selects one region, but it behaves as a toggle, and in a multi-selection it toggles items off. Use Edit > Select > Deselect All first.
- Region Inspector fade mode/type popups do not open through AX actions. A mouse click opens them, then the items can be `AXPress`ed. Close menus with `AXCancel`.
- Plugin slot numbering in the Mixer AX order is reversed compared with the Inspector. Prefer Inspector slot names when removing a specific slot.
- Stereo Out is not on the Mackie Control banks, so plugins are inserted there through the Inspector slot menu.
- The stock Gain plugin shows phase controls as radio buttons, which the generic parameter reader does not parse.
- Modal sheets such as "Save changes?" block the calling thread, so menu presses that can open them run in a separate thread.
- Opening top-level menus with `AXPress` triggers `menuNeedsUpdate:`, so menu items are read after opening the menu.
- An unbounded AX tree walk can wander into browsers such as Apple Loops and take minutes. Use bounded searches (depth, node and time limits).
- Track Power and Freeze buttons may be hidden until enabled in Track > Configure Track Header.
- Track renaming works without keystrokes: Track > Rename Track, set the header name field's `AXValue`, then `AXConfirm`.
- `create_marker_at_playhead` cannot name the new marker by itself. Marker List rows historically did not expose an inline editable text field.
- Overall bus trim belongs on Stereo Out rather than Master (Master is strictly read-only).
- Use `get_open_project` to inspect the active project, not `osascript` document queries.
- Put test bounces in `/tmp/logic-mcp-bounces/`.
- When copying project templates with `rsync`, pass `--exclude='Media/Audio Files'`.
- Leave a mixed project unsaved until the user approves, and keep `caffeinate` running during long Logic sessions or verification runs.
- Insert slots sort by `AXPosition.y` (Mixer AX child order is reversed compared with the Inspector).
- Plugin window header bypass checkboxes are inverted (`AXValue == 1` means active / not bypassed).
- UAD plugin sliders expose raw `0–10000` values; pass `value_display` rather than raw numbers.
- In the Bounce dialog, PCM WAV is selected via `"Uncompressed"` / `WAVE`.
- `ffmpeg` is not installed on the studio Mac.

## Tracking tool decisions with OpenSpec

Every non-trivial tool change MUST start with an OpenSpec change proposal before implementation. Create it with `openspec new change <name>` and record the decision, its reasons, and rejected alternatives in `proposal.md` and `design.md`, plus the behavior changes in the change's specs and the work in `tasks.md`. Run `openspec validate --all --strict` and archive the change with `openspec archive <name> -y` when the work is done, including the updated `openspec/specs/` in the same commit. AGENTS.md remains the single source of truth for tool and development rules; OpenSpec records decisions and expected tool behavior.

## Adding a new tool

1. Put the implementation in the right feature module, or a new module, and keep pure logic (planning, validation, path handling) separate from UI code so it can be unit-tested.
2. Register it in `server.py` with ``mcp.tool()` and a clear docstring, including its safety behavior.
3. Add unit tests for the non-UI logic in `tests/`.
4. Document it in `README.md`.
5. Mark it **not yet live-verified** in the docstring and README until it has been checked against a running Logic Pro, then remove that note.
6. Follow the hard rules above: zero keystrokes, dry run by default for destructive actions, Master untouched, post-state verified, no personal info.

## Live-unverified tools

These tools are implemented and unit-tested offline, but have not been verified against a running Logic Pro. This is the single consolidated list; the per-branch sections below describe each group and its live checks. The same status is recorded in `tool_status.py` (`UNVERIFIED`), which `logic://tools/catalog` reports. `write_midi_file`, `read_midi_file`, `list_midi_ports`, `doctor` and `offline_read_project` do not drive Logic's UI, but they are listed until checked in a real setup.

- Templates, organization and markers: `create_template_from_project`, `organize_session`, `mix_to_template`, `create_marker`, `rename_marker`, `edit_marker`, `delete_marker`, `delete_markers`, `create_markers_from_map`, `track_mapping` with `create_markers=True`
- Popup-menu I/O, import/export, channel strip settings, undo history: `get_track_io`, `list_track_io_options`, `set_track_input`, `set_track_output`, `set_send_destination`, `import_audio_file`, `export_all_tracks`, `list_channel_strip_settings`, `load_channel_strip_setting`, `save_channel_strip_setting`, `list_undo_history`
- Region editing: `list_regions`, `select_regions`, `move_region`, `trim_region`, `split_region_at_bar`, `join_regions`, `copy_regions`, `paste_regions`, `duplicate_regions`, `delete_regions`, `set_region_mute`, `set_region_loop`, `bounce_regions_in_place`, `normalize_region_gain`, `strip_silence`
- Take extraction: `extract_take_audio`, `extract_take_to_new_project`
- Track management and project files: `select_tracks`, `duplicate_track`, `delete_tracks`, `move_track`, `set_track_hidden`, `list_hidden_tracks`, `set_record_enable`, `set_input_monitoring`, `create_tracks`, `create_stack`, `flatten_stack`, `set_stack_collapsed`, `get_track_group`, `assign_tracks_to_group`, `new_empty_project`, `new_from_template`, `save_project_as`, `save_copy_as`, `list_recent_projects`, `open_recent_project`, `close_project`, `get_project_settings`, `set_project_sample_rate`
- Tempo, signatures, global tracks, automation, mastering and recording: `get_tempo`, `get_time_signature`, `get_key_signature`, `set_tempo`, `add_tempo_change`, `set_time_signature`, `set_key_signature`, `delete_global_event`, `get_smart_tempo`, `set_smart_tempo`, `get_global_tracks`, `set_global_tracks`, `get_track_automation_mode`, `set_track_automation_mode`, `show_automation_lane`, `read_automation_points`, `add_automation_points`, `delete_automation_points`, `delete_all_track_automation`, `get_mastering_assistant`, `set_mastering_assistant_enabled`, `set_mastering_assistant`, `analyze_mastering_assistant`, `read_loudness_meter`, `insert_chromaglow`, `split_stems`, `get_recording_settings`, `set_count_in`, `get_metronome_settings`, `set_metronome`, `get_cycle_recording`, `set_cycle_recording`, `set_autopunch`, `get_monitoring_settings`, `set_monitoring_settings`, `set_low_latency_mode`
- MIDI, instruments and Session Players: `write_midi_file`, `read_midi_file`, `import_midi_file`, `create_midi_region`, `export_selection_as_midi`, `read_region_notes`, `get_region_midi_params`, `set_region_midi_params`, `quantize_region`, `transpose_region`, `set_region_velocity`, `list_midi_ports`, `open_midi_play_port`, `close_midi_play_port`, `send_midi`, `play_midi_sequence`, `create_software_instrument_track`, `list_library_patches`, `load_library_patch`, `get_instrument_slot`, `insert_instrument_plugin`, `create_session_player_track`, `list_session_player_styles`, `get_session_player_params`, `set_session_player_params`
- Session audit, cleanup, stem export and support: `audit_session`, `plan_session_cleanup`, `apply_session_cleanup`, `undo_session_cleanup`, `export_plan`, `export_run`, `export_resume`, `support_bundle`
- Logging: `get_recent_logs` and `logic://logs/recent`
- Outcome contract, resources and offline reading: `inspect_session`, `doctor`, `offline_read_project`, and the `outcome` block added to every state-changing tool

Things to check when verifying them live, on a scratch project only:
- Template creation: whether Edit > Select > All selects regions in the Tracks area, whether Edit > Delete removes them, and the layout of the File > Save as Template dialog.
- Markers: whether Marker List name, position and length cells accept `AXValue`, and whether Navigate > Other > Delete Marker or Edit > Delete removes the selected marker.
- Organization: the exact palette swatches for brown/tan, navy, grey and slate, the icon names, and stack creation order.


## Localization

Put every Logic Pro menu, button or control title that code matches in `locale_strings.py` and reference it with `_L("...")`. Do not add guessed translations; see `docs/LOCALIZATION.md`.

## Popup-menu pattern

When Logic hides a control's value from accessibility, open the control's popup menu and read or press its items. `popup_menu.py` provides `open_popup`, `read_popup`, `walk_menu`, `select_popup_path` and `close_menus` for this. Close menus with `AXCancel`, never with a keystroke. `docs/UI_PARITY.md` tracks which Logic UI capabilities are covered.

Added to the live-unverified list (see `docs/UI_PARITY.md`):

- `get_track_io` (now menu-based), `list_track_io_options`
- `set_track_input`, `set_track_output` (now menu-based; MCU versions kept as `set_track_input_mcu`, `set_track_output_mcu`)
- `set_send_destination`
- `import_audio_file`, `export_all_tracks`
- `list_channel_strip_settings`, `load_channel_strip_setting`, `save_channel_strip_setting`
- `list_undo_history`

When verifying them live, on a scratch project only, check: that the Input/Output slot buttons open their menus with `AXPress`; that submenu children are exposed (or need `probe_submenus` hovering); that the open and save panels let a file or folder be chosen through a text field or browser row without keystrokes; and the exact menu titles for import, export and channel strip settings.

## Region editing tools (not yet live-verified)

`region_ops.py` implements `list_regions`, `select_regions`, `move_region`, `trim_region`, `split_region_at_bar`, `join_regions`, `copy_regions`, `paste_regions`, `duplicate_regions`, `delete_regions`, `set_region_mute`, `set_region_loop`, `bounce_regions_in_place`, `normalize_region_gain` and `strip_silence`. They are registered in `server.py` in the block marked `# --- regions tools ---`. None has been checked against a running Logic Pro. Menu paths come from Apple's Logic Pro User Guide: Edit > Bounce or Join > Join, Edit > Repeat > Once, File > Bounce > Regions in Place, Functions > Normalize Region Gain, and the region shortcut menu item Split > Remove Silence from Audio Region. Region shortcut menus are opened with a Quartz right-click, never a keystroke. See `docs/UI_PARITY.md` for the full inventory and the live checks still needed.

When verifying take extraction live, on a scratch project only, check: that `export_all_tracks` with a bar range writes files that start exactly at the cycle start and have the cycle length, and how the exported files are named; that importing a WAV at bar 1 lands exactly on bar 1 and does not change the track's input; and that closing the previous project behaves as planned when it has unsaved changes.

## Track management and project file tools (not yet live-verified)

Modules `tracks_mgmt.py` and `project_files.py`; registered in `server.py` in the block headed `# --- tracks & project-file tools ---`.

- `select_tracks`, `duplicate_track`, `delete_tracks`, `move_track`, `set_track_hidden`, `list_hidden_tracks`
- `set_record_enable`, `set_input_monitoring`, `create_tracks`, `create_stack`, `flatten_stack`, `set_stack_collapsed`
- `get_track_group`, `assign_tracks_to_group`
- `new_empty_project`, `new_from_template`, `save_project_as`, `save_copy_as`, `list_recent_projects`, `open_recent_project`, `close_project`
- `get_project_settings`, `set_project_sample_rate`

When verifying them live, on a scratch project only, check:
- Duplicate: the exact titles under Track > Other ("New Track with Duplicate Settings", "... and Content", "New Track with Same Instrument").
- New tracks: the menu path that opens the New Tracks dialog (Track > New Tracks...), and how its type buttons, Details disclosure, count field and format/input/output pop-ups are exposed.
- Reorder: whether a Quartz drag on an empty part of the header moves the track, and where to drop it.
- Hide: whether hidden tracks reappear after Track > Toggle Hide View, and whether the header Hide button is exposed.
- Record Enable / Input Monitoring: the header button descriptions used to find them.
- Stacks: the disclosure triangle's role and value on a stack header.
- Project files: the menu titles File > New, File > New from Template, File > Save As..., File > Save a Copy As...; whether the save panel lets the destination folder be set through a path field or the Where pop-up without keystrokes; and the prompts shown when another project is open.
- Project settings: the titles of the Project Settings windows and the Sample Rate and Bit Depth pop-ups.

Global tracks, automation, mastering and recording tools (not yet live-verified):

- Tempo, signatures and global tracks: `get_tempo`, `get_time_signature`, `get_key_signature`, `set_tempo`, `add_tempo_change`, `set_time_signature`, `set_key_signature`, `delete_global_event`, `get_smart_tempo`, `set_smart_tempo`, `get_global_tracks`, `set_global_tracks`
- Automation: `get_track_automation_mode`, `set_track_automation_mode`, `show_automation_lane`, `read_automation_points`, `add_automation_points`, `delete_automation_points`, `delete_all_track_automation`
- Mastering Assistant and ChromaGlow: `get_mastering_assistant`, `set_mastering_assistant_enabled`, `set_mastering_assistant`, `analyze_mastering_assistant`, `read_loudness_meter`, `insert_chromaglow`
- Stem Splitter: `split_stems`
- Recording settings: `get_recording_settings`, `set_count_in`, `get_metronome_settings`, `set_metronome`, `get_cycle_recording`, `set_cycle_recording`, `set_autopunch`, `get_monitoring_settings`, `set_monitoring_settings`, `set_low_latency_mode`

When verifying these live, on a scratch project only, check: the Tempo List and Signature List columns and create buttons; both signature dialogs; the Smart Tempo, Recording, Metronome and Audio settings labels and window titles; the automation popup values including Trim; whether the Automation Event List opens without keystrokes; the Mastering Assistant slot, bypass polarity and controls; the Stem Splitter shortcuts and checkboxes; and the autopunch locator fields.

## MIDI, instruments and Session Players (not yet live-verified)

| Module | Responsibility |
| --- | --- |
| `midi_compose.py` | Standard MIDI File writer/parser, note/chord/position math, `write_midi_file`, `read_midi_file`, `import_midi_file`, `create_midi_region`, `export_selection_as_midi`, `read_region_notes`, Region Inspector MIDI parameters (`get_region_midi_params`, `set_region_midi_params`, `quantize_region`, `transpose_region`, `set_region_velocity`), and real-time MIDI on a second virtual port (`list_midi_ports`, `open_midi_play_port`, `close_midi_play_port`, `send_midi`, `play_midi_sequence`). |
| `instruments.py` | `create_software_instrument_track`, `list_library_patches`, `load_library_patch`, `get_instrument_slot`, `insert_instrument_plugin`. |
| `session_players.py` | `create_session_player_track`, `list_session_player_styles`, `get_session_player_params`, `set_session_player_params`. |

These tools are registered in `server.py` in the block between `# --- midi / instruments / session players tools ---` and `# --- end midi / instruments / session players tools ---`. The real-time play port (default `LogicMCP Notes`) is stored on `_runtime` so it survives reloads; never reuse the MCU port name `LogicMCP`.

Live checks needed, on a scratch project only: the exact File > Import > MIDI File and File > Export > Selection as MIDI File menu titles and dialogs (including any tempo prompt); whether an imported file lands on the selected track at the playhead; Region Inspector Quantize popup item titles and whether Transpose/Velocity accept `AXValue`; whether Logic receives from the second virtual port; the Library/Browser pane AX structure and whether selecting a patch row loads it; the Instrument slot's AX description; the New Tracks dialog's Session Player buttons, Details/Style controls; and which Session Player Editor controls are exposed to AX.

Audit, export and support tools (not yet live-verified; also in the consolidated list above):

- `audit_session`, `plan_session_cleanup`, `apply_session_cleanup`, `undo_session_cleanup`
- `export_plan`, `export_run`, `export_resume`
- `support_bundle`

When verifying them live, on a scratch project only, check: the accessibility labels for hidden tracks, peaks and inputs; each cleanup action and its reversal; the File > Export menu title for a single selected track; the export dialog's format and destination controls; restored selection and cycle; and resuming after an interruption.

## Outcome contract, resources, doctor and tool status

- State-changing tools are wrapped by `outcome.apply_outcome_contract` (called from `contract.register_mcp_tools`). Results keep their old keys and gain an `outcome` block. A tool counts as state-changing when its name starts with a write verb (`set_`, `create_`, `delete_`, ...); list exceptions in `outcome.EXTRA_MUTATING` or `outcome.CONDITIONAL_WRITES`.
- Report `verified: True` only after an independent readback agrees, because that is what makes `outcome.status` `confirmed`.
- Use `target_ref` from `inspect_session` when a track could have moved.
- Resources are registered in `resources.register_resources`. `hot_reload.reload_all` re-applies `contract.register_mcp_tools` after extension hooks, so resources and wrapping survive reloads.
- Tool verification status lives in `tool_status.py`. After checking a tool live, move it out of `UNVERIFIED` (or add an `OVERRIDES` entry with the date and Logic version). `logic://tools/catalog` shows the registry.
- New modules in this area: `outcome.py`, `targets.py`, `resources.py`, `doctor.py`, `offline_project.py`, `tool_status.py`, `contract.py`, `__main__.py`.

## Overlapping tools from the parity branches

No two branches registered the same tool name. Some tools overlap in function with older tools or with each other. The older tool stays available unchanged; prefer the newer one for new work because it plans first and verifies afterwards:

- `create_track_stack` (older, acts immediately) and `create_stack` (dry run unless `confirm=True`).
- `flatten_track_stack` (older, acts immediately) and `flatten_stack` (dry run unless `confirm=True`).
- `delete_track` (one track, acts immediately) and `delete_tracks` (one or more tracks, dry run unless `confirm=True`).
- `close_project_without_saving` (older) and `close_project` (dry run unless `confirm=True`; needs `discard_unsaved=True` when there are unsaved changes). Both close without saving.
- `set_track_group` (one track) and `assign_tracks_to_group` (several tracks, dry run unless `confirm=True`); `get_track_group` reads the assignment.
- `get_automation_mode` / `set_automation_mode` (older) and `get_track_automation_mode` / `set_track_automation_mode` (channel strip popup, dry run unless `confirm=True`).
- `create_tracks` (audio, software instrument, external MIDI, aux, bus via the New Tracks dialog) and `create_software_instrument_track` (software instrument or external MIDI, optionally with a name, Library patch or instrument plugin).
- `select_tracks` (track headers) and `select_regions` (regions) select different things.
- `export_all_tracks` and `export_plan` / `export_run` / `export_resume` (planned, verified, resumable stem export).
- `get_tempo` / `set_tempo` are the only tempo tools; `transport` has no tempo action.

## Track aliases for take extraction

`extract_take.py` keeps only generic name aliases in code (for example plural to singular, `vox`, `gtr`, `oh`, piano/keyboard to keys). Session-specific aliases belong in the optional `[track_aliases]` table of `~/.config/logic-studio-mcp/config.toml` (or `config.json`), outside the repo. A `name_map` argument overrides both.

## Live verification (required for every tool)

**A tool isn't done until it passes the live verifier; every new tool must ship with a verification case.**

The live verifier is a command-line tool, not an MCP tool, so clients cannot start a live run by accident:

```bash
PYTHONPATH=src .venv/bin/python -m logic_studio_mcp.verify            # full live pass
PYTHONPATH=src .venv/bin/python -m logic_studio_mcp.verify --list     # coverage + run order, no Logic access
PYTHONPATH=src .venv/bin/python -m logic_studio_mcp.verify --only set_mute,undo
PYTHONPATH=src .venv/bin/python -m logic_studio_mcp.verify --module cases_tracks
PYTHONPATH=src .venv/bin/python -m logic_studio_mcp.verify --since-failed
PYTHONPATH=src .venv/bin/python -m logic_studio_mcp.verify --stop-on-fail --timeout 180
```

How it works:

- Tools are discovered from the running server at runtime. If any registered tool has no verification case, the run fails loudly and lists those tools. `tests/test_live_verify_harness.py` enforces the same rule offline.
- It only runs in the scratch project `~/Music/Logic/_lsm_verify_scratch.logicx`, which it creates from a factory Logic template if missing. If any other project is open, it refuses and changes nothing. It never saves, closes or reverts a user project, and at the end it closes only the scratch project, without saving.
- Each case calls the tool, then reads the real state back independently (AX track headers, mixer strips, Region/Marker inspectors, MCU LEDs, files on disk) instead of trusting the tool's own return value. Destructive tools are checked in both dry-run and `confirm=True` modes. Audio output is checked through measurable proxies: file exists, duration, not silent.
- Fixtures (generated test-tone WAVs, dedicated `LSMV A`/`LSMV B` tracks, an imported region, markers) are built on demand, and cases run in dependency order. If a fixture cannot be built, dependent cases are skipped with the reason.
- The Master fader is read before and after every case; any change fails that case.
- Cases that change track input/output restore the original assignments afterwards. Apollo/UA tools are skipped with a reason when the UA Mixer Engine is not reachable.
- Each case runs in a subprocess with a per-case timeout. A screenshot is saved on failure. Reports (JSON and Markdown) go to `~/lsm-verify-runs/<timestamp>/`.
- Results are merged into `verify/status.json` and `docs/TOOL_STATUS.md`, with the Logic version and date.

To add a case for a new tool, add a function decorated with `@case("<tool_name>", ...)` in one of the `src/logic_studio_mcp/verify/cases_*.py` modules (or a new `cases_*.py` module). Give it `requires=(...)` for fixtures, `destructive=True` if the tool has a confirm flag, and `changes_io=True` if it changes input/output routing.

## Silent control routes (not yet live-verified)

Added to the live-unverified list with verification case stubs for the live-verify harness (run on a scratch project only):

- `osc_surface_status`: verify read-only status reports valid non-loopback `lan_ip`, `logic_running=True`, and `surface.connected` once paired.
- `setup_osc_surface`: verify `confirm=False` is a pure dry run; with `confirm=True`, verify `dns-sd -P` advertises `"LogicStudioMCP [iPad] (TouchOSC)"`, Logic connects (pressing Connect once on the one-time OSC alert if shown), and `/3/trackname` echoes arrive.
- `teardown_osc_surface`: verify `confirm=False` is a dry run; with `confirm=True` while Logic runs, verify marker is removed, socket closes, and Bonjour advert stays supervised so Logic does not crash.
- `get_channel_eq_band` / `set_channel_eq_band`: on a scratch track with Channel EQ, read Peak 1 and set Peak 1 Gain / Low Shelf Q via OSC page 4 (`route="osc"`, `verified=True`) and confirm echo matches Logic's Channel EQ display; verify Master is refused.
- `select_track`: switch between two scratch tracks via OSC (`/3/track+`/`/3/track-`) and AX header fallback, verifying Inspector updates to the selected track.
- `list_key_command_bindings` / `bind_key_command` / `bind_default_key_commands` / `run_key_command` / `unbind_key_command`: verify dry-run defaults; bind `"Open Automation Event List"` and `"Pause"` via AX `Learn New Assignment` on `LogicMCP Keys` Ch 16, confirm assignment appears in Key Commands outline, trigger with `run_key_command(..., confirm=True)` and verify Automation Event List opens / transport pauses, then unbind cleanly.
- `open_automation_event_list`: verify it opens the Automation Event List window via `keycmd` when bound and falls back to `menu` when unbound.
- `get_routing_config`: verify active route table reflects `config.toml` and `LOGIC_MCP_DISABLE_OSC` / `LOGIC_MCP_DISABLE_KEYCMD`.
- Regression checks on upgraded existing tools:
  - `open_plugin`: call twice in a row on the same track/slot; confirm the second call returns `already_open=True` and leaves the window open instead of toggling it closed.
  - `set_plugin_param` / `get_plugin_params` / `toggle_plugin_bypass`: verify `route="osc"` works silently with zero plugin windows opened, and `LOGIC_MCP_DISABLE_OSC=1` cleanly falls back to `route="ax_window"`.
  - `set_send_level` / `toggle_send_bypass` / `add_track_send`: verify `set_send_level` converges via OSC `/3/sendlevelN`, `toggle_send_bypass` reports real bus name (not `"send button"`) with `verified=True`, and `add_track_send` on an unselected track auto-selects it before opening the Inspector send menu.

## Live verification cases for new tools

Every registered tool needs a `@case(...)` in `src/logic_studio_mcp/verify/cases_*.py`, and every MCP resource needs an entry in `cases_resources.py`. `python -m logic_studio_mcp.verify --check-coverage` must report 100% for tools and resources. Each case reads Logic back independently and checks that `outcome.status` agrees with that read-back (a dry run is never `confirmed`; `confirmed` only when the state really changed).

The `silent-control` branch (TouchOSC surface, MIDI key commands, route layer) is merged here, and its tools have cases. If a later revision of that branch adds or renames tools, add cases for them before merging, or the coverage test fails.

Live-verification status has one source of truth: `verify/status.json`, written by the live verifier. `tool_status.py` reads it, so `logic://tools/catalog` and `docs/TOOL_STATUS.md` show the same results.

## Logging and debugging

`log.py` is the single logging module. Wrap new low-level helpers with `log.traced(route, name, ...)`; do not add logging separately to every tool. Never format DEBUG data unless `log.S.debug` is true. Add new tools as usual: the contract registration wraps every registered tool automatically.

- Read failures with `jq 'select(.level == "ERROR" or .level == "WARNING")' ~/Library/Logs/logic-studio-mcp/server.jsonl`, or call the `get_recent_logs` tool. Check rotated files (`server.jsonl.1` ...) for older calls.
- Trace a call by its `call_id`: stderr shows the first 8 characters as `[call=xxxxxxxx]`. Use `jq -c 'select((.call_id // "") | startswith("xxxxxxxx"))' ~/Library/Logs/logic-studio-mcp/server.jsonl` to see `tool.start`, DEBUG steps and `tool.end`. Nested calls have `parent_call_id`. `context_inferred: true` marks a record from a helper or callback thread that did not inherit the context.
- Failed calls include `logic_state` (frontmost window, dialogs and sheets, focused element, project) and, when enabled, `screenshot`.
- Verifier progress: `~/lsm-verify-runs/latest/progress.json` has `total`, `done`, `pass`, `fail`, `skip`, `timeouts`, `current_case`, `current_step`, `started_at`, `elapsed_s`, `eta_s`, `last_failures` and `state` (`running`, `finished`, `aborted`, `interrupted`). Read this small file to check progress without opening the logs. The same folder's `run.log` holds every line tagged with `[case=...]` and ends with a summary table.

## Session audio audit, full bounce and quick samples

- `audit_session_audio` (wrapper: `PYTHONPATH=~/lsm-wt/live-fixes/src ~/logic-studio-mcp/.venv/bin/python ~/lsm-quick/audit.py '<json>'`) reads the project's audio files from disk and, with `use_logic=true` (default), reads tracks, regions and markers from Logic without changing anything. It reports tracks with no audio region or a silent file (buses, outputs, stacks and muted empty tracks are excluded), clipped files (sample peak >= -0.1 dBFS, with clipped-run counts), paired-mic polarity and offset from a 40-150 Hz cross-correlation (positive `set_region_delay` ticks delay the second mic), a per-bar section map, and `recommended_end_bar`. Pass `audio_dir` when the audio lives outside the project bundle. `bounce_section`'s `end_bar` is exclusive.
- Markers: markers inside the song are used as the section map. Markers that start after the end of the audio are ignored for the section map and the bounce end. `write_markers=true` creates the audio-guess sections as named markers only when the song has no markers, never deletes or overwrites markers, retries failed renames, and verifies by reading the markers back, including that no name landed on the wrong bar. `rename_marker` (optionally called with bar and beat) moves the playhead to the marker because Logic's marker text editor follows the playhead, checks the editor and the read-back by bar position, and restores the playhead afterward.
- Audio-guess sections use Intro, Verse 1/2/…, Chorus 1/2/…, Bridge, Interlude, Jam, Solo and Outro. Each guessed section has confidence, low_confidence and reason fields.
- `~/lsm-quick/full_bounce.py '<json>'` (`project`, `name`, optional `out_dir`, `end_bar`, `audio_dir`; `upload_folder_id` is ignored) refuses a project mismatch or soloed tracks, computes the end bar from the last audio plus a 4 s tail, or the last in-song marker if later, bounces bars 1 to that end with Normalize Off, checks that the last 2 s are below -50 dBFS RMS (extends and re-bounces once if not), reports LUFS, true peak and clips, and writes a 320 kbps `.m4a` with `afconvert`.
- `~/lsm-quick/quick_sample.py '<json>'` accepts `section` (a marker name, or an audio-guess section name when the song has no markers) instead of `start`/`end`. After the bounce it compares with the previous sample of the same bar range using logic_studio_mcp.sample_compare: the aligned difference-signal level relative to the sample (residual dB), broad-band deltas, and the largest 1/3-octave moves. It prints a WARNING only for a residual at bounce-variation level (below -35 dB) or widespread small fluctuations with little net tonal change. Run PYTHONPATH=src python -m logic_studio_mcp.sample_compare previous.wav current.wav to compare existing files offline.
