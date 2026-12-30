# Logic Pro UI parity inventory

Owner's standard: anything a person can do in Logic Pro by clicking around must be doable through this MCP.

Logic often hides a control's value from accessibility. For example, the mixer Input/Output slot buttons expose only a generic description. Their click targets open standard NSMenus, though, and those menus expose every item and its checked state (`AXMenuItemMarkChar`), and items can be pressed. That popup-menu pattern is the default workaround. The reusable implementation is `popup_menu.py` (`open_popup`, `read_popup`, `walk_menu`, `select_popup_path`, `close_menus`).

Status legend:
- **Covered**: an MCP tool does this.
- **Partial**: a tool exists but is incomplete, indirect, or unverified in a way that matters.
- **Missing**: no MCP tool.

"New" marks tools added with this inventory. Every new tool is **not yet live-verified**.

Implementation routes:
- **AX**: accessibility attribute or action on an element.
- **Menu bar**: `AXPress` on a menu-bar item path.
- **Popup**: open a control's NSMenu, read or press items, close with `AXCancel`.
- **MCU**: Mackie Control MIDI message.
- **Quartz**: targeted mouse click or drag.
- **Dialog**: AX on a sheet, open panel or save panel (set `AXValue` on text fields, press buttons).

## Tracks

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| List tracks | Covered | `list_tracks_and_regions`, `get_mixer_state` | Mixer AX strips; MCU LCD |
| Create audio track | Covered | `create_audio_track` | Menu bar Track > New Audio Track |
| Create software instrument / external MIDI / drummer track | Missing | | Menu bar Track > New Software Instrument Track etc., or the New Tracks dialog (AXDialog: choose type radio, count field, Create button) |
| Delete track | Covered | `delete_track` | Select header, menu bar Track > Delete Track; aux via Mixer Edit > Delete |
| Duplicate track | Missing | | Menu bar Track > Other > New Track with Duplicate Settings, or Track > New Track with Same Channel Strip/Instrument; verify track list |
| Rename track | Covered | `rename_track` | Track > Rename Track, `AXValue` + `AXConfirm` |
| Reorder tracks | Missing | | Quartz drag of the track header to the target row; or select + Edit cut/paste of track. Verify header order |
| Track color | Covered | `list_track_colors`, `set_track_color`, `read_track_appearance` | Color palette window, Quartz click on swatch, screenshot verify |
| Track icon | Covered | `list_track_icons`, `set_track_icon` | Icon popover, Quartz double click |
| Hide track / Hide View | Missing | | Track header Hide button (enable via Track > Configure Track Header), or Track > Hide Track; verify header list |
| Freeze | Covered | `set_track_freeze` | Header Freeze button AX |
| Track power (on/off) | Covered | `set_track_power` | Header On/Off button AX |
| Mute / solo | Covered | `set_mute`, `set_solo` | MCU; AX readback |
| Record enable (arm) | Missing | | Header Record Enable button AX (`AXPress`, read `AXValue`); MCU record-arm button |
| Input monitoring | Missing | | Header Input Monitoring button AX; MCU |
| Track Alternatives (new/duplicate/switch/rename/delete) | Missing | | Track header alternative popup (popup pattern) or Track > Track Alternatives submenu |

