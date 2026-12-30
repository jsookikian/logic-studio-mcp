# logic-studio-mcp

An MCP (Model Context Protocol) server for controlling Logic Pro 11 during mixing workflows. It uses Mackie Control Universal over a virtual MIDI port named `LogicMCP`, macOS Accessibility (PyObjC), and targeted Quartz mouse events to control Logic without keystrokes. The server communicates with MCP clients over stdio. Developed and tested with Logic Pro 11.2.2.

## Features

- **Mixer and transport:** Read mixer state, set faders, pan, mute and solo, bank channels, and control transport.
- **Tracks and routing:** Create and organize tracks, summing track stacks and aux tracks; configure inputs, outputs, sends, sidechains, groups, track colors and track icons.
- **Regions and navigation:** Work with the playhead, cycle ranges, markers, region gain, fades and delay; undo and redo edits.
- **Plugins and automation:** Insert, remove and reorder Logic and third-party plugins, including Universal Audio (UAD) plugins; adjust parameters and bypass states; edit plugin sidechains; write fader, send and plugin-parameter automation.
- **Universal Audio:** Inspect UAD DSP usage, suggest native plugin replacements, and read Apollo and monitoring status (optional).
- **Multitrack session mapping:** Use `track_mapping` to quickly map takes by start and end points and measure every instrument group's average level during the active playing span. It marks each group as ok, low (12 dB or more below the loudest other group, adjustable), or absent (below -42 dBFS, mostly silence or bleed). `detect_tunes` finds tunes separated by silence.
- **Bouncing and analysis:** Bounce a section or batch-bounce multiple tunes. Analyze loudness, true peak, stereo image and tonal balance; check phase and polarity, test mono compatibility, and compare loudness-matched references.
- **Projects:** Inspect, open, save and close Logic projects. Audit a session and apply selected cleanup fixes.
- **Stem export:** Export selected tracks over a bar range, verify every audio file, and resume interrupted exports.
- **Diagnostics:** Write a redacted local support bundle.

The full tool list and descriptions are in [`src/logic_studio_mcp/server.py`](src/logic_studio_mcp/server.py).

## Requirements

- macOS
- Logic Pro 11.2.x
- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/)
- Optional: Universal Audio plugins or an Apollo interface for the UAD features

## Install and run

From the project directory:

```bash
uv sync
```

Grant the application that launches the MCP server permission under **System Settings → Privacy & Security → Accessibility**. Logic Pro must be open, with its Mackie Control control surface connected to the virtual `LogicMCP` MIDI port, which the server creates when mixer control is first needed. Use only one server instance at a time because each uses the same port name.

Run the server:

```bash
uv run logic-studio-mcp
```

To install the command-line tool without a development environment:

    uv tool install .
    # or
    pipx install .

See [client setup](docs/CLIENTS.md) for Claude Desktop, Claude Code and Cursor, and [localization](docs/LOCALIZATION.md) for Logic Pro interface languages. The command `logic-studio-mcp doctor` runs setup diagnostics.

To register it with an MCP client, set the command to the absolute path of `.venv/bin/logic-studio-mcp` in this project:

```json
{
  "mcpServers": {
    "logic-studio-mcp": {
      "command": "/absolute/path/to/logic-studio-mcp/.venv/bin/logic-studio-mcp",
      "args": []
    }
  }
}
```

The server can change tracks, audio and projects. Keep backups, and review any request to save, close or delete before running it.

## Tests

The offline unit tests use Python's built-in `unittest` and do not control Logic Pro:

```bash
.venv/bin/python -m unittest discover -s tests
```

To run them with pytest:

```bash
uv pip install --python .venv/bin/python pytest
.venv/bin/python -m pytest
```

## Mapping takes and checking levels

`track_mapping` takes each take's boundaries from the chosen `reference_track`, or from the track with the most regions. For each take it combines all present instrument groups into one loudness envelope and finds the active playing span: where that envelope stays above `active_thresh_db` (default -36 dBFS) for at least `min_active_sec` (default 8 seconds). This leaves out quiet count-ins, short tuning bursts and dead air at either end. Set `analysis_groups` to use only selected groups for finding this span.

Over that span, the tool measures the average RMS level of each group, using the loudest recorded file in the group. `levels` gives every group its `rms_db`, its `gap_db` below the loudest group, and a `status`:

- `absent`: below `absent_thresh_db` (default -42 dBFS), meaning silence or mostly bleed.
- `low`: `level_margin_db` (default 12 dB) or more below the loudest other present group. `level_margins` overrides this per group, for example `{"bass": 8}`.
- `ok`: neither of the above.

`low_groups` and `absent_groups` list the groups that need attention, so you know before mixing which takes need an instrument pushed up or rebuilt from other mics. The old `drum_low_margin_db` parameter and `drum_low` output remain for compatibility; `drum_low` is true when drums are low or absent.

`detect_tunes` uses `reference_stems` if given; otherwise it picks up to three non-silent audio files per take, preferring the longest and then the loudest, whatever the instrument.

## Reloading code without restarting

After editing the server's code, call the `reload_server` tool instead of restarting the client or server. It reloads the package modules, dependencies first, and replaces the registered tools on the running server. The virtual MIDI connection stays open. If the new code fails to import, the previous code and tools remain active and the tool returns the errors. Clients that support it receive a tools-changed notification.

Set `LOGIC_MCP_AUTORELOAD=1` in the server's environment to reload automatically when files in the package change. Changes are debounced so several saved edits cause one reload.

## Local configuration

Some defaults can be set per machine in `~/.config/logic-studio-mcp/config.toml` (or `config.json`), which lives outside the repository:

```toml
# Default template used by save_project(sync_template=True) when template_path is omitted.
default_template = "~/Music/Audio Music Apps/Project Templates/Rehearsal Mix.logicx"

# Optional overrides for the organize_session palette (Logic color-grid "row,col" or a named color; red is rejected).
[palette]
drums = "1,2"
bass = "2,15"
guitars = "1,8"
keys = "1,19"
vocals = "1,4"
```

The default template is resolved in this order: the `LOGIC_MCP_DEFAULT_TEMPLATE` environment variable, then `default_template` in the config file, then `~/Music/Audio Music Apps/Project Templates/Rehearsal Mix.logicx`.

## Logging and debugging

