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