## Channel strip

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Read input / output | Partial -> New | `get_track_io` (now menu-based), `list_track_io_options` (new) | Popup: open Input/Output slot menu, read checked path. Old description-based read kept as fallback |
| Set input | Partial -> New | `set_track_input` (now menu-based, `confirm`), `set_track_input_mcu` (legacy) | Popup: select path in Input slot menu, verify checked item |
| Set output | Partial -> New | `set_track_output` (now menu-based, `confirm`), `set_track_output_mcu` (legacy) | Popup: select path in Output slot menu, verify checked item |
| Channel format mono/stereo/left/right/surround | Covered | `set_channel_format` | Popup on 'channel mode' button |
| Fader level | Covered | `set_fader_db` | MCU fader |
| Pan / balance | Covered | `set_pan` | MCU V-Pot |
| List sends, send level, send bypass | Covered | `list_track_sends`, `set_send_level`, `toggle_send_bypass` | Mixer/Inspector AX; MCU send view |
| Add / remove send | Covered | `add_track_send`, `remove_track_send` | Inspector send-slot popup; MCU |
| Send pre/post/post-pan | Covered | `get_send_position`, `set_send_position` | Inspector send 'list' popup, check marks |
| Send bus assignment (change existing) | New | `set_send_destination` | Popup on Inspector send-slot menu, choose Bus > Bus N |
| Send pan | Missing | | Send slot menu or Mixer send pan control; MCU send pan page |
| Insert add / remove / bypass | Covered | `insert_plugin`, `remove_plugin`, `toggle_plugin_bypass` | Insert slot popup menu path; MCU |
| Insert reorder | Covered | `reorder_plugin` | Quartz drag |
| Insert replace | Partial | remove + insert | Insert slot popup: choose new plugin replaces the old one |
| Plugin parameters | Covered | `get_plugin_params`, `set_plugin_param`, `open_plugin` | Plugin window Controls view AX |
| Plugin sidechain | Covered | `set_plugin_sidechain` | Plugin window sidechain popup |
| Plugin presets (load/save/next/prev) | Missing | | Plugin window preset popup / Settings menu (popup pattern), or Library |
| Channel strip setting copy/paste | Covered | `copy_channel_strip_setting` | Setting button popup |
| Channel strip setting save / load / list | New | `save_channel_strip_setting`, `load_channel_strip_setting`, `list_channel_strip_settings` | Setting button popup; save panel for the name |
| Channel strip EQ thumbnail / open EQ | Partial | `insert_plugin` + plugin params | Insert Channel EQ, then plugin parameters |
| Polarity | Covered | `set_polarity` | Gain plugin radio buttons |
| VCA assignment / create VCA | Missing | | Output slot is not VCA; group/VCA via Mixer Options > Create New VCA, or track's Group slot popup; MCU VCA |
| Groups (assign, settings) | Partial | `set_track_group` | Group slot popup. Group settings window (which parameters are linked) missing |
| Stereo Out mono check | Covered | `toggle_mono_out` | Gain plugin |

## Track stacks, auxes and buses

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Create summing / folder stack | Covered | `create_track_stack` | Multi-select headers via `AXSelectedChildren`, Track > Create Track Stack..., sheet |
| Flatten stack | Covered | `flatten_track_stack` | Track > Flatten Stack |
| Collapse / expand stack | Missing | | Stack disclosure triangle AX (`AXPress` or `AXDisclosing`) |
| Create aux track | Covered | `create_aux_track` | Mixer Options > Create New Auxiliary Channel Strip, input popup |
| Create bus (implicit) | Partial | `add_track_send`, `create_aux_track` | Buses exist when assigned |

## Regions

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| List regions | Covered | `list_tracks_and_regions` | Tracks area AX |
| Select region | Partial | internal `select_region` (not an MCP tool) | `AXSelected` on region; expose as tool |
| Move region (time / track) | Missing | | Region Inspector Position field (`AXValue`) for time; Quartz drag for track moves |
| Trim region edges | Missing | | Region Inspector Length/End fields, or Quartz drag on edges |
| Split at playhead | Covered | `split_at_playhead` | Menu bar Edit |
| Join regions | Missing | | Select regions, Edit > Join > Regions (menu bar) |
| Region gain | Covered | `set_region_gain` | Region Inspector |
| Fades | Covered | `set_region_fades` | Region Inspector popups (Quartz click to open) |
| Region delay | Covered | `set_region_delay` | Region Inspector |
| Region mute | Covered | `toggle_region_mute` | Region Inspector checkbox |
| Region loop | Missing | | Region Inspector Loop checkbox AX |
| Copy / paste / delete region | Missing | | Edit > Copy / Paste / Delete menu bar; paste at playhead on selected track |
| Bounce in place | Missing | | File > Bounce > Regions in Place or Track in Place, dialog AX |
| Flex (enable, mode, markers) | Missing | | Track header / Region Inspector Flex controls; Flex menu |
| Region name / color | Missing | | Region Inspector name field; color palette |

## Markers

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| List / create / rename / move / resize / delete / bulk | Covered (some not yet live-verified) | `list_markers`, `create_marker_at_playhead`, `create_marker`, `rename_marker`, `edit_marker`, `delete_marker`, `delete_markers`, `create_markers_from_map`, `jump_to_marker` | Marker List AX |