The server writes structured JSON Lines to `~/Library/Logs/logic-studio-mcp/server.jsonl` and human-readable messages to stderr. The MCP connection itself uses stdout, so logs never go to stdout from the server. The file rotates at 10 MB and keeps 5 backups (`server.jsonl.1` to `server.jsonl.5`).

Configure logging in `~/.config/logic-studio-mcp/config.toml`:

```toml
[logging]
level = "INFO"                  # DEBUG, INFO, WARNING, ERROR, CRITICAL or OFF
stderr_level = "INFO"           # optional; default INFO, or level when level is higher
directory = "~/Library/Logs/logic-studio-mcp"
max_bytes = 10485760
backup_count = 5
capture_logic_state = true      # read-only snapshot of Logic on failures
screenshot_on_failure = false   # saves failure-<call_id>.png next to the log; keeps the newest 20
```

`LOGIC_MCP_LOG_LEVEL` overrides the file and stderr level. `LOGIC_MCP_STDERR_LOG_LEVEL` and `LOGIC_MCP_LOG_DIR` override the stderr level and directory. Restart the server or reload it to apply changes to the config file.

Each tool call writes a `tool.start` and a `tool.end` record with the same `call_id`. The end record includes the redacted arguments, duration, outcome status, control route, fallbacks, retries, timeouts and a short summary of the state before and after. At DEBUG, the AX, MCU, OSC, MIDI key-command, menu and subprocess steps inside the call are logged with their own timing. Successful read-only tools are logged with status `ok`. Home directories are written as `~`, and secrets such as tokens and passwords are removed.

```bash
tail -f ~/Library/Logs/logic-studio-mcp/server.jsonl | jq .
jq 'select(.level == "ERROR" or .level == "WARNING")' ~/Library/Logs/logic-studio-mcp/server.jsonl
jq 'select(.call_id == "CALL_ID")' ~/Library/Logs/logic-studio-mcp/server.jsonl
```

The read-only MCP tool `get_recent_logs(level="WARNING", tool=None, call_id=None, limit=100)` and the resource `logic://logs/recent` return recent records (**not yet live-verified**). `support_bundle` includes the recent server logs and the latest verifier log, redacted again. It does not include failure screenshots, because a screenshot can show anything on the screen.

Each live verification run also writes `run.log` and `progress.json` in its run folder:

```bash
tail -f ~/lsm-verify-runs/latest/run.log
cat ~/lsm-verify-runs/latest/progress.json
```

## Templates and session organization (not yet live-verified)

- `create_template_from_project(template_name, source_project_path=None, confirm=False, overwrite=False, reopen_source=True, allow_unsaved_changes=False)` turns a mixed project into a Logic Project Template in `~/Music/Audio Music Apps/Project Templates/<name>.logicx`, with all audio/MIDI regions removed. Tracks, stacks, aux/bus channels, sends, levels, plugin chains, colors, icons, names and I/O are kept. The source project is never modified or saved: the tool copies the `.logicx` package to `~/logic-mcp-backups/template-work/`, opens the copy, deletes its regions through Edit > Select > All and Edit > Delete (menu AX presses), saves it with File > Save as Template…, closes the copy without saving, and reopens the previously open project. With `confirm=False` it only returns a dry-run plan. It refuses when the open project has unsaved changes unless `allow_unsaved_changes=True`, and refuses to overwrite an existing template unless `overwrite=True`, in which case the old template is backed up to `~/logic-mcp-backups/template-backups/` first. Editing Logic's binary project data directly to strip regions was considered and rejected as not robust.
- `organize_session(confirm=False, color_mode="respect", apply_icons=True, apply_stacks=True, apply_plugins=True)` classifies track names into drums, bass, guitars, keys, vocals, fx and other, then plans calm per-group colors (never red), matching icons, a summing stack for each classified instrument group with two or more tracks, and starter stock plugin chains. Pass `stack_groups` (for example `["guitars", "keys"]`) to choose which groups are stacked. `color_mode="respect"` keeps a group's existing colors when they are consistent within the group, distinct from other groups and not red, and recolors only default/uncolored, red or inconsistent tracks; `"fill_missing"` colors only default/uncolored or red tracks; `"recolor_all"` applies the palette everywhere. Each track is reported as kept or changed, with the reason. Default palette: drums warm tan/brown (kick/snare deeper, overheads/room lighter), bass deep blue, guitars green (lead brighter), keys purple, lead vocal gold, backing vocals lighter gold, group buses a darker shade of their group, FX returns grey, unknown tracks slate.
- `mix_to_template(template_name, confirm_organize=False, confirm_template=False, ...)` describes the workflow organize_session, then mixing, then create_template_from_project. The template is saved only when `confirm_template=True`.

## Marker management (not yet live-verified)

Alongside `list_markers`, `create_marker_at_playhead` and `jump_to_marker`:

- `create_marker(bar, beat=1, name=None, length_bars=None)` moves the playhead with Go To Position, creates the marker, then renames or resizes it.
- `rename_marker(index_or_name, new_name)`
- `edit_marker(index_or_name, new_bar=None, new_beat=None, new_length=None, new_name=None)` moves, resizes or renames a marker.
- `delete_marker(index_or_name)`
- `delete_markers(indices_or_names=None, start_bar=None, end_bar=None, confirm=False)` bulk-deletes; the dry run lists what would be deleted.
- `create_markers_from_map(items, confirm=True)` bulk-creates from `[{"bar", "beat"?, "name"?}]`. `track_mapping(create_markers=True)` uses it.

Markers are addressed by 1-based index or by name. Each tool returns the marker list afterwards so the result can be checked. These tools use only AX menu presses and AXValue writes, never keystrokes. If Marker List cells turn out not to accept AXValue for names, positions or lengths, no keystroke fallback is implemented; the tool reports that the change was not confirmed.

## UI parity and popup-menu tools (not yet live-verified)

The goal is that anything a person can do in Logic by clicking around is doable through the MCP. [`docs/UI_PARITY.md`](docs/UI_PARITY.md) lists Logic mixing and session capabilities and, for each, the MCP tool that covers it or that it is missing, plus the likely zero-keystroke route.

Logic often hides a control's value from accessibility. The mixer Input/Output slot buttons, for example, expose only a generic description. Clicking them opens a standard menu whose items and checked state (`AXMenuItemMarkChar`) are readable and pressable. `popup_menu.py` implements this pattern once: open the control (`AXPress`, then `AXShowMenu`, then a targeted mouse click), walk the menu tree including submenus, read the checked path, select an item by path, close the menu with `AXCancel`, and verify by reopening it. No keystrokes are used.

