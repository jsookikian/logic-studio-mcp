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

## Silent control routes (not yet live-verified)

To keep mixing fast and window-free ("silent mixing"), the server adds two background control routes alongside MCU and Accessibility, coordinated by an ordered route-selection layer (`routes.py`):

### 1. TouchOSC control surface (`osc_surface.py`)
Talks to Logic Pro's built-in TouchOSC control-surface plugin over UDP using a pure-Python OSC 1.0 codec (no extra dependencies).
- **Discovery & pairing:** advertises a Bonjour `_osc._udp` proxy record via `dns-sd -P "LogicStudioMCP [iPad] (TouchOSC)" _osc._udp local <port> logicstudiomcp-osc.local <lan-ip>` (Logic requires the `[iPad] (TouchOSC)` suffix and a non-loopback LAN IPv4 address). Logic receives on UDP 7000 and sends echoes to our local UDP port (default 9000).
- **One-time Connect alert:** on the very first press from a newly advertised surface, Logic displays `"OSC app … wants to connect"`. Clicking Connect once (or passing `auto_accept_connect_alert=True` to `setup_osc_surface`) persists the device so Logic re-binds silently afterward.
- **Crash-safe supervisor:** withdrawing a bound Bonjour advert while Logic Pro is running can crash Logic, so `dns-sd` runs under a supervisor shell that remains alive until both the MCP server and Logic Pro have exited.
- **Echo-proof writes & rollback:** before writing any value, the controller proves track, insert, and parameter identity from Logic's own echoes. Any track, insert-focus, or parameter-page move is walked back on completion or refusal. A write is reported as `confirmed` only when Logic echoes the sent value back within tolerance (accounting for stepped controls such as `/4/loslvq` and `/4/hislvq`). If target identity cannot be proved, it returns `not_applicable` (`sent=False`) so the route layer falls back to Accessibility.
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