## Tempo, time signature, key

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Read tempo | Covered (not yet live-verified) | `get_tempo` | Tempo List AX |
| Set tempo | Covered (not yet live-verified) | `set_tempo` | Tempo List initial event AXValue |
| Time signature read/set | Covered (not yet live-verified) | `get_time_signature`, `set_time_signature` | Signature List; Add Signature; Time Signature dialog |
| Key signature | Covered (not yet live-verified) | `get_key_signature`, `set_key_signature` | Signature List; Key Signature dialog |
| Tempo changes / tempo track | Covered (not yet live-verified) | `get_tempo`, `add_tempo_change`, `delete_global_event` | Tempo List: move playhead, Add Tempo, edit value; Edit > Delete |
| Smart Tempo settings | Covered (not yet live-verified) | `get_smart_tempo`, `set_smart_tempo` | File > Project Settings > Smart Tempo |
| Show / hide global tracks | Covered (not yet live-verified) | `get_global_tracks`, `set_global_tracks` | Track > Global Tracks |

## Transport, cycle, navigation, zoom

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Play / stop / record / cycle toggle | Covered | `transport` | MCU |
| Playhead read / set | Covered | `get_playhead`, `set_playhead` | LCD; Navigate > Go To > Position |
| Cycle range / locators | Covered | `set_cycle_range` | LCD locators |
| Rewind / forward / go to start/end | Missing | | MCU transport buttons; Navigate menu bar |
| Zoom (horizontal/vertical, fit) | Missing | | Zoom sliders AXValue; View/menu bar zoom commands |
| Show/hide Mixer, Inspector, editors | Partial | Mixer is opened on demand internally | Control Bar checkboxes AX; View menu bar |
| Screensets | Missing | | View > Screensets menu bar |

## Automation

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Automation mode read/set (read/touch/latch/write) | Covered | `get_automation_mode`, `set_automation_mode`, `get_track_automation_mode`, `set_track_automation_mode` | Channel strip automation popup, including Off, Write and Trim (popup tools not yet live-verified); MCU |
| Fader / send / plugin parameter rides | Covered | `write_fader_ride`, `write_send_ride`, `write_plugin_param_ride` | MCU while playing |
| Show automation lanes / choose parameter | Covered (not yet live-verified) | `show_automation_lane` | Mix > Show Automation; track header Automation Parameter popup |
| Create / edit / delete automation points offline | Partial | `read_automation_points`, `add_automation_points`, `delete_automation_points` | Automation Event List or exposed lane points; Availability depends on Logic accessibility; otherwise use real-time rides |
| Delete track automation | Covered (not yet live-verified) | `delete_all_track_automation` | Mix > Delete Automation > Delete All Automation on Selected Track |

## Mixer views

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Mixer view Single / Tracks / All | Missing | | Mixer View menu bar items (check marks readable) |
| Mixer filter buttons (audio, aux, output...) | Missing | | Mixer filter buttons AX |

## Project settings

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Sample rate | Missing | | File > Project Settings > Audio, popup |
| Audio settings (buffer, device) | Missing | | Logic Pro > Settings > Audio, dialog AX |
| Bounce settings (format, bit depth, sample rate, normalize) | Partial | `bounce_section` sets these in the Bounce dialog | Bounce dialog popups |
| Recording settings (file type, bit depth) | Missing | | Project Settings > Recording |
| Count-in | Covered (not yet live-verified) | `get_recording_settings`, `set_count_in` | Control bar Count-in; Record > Count-in |
| Metronome and metronome settings | Covered (not yet live-verified) | `get_metronome_settings`, `set_metronome` | Control bar Metronome; File > Project Settings > Metronome |
| Cycle recording | Covered (not yet live-verified) | `get_cycle_recording`, `set_cycle_recording` | Control bar Cycle; Logic Pro > Settings > Recording overlapping recording popups |
| Autopunch locators | Covered (not yet live-verified) | `set_autopunch` | Control bar Autopunch and punch locator fields; Record > Allow Quick Punch-In |
| Low Latency Monitoring mode | Covered (not yet live-verified) | `set_low_latency_mode`, `set_monitoring_settings` | Control bar; Logic Pro > Settings > Audio > General |
| Input monitoring defaults | Covered (not yet live-verified) | `get_monitoring_settings`, `set_monitoring_settings` | Record > Auto Input Monitoring; Logic Pro > Settings > Audio > General |

