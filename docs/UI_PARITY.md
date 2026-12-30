# Logic Pro UI parity inventory

Owner's standard: anything a person can do in Logic Pro by clicking around must be doable through this MCP. This inventory covers Logic Pro as a whole, not only mixing.

Sources: Apple's Logic Pro for Mac User Guide (the downloadable guide, current edition, which documents Logic Pro 11 through 13) and the menu paths quoted in it, plus the existing MCP tool list. The Mac runs Logic Pro 11.2.2, so features added after 11.2 (for example the consolidated inspector with Region Position/Length fields, noted in "What's new in Logic Pro 13") may not be present there; tools that rely on them say so and are not yet live-verified.

Logic often hides a control's value from accessibility. For example, the mixer Input/Output slot buttons expose only a generic description. Their click targets open standard NSMenus, though, and those menus expose every item and its checked state (`AXMenuItemMarkChar`), and items can be pressed. That popup-menu pattern is the default workaround. The reusable implementation is `popup_menu.py` (`open_popup`, `read_popup`, `walk_menu`, `select_popup_path`, `close_menus`). Region shortcut menus can be opened with a Quartz right-click and then read and pressed the same way.

Status legend:
- **Covered**: an MCP tool does this.
- **Partial**: a tool exists but is incomplete, indirect, or unverified in a way that matters.
- **Missing**: no MCP tool.

"Not yet live-verified" marks tools implemented and unit-tested offline but not yet checked against a running Logic Pro.

Priority:
- **P1**: mixing or session-critical.
- **P2**: production work.
- **P3**: niche.

