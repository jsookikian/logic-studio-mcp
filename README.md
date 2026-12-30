# logic-studio-mcp

An MCP (Model Context Protocol) server for controlling Logic Pro 11 during mixing workflows. It uses Mackie Control Universal over a virtual MIDI port named `LogicMCP`, macOS Accessibility (PyObjC), and targeted Quartz mouse events to control Logic without keystrokes. The server communicates with MCP clients over stdio. Developed and tested with Logic Pro 11.2.2.

## Features

- **Mixer and transport:** Read mixer state, set faders, pan, mute and solo, bank channels, and control transport.
- **Tracks and routing:** Create and organize tracks, summing track stacks and aux tracks; configure inputs, outputs, sends, sidechains, groups, track colors and track icons.
- **Regions and navigation:** Work with the playhead, cycle ranges, markers, region gain, fades and delay; undo and redo edits.
- **Plugins and automation:** Insert, remove and reorder Logic and third-party plugins, including Universal Audio (UAD) plugins; adjust parameters and bypass states; edit plugin sidechains; write fader, send and plugin-parameter automation.
- **Universal Audio:** Inspect UAD DSP usage, suggest native plugin replacements, and read Apollo and monitoring status (optional).
- **Live-band session mapping:** Use `track_mapping` to quickly map takes by start and end points, report per-instrument levels and flag low drum levels. `detect_tunes` finds tunes separated by silence.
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
.venv/bin/python -m unittest discover -s tests -t .
```

To run them with pytest:

```bash
uv pip install --python .venv/bin/python pytest
.venv/bin/python -m pytest
```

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
- `organize_session(confirm=False, color_mode="respect", apply_icons=True, apply_stacks=True, apply_plugins=True)` classifies track names into drums, bass, guitars, keys, vocals, fx and other, then plans calm per-group colors (never red), matching icons, summing stacks for drums and for vocals, and starter stock plugin chains. `color_mode="respect"` keeps a group's existing colors when they are consistent within the group, distinct from other groups and not red, and recolors only default/uncolored, red or inconsistent tracks; `"fill_missing"` colors only default/uncolored or red tracks; `"recolor_all"` applies the palette everywhere. Each track is reported as kept or changed, with the reason. Default palette: drums warm tan/brown (kick/snare deeper, overheads/room lighter), bass deep blue, guitars green (lead brighter), keys purple, lead vocal gold, backing vocals lighter gold, group buses a darker shade of their group, FX returns grey, unknown tracks slate.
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
