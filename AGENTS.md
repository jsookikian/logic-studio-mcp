# AGENTS.md

Guide for coding agents working on this repository. `CLAUDE.md` points here.

## What this project is

`logic-studio-mcp` is a Python MCP (Model Context Protocol) server that controls Logic Pro 11 on macOS for mixing work. It drives Logic without keystrokes, using Mackie Control Universal (MCU) MIDI, the macOS Accessibility API (PyObjC) and targeted Quartz mouse events. It talks to MCP clients over stdio. It was developed and tested with Logic Pro 11.2.2.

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
| `hot_reload.py`, `_runtime.py` | Transactional hot reload, automatic file watching, and process-lifetime state (the running server and MIDI connection) that survives reloads. |
| `templates.py` | `create_template_from_project`: makes a Logic Project Template from a mixed project, working on a copy. Not yet live-verified. |
| `osc_surface.py` | Pure-Python OSC 1.0 codec, supervised Bonjour `_osc._udp` TouchOSC surface client, echo-proof silent plugin/EQ/send/track control, and setup/status/teardown tools. Not yet live-verified. |
| `midi_keycmds.py` | Channel-16 MIDI-triggered key commands on dedicated virtual port `LogicMCP Keys`, AX-driven `Learn New Assignment`, and `~/.config/logic-studio-mcp/keycmd_bindings.json` catalog. Not yet live-verified. |
| `routes.py` | Ordered route-selection layer (`osc` -> `ax_window`, `keycmd` -> `menu`/`mcu`) enforcing the no-double-action fallback invariant. Configurable via `config.toml` and env. |
| `organize.py` | `organize_session` (classify tracks, plan colors/icons/stacks/starter chains) and `mix_to_template`. Not yet live-verified. |

Control paths:
- **MCU over the `LogicMCP` virtual MIDI port**: mixer faders, pans, mutes, solos and banking.
- **Accessibility (PyObjC `ApplicationServices`/`AppKit`)**: menus (`AXPress`), reading UI state, setting values (`AXValue`), confirming text fields (`AXConfirm`).
- **Quartz mouse events**: only where AX cannot apply an action, such as color swatches, icon cells, some popups and plugin drags.

## Tool registration and direct calls

Tools are functions in `server.py` decorated with `@mcp.tool()`. Each one usually delegates to a function in a feature module.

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
- Install with `uv sync`, which creates `.venv`.
- Give the app that launches the server **Accessibility** permission (System Settings > Privacy & Security > Accessibility). Color and icon verification also needs **Screen Recording** permission.
- Logic Pro must be running. Its Mackie Control surface connects to the virtual `LogicMCP` MIDI port, which the server creates when mixer control is first needed. Run only one server instance at a time, because they share that port name.
- Run the server with `uv run logic-studio-mcp`.
- Optional local settings live outside the repo in `~/.config/logic-studio-mcp/config.toml` (or `config.json`). See the README section "Local configuration".

## Tests

The unit tests are offline and do not control Logic:

```bash
.venv/bin/python -m unittest discover -s tests
```

Run the full suite before and after every change.

## Hard rules for agents

1. **Zero keystrokes.** Never send `System Events` `keystroke` or `key code`, and never synthesize keyboard events. Use MCU, AX and targeted Quartz mouse events only. A keystroke fallback is acceptable only if no zero-keystroke method works, and then only if it is easy, safe and documented in the tool and README.
2. **Never save, close or revert a user's project without explicit confirmation.** Tools that close a project must close it without saving, and only when the caller asked for that.
3. **Destructive or state-changing bulk tools default to dry run.** They return a plan unless `confirm=True` is passed.
4. **Never touch the Master fader or Master channel.** Master is read-only.
5. **Verify after every write.** Read the post-state back (AX value, marker list, track list, screenshot) and report whether it matches what was requested.
6. **Never use red as a track color.** Use calm colors that match the instrument group.
7. **Keep personal info out of the repo.** No personal names, band or song names, project names or dates, email addresses, machine names or absolute home paths. Put user-specific paths in the local config file instead.
8. **Back up before overwriting** any project or template file.
9. **Generic by default; instrument-specific only where the job inherently is.** Tools, checks and descriptions must work for any track or group. Choose reference audio from the user's selection or from signal properties such as duration and loudness, and phrase analysis in terms of frequencies, transients and sources. Exceptions are things that are inherently per instrument, such as the name-to-group classifier and per-instrument-type processing chains, colors and icons.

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

## Adding a new tool

1. Put the implementation in the right feature module, or a new module, and keep pure logic (planning, validation, path handling) separate from UI code so it can be unit-tested.
2. Register it in `server.py` with `@mcp.tool()` and a clear docstring, including its safety behavior.
3. Add unit tests for the non-UI logic in `tests/`.
4. Document it in `README.md`.
5. Mark it **not yet live-verified** in the docstring and README until it has been checked against a running Logic Pro, then remove that note.
6. Follow the hard rules above: zero keystrokes, dry run by default for destructive actions, Master untouched, post-state verified, no personal info.

## Live-unverified tools

These tools are implemented and unit-tested offline, but have not been verified against a running Logic Pro:

- `create_template_from_project`
- `organize_session`
- `mix_to_template`
- `create_marker`, `rename_marker`, `edit_marker`, `delete_marker`, `delete_markers`, `create_markers_from_map`
- `track_mapping` with `create_markers=True`, which now creates markers through `create_markers_from_map`

Things to check when verifying them live, on a scratch project only:
- Template creation: whether Edit > Select > All selects regions in the Tracks area, whether Edit > Delete removes them, and the layout of the File > Save as Template dialog.
- Markers: whether Marker List name, position and length cells accept `AXValue`, and whether Navigate > Other > Delete Marker or Edit > Delete removes the selected marker.
- Organization: the exact palette swatches for brown/tan, navy, grey and slate, the icon names, and stack creation order.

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