Implementation routes:
- **AX**: accessibility attribute or action on an element.
- **Menu bar**: `AXPress` on a menu-bar item path (app menu bar, or a working area's local menu bar).
- **Popup**: open a control's NSMenu, read or press items, close with `AXCancel`.
- **Shortcut menu**: Quartz right-click on a region or header, then press menu items.
- **MCU**: Mackie Control MIDI message.
- **Quartz**: targeted mouse click or drag.
- **Dialog**: AX on a sheet, window, open panel or save panel (set `AXValue` on text fields, press buttons).

## Tracks

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| List tracks | Covered | `list_tracks_and_regions`, `get_mixer_state` | Mixer AX strips; MCU LCD | P1 |
| Create audio track | Covered | `create_audio_track` | Menu bar Track > New Audio Track | P1 |
| Create software instrument / external MIDI / drummer track | New (not yet live-verified) | `create_tracks` (software_instrument, external_midi), `create_software_instrument_track` (software instrument / external MIDI), `create_session_player_track` (Drummer / Bass Player / Keyboard Player) | Track > New Tracks... opens the New Tracks dialog (AX: choose type, count field, format/input/output pop-ups, Create button) | P1 |
| Delete track | Covered | `delete_track`, `delete_tracks` (new, confirm-gated, not yet live-verified) | Select header, menu bar Track > Delete Track; aux via Mixer Edit > Delete | P1 |
| Duplicate track | New (not yet live-verified) | `duplicate_track` | Menu bar Track > Other > New Track with Duplicate Settings, or Track > New Track with Same Channel Strip/Instrument; verify track list | P1 |
| Rename track | Covered | `rename_track` | Track > Rename Track, `AXValue` + `AXConfirm` | P1 |
| Reorder tracks | New (not yet live-verified) | `move_track` | Quartz drag of the track header to the target row; or select + Edit cut/paste of track. Verify header order | P2 |
| Track color | Covered | `list_track_colors`, `set_track_color`, `read_track_appearance` | Color palette window, Quartz click on swatch, screenshot verify | P1 |
| Track icon | Covered | `list_track_icons`, `set_track_icon` | Icon popover, Quartz double click | P1 |
| Hide track / Hide View | New (not yet live-verified) | `set_track_hidden`, `list_hidden_tracks`; `audit_session`, `plan_session_cleanup`, `apply_session_cleanup` (inspect, unhide and reverse that cleanup) | Track header Hide button (enable via Track > Configure Track Header), or Track > Hide Track; verify header list | P2 |
| Freeze | Covered | `set_track_freeze` | Header Freeze button AX | P1 |
| Track power (on/off) | Covered | `set_track_power` | Header On/Off button AX | P1 |
| Mute / solo | Covered | `set_mute`, `set_solo` | MCU; AX readback | P1 |
| Record enable (arm) | New (not yet live-verified) | `set_record_enable` | Header Record Enable button AX (`AXPress`, read `AXValue`); MCU record-arm button | P1 |
| Input monitoring | New (not yet live-verified) | `set_input_monitoring` | Header Input Monitoring button AX; MCU | P1 |
| Track Alternatives (new/duplicate/switch/rename/delete) | Missing |  | Track header alternative popup (popup pattern) or Track > Track Alternatives submenu | P3 |
| Configure Track Header (show record enable, monitoring, hide buttons) | Missing |  | Menu bar Track > Configure Track Header dialog checkboxes | P2 |
| Sort tracks | Missing |  | Menu bar Track > Sort Tracks By submenu | P3 |
| Track notes | Missing |  | Notes pane AX text area | P3 |
| Groove track | Missing |  | Track header shortcut menu > Set Groove Track | P3 |
| Track on/off vs mute | Partial | `set_track_power` | Header On/Off button | P2 |

## Channel strip

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Read input / output | Partial -> New | `get_track_io` (now menu-based), `list_track_io_options` (new) | Popup: open Input/Output slot menu, read checked path. Old description-based read kept as fallback | P1 |
| Set input | Partial -> New | `set_track_input` (now menu-based, `confirm`), `set_track_input_mcu` (legacy) | Popup: select path in Input slot menu, verify checked item | P1 |
| Set output | Partial -> New | `set_track_output` (now menu-based, `confirm`), `set_track_output_mcu` (legacy) | Popup: select path in Output slot menu, verify checked item | P1 |
| Channel format mono/stereo/left/right/surround | Covered | `set_channel_format` | Popup on 'channel mode' button | P1 |
| Fader level | Covered | `set_fader_db` | MCU fader | P1 |
| Pan / balance | Covered | `set_pan` | MCU V-Pot | P1 |
| List sends, send level, send bypass | Covered | `list_track_sends`, `set_send_level`, `toggle_send_bypass` | Mixer/Inspector AX; MCU send view | P1 |
| Add / remove send | Covered | `add_track_send`, `remove_track_send` | Inspector send-slot popup; MCU | P1 |
| Send pre/post/post-pan | Covered | `get_send_position`, `set_send_position` | Inspector send 'list' popup, check marks | P1 |
| Send bus assignment (change existing) | New | `set_send_destination` | Popup on Inspector send-slot menu, choose Bus > Bus N | P1 |
| Send pan | Missing |  | Send slot menu or Mixer send pan control; MCU send pan page | P2 |
| Insert add / remove / bypass | Covered | `insert_plugin`, `remove_plugin`, `toggle_plugin_bypass` | Insert slot popup menu path; MCU | P1 |
| Insert reorder | Covered | `reorder_plugin` | Quartz drag | P1 |
| Insert replace | Partial | remove + insert | Insert slot popup: choose new plugin replaces the old one | P2 |
| Plugin parameters | Covered | `get_plugin_params`, `set_plugin_param`, `open_plugin` | Plugin window Controls view AX | P1 |
| Plugin sidechain | Covered | `set_plugin_sidechain` | Plugin window sidechain popup | P1 |
| Plugin presets (load/save/next/prev) | Missing |  | Plugin window preset popup / Settings menu (popup pattern), or Library | P1 |
| Channel strip setting copy/paste | Covered | `copy_channel_strip_setting` | Setting button popup | P1 |
| Channel strip setting save / load / list | New | `save_channel_strip_setting`, `load_channel_strip_setting`, `list_channel_strip_settings` | Setting button popup; save panel for the name | P1 |
| Channel strip EQ thumbnail / open EQ | Partial | `insert_plugin` + plugin params | Insert Channel EQ, then plugin parameters | P2 |
| Polarity | Covered | `set_polarity` | Gain plugin radio buttons | P1 |
| VCA assignment / create VCA | Missing |  | Output slot is not VCA; group/VCA via Mixer Options > Create New VCA, or track's Group slot popup; MCU VCA | P2 |
| Groups (assign, settings) | Partial | `set_track_group`, `get_track_group` (new, not yet live-verified), `assign_tracks_to_group` (new, not yet live-verified) | Group slot popup. Group settings window (which parameters are linked) missing | P2 |
| Stereo Out mono check | Covered | `toggle_mono_out` | Gain plugin | P1 |
| ChromaGlow (saturation plug-in) | Covered (not yet live-verified) | `insert_chromaglow` (uses `insert_plugin`, Distortion > ChromaGlow), `set_plugin_param` | Insert slot popup > Audio Units/Logic > ChromaGlow, then plugin parameters | P2 |
| Mastering Assistant (open, analyze, character, loudness compensation) | Covered (not yet live-verified) | `get_mastering_assistant`, `set_mastering_assistant_enabled`, `set_mastering_assistant`, `analyze_mastering_assistant` | Stereo Out Mastering slot; Mix > Mastering Assistant; plugin window AX | P1 |
| Loudness Meter plug-in / loudness metering | Partial | `read_loudness_meter`; `analyze_mix` measures LUFS offline | Read accessible values from an open Loudness Meter or Mastering Assistant window | P1 |
| Level meters read (peak) | Partial | `get_mixer_state` | Mixer strip meter AXValue if exposed | P2 |
| Stem Splitter on a region | Covered (not yet live-verified) | `split_stems` | Region shortcut menu Processing > Stem Splitter; checkboxes; Apply | P2 |

## Track stacks, auxes and buses

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Create summing / folder stack | Covered | `create_track_stack`, `create_stack` (new, dry-run capable, not yet live-verified) | Multi-select headers via `AXSelectedChildren`, Track > Create Track Stack..., sheet | P1 |
| Flatten stack | Covered | `flatten_track_stack`, `flatten_stack` (new, dry-run capable, not yet live-verified) | Track > Flatten Stack | P1 |
| Collapse / expand stack | New (not yet live-verified) | `set_stack_collapsed` | Stack disclosure triangle AX (`AXPress` or `AXDisclosing`) | P2 |
| Create aux track | Covered | `create_aux_track` | Mixer Options > Create New Auxiliary Channel Strip, input popup | P1 |
| Create bus (implicit) | Partial | `add_track_send`, `create_aux_track` | Buses exist when assigned | P2 |

## Regions

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| List regions | Covered | `list_tracks_and_regions` | Tracks area AX | P1 |
| Select region | Covered (not yet live-verified) | `select_regions`, `list_regions` | `AXSelected` on region items after Edit > Select > Deselect All; select by track, index, bar range or all | P1 |
| Move region (time / track) | Covered (not yet live-verified) | `move_region` | Region Inspector Position field (`AXValue`) for time; Quartz drag onto the target lane for track moves; verify from region AXHelp | P1 |
| Trim region edges | Covered (not yet live-verified) | `trim_region` | Region Inspector Position (start) and Length (end) fields, `AXValue`; verify from region AXHelp | P1 |
| Split at playhead | Covered | `split_at_playhead` | Menu bar Edit | P1 |
| Join regions | Covered (not yet live-verified) | `join_regions` | Select regions, menu bar Edit > Bounce or Join > Join (or Join per Tracks) | P1 |
| Region gain | Covered | `set_region_gain` | Region Inspector | P1 |
| Fades | Covered | `set_region_fades` | Region Inspector popups (Quartz click to open) | P1 |
| Region delay | Covered | `set_region_delay` | Region Inspector | P1 |
| Region mute | Covered | `toggle_region_mute`, `set_region_mute` (not yet live-verified) | Region Inspector Mute checkbox | P1 |
| Region loop | Covered (not yet live-verified) | `set_region_loop` | Region Inspector Loop checkbox AX | P1 |
| Copy / paste / delete region | Covered (not yet live-verified) | `copy_regions`, `paste_regions`, `duplicate_regions`, `delete_regions` | Menu bar Edit > Copy / Paste / Delete; Edit > Repeat > Once to duplicate; paste at playhead on selected track | P1 |
| Bounce in place | Covered (not yet live-verified) | `bounce_regions_in_place` | Menu bar File > Bounce > Regions in Place, dialog AX (destination, source, normalize) | P1 |
| Split region at a bar | Covered (not yet live-verified) | `split_region_at_bar` | Select region, `set_playhead`, menu bar Edit > Split > Regions at Playhead; verify region count and boundary | P1 |
| Normalize region gain | Covered (not yet live-verified) | `normalize_region_gain` | Menu bar Functions > Normalize Region Gain (Tracks area menu bar), or right-click region > Processing > Normalize Region Gain; Normalize Gain dialog (Process, Method, Target Level) | P1 |
| Strip Silence / Remove Silence | Covered (not yet live-verified) | `strip_silence` | Right-click (Quartz) region > Split > Remove Silence from Audio Region; Remove Silence window parameters, OK, Replace | P1 |
| Region name | Missing |  | Region Inspector region name field (`AXValue` + `AXConfirm`) | P2 |
| Region color | Missing |  | Region Inspector color swatch opens Color palette; Quartz click on swatch | P2 |
| Region reverse | Missing |  | Region Inspector Reverse checkbox AX | P2 |
| Region quantize / transpose (MIDI and audio region parameters) | Missing |  | Region Inspector Quantize popup (popup pattern) and Transpose field | P2 |
| Region lock (SMPTE / time position) | Missing |  | Region Inspector Lock checkbox; Functions > Lock SMPTE Position | P3 |
| Nudge / slip / move to playhead | Missing |  | Menu bar Edit > Move > To Playhead / Slip Left / Slip Right / Nudge | P2 |
| Cut / insert time (cut, insert, repeat section between locators) | Missing |  | Menu bar Edit > Cut/Insert Time submenu | P2 |
| Trim commands (region end to next region, remove overlaps, fill within locators) | Missing |  | Menu bar Edit > Trim submenu | P2 |
| Convert regions (loops to regions, repetitions to regions, audio region to new audio file) | Missing |  | Menu bar Edit > Convert submenu | P2 |
| Region aliases and clones (MIDI) | Missing |  | Menu bar Functions > Region Alias submenu; Option-drag | P3 |
| Folder regions (pack / unpack) | Missing |  | Menu bar Functions > Folder submenu | P3 |
| Marquee selection and marquee edits | Missing |  | Quartz drag with the Marquee tool; no AX exposure expected | P2 |
| Snap mode and drag modes (overlap, no overlap, shuffle, X-fade) | Missing |  | Tracks area Snap popup and Drag popup (popup pattern) | P2 |
| Crossfades between regions | Partial | `set_region_fades` (fade-out type X / EqP) | Region Inspector Fade Out Type popup | P1 |
| Selection-based processing | Missing |  | Functions > Selection-Based Processing window AX | P2 |
| Take folders / Quick Swipe Comping (choose comp, flatten, unpack takes) | Missing |  | Take folder disclosure and take rows AX; region shortcut menu Take Folder submenu | P2 |
| Flex Time (enable, algorithm, flex markers) | Missing |  | Track header Flex button, Region Inspector Flex checkbox, Flex pop-up menu; flex markers by Quartz | P2 |
| Flex Pitch (notes, pitch correction) | Missing |  | Audio Track Editor / Tracks area Flex Pitch view; Quartz note drags | P3 |
| Audio Track Editor edits | Missing |  | Window > Open Audio Track Editor; same region commands | P3 |

## Markers

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| List / create / rename / move / resize / delete / bulk | Covered (some not yet live-verified) | `list_markers`, `create_marker_at_playhead`, `create_marker`, `rename_marker`, `edit_marker`, `delete_marker`, `delete_markers`, `create_markers_from_map`, `jump_to_marker` | Marker List AX | P1 |

## Tempo, time signature, key

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Read tempo | Covered (not yet live-verified) | `get_tempo`; `offline_read_project` and `logic://tempo` read saved tempo, time signature and key | Tempo List AX | P1 |
| Set tempo | Covered (not yet live-verified) | `set_tempo` | Tempo List initial event AXValue | P1 |
| Time signature read/set | Covered (not yet live-verified) | `get_time_signature`, `set_time_signature` | Signature List; Add Signature; Time Signature dialog | P1 |
| Key signature | Covered (not yet live-verified) | `get_key_signature`, `set_key_signature` | Signature List; Key Signature dialog | P2 |
| Tempo changes / tempo track | Covered (not yet live-verified) | `get_tempo`, `add_tempo_change`, `delete_global_event` | Tempo List: move playhead, Add Tempo, edit value; Edit > Delete | P2 |
| Key signature read/set | Covered (not yet live-verified) | `get_key_signature`, `set_key_signature` | Signature List editor; LCD signature display; global Key Signature track | P1 |
| Smart Tempo (analyze, adapt/keep modes, Smart Tempo editor) | Partial | `get_smart_tempo`, `set_smart_tempo` (settings; Smart Tempo analysis and editor not yet) | File > Project Settings > Smart Tempo | P2 |
| Beat mapping | Missing |  | Global Beat Mapping track; Quartz | P3 |
| Global tracks show/hide and configure | Covered (not yet live-verified) | `get_global_tracks`, `set_global_tracks` | Track > Global Tracks | P2 |
| Arrangement markers (create, move, rename) | Missing |  | Arrangement global track; Quartz; arrangement marker shortcut menu | P2 |
| Chord track (create chords, analyze chords) | Missing |  | Chord global track; Quartz; Chord track shortcut menu | P3 |

## Transport, cycle, navigation, zoom

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Play / stop / record / cycle toggle | Covered | `transport` | MCU | P1 |
| Playhead read / set | Covered | `get_playhead`, `set_playhead` | LCD; Navigate > Go To > Position | P1 |
| Cycle range / locators | Covered | `set_cycle_range` | LCD locators | P1 |
| Rewind / forward / go to start/end | Missing |  | MCU transport buttons; Navigate menu bar | P2 |
| Zoom (horizontal/vertical, fit) | Missing |  | Zoom sliders AXValue; View/menu bar zoom commands | P2 |
| Show/hide Mixer, Inspector, editors | Partial | Mixer is opened on demand internally | Control Bar checkboxes AX; View menu bar | P2 |
| Screensets | Missing |  | View > Screensets menu bar | P3 |
| Metronome (click) on/off and settings | Covered (not yet live-verified) | `get_metronome_settings`, `set_metronome` | Control bar Metronome; File > Project Settings > Metronome | P1 |
| Tuner | Missing |  | Control Bar Tuner button or Tuner plug-in window AX | P2 |
| Count-in | Covered (not yet live-verified) | `get_recording_settings`, `set_count_in` | Control bar Count-in; Record > Count-in | P1 |
| Low Latency Mode | Covered (not yet live-verified) | `set_low_latency_mode`, `set_monitoring_settings` | Control bar; Logic Pro > Settings > Audio > General | P1 |
| Auto input monitoring / punch settings | Covered (not yet live-verified) | `get_monitoring_settings`, `set_monitoring_settings` | Record > Auto Input Monitoring; Logic Pro > Settings > Audio > General | P2 |
| Autopunch locators | Covered (not yet live-verified) | `set_autopunch` | Control bar Autopunch and punch locator fields; Record > Allow Quick Punch-In | P2 |
| Loop recording modes (take folder, new track, tracks and mute) | Covered (not yet live-verified) | `get_cycle_recording`, `set_cycle_recording` | Control bar Cycle; Logic Pro > Settings > Recording overlapping recording popups | P2 |
| Replace / merge recording modes | Missing |  | Control Bar buttons AX; Record menu | P3 |
| Varispeed | Missing |  | Control Bar Varispeed display; LCD AX | P3 |
| Solo modes (solo, solo lock, solo safe) | Partial | `set_solo` | MCU solo; Control-click solo for safe | P2 |

## Automation

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Automation mode read/set (read/touch/latch/write) | Covered | `get_automation_mode`, `set_automation_mode`, `get_track_automation_mode`, `set_track_automation_mode` | Channel strip automation popup, including Off, Write and Trim (popup tools not yet live-verified); MCU | P1 |
| Fader / send / plugin parameter rides | Covered | `write_fader_ride`, `write_send_ride`, `write_plugin_param_ride` | MCU while playing | P1 |
| Show automation lanes / choose parameter | Covered (not yet live-verified) | `show_automation_lane` | Mix > Show Automation; track header Automation Parameter popup | P2 |
| Create / edit / delete automation points offline | Partial | `read_automation_points`, `add_automation_points`, `delete_automation_points` | Automation Event List or exposed lane points; Availability depends on Logic accessibility; otherwise use real-time rides | P2 |
| Delete track automation | Covered (not yet live-verified) | `delete_all_track_automation` | Mix > Delete Automation > Delete All Automation on Selected Track | P1 |
| Track vs region automation | Missing |  | Automation parameter popup; Mix > Convert Automation | P2 |
| Copy / move / delete automation selections | Missing |  | Mix menu automation commands; Quartz selection on lanes | P2 |

## Mixer views

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Mixer view Single / Tracks / All | Missing |  | Mixer View menu bar items (check marks readable) | P2 |
| Mixer filter buttons (audio, aux, output...) | Missing |  | Mixer filter buttons AX | P2 |

## Project settings

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Sample rate | New (not yet live-verified) | `get_project_settings`, `set_project_sample_rate` | File > Project Settings > Audio, popup | P2 |
| Audio settings (buffer, device) | Missing |  | Logic Pro > Settings > Audio, dialog AX | P2 |
| Bounce settings (format, bit depth, sample rate, normalize) | Partial | `bounce_section` sets these in the Bounce dialog | Bounce dialog popups | P1 |
| Recording settings (file type, bit depth) | Missing |  | Project Settings > Recording | P2 |
| Project Settings panes (general, MIDI, synchronization, assets) | Missing |  | Menu bar File > Project Settings submenu, dialog AX | P2 |
| Logic Pro Settings (preferences) | Missing |  | Menu bar Logic Pro > Settings submenu, settings window AX | P2 |
| Key commands editor | Missing |  | Menu bar Logic Pro > Key Commands > Edit Assignments | P3 |

## File operations

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| New project (empty) | New (not yet live-verified) | `new_empty_project` | File > New, template chooser dialog | P2 |
| New from template | New (not yet live-verified) | `new_from_template` | File > New from Template / Project Chooser | P2 |
| Open project | Covered | `open_project`; Open Recent: `list_recent_projects`, `open_recent_project` (new, not yet live-verified) | `open -a` | P1 |
| Close without saving | Covered | `close_project_without_saving`, `close_project` (new, confirm-gated, not yet live-verified) | Menu bar + sheet | P1 |
| Save | Covered | `save_project` | File > Save | P1 |
| Save as / save a copy as | New (not yet live-verified) | `save_project_as`, `save_copy_as` | File > Save As..., save panel (set name/path fields) | P1 |
| Save as template | Covered (not yet live-verified) | `create_template_from_project` | File > Save as Template... | P1 |
| Import audio file onto a track at a position | New | `import_audio_file` | Select track, set playhead, File > Import > Audio File..., open panel | P1 |
| Export all tracks as audio files (range) | New | `export_all_tracks`, `export_plan`, `export_run`, `export_resume` | File > Export > All Tracks as Audio Files..., cycle range only | P1 |
| Export one track / selection as audio file | Partial | `export_plan`, `export_run`, `export_resume` (individual tracks; falls back to exporting all tracks and keeping the requested ones; no region-selection export) | File > Export > 1 Track as Audio File...; File > Export > Selection as Audio File... | P2 |
| Bounce project or section | Covered | `bounce_section`, `batch_bounce` | Bounce dialog + save panel | P1 |
| Project Alternatives | Missing |  | File > Project Alternatives menu bar | P3 |
| Export region / track as audio file | Missing |  | Menu bar File > Export > Region as Audio File / 1 Track as Audio File | P1 |
| Import MIDI file | New (not yet live-verified) | `import_midi_file` | Menu bar File > Import > MIDI File, open panel | P2 |
| Project Management (consolidate, clean up, rename) | Missing |  | Menu bar File > Project Management submenu | P2 |
| Read a saved project offline (metadata, audio files, alternatives, backups) | New (not yet live-verified) | `offline_read_project` (read-only; binary ProjectData not parsed) | Read plists inside the .logicx package | P2 |
| Revert to saved | Missing |  | Menu bar File > Revert to (destructive; confirm-gated) | P3 |
| Share (Music app, AirDrop, Mail, Voice Memos) | Missing |  | Menu bar File > Share submenu, dialog AX | P3 |
| Export project (AAF, Final Cut XML, Spatial Audio) | Missing |  | Menu bar File > Export submenu | P3 |
| Bounce and replace all tracks | Missing |  | Menu bar File > Bounce > And Replace All Tracks | P2 |

## Inspectors, Smart Controls, history

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Region Inspector fields | Partial | `get_region_inspector`, gain/fades/delay/mute, `get_region_midi_params`, `set_region_midi_params` (New) | Region Inspector AX; quantize, transpose and velocity added (not yet live-verified); loop and flex fields missing | P1 |
| Track Inspector fields | Partial | routing, plugins, automation tools read Inspector strips | Inspector AX; expose a generic `get_track_inspector` | P1 |
| Smart Controls (open, read, move knobs) | Missing |  | Smart Controls pane AX sliders/buttons | P2 |
| Undo / redo | Covered | `undo`, `redo`, `get_undo_status` | Edit menu AX | P1 |
| Undo History list | New | `list_undo_history` | Edit > Undo History window, read rows, close | P1 |
| Undo History jump to step | Missing |  | Select a row in the Undo History window | P3 |

## Editors and MIDI

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Piano Roll Editor (open, add/edit notes, quantize, velocity) | Missing |  | Menu bar Window > Open Piano Roll; note events AX in editor or Event List | P2 |
| Score Editor | Missing |  | Menu bar Window > Open Score Editor | P3 |
| Step Editor | Missing |  | Menu bar Window > Open Step Editor | P3 |
| Event List (regions and MIDI events, numeric position/length) | Missing |  | Menu bar Window > Open Event List; rows and position cells AXValue | P2 |
| MIDI Transform window | Missing |  | Menu bar Functions > MIDI Transform | P3 |
| MIDI quantize, transpose, velocity of regions | New (not yet live-verified) | `set_region_midi_params`, `quantize_region`, `transpose_region`, `set_region_velocity`, `get_region_midi_params` | Region Inspector Quantize/Transpose/Velocity fields | P2 |
| MIDI FX plug-ins (insert, parameters) | Partial | `insert_plugin`, `set_plugin_param` | MIDI FX slot popup on software instrument strips | P2 |
| Step Sequencer / pattern regions | Missing |  | Step Sequencer editor; pattern region shortcut menu | P3 |
| Audio File Editor (normalize, fade, reverse, silence, change gain, trim) | Missing |  | Menu bar Window > Open Audio File Editor; its Functions menu (destructive on the file) | P2 |

## MIDI, instruments and Session Players

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Write MIDI file from notes/chords/controllers | New | `write_midi_file`, `read_midi_file` | Pure Python Standard MIDI File writer/parser | P2 |
| Create MIDI region with notes | New | `create_midi_region`, `import_midi_file` | Generate .mid, select track, set playhead, File > Import > MIDI File... | P2 |
| Read a region's notes | New | `read_region_notes`, `export_selection_as_midi` | Select region, File > Export > Selection as MIDI File..., parse | P2 |
| Quantize / transpose / velocity of a MIDI region | New | `set_region_midi_params`, `quantize_region`, `transpose_region`, `set_region_velocity`, `get_region_midi_params` | Region Inspector fields (popup for Quantize, AXValue for numbers) | P2 |
| Send MIDI in real time (notes, chords, CC, program, pitch bend, aftertouch, SysEx) | New | `send_midi`, `play_midi_sequence`, `open_midi_play_port`, `close_midi_play_port`, `list_midi_ports` | Second virtual MIDI source, separate from the MCU port | P2 |
| Piano Roll / Event List note editing | Missing |  | Editor AX or export/modify/re-import the region | P2 |
| Library / Browser patch list and load | New | `list_library_patches`, `load_library_patch` | Library/Browser pane rows AX; select or Quartz double click | P2 |
| Instrument slot (insert instrument plugin) | New | `get_instrument_slot`, `insert_instrument_plugin` | Instrument slot popup menu | P2 |
| Session Player styles | New | `list_session_player_styles` | New Tracks dialog Details > Style popup, then Cancel | P2 |
| Session Player Editor parameters | New | `get_session_player_params`, `set_session_player_params` | Session Player Editor sliders/popups AX | P2 |

All "New" rows in this section are not yet live-verified.

## Production features

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Session Players: Drummer, Bass Player, Keyboard Player (create region, style, editor controls, regenerate) | Missing |  | Track > New Tracks dialog Session Player type; Session Player Editor AX controls | P2 |
| Convert Session Player regions to MIDI or pattern regions | Missing |  | Region shortcut menu Convert submenu | P3 |
| Live Loops grid, cells and scenes | Missing |  | Live Loops grid AX cells; cell shortcut menu | P3 |
| Library / patches (browse, load, save) | Missing |  | Library pane AX outline; channel strip Setting menu covers channel strip settings | P2 |
| Sampler / Quick Sampler (load sample, parameters) | Missing |  | Instrument slot popup; plug-in window AX; drag sample from Finder | P3 |
| Apple Loops browser | Missing |  | Loop Browser AX; drag loop to track | P3 |
| Spatial Audio / Dolby Atmos (enable, panner, renderer, export) | Missing |  | File > Project Settings > Audio spatial settings; Surround/3D Object Panner window; Dolby Atmos plug-in | P3 |
| Surround and binaural panning | Missing |  | Pan control mode popup; Surround Panner window | P3 |
| Movie / video track and synchronization | Missing |  | Menu bar File > Movie submenu; global tracks | P3 |
| Control surfaces setup | Missing |  | Menu bar Logic Pro > Control Surfaces | P3 |
| Windows and panes show/hide (Library, Inspector, editors, browsers) | Partial | Mixer opened on demand internally | Control Bar buttons AX; View and Window menu bars | P2 |
| Tools (pointer, pencil, scissors, etc.) | Missing |  | Tool menus in the Tracks area (popup pattern) | P3 |
| Undo and redo edits | Covered | `undo`, `redo`, `get_undo_status` | Edit menu AX | P1 |

## Session maintenance and diagnostics

| Capability | Status | MCP tool(s) | Zero-keystroke route | Priority |
| --- | --- | --- | --- | --- |
| Audit session (empty or unused tracks, routing, levels, names, inputs) | Partial | `audit_session` | Read Mixer and track headers through AX; input/output popups. Checks Logic does not expose are reported as unavailable | P2 |
| Clean up session | Partial | `plan_session_cleanup`, `apply_session_cleanup`, `undo_session_cleanup` | Individual reversible fixes through AX and existing tools; deletions only when requested | P2 |
| Find missing or offline audio | Partial | `audit_session`, `plan_session_cleanup` | Read saved project metadata; restore missing relative files from a unique match. External absolute references need relinking in Logic | P2 |
| Support diagnostics | Covered | `support_bundle`, `logic-studio-mcp doctor` | Local diagnostics and redacted zip | P2 |
| Localized Logic interface | Partial | all tools using `locale_strings.py` | Detect Logic's language and map known labels to canonical English; only a few verified translations are included | P2 |

## Counts

198 capabilities are listed (recounted from the rows above after merging the parity branches).

| Priority | Covered | Partial | Missing | Total |
| --- | --- | --- | --- | --- |
| P1 | 76 | 5 | 2 | 83 |
| P2 | 28 | 17 | 37 | 82 |
| P3 | 0 | 0 | 33 | 33 |
| All | 104 | 22 | 72 | 198 |

"Covered" includes tools that are implemented but not yet live-verified.

## Region editing tools (not yet live-verified)

Implemented in `region_ops.py` and registered in `server.py` in the "regions tools" block:

- `list_regions(track=None, start_bar=None, end_bar=None)`: every Tracks-area region with track, index within the track, name, start/end bar (from the region AXHelp) and selection state.
- `select_regions(tracks=None, region_indices=None, start_bar=None, end_bar=None, all_regions=False, name_contains=None)`: selects by track(s), index, overlapping bar range, name, or all; verifies the selection.
- `move_region(track, region_index=0, to_bar=None, to_beat=1, to_track=None, confirm=False)`: time move through the Region Inspector Position field, track move by Quartz drag.
- `trim_region(track, region_index=0, new_start_bar=None, new_start_beat=1, new_end_bar=None, new_end_beat=1, confirm=False)`: Region Inspector Position and Length fields.
- `split_region_at_bar(track, region_index=0, bar=1, beat=1)`: selects the region, moves the playhead, Edit > Split > Regions at Playhead.
- `join_regions(..., per_track=False, confirm=False)`: Edit > Bounce or Join > Join.
- `copy_regions(...)`, `paste_regions(track=None, bar=None, beat=1)`, `duplicate_regions(..., copies=1)`.
- `delete_regions(..., confirm=False)`: Edit > Delete; the dry run lists what would be deleted, and it refuses to delete if the selection does not match the plan.
- `set_region_mute(track, region_index=0, muted=None)`, `set_region_loop(track, region_index=0, loop=None)`.
- `bounce_regions_in_place(..., destination='new_track', source='leave', confirm=False)`: File > Bounce > Regions in Place.
- `normalize_region_gain(..., process=None, method=None, target_level=None, confirm=False)`.
- `strip_silence(track, region_index=0, ..., confirm=False)`.

Region gain, fades and delay stay with `set_region_gain`, `set_region_fades` and `set_region_delay`.

Things to check when verifying live, on a scratch project only: whether setting `AXSelected` on several regions one after another builds a multi-selection; whether the Region Inspector on Logic Pro 11.2.2 shows Position and Length (the guide lists them, but they were announced as new in Logic Pro 13) and whether those controls accept `AXValue`; whether Functions > Normalize Region Gain is reachable from the app menu bar or only the Tracks area local menu bar; the exact shortcut-menu path for Remove Silence; and the control layout of the Bounce Regions In Place, Normalize Gain and Remove Silence dialogs.

## Earlier tools (not yet live-verified)

- `get_track_io`, `list_track_io_options`, `set_track_input`, `set_track_output`, `set_send_destination`
- `import_audio_file`, `export_all_tracks`
- `list_channel_strip_settings`, `load_channel_strip_setting`, `save_channel_strip_setting`
- `list_undo_history`

## Top remaining gaps (priority order)

1. Live-verify the new region tools, especially Position/Length editing on 11.2.2, and add a fallback (Event List position cells) if those fields are missing.
2. Import/export robustness, plus single-track and region export.
3. Track management: duplicate, reorder, record enable, input monitoring, hide, other track types.
4. Save As / Save a Copy As, New project, New from Template.
5. Tempo, time signature and key signature; metronome, count-in, low latency mode.
6. Mastering Assistant and loudness metering.
7. Automation lanes and offline automation point editing.
8. Take folders/comping, Flex Time, plugin presets, VCA, group settings, send pan.
9. Smart Controls, Track and Project Alternatives, project settings, editors and MIDI editing.

## Track management and project file tools (not yet live-verified)

Added on branch `parity-tracks-project`. State-changing tools return a dry-run plan unless `confirm=True`. The rows above marked "New (not yet live-verified)" were Missing before.

- Tracks: `select_tracks`, `duplicate_track`, `delete_tracks`, `move_track`, `set_track_hidden`, `list_hidden_tracks`, `set_record_enable`, `set_input_monitoring`, `create_tracks`, `create_stack`, `flatten_stack`, `set_stack_collapsed`, `get_track_group`, `assign_tracks_to_group`.
- Project files: `new_empty_project`, `new_from_template`, `save_project_as`, `save_copy_as`, `list_recent_projects`, `open_recent_project`, `close_project`, `get_project_settings`, `set_project_sample_rate`.

## Outcome contract, resources and setup doctor (not yet live-verified)

- `inspect_session`: tracks with stable `target_ref` values. Mutating track tools accept optional `target_ref` or `expected_name`.
- Every state-changing tool adds an `outcome` block: `confirmed`, `unverified`, `failed`, `planned` (dry run) or `refused`, with `retry_safe`, `target`, `before`/`after`, `restored` and `warnings`.
- Read-only MCP resources: `logic://health`, `logic://transport`, `logic://tracks`, `logic://mixer`, `logic://markers`, `logic://tempo`, `logic://project`, `logic://plugins/installed`, `logic://uad/dsp`, `logic://tools/catalog`, plus `logic://track/{name}` and `logic://strip/{name}/plugins`.
- `doctor` and `python -m logic_studio_mcp doctor`: read-only setup checks with remediation.
- `offline_read_project`: read-only inspection of a saved `.logicx` package.


## Silent control routes update (not yet live-verified)

Added two background zero-keystroke routes and a unified route-selection layer (`routes.py`):

- **TouchOSC surface (`osc_surface.py`)**: silent plugin parameter read/write (`/3/parN`, `/3/valueN`), insert bypass (`/3/insertbypass/(13-N)/1`), Channel EQ bands (`/4/...`), send levels (`/3/sendlevelN`, `/3/sendvalN`), and track selection (`/3/track+`/`/3/track-`) without opening plugin windows. New tools: `osc_surface_status`, `setup_osc_surface`, `teardown_osc_surface`, `get_channel_eq_band`, `set_channel_eq_band`, `select_track`.
- **MIDI-triggered key commands (`midi_keycmds.py`)**: Channel 16 CCs on dedicated virtual port `LogicMCP Keys` learned via AX `Key Commands > Edit Assignments…`. Unblocks menu-less Logic commands such as `Open Automation Event List`, `Pause`, `Go to Position…`, `Toggle Zoom Focused Track`, `Join Regions`, and `Nudge`. New tools: `list_key_command_bindings`, `bind_key_command`, `bind_default_key_commands`, `run_key_command`, `unbind_key_command`, `open_automation_event_list`, `get_routing_config`.
- **Bug fixes on existing tools**: idempotent `open_plugin`, real bus-label parsing and fresh AX readback in `toggle_send_bypass`, auto-selecting the target track in `_inspector_strip` (`add_track_send`), and silent OSC routing for `set_plugin_param`, `get_plugin_params`, `toggle_plugin_bypass`, `list_track_plugins`, `set_send_level`, and `list_track_sends`.