- `get_track_io(track_name, include_choices=False)` now reads a track's Input and Output by opening the slot menus and reading the checked item. It falls back to the slot description if a menu cannot be opened.
- `list_track_io_options(track_name, which="both")` lists the choices in the Input and Output menus.
- `set_track_input(track_name, path, confirm=True)` and `set_track_output(track_name, path, confirm=True)` choose an item in the slot menu, for example `"Input 3"`, `"Bus > Bus 5"` or `"Stereo Output"`. With `confirm=False` they return a dry-run plan. They verify by reopening the menu. The previous MCU-based versions remain as `set_track_input_mcu` and `set_track_output_mcu`. The old keyword names `input_source` and `output` still work.
- `set_send_destination(track_name, slot, bus, confirm=False)` changes the bus of an existing send through the Inspector send-slot menu. Dry run unless `confirm=True`.
- `import_audio_file(path, track_name=None, bar=None, beat=1, confirm=False)` selects the track, moves the playhead, and uses File > Import > Audio File... and the open panel. Dry run unless `confirm=True`.
- `export_all_tracks(output_dir, start_bar=None, end_bar=None, start_beat=1, end_beat=1, confirm=False, overwrite=False)` uses File > Export > All Tracks as Audio Files..., optionally limited to a bar range. Dry run unless `confirm=True`. It refuses a folder that already contains audio files unless `overwrite=True`, and then backs them up first.
- `list_channel_strip_settings(track_name)`, `load_channel_strip_setting(track_name, setting, confirm=False)` and `save_channel_strip_setting(track_name, name, confirm=False, overwrite=False)` use the channel strip Setting menu.
- `list_undo_history(close=True)` opens Edit > Undo History, reads the steps and closes the window.

All of these reject Master where they change a track. None has been checked against a running Logic Pro yet.

## Region editing tools (not yet live-verified)

`region_ops.py` adds Tracks-area region editing. All of these are implemented and unit-tested offline but **not yet live-verified** in Logic Pro. Destructive ones default to a dry run unless `confirm=True`, and every write reads the result back.

- `list_regions(track=None, start_bar=None, end_bar=None)` lists regions with track, index within the track, name, start/end bar and selection state.
- `select_regions(tracks=None, region_indices=None, start_bar=None, end_bar=None, all_regions=False, name_contains=None)` selects regions by track, index, overlapping bar range, name, or all regions.
- `move_region(track, region_index=0, to_bar=None, to_beat=1, to_track=None, confirm=False)` moves a region in time through the Region Inspector Position field, and to another track by dragging it.
- `trim_region(track, region_index=0, new_start_bar=None, new_start_beat=1, new_end_bar=None, new_end_beat=1, confirm=False)` sets a region's start and/or end through the Region Inspector Position and Length fields.
- `split_region_at_bar(track, region_index=0, bar=1, beat=1)` selects the region, moves the playhead and uses Edit > Split > Regions at Playhead.
- `join_regions(...)` uses Edit > Bounce or Join > Join (or Join per Tracks).
- `copy_regions(...)`, `paste_regions(track=None, bar=None, beat=1)` and `duplicate_regions(..., copies=1)` use Edit > Copy, Edit > Paste and Edit > Repeat > Once.
- `delete_regions(..., confirm=False)` uses Edit > Delete. The dry run lists exactly which regions would go, and nothing is deleted if the selection does not match the plan.
- `set_region_mute(track, region_index=0, muted=None)` and `set_region_loop(track, region_index=0, loop=None)` use the Region Inspector checkboxes.
- `bounce_regions_in_place(..., destination="new_track", source="leave", confirm=False)` uses File > Bounce > Regions in Place.
- `normalize_region_gain(..., process=None, method=None, target_level=None, confirm=False)` uses Functions > Normalize Region Gain, which changes region gain without altering the audio file.
- `strip_silence(track, region_index=0, ..., confirm=False)` opens the region's shortcut menu with a right-click, chooses Remove Silence, and sets the Remove Silence window.

Region gain, fades and delay remain `set_region_gain`, `set_region_fades` and `set_region_delay`. The Region Inspector Position and Length fields are documented in the current Logic Pro guide but were announced as new in Logic Pro 13, so on 11.2.2 move and trim may find no such fields; they then fail with a clear error instead of guessing.

## Extracting a take into a new project (not yet live-verified)

- `extract_take_audio(start_bar, end_bar, output_dir, source_project_path=None, pre_roll_bars=1, post_roll_bars=1, tracks=None, method="auto", exported_dir=None, exported_start_bar=1, bpm=None, confirm=False)` writes one WAV per track for a take. `start_bar` is inclusive and `end_bar` is exclusive (the cycle end). The range is padded by `pre_roll_bars` before it (never before bar 1) and `post_roll_bars` after it. Every output starts at the same sample and has the same length, and the source sample rate, bit depth and channel count are kept (normally 48 kHz / 24-bit).
- `extract_take_to_new_project(start_bar, end_bar, new_project_path, template=None, pre_roll_bars=1, post_roll_bars=1, source_project_path=None, tracks=None, keep_inputs=True, confirm=False, method="auto", exported_dir=None, exported_start_bar=1, bpm=None, name_map=None, target_track_names=None, save_new=False, allow_closing_dirty=False)` does the same extraction, then copies the template to `new_project_path` (the template is never modified; the default template comes from local config, as for `save_project`), opens the copy, imports each WAV at bar 1 onto the matching track, and checks track inputs.

How the audio is obtained (`method`):

- `files`: use WAVs already exported to `exported_dir`, for example by `export_all_tracks`. If they already have the padded range's length they are copied; otherwise they are sliced from `exported_start_bar`.
- `slice`: slice the source project's audio files on disk. This is allowed only when each track has exactly one used audio file, all of those files have the same length, and they share one start time (checked from the WAV `bext` time reference when present), which means each track is a single region starting at bar 1. Offsets are computed from the project tempo and time signature, assuming a constant tempo. Region edits, fades and region gain are not applied.
- `export`: Logic's own File > Export > All Tracks as Audio Files... limited to the cycle range, through `export_all_tracks`. This renders region offsets, edits, fades and tempo changes correctly, but it drives the open source project.
- `auto` (default) picks `files` when `exported_dir` is given, then `slice` when it is valid, otherwise `export`.

