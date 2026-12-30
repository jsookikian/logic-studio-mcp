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
- **Projects:** Inspect, open, save and close Logic projects.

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

## Track management and project file tools (not yet live-verified)

Implemented in `tracks_mgmt.py` and `project_files.py`. Every state-changing tool returns a dry-run plan unless `confirm=True`, reads the result back and reports `verified`. Master and Stereo Out are rejected, and no keystrokes are used. None of these has been checked against a running Logic Pro yet.

Track management:

- `select_tracks(tracks)` selects one or more arrange tracks by name and verifies the selection.
- `duplicate_track(track, mode="settings", new_name=None, confirm=False)` duplicates a track directly below itself. `mode` is `"settings"` (an empty copy with the same settings, Track > Other > New Track with Duplicate Settings), `"settings_and_content"` (also copies the regions) or `"same_instrument"` (the same channel strip).
- `delete_tracks(tracks, confirm=False, force=False)` is a confirm-gated delete for one or more tracks. Tracks that contain regions are refused unless `force=True`.
- `move_track(track, to_index=None, before=None, after=None, confirm=False)` reorders a track by dragging its header. `to_index` is the 1-based position in the final order. The result is checked against the expected header order.
- `set_track_hidden(tracks, hidden=True, confirm=False)` hides tracks with Track > Hide Selected Tracks. To unhide, it shows hidden tracks with Track > Toggle Hide View, turns off each track's Hide button, then restores the previous view. `list_hidden_tracks()` reports hidden tracks the same way and restores the view.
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