## File operations

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| New project (empty) | Missing | | File > New, template chooser dialog |
| New from template | Missing | | File > New from Template / Project Chooser |
| Open project | Covered | `open_project` | `open -a` |
| Close without saving | Covered | `close_project_without_saving` | Menu bar + sheet |
| Save | Covered | `save_project` | File > Save |
| Save as / save a copy as | Missing | | File > Save As..., save panel (set name/path fields) |
| Save as template | Covered (not yet live-verified) | `create_template_from_project` | File > Save as Template... |
| Import audio file onto a track at a position | New | `import_audio_file` | Select track, set playhead, File > Import > Audio File..., open panel |
| Export all tracks as audio files (range) | New | `export_all_tracks` | File > Export > All Tracks as Audio Files..., cycle range only |
| Export one track / selection as audio file | Missing | | File > Export > Selection as Audio File... |
| Bounce project or section | Covered | `bounce_section`, `batch_bounce` | Bounce dialog + save panel |
| Project Alternatives | Missing | | File > Project Alternatives menu bar |

## Inspectors, Smart Controls, history

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Region Inspector fields | Partial | `get_region_inspector`, gain/fades/delay/mute | Region Inspector AX; loop, quantize, transpose, flex fields missing |
| Track Inspector fields | Partial | routing, plugins, automation tools read Inspector strips | Inspector AX; expose a generic `get_track_inspector` |
| Smart Controls (open, read, move knobs) | Missing | | Smart Controls pane AX sliders/buttons |
| Undo / redo | Covered | `undo`, `redo`, `get_undo_status` | Edit menu AX |
| Undo History list | New | `list_undo_history` | Edit > Undo History window, read rows, close |
| Undo History jump to step | Missing | | Select a row in the Undo History window |

## Mastering and separation

| Capability | Status | MCP tool(s) | Likely zero-keystroke route |
| --- | --- | --- | --- |
| Stem Splitter | Covered (not yet live-verified) | `split_stems` | Region shortcut menu Processing > Stem Splitter; checkboxes; Apply |
| Mastering Assistant | Covered (not yet live-verified) | `get_mastering_assistant`, `set_mastering_assistant_enabled`, `set_mastering_assistant`, `analyze_mastering_assistant` | Stereo Out Mastering slot; Mix > Mastering Assistant; plugin window AX |
| Loudness meter | Partial | `read_loudness_meter` | Read accessible values from an open Loudness Meter or Mastering Assistant window |
| ChromaGlow insert | Covered (not yet live-verified) | `insert_chromaglow` | Existing `insert_plugin`, Distortion > ChromaGlow |

## Counts

114 capabilities are listed.

| Status | Before this change | Now |
| --- | --- | --- |
| Covered | 51 | 69 |
| Partial | 10 | 11 |
| Missing | 41 | 34 |

The previous inventory listed 97 capabilities. This change adds Stem Splitter, Mastering Assistant, loudness meter, ChromaGlow, Smart Tempo, global tracks and recording-setting capabilities.

"Covered" includes tools that are implemented but not yet live-verified (template creation, marker editing, and all tools marked New).

## New tools (not yet live-verified)

- `get_track_io(track_name, include_choices=False)`: now opens the Input and Output slot menus and reads the checked path.
- `list_track_io_options(track_name, which='both')`
- `set_track_input(track_name, path, confirm=True)` and `set_track_output(track_name, path, confirm=True)`: now menu-based. The MCU versions remain as `set_track_input_mcu` and `set_track_output_mcu`.
- `set_send_destination(track_name, slot, bus, confirm=False)`
- `import_audio_file(path, track_name=None, bar=None, beat=1, confirm=False)`
- `export_all_tracks(output_dir, start_bar=None, end_bar=None, ..., confirm=False, overwrite=False)`
- `list_channel_strip_settings(track_name)`, `load_channel_strip_setting(track_name, setting, confirm=False)`, `save_channel_strip_setting(track_name, name, confirm=False, overwrite=False)`
- `list_undo_history(close=True)`

## Top remaining gaps (priority order)

1. Import/export robustness: confirm live how the open and save panels expose file selection and destination without keystrokes, and add single-track and selection export.
2. Region editing: select (expose as a tool), move, trim, copy/paste/delete, join, loop, bounce in place.
3. Track management: duplicate track, reorder tracks, record enable, input monitoring, hide tracks, other track types.
4. Save As / Save a Copy As, New project, New from Template.
6. Automation lanes and offline automation point editing.
7. Plugin presets, VCA, group settings, send pan.
8. Mixer views, zoom, navigation commands, Smart Controls, Track and Project Alternatives, project sample rate and audio settings.