Checks: all outputs must have the same length and format. Each track's RMS is reported, and tracks below -60 dBFS are listed as silent. Alignment is checked by cross-correlating log-RMS envelopes between every pair of tracks; tracks that share enough signal are grouped, and a track whose offset within its group is more than 20 ms is flagged. Tracks that share too little signal with any other track are reported as inconclusive.

Track mapping: an identical name wins, then a small alias table of generic names (for example a plural "lead vocals" to "lead vocal", or a piano track to a keys track), extended by an optional `[track_aliases]` table in the local config (`~/.config/logic-studio-mcp/config.toml` or `config.json`, mapping source track names to target track names) and by `name_map`, then a match ignoring spaces and punctuation, then a fuzzy match that requires the numbers in the names to agree. Each target track is used once. A track is created only when nothing matches. `name_map` adds aliases, and `target_track_names` lets the dry run preview the mapping.

Safety: both tools return the full plan unless `confirm=True`. `new_project_path` must end in `.logicx`, must not already exist, and must not be the template or the source project or lie inside either. The source project is never saved. If a project is open when the new one must be opened, it is closed without saving only when it has no unsaved changes or `allow_closing_dirty=True`. With `keep_inputs=True`, inputs are read with `get_track_io` before and after the imports, and any input that changed is set back and re-read. The new project is saved only when `save_new=True`. The take starts at bar `1 + pre_roll` in the new project; the result reports this offset, the mapping, file paths, per-track RMS and the input check.

## Track management and project file tools (not yet live-verified)

Implemented in `tracks_mgmt.py` and `project_files.py`. Every state-changing tool returns a dry-run plan unless `confirm=True`, reads the result back and reports `verified`. Master and Stereo Out are rejected, and no keystrokes are used. None of these has been checked against a running Logic Pro yet.

Track management:

- `select_tracks(tracks)` selects one or more arrange tracks by name and verifies the selection.
- `duplicate_track(track, mode="settings", new_name=None, confirm=False)` duplicates a track directly below itself. `mode` is `"settings"` (an empty copy with the same settings, Track > Other > New Track with Duplicate Settings), `"settings_and_content"` (also copies the regions) or `"same_instrument"` (the same channel strip).
- `delete_tracks(tracks, confirm=False, force=False)` is a confirm-gated delete for one or more tracks. Tracks that contain regions are refused unless `force=True`.
- `move_track(track, to_index=None, before=None, after=None, confirm=False)` reorders a track by dragging its header. `to_index` is the 1-based position in the final order. The result is checked against the expected header order.
- `set_track_hidden(tracks, hidden=True, confirm=False)` hides tracks with the singular or plural Hide Selected Track(s) command in Track or Track > Other. If that command is missing, it uses the track header shortcut menu or the per-track Hide buttons. To unhide, it shows hidden tracks with Track > Toggle Hide View, turns off each track's Hide button, then restores the previous view. `list_hidden_tracks()` reports hidden tracks the same way and restores the view.
- `set_record_enable(track, enabled, confirm=False)` and `set_input_monitoring(track, enabled, confirm=False)` click the header button if needed and read its state back. If the button is hidden, it is shown through Track > Configure Track Header.
- `create_tracks(track_type, count=1, channel_format=None, input=None, output=None, names=None, bus=None, ascending_inputs=False, confirm=False)` creates `audio`, `software_instrument` or `external_midi` tracks through the New Tracks dialog (Track > New Tracks...), or `aux` / `bus` channel strips through the Mixer. `names` gives one name per new track.
- `create_stack(tracks, stack_type="summing", name=None, confirm=False)` wraps `create_track_stack` with a dry run. `flatten_stack(stack_track, confirm=False)` wraps `flatten_track_stack` (Track > Flatten Stack) and checks that the menu item is enabled. `set_stack_collapsed(stack_track, collapsed=True, confirm=False)` uses the stack's disclosure triangle.
- `get_track_group(track)` reads a track's Mixer group. `assign_tracks_to_group(tracks, group, confirm=False)` assigns several tracks to a group, or clears it with `None`.

Project files (confirm-gated; the open project is never closed or replaced unless you allow it):

- `new_empty_project(confirm=False, close_current_without_saving=False)` uses File > New and presses Create in the New Tracks dialog.
- `new_from_template(template, destination_path=None, confirm=False, close_current_without_saving=False, overwrite=False)` takes a template name or path. With `destination_path`, the template is copied there and the copy is opened, so the template is never modified. Without it, File > New from Template (the Project Chooser) is used.
- `save_project_as(path, confirm=False, overwrite=False)` uses File > Save As..., and `save_copy_as(path, confirm=False, overwrite=False)` uses File > Save a Copy As.... Paths get `.logicx` if they have no suffix. An existing destination is refused unless `overwrite=True`, and then it is backed up to `~/logic-mcp-backups/project-files/` first. The open project's own file is never a destination.
- `list_recent_projects()` lists File > Open Recent. `open_recent_project(name_or_index, confirm=False, close_current_without_saving=False)` opens one of those entries.
- `close_project(confirm=False, discard_unsaved=False)` is a confirm-gated wrapper around `close_project_without_saving`. If the project has unsaved changes, `discard_unsaved=True` is also required.
- `get_project_settings()` reads the tempo and sample rate from the saved project metadata, and reads the sample rate and recording bit depth from File > Project Settings > Audio and Recording, closing those windows afterwards. `set_project_sample_rate(sample_rate, confirm=False)` uses the Sample Rate pop-up menu in File > Project Settings > Audio.

New, New from Template and Open Recent refuse to replace an open project unless `close_current_without_saving=True`. When the open project has unsaved changes, that flag discards them, so save first if you want to keep them.

## Global tracks, automation, mastering and recording (not yet live-verified)

Every tool in this section is **not yet live-verified**. All state-changing tools return a plan unless `confirm=True`, and then read back the result. Master remains read-only. None of these tools saves or closes a project, and none sends keystrokes.

### Tempo, signatures and global tracks

Tempo and signature tools use the Tempo List and Signature List. Creating an event moves the playhead and restores its previous bar and beat afterwards. Signature changes are entered in Logic's Time Signature and Key Signature dialogs.

- `get_tempo()`: Read the live tempo at the playhead and every tempo event from the Tempo List.
- `get_time_signature()`: Read the time signature at the playhead and all time signature events from the Signature List.
- `get_key_signature()`: Read the key signature at the playhead and all key signature events from the Signature List.
- `set_tempo(bpm, confirm=False)`: Set the project's initial tempo (the first Tempo List event). Later tempo changes are preserved.
- `add_tempo_change(bar, bpm, beat=1, replace=False, confirm=False)`: Add a tempo change at a bar and beat in the Tempo List. replace=True edits an existing tempo event there.
- `set_time_signature(time_signature, bar=1, confirm=False)`: Set the time signature (for example '3/4') at a bar, creating or editing that bar's event.
- `set_key_signature(key, bar=1, beat=1, confirm=False)`: Set the key signature (for example 'F minor') at a bar and beat, creating or editing that position's event.
- `delete_global_event(kind, bar, beat=1, confirm=False)`: Delete one tempo, time_signature or key_signature change. The initial event is protected.
- `get_smart_tempo()`: Read File > Project Settings > Smart Tempo: project tempo mode and defaults for new recordings and imports.
- `set_smart_tempo(mode=None, new_recordings=None, imported_files=None, trim_new_regions=None, confirm=False)`: Set Smart Tempo. mode: Keep, Adapt or Automatic. new_recordings/imported_files: off, flex_only, on, align_bars or align_bars_and_beats. Adapt mode can turn Cycle off and changes project tempo.
- `get_global_tracks()`: Read whether global tracks are shown and which individual global tracks are enabled.
- `set_global_tracks(visible=None, tracks=None, confirm=False)`: Show or hide global tracks and/or individual ones such as {'Tempo': True, 'Marker': False}.

### Automation

Modes are chosen from the channel strip's automation popup. Lanes are shown with Mix > Show Automation and the track header's Automation Parameter popup. Point tools use the Automation Event List if a zero-keystroke menu command opens it, or accessibility-exposed points on the automation lane. Apple documents the Automation Event List as a key command, so it may not be available without one; no keystroke fallback is used. If neither route exposes numeric points, the tools stop without guessing coordinates, and the existing real-time rides (write_fader_ride, write_send_ride, write_plugin_param_ride) remain available. Reading automation points selects the track and shows its automation lane.

- `get_track_automation_mode(track_name)`: Read a track's automation mode from its channel strip automation popup.
- `set_track_automation_mode(track_name, mode, confirm=False)`: Set Off, Read, Touch, Latch, Write or Trim through the channel strip's automation popup. Trim uses Touch when the track is not already in Touch or Latch. Write erases existing automation during playback. Master is blocked.
- `show_automation_lane(track_name, parameter="volume", plugin=None, visible=True, confirm=False)`: Show a track's automation for volume, pan, or a plugin parameter (parameter + plugin), via Mix > Show Automation. visible=False hides automation on all tracks.
- `read_automation_points(track_name, parameter="volume", plugin=None, start_bar=None, end_bar=None)`: Read automation points for volume, pan or a plugin parameter. Selects the track and shows that automation lane. If Logic exposes no points, reports that and does not claim the lane is empty.
- `add_automation_points(track_name, points, parameter="volume", plugin=None, replace=False, confirm=False)`: Add automation points [{'bar': 5, 'beat': 1, 'value': -6}] for volume (dB), pan (-64 to 63) or a plugin parameter. replace=True edits existing points at the same positions. Dry run unless confirm=True; reads select the track and show its automation.
- `delete_automation_points(track_name, parameter="volume", plugin=None, bar=None, beat=1, start_bar=None, end_bar=None, confirm=False)`: Delete automation points of one parameter at a bar/beat or within an inclusive bar range.
- `delete_all_track_automation(track_name, confirm=False)`: Delete all automation on exactly one track with Mix > Delete Automation > Delete All Automation on Selected Track. Never uses the all-tracks command. Master is blocked.

### Mastering Assistant and ChromaGlow

Mastering Assistant is used only on Stereo Out. Disabling it bypasses it and keeps its settings. Loudness and width use the values that Logic displays.

- `get_mastering_assistant()`: Read Mastering Assistant state and settings on Stereo Out. Does not create it if absent.
- `set_mastering_assistant_enabled(enabled, confirm=False)`: Enable or bypass Mastering Assistant on Stereo Out. Enabling adds it through Mix > Mastering Assistant if absent, which starts analysis. Disabling bypasses it without removing it.
- `set_mastering_assistant(character=None, loudness=None, eq=None, excite=None, width=None, auto_eq=None, loudness_compensation=None, low_freq=None, low_gain=None, mid_freq=None, mid_gain=None, high_freq=None, high_gain=None, confirm=False)`: Change Mastering Assistant on Stereo Out. character: Clean, Valve, Punch or Transparent. loudness and width use the values Logic displays. eq toggles Custom EQ; auto_eq is a percentage.
- `analyze_mastering_assistant(timeout_seconds=120, confirm=False)`: Analyze or reanalyze the project with Mastering Assistant on Stereo Out. Uses the cycle range if Logic has one set. This recalculates mastering settings.
- `read_loudness_meter(open_mastering_assistant=False)`: Read loudness values exposed by an open Loudness Meter or Mastering Assistant window. Set open_mastering_assistant=True to open the existing Mastering Assistant. Does not start playback or create plugins.
- `insert_chromaglow(track_name, parameters=None, allow_duplicate=False, confirm=False)`: Insert the stock ChromaGlow saturation plugin into an empty Audio FX slot on any track, reusing an existing instance unless allow_duplicate=True, and optionally set its parameters. Master is blocked.

### Stem Splitter

The separator uses the region's Processing > Stem Splitter shortcut menu unless a menu-bar command is available. It requires Apple silicon.

- `split_stems(stems, track_name=None, region_index=None, submix=None, timeout_seconds=300, confirm=False)`: Run Stem Splitter on one audio region. stems: Vocals, Drums, Bass, Other, and Guitar/Piano in Logic 11.2. Uses the single selected region unless track_name and zero-based region_index are given. Creates a summing stack and mutes the original region.

### Recording settings

These tools only change settings; they never start recording. Hidden control-bar buttons may need to be added by customizing the control bar.

- `get_recording_settings()`: Read control-bar and Record menu states: count-in, metronome, cycle, replace, autopunch, quick punch, low latency and monitoring, plus autopunch locators. None means the control is hidden or unreadable.
- `set_count_in(enabled=None, duration=None, confirm=False)`: Turn count-in on/off and/or set its duration ('1 Bar' to '6 Bars', or beats like '2/4', or 'None') via Record > Count-in.
- `get_metronome_settings()`: Read the metronome button and File > Project Settings > Metronome.
- `set_metronome(enabled=None, settings=None, confirm=False)`: Turn the metronome on/off and/or change metronome settings: simple_mode, click_while_recording, only_during_count_in, click_while_playing, polyphonic, audio_click, bar, group, beat, division, tone, volume.
- `get_cycle_recording()`: Read Cycle and Replace states and the overlapping-recording modes in Logic Pro > Settings > Recording.
- `set_cycle_recording(enabled=None, start_bar=None, end_bar=None, audio_mode=None, midi_mode=None, replace=None, confirm=False)`: Set Cycle, its bar range, audio and MIDI behavior for overlapping cycle recordings, and Replace mode. Does not start recording.
- `set_autopunch(enabled=None, start_bar=None, end_bar=None, start_beat=1, end_beat=1, quick_punch=None, confirm=False)`: Set Autopunch mode and its punch-in/punch-out locators, and optionally Allow Quick Punch-In. Does not start recording.
- `get_monitoring_settings()`: Read low-latency and input-monitoring defaults from Logic Pro > Settings > Audio > General and Record > Auto Input Monitoring.
- `set_monitoring_settings(software_monitoring=None, auto_input_monitoring=None, input_monitoring_focused_track_only=None, independent_monitoring_level=None, low_latency=None, low_latency_limit_ms=None, confirm=False)`: Set default input monitoring and Low Latency Monitoring mode (Logic Pro > Settings > Audio > General). These software preferences apply beyond the current project.
- `set_low_latency_mode(enabled, confirm=False)`: Turn Low Latency Monitoring mode on or off.

## MIDI composition, instruments and Session Players

These tools are implemented and unit-tested offline, but **not yet live-verified** in Logic Pro. Every tool that changes Logic or writes a file is a dry run unless `confirm=True`, and tools that change a track reject Master.

**Positions.** Notes and events use bar/beat positions relative to the start of the MIDI file or region (bar 1, beat 1 is the start). A beat is counted in the denominator unit of `time_signature` (default 4/4). A note is an object such as `{"pitch": "C4", "bar": 1, "beat": 1, "length_beats": 1, "velocity": 100, "channel": 1}`; `pitch` can be a MIDI number or a name (C4 = 60 by default; pass `middle_c_octave=3` for C3 = 60). `start: "2.3"` or `start: [2, 3]` also work. A chord is `{"symbol": "Am7", "bar": 2}` or `{"root": "C", "quality": "minor", "octave": 4, "inversion": 1, "bass": "G"}`, or an explicit `notes` list. Qualities include major, minor, dim, aug, sus2, sus4, 5, 6, m6, 7, maj7, m7, m7b5, dim7, 9, maj9, m9, add9 and 7sus4, and slash chords set the bass. CC, program change, pitch bend (`value` -8192..8191 or `unsigned` 0..16383), aftertouch (channel, or polyphonic when `pitch` is given) and SysEx (hex string or byte list) events take the same positions. Pass `tracks` (a list of these specs) to write a format 1 file.

- `write_midi_file(path=None, notes=None, chords=None, cc=None, program_changes=None, pitch_bends=None, aftertouch=None, sysex=None, tracks=None, tempo=None, time_signature=None, ppq=960, name=None, length_bars=None, middle_c_octave=4, overwrite=False, confirm=False)` writes a Standard MIDI File without touching Logic. Without `path` it writes under `~/logic-mcp-midi/`. It never overwrites unless `overwrite=True`.
- `read_midi_file(path, time_signature=None)` parses a `.mid` file and lists its notes and other events.
- `import_midi_file(path, track_name=None, bar=None, beat=1, confirm=False)` selects the track, moves the playhead and uses File > Import > MIDI File....
- `create_midi_region(track_name, bar=1, beat=1, notes=None, chords=None, cc=None, program_changes=None, pitch_bends=None, aftertouch=None, sysex=None, tracks=None, tempo=None, time_signature=None, length_bars=None, name=None, middle_c_octave=4, confirm=False)` writes a `.mid` file under `~/logic-mcp-midi/` and imports it onto the track at the bar.
- `export_selection_as_midi(track_name, region_index=0, output_path=None, overwrite=False, confirm=False)` selects the region and uses File > Export > Selection as MIDI File.... An existing output file blocks the export unless `overwrite=True`, which backs it up first.
- `read_region_notes(track_name, region_index=0, time_signature=None, output_path=None, overwrite=False, confirm=False)` exports the region as MIDI and returns its notes (bar, beat, length, pitch, velocity, channel) and other events.
- `get_region_midi_params(track_name=None, region_index=0)` reads Quantize, Transpose, Velocity, Dynamics, Gate Time and Delay from the Region Inspector.
- `set_region_midi_params(track_name, region_index=0, quantize=None, transpose=None, velocity=None, dynamics=None, gate_time=None, confirm=False)` sets those fields and reads them back. `quantize_region(track_name, grid, region_index=0, confirm=False)` (grids such as `1/16`, `1/8T`, `1/16S`, `off`), `transpose_region(track_name, semitones, region_index=0, confirm=False)` and `set_region_velocity(track_name, offset, region_index=0, confirm=False)` are shortcuts.
- `list_midi_ports()`, `open_midi_play_port(name="LogicMCP Notes")`, `close_midi_play_port()`, `send_midi(kind, channel=1, note=None, velocity=100, controller=None, value=None, program=None, unsigned=None, duration_ms=None, notes=None, data=None, port_name="LogicMCP Notes")` and `play_midi_sequence(events, tempo=120.0, time_signature=None, port_name="LogicMCP Notes", max_seconds=600.0, confirm=False)` send MIDI in real time on a second virtual source, separate from the Mackie Control port `LogicMCP` (that name is refused). `kind` is `note`, `note_off`, `chord`, `cc`, `program`, `pitch_bend`, `aftertouch` or `sysex`. Logic only plays or records these messages if it receives from that port. The play port is kept in process state so it survives `reload_server`.
- `create_software_instrument_track(name=None, patch=None, instrument=None, kind="software_instrument", confirm=False)` uses Track > New Software Instrument Track (or Track > New External MIDI Track with `kind="external_midi"`), then optionally renames the track, loads a Library patch and inserts an instrument.
- `list_library_patches(query=None, max_items=500)` opens the Library (or Browser) pane if needed and lists visible patch rows.
- `load_library_patch(track_name, patch, confirm=False)` selects the track, finds the patch row (exact match, otherwise a unique partial match; ambiguous names are refused), selects or double-clicks it, and checks the channel strip Setting name or track name.
- `get_instrument_slot(track_name)` and `insert_instrument_plugin(track_name, instrument, confirm=False)` read and set the Instrument slot through its popup menu.
- `create_session_player_track(player="drummer", name=None, style=None, use_default_chord_progression=None, confirm=False)` uses Track > New Tracks... and the Session Player buttons (Drummer, Bass Player, Keyboard Player), with an optional style from the dialog's Details area.
- `list_session_player_styles(player=None)` reads the player types and styles from the New Tracks dialog, then cancels it.
- `get_session_player_params(track_name=None, region_index=0)` and `set_session_player_params(track_name=None, region_index=0, complexity=None, intensity=None, fill_amount=None, fill_complexity=None, swing=None, feel=None, dynamics=None, humanize=None, pattern=None, style=None, preset=None, follow_chords=None, confirm=False)` read and set Session Player Editor controls. Slider values are 0..1, mapped onto each control's range.

## Session audit, cleanup and support (not yet live-verified)

Show the Mixer before auditing; the audit does not open a hidden Mixer. By default it opens and closes input/output menus to read their checked items, without changing assignments. Use `deep_io=False` to skip that. `inspect_hidden=True` temporarily shows hidden tracks and restores the view.

1. `audit_session()` reports empty tracks, unused auxes and buses, muted and hidden tracks, orphan sends, bypassed plugins, clipping and high faders, missing or offline audio, duplicate names, tracks without inputs, potentially heavy plugin chains and unsaved changes. Audio references come from the last saved project. Heavy chains are estimated from plugin names and counts; they are not a live CPU or DSP measurement. Checks that could not be read are listed under `unavailable`.
2. `plan_session_cleanup()` returns a `plan_id` and individual fixes. No fix is selected by default. `select_reversible=True` preselects reversible fixes; `include_deletions=True` also offers deletions, which are never preselected.
3. `apply_session_cleanup(plan_id, fix_ids=[...])` previews the chosen fixes. Add `confirm=True` to apply and verify them. Fixes whose state changed since planning are skipped or rejected.
4. `undo_session_cleanup(plan_id, confirm=True)` reverses applied fixes if their state has not changed since.

Reversible fixes rename duplicate tracks, copy a uniquely matching missing audio file into the project, change mute or hidden state, turn empty tracks off, bypass orphan sends, enable plugins, lower faders, assign inputs you specify, and freeze heavy chains. External missing audio references, unsaved changes and Master are reported for manual attention. The cleanup tools never save or close the project.

### Verified stem export

- `export_plan(range={"start_bar": 1, "end_bar": 9}, tracks=None, format="wav", folder="~/Music/Stems")` stores a plan. The end bar is exclusive. Omit `range` for the full project and `tracks` for all tracks. Formats: WAV, AIFF, CAF, FLAC, MP3 and M4A. Logic track export uses the project sample rate.
- `export_run(plan_id, confirm=False)` previews the plan; `confirm=True` exports into a staging folder, checks that each file exists and has the expected duration, signal and sample rate, then moves verified files into the destination. It restores the previous track selection and cycle.
- `export_resume(plan_id, confirm=False)` continues an interrupted export, keeping verified files that are unchanged and exporting the rest. Add `confirm=True` to run it.

`export-manifest.json` in the destination maps each file to its track and records checksums and verification results. Existing files block the plan unless `overwrite=True`; replaced files are backed up. Silent files fail verification unless listed in `allow_silent`. For projects with tempo changes, pass `expected_duration_s`.

Plans persist in `~/Library/Application Support/logic-studio-mcp` (or `LOGIC_MCP_STATE_DIR`) and are tied to the project they were made for.

### Support bundle

`support_bundle()` or `logic-studio-mcp support-bundle` writes a local zip containing versions, the tool registry, recent logs and tool traces, and diagnostic checks. Home paths, usernames, hostnames and common secrets are redacted. Nothing is uploaded. Review the contents before sharing, because log messages can still contain project details such as track names.

## Outcome contract, stable targets, resources and setup doctor (not yet live-verified)

Every state-changing tool keeps its existing result keys and adds an `outcome` block:

- `status`: `confirmed` (the tool wrote and its independent readback agreed), `unverified` (attempted, but no readback confirmed it), `failed` (it did not land), `planned` (dry run, nothing written) or `refused` (a typed precondition failed before Logic was touched).
- `retry_safe`, `write_attempted`, `target` (the resolved track identity), `before`/`after`, `restored` (view or selection state put back, when the tool reports it) and `warnings`.
- Refusals use codes such as `no_project_open`, `logic_not_running`, `blocking_dialog`, `permission_missing`, `ambiguous_target`, `target_identity_mismatch` and `writes_blocked_unknown_state`. Set `LOGIC_MCP_PREFLIGHT=0` to skip the precondition checks.
- If a write times out, Logic's state is treated as unknown and later writes are refused until a fresh successful read (a read-only tool, `inspect_session`, or a resource read) succeeds.

`inspect_session()` lists the open project's tracks with a stable `target_ref` for each (index, name, occurrence among same-named tracks, and a channel-strip fingerprint). Track tools accept optional `target_ref` or `expected_name`. A `target_ref` is resolved against a fresh track list; if the track moved it is followed only when the identity is unambiguous. Name-addressed tools refuse a `target_ref` whose name is shared by several tracks, because they cannot tell those tracks apart. For the MCU channel tools (`set_fader_db`, `set_pan`, `set_mute`, `set_solo`), `target_ref` is mapped to the visible MCU channel by name, and `expected_name` checks the channel's LCD name, allowing for Logic's abbreviations.

Read-only MCP resources can be read without calling a tool: `logic://health`, `logic://transport`, `logic://tracks`, `logic://mixer`, `logic://markers`, `logic://tempo`, `logic://project`, `logic://plugins/installed`, `logic://uad/dsp` and `logic://tools/catalog` (every tool with its live-verified status), plus the templates `logic://track/{name}` and `logic://strip/{name}/plugins`. `reload_server` re-registers them.

`doctor()` and `python -m logic_studio_mcp doctor [--json] [--strict]` check the macOS version, Logic version, whether Logic is running, Accessibility, Automation and Screen Recording permissions for the current process, the `LogicMCP` MIDI port, the Mackie Control surface setup (a string check of Logic's control-surface preferences), the UA Mixer Engine on 127.0.0.1:4710, Python dependencies and the local config file. Each non-passing check includes a fix. The doctor never creates MIDI ports or changes anything.

`offline_read_project(path)` reads a saved `.logicx` package without opening Logic: tempo, sample rate, time signature, key, saved track count, referenced audio files with WAV durations, alternatives, backups and autosaves. It reports what cannot be parsed: track names, regions, MIDI, automation, markers and plugins are in the binary `ProjectData` file, which is not parsed. It never writes.

## Silent control routes (not yet live-verified)

To keep mixing fast and window-free ("silent mixing"), the server adds two background control routes alongside MCU and Accessibility, coordinated by an ordered route-selection layer (`routes.py`):

### 1. TouchOSC control surface (`osc_surface.py`)
Talks to Logic Pro's built-in TouchOSC control-surface plugin over UDP using a pure-Python OSC 1.0 codec (no extra dependencies).
- **Discovery & pairing:** advertises a Bonjour `_osc._udp` proxy record via `dns-sd -P "LogicStudioMCP [iPad] (TouchOSC)" _osc._udp local <port> logicstudiomcp-osc.local <lan-ip>` (Logic requires the `[iPad] (TouchOSC)` suffix and a non-loopback LAN IPv4 address). Logic receives on UDP 7000 and sends echoes to our local UDP port (default 9000).
- **One-time Connect alert:** on the very first press from a newly advertised surface, Logic displays `"OSC app … wants to connect"`. Clicking Connect once (or passing `auto_accept_connect_alert=True` to `setup_osc_surface`) persists the device so Logic re-binds silently afterward.
- **Crash-safe supervisor:** withdrawing a bound Bonjour advert while Logic Pro is running can crash Logic, so `dns-sd` runs under a supervisor shell that remains alive until both the MCP server and Logic Pro have exited.
- **Echo-proof writes & rollback:** before writing any value, the controller proves track, insert, and parameter identity from Logic's own echoes. Any track, insert-focus, or parameter-page move is walked back on completion or refusal. A write is reported as `confirmed` only when Logic echoes the sent value back within tolerance (accounting for stepped controls such as `/4/loslvq` and `/4/hislvq`). If target identity cannot be proved, it returns `not_applicable` (`sent=False`) so the route layer falls back to Accessibility.
- **Persistent reuse:** setup_osc_surface(confirm=True) uses the TouchOSC surface hosted by the persistent MCU daemon. If that surface is already running and healthy, setup reuses it without withdrawing its Bonjour advertisement. Different settings or an unhealthy surface produce an error and leave the existing surface unchanged. teardown_osc_surface(confirm=True) stops the OSC listener but keeps the MCU daemon running.
- **Channel EQ bands:** get_channel_eq_band and set_channel_eq_band accept 'Low Cut', 'Low Shelf', 'Peak 1' through 'Peak 4', 'High Shelf', and 'High Cut'. Case and spaces, underscores, or hyphens are ignored, so 'peak1' and 'peak_1' both select 'Peak 1'. Use value_display to request a displayed value such as '+3.0 dB'.
- **Tools:** `osc_surface_status()`, `setup_osc_surface(confirm=False, ...)`, `teardown_osc_surface(confirm=False, ...)`, `get_channel_eq_band(track_name, band)`, `set_channel_eq_band(track_name, band, parameter, value=None, value_display=None)`, `select_track(track_name)`.

### 2. MIDI-triggered key commands (`midi_keycmds.py`)
Triggers Logic Pro 11 key commands without keystrokes by sending MIDI Control Change (CC) messages on Channel 16 over a dedicated virtual CoreMIDI port (`LogicMCP Keys` by default; never collides with MCU's `LogicMCP`).
- **Binding & verification:** `bind_key_command` and `bind_default_key_commands` open `Logic Pro > Key Commands > Edit Assignments…` via menu AX, set the search field's `AXValue`, select the command row, press `Learn New Assignment`, transmit the Channel 16 CC, disarm Learn, and verify the learned assignment via AX. Bindings are saved in `~/.config/logic-studio-mcp/keycmd_bindings.json`.
- **Tools:** `list_key_command_bindings(include_defaults=True)`, `bind_key_command(command, cc=None, confirm=False)`, `bind_default_key_commands(commands=None, confirm=False)`, `run_key_command(command, confirm=False, verify=True)`, `unbind_key_command(command, confirm=False, remove_in_logic=False)`, `open_automation_event_list()`.

### 3. Route-selection layer (`routes.py`)
Each supported operation has an ordered route list (for example `plugin.set_param`: `["osc", "ax_window"]`, `send.set_level`: `["osc", "ax_mcu"]`, `automation.open_event_list`: `["keycmd", "menu"]`, `transport.pause`: `["keycmd", "mcu"]`).
- **No-double-action invariant:** fallback occurs *only* when a route returns `status="not_applicable"` with `sent=False`. Once a route transmits a mutation (`sent=True`), the router stops immediately and never falls back.
- **Configuration:** override per-operation order under `[routes]` in `~/.config/logic-studio-mcp/config.toml` or via `LOGIC_MCP_ROUTES` (JSON), or disable a route globally with `LOGIC_MCP_DISABLE_OSC=1` / `LOGIC_MCP_DISABLE_KEYCMD=1`. Inspect the active table with `get_routing_config()`.
- **Existing tools upgraded:** `set_plugin_param`, `get_plugin_params`, `toggle_plugin_bypass`, `list_track_plugins`, `set_send_level`, `list_track_sends`, `split_at_playhead`, and `transport("pause" | "resume")` now dispatch through `routes.py` and report their active `route`. Additionally, `open_plugin` is now idempotent (no longer toggles an already-open window closed), `toggle_send_bypass` re-reads fresh AX state and parses real bus labels instead of `"send button"`, and `add_track_send` / Inspector helpers automatically select the target track if the Inspector is showing another track.

All silent-control tools and upgraded routes are **not yet live-verified** against a running Logic Pro.
