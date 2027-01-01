# Mixer control Specification

## Purpose
Controls Logic Pro channel strips and their inserts, and verifies each write against a fresh reading of Logic's actual state.

## Requirements

### Requirement: Mixer state
`get_mixer_state` SHALL return the live mixer state received over the Mackie Control virtual MIDI port `LogicMCP`.

#### Scenario: Read mixer
- **WHEN** the caller requests the mixer state
- **THEN** the system returns the current channel strips and the read-only Master state

### Requirement: Channel strip routing
`set_fader_db`, `set_pan`, `set_mute`, and `set_solo` SHALL control channels 1 to 8 of the current MCU bank, using MCU as the primary route. When a track name is given and the MCU channel does not match it, or MCU fails or reads back differently, the system SHALL use the Inspector Accessibility route and report the route used, unless that fallback is disabled.

#### Scenario: Matching MCU channel
- **WHEN** the caller sets a fader on the MCU channel that matches the named track
- **THEN** the system writes through MCU and reports route `mcu`

#### Scenario: Track on another bank
- **WHEN** the named track is not on the given MCU channel
- **THEN** the system writes the named track through the Inspector and reports route `inspector_ax`

### Requirement: Channel strip values
Faders SHALL be expressed in dB from negative infinity to +6.0, and pan from -64 to +63. The MCU pan route MUST reject values outside that range. Mute and solo SHALL set an absolute state and toggle the MCU button only when the current state differs.

#### Scenario: Mute an already muted channel
- **WHEN** the caller mutes a channel whose MCU state is already muted
- **THEN** the system sends no mute toggle and leaves the channel muted

#### Scenario: Invalid pan
- **WHEN** the MCU pan route receives a pan value outside -64 to +63
- **THEN** the system raises an error without changing pan

### Requirement: Master protection
The system SHALL refuse to change the Master channel. After an MCU fader write, it SHALL check that the Master fader did not move and MUST fail without silently moving Master back if it did.

#### Scenario: Explicit Master write
- **WHEN** the caller sets the fader of channel 9 or of a track named Master
- **THEN** the system refuses the write

#### Scenario: Master moved
- **WHEN** an MCU fader write is followed by a reading showing a different Master position
- **THEN** the system raises an error reporting the change

### Requirement: Fresh read-back verification
After a core mixing write, the system SHALL read the target afresh from Logic and compare it with the requested value, without treating the tool's own returned value as evidence. It SHALL report `confirmed`, `mismatch`, or `unverified`. A mismatch MUST fail the call, and a missing reading MUST be `unverified`. This verification MUST NOT create additional bounces.

#### Scenario: Matching value
- **WHEN** a fresh read shows the requested value
- **THEN** the postcondition is `confirmed`

#### Scenario: Different value
- **WHEN** a fresh read shows a value that does not match
- **THEN** the postcondition is `mismatch` and the call reports failure

#### Scenario: No reading
- **WHEN** the target cannot be read
- **THEN** the postcondition is `unverified`

### Requirement: Channel strip comparison tolerances
Fresh verification SHALL confirm a fader only when the reading equals the requested value clamped to -96 to +6 dB. Both the minimum clamped value and negative infinity SHALL count as the minimum fader level. It SHALL confirm pan within 1 unit and mute and solo only on exact boolean equality.

#### Scenario: Fader outside tolerance
- **WHEN** a fader requested at -6 dB reads back as -5 dB or -6.1 dB
- **THEN** the system reports a mismatch

#### Scenario: Pan within tolerance
- **WHEN** a pan requested at 10 reads back as 11
- **THEN** the system reports `confirmed`

### Requirement: Channel strip inserts
The system SHALL list, insert, remove, and bypass Audio FX inserts on a named channel strip. Plugin insertion MUST refuse Master. Insert, removal, and bypass SHALL be verified by a fresh read of the strip's plugins, resolving generic plugin labels when needed.

#### Scenario: Insert a plugin
- **WHEN** the caller inserts a plugin and the fresh plugin list contains it with one additional insert
- **THEN** the insertion is confirmed

#### Scenario: Remove a numbered slot
- **WHEN** the caller removes the plugin in a numbered slot
- **THEN** removal is confirmed only if the fresh list equals the previous list without that slot

#### Scenario: Insert on Master
- **WHEN** the caller inserts a plugin on Master
- **THEN** the system refuses the insertion

### Requirement: Plugin and EQ parameters
The system SHALL set Channel EQ and other plugin parameters and verify them with a fresh read. A numeric Channel EQ `value_display` SHALL be confirmed only when the displayed value equals the requested value after unit normalization, using the Controls view if no fresh OSC echo arrives.

#### Scenario: Equivalent units
- **WHEN** the caller requests 1 kHz on a Channel EQ band and Logic displays 1000 Hz
- **THEN** the change is confirmed

#### Scenario: EQ near miss
- **WHEN** the caller requests 100 Hz on a Channel EQ band and Logic displays 102 Hz
- **THEN** the system reports a mismatch

### Requirement: Exact Inspector fader values
The Inspector fader route SHALL continue fine adjustment until the displayed fader value equals the requested dB value, and SHALL report failure if the final reading is different. When a named track is used and the MCU reading differs from the requested value, the system SHALL check the Inspector and use it to correct any difference.

#### Scenario: One tenth of a decibel low
- **WHEN** a fader requested at -3.0 dB reads -3.1 dB
- **THEN** the Inspector route continues adjusting and confirms success only when the display reads -3.0 dB

#### Scenario: Exact value unreachable
- **WHEN** the Inspector cannot reach the requested fader value
- **THEN** the system reports a failure with the final reading

### Requirement: Exact generic plugin parameters
Generic plugin parameter writes and their postconditions SHALL succeed only when the read-back exactly equals the requested value. Displayed numeric values SHALL be compared after normalizing equivalent units. Missing readings SHALL not be confirmed.

#### Scenario: Nearby value
- **WHEN** the caller requests 100 Hz and Logic displays 102 Hz
- **THEN** the write and its postcondition report failure

#### Scenario: Equivalent unit
- **WHEN** the caller requests 1 kHz and Logic displays 1000 Hz
- **THEN** the system confirms the value

#### Scenario: Raw value differs
- **WHEN** the caller requests a raw plugin value and the fresh read differs
- **THEN** the system reports a mismatch

#### Scenario: Boolean value
- **WHEN** the caller requests a boolean plugin state and Logic reports that same state
- **THEN** the system confirms the state

### Requirement: Fresh slot verification for inserts and bypass
`insert_plugin` and `toggle_plugin_bypass` SHALL verify their result from a fresh read of the target channel's slots. They SHALL prefer Inspector slots, temporarily selecting an arrange track and restoring the previous selection when needed.

#### Scenario: Track not shown in Inspector
- **WHEN** a plugin is inserted on an arrange track that the Inspector is not showing
- **THEN** the system reads that track's Inspector slots and restores the previous selection

#### Scenario: Bypass differs
- **WHEN** the fresh slot read shows a bypass state different from the requested state
- **THEN** the system does not report success

### Requirement: Auxiliary slot verification
For auxiliary strips without an arrange track, verification SHALL freshly read the specific slot. If its label is generic, the system SHALL read that slot's own plugin details, ignoring window header labels, and wait for the details to load.

#### Scenario: Plugin window still loading
- **WHEN** ChromaVerb is inserted on an auxiliary strip and the first window reading contains only a header label
- **THEN** the system waits for the actual plugin name and confirms insertion if the slot contains ChromaVerb

#### Scenario: Unreadable slot
- **WHEN** the target slot's actual plugin state cannot be read
- **THEN** the system does not confirm the result

### Requirement: UAD plugin processing state
Plugin read and insert results SHALL report when a UAD plugin is in demo, unauthorized, or DSP-disabled state, using a non-screenshot source when one exists. A plugin that is not authorized to process audio SHALL be flagged so the caller does not treat it as working.

#### Scenario: Demo UAD plugin inserted
- **WHEN** a UAD plugin that is not authorized is inserted or listed
- **THEN** the result flags it as demo or unauthorized

#### Scenario: Authorized UAD plugin
- **WHEN** an authorized UAD plugin is listed
- **THEN** the result does not flag it

### Requirement: Fader by track name
`set_fader_db` SHALL accept `track_name` without `channel`. It SHALL resolve the named track and set its fader, refuse Master, and fail clearly when neither `channel` nor `track_name` is given or the name is ambiguous.

#### Scenario: Track name only
- **WHEN** the caller sets a fader with only `track_name` and `db`
- **THEN** the system sets that track's fader and verifies the exact displayed value

#### Scenario: No target
- **WHEN** the caller gives neither `channel` nor `track_name`
- **THEN** the system fails with a message naming the missing arguments

### Requirement: Plugin addressing after slot shifts
Plugin tools SHALL accept a plugin name, optionally with an occurrence such as `Name#2`, so a plugin can be addressed after slot numbers shift. When a numeric slot does not exist, the error SHALL list the current slots with their names.

#### Scenario: Slot out of range
- **WHEN** the caller addresses slot 8 on a track with 7 inserts
- **THEN** the system fails and lists the current slots and plugin names

#### Scenario: Duplicate plugin names
- **WHEN** the caller addresses `Name#2` and the track has two inserts named Name
- **THEN** the system targets the second one

### Requirement: Fresh slot verification for removal
`remove_plugin` SHALL read the target channel's actual plugin slots before and after removal with the same fresh reader. If a required plugin identity cannot be read, the system SHALL report the removal as unverified rather than confirmed.

#### Scenario: Plugin removed
- **WHEN** the fresh remaining slots equal the previous chain without the requested plugin
- **THEN** the removal is confirmed

#### Scenario: Wrong plugin removed
- **WHEN** the fresh remaining slots differ from the previous chain without the requested plugin
- **THEN** the system reports a mismatch

### Requirement: Name-only channel strip controls
`set_pan`, `set_mute`, and `set_solo` SHALL accept `track_name` without requiring an MCU `channel` number, routing directly through Inspector Accessibility just as `set_fader_db` does, and SHALL refuse `Master` by name or channel 9.

#### Scenario: Mute a track by name alone
- **WHEN** the caller invokes `set_mute(mute=True, track_name="Guitar 1")` without `channel`
- **THEN** the system mutes the named track via Inspector AX, reports route `inspector_ax`, and confirms the state with a fresh read

#### Scenario: Refuse Master mute by name
- **WHEN** the caller invokes `set_mute(mute=True, track_name="Master")`
- **THEN** the system refuses the write without modifying Master

### Requirement: Accurate plugin window naming
`open_plugin` and `get_plugin_params` SHALL report the actual plugin name (such as `Compressor`) rather than plugin window header chrome labels (such as `Side Chain:`), and when reusing an already-open window `get_plugin_params` SHALL read from that matched window.

#### Scenario: Compressor parameters report plugin name
- **WHEN** the caller opens or reads parameters of `Compressor` on a track
- **THEN** `plugin_name` is `Compressor` rather than `Side Chain:`

### Requirement: Track automation mode from any view state
`get_track_automation_mode` and `set_track_automation_mode` SHALL read and set the track's automation mode even when the track header Automation Mode popup is not visible, by falling back to the channel strip automation control without sending keystrokes.

#### Scenario: Read automation mode with Show Automation off
- **WHEN** Show Automation is off and the caller calls `get_track_automation_mode`
- **THEN** the tool falls back to the channel strip and returns the track's current automation mode

### Requirement: Logic health check and hang recovery
`check_logic_health` SHALL probe Logic Pro's Accessibility responsiveness within a bounded timeout and report `healthy`, `hung`, or `not_running` along with any blocking dialogs. `recover_logic_hang` SHALL default to dry run (`confirm=False`), refuse to kill a healthy Logic process, never affect `mcu_daemon`, and terminate only a confirmed-hung Logic process when `confirm=True`.

#### Scenario: Health check on responsive Logic
- **WHEN** Logic Pro is running and responsive and the caller invokes `check_logic_health`
- **THEN** the system returns `status="healthy"` with `pid` and `ax_elapsed_ms`

#### Scenario: Recovery dry run on healthy Logic
- **WHEN** Logic Pro is healthy and the caller invokes `recover_logic_hang(confirm=False)`
- **THEN** the system reports no action needed and does not terminate Logic

### Requirement: Reorder-invariant track IDs
`list_tracks_and_regions` SHALL include a deterministic `track_id` on every returned track that does not depend on the track's 1-based list index and therefore remains unchanged when tracks are reordered.

#### Scenario: Track ID survives reordering
- **WHEN** tracks are listed, a new track is inserted or tracks are reordered, and tracks are listed again
- **THEN** existing tracks keep their exact `track_id` values even when their `index` changes

### Requirement: Occurrence-addressed plugin verification
Plugin postconditions for `toggle_plugin_bypass` and `remove_plugin` SHALL support `Name#n` occurrence addressing (1-based) so duplicate plugins on the same strip verify the requested instance after slot shifts.

#### Scenario: Remove second duplicate plugin by Name#2
- **WHEN** two `Channel EQ` inserts exist on a track and the caller calls `remove_plugin` with `slot_or_name="Channel EQ#2"`
- **THEN** the second instance is removed and the fresh postcondition confirms removal of that exact instance

### Requirement: Timed fader ride read-back verification
After `write_fader_ride` stops playback, restores the track automation mode, and confirms Master did not move, it SHALL perform a fresh read of the track's volume automation points from Logic's Automation Event List and report `readback_verified` and `readback_point_count` within the ridden bar range without creating any audio bounce.

#### Scenario: Fader ride confirmed by read-back
- **WHEN** `write_fader_ride` writes a volume ride across bars 2 to 4 on an audio track
- **THEN** the response includes `readback_verified=True`, `readback_point_count >= 1`, and `readback_source="automation_event_list"`

### Requirement: Key Commands window cleanup on lookup failure
`bind_key_command` SHALL close the Key Command Assignments window before raising an error when a requested command name is not found.

#### Scenario: Missing key command closes window
- **WHEN** `bind_key_command` is called with a command name not present in Logic's Key Commands window
- **THEN** the Key Command Assignments window is closed before the error is raised

### Requirement: Reliable project save via refreshed File menu
`save_project` SHALL open Logic's `File` menu via `AXPress` before inspecting `Save`'s `AXEnabled` state so macOS `menuNeedsUpdate:` refreshes dirty state, and SHALL confirm the project is saved.

#### Scenario: Save a dirty scratch project
- **WHEN** the open project has unsaved edits and `save_project` is called
- **THEN** `File > Save` is pressed and the project's dirty flag clears

### Requirement: MCU Track I/O Menu-Path Normalization and Send-Ride AEL Read-Back
`set_track_input_mcu` and `set_track_output_mcu` SHALL accept both bare labels (`Input 3-4`, `Bus 2`) and AX menu-path strings (`Input > Input 3-4`, `Bus > Bus 2 → ...`), and `write_send_ride` SHALL verify written points via fresh Automation Event List read-back.

#### Scenario: MCU routing and send ride live verification
- **WHEN** `set_track_input_mcu`, `set_track_output_mcu`, and `write_send_ride` run on scratch tracks
- **THEN** all three complete without timing out and confirm via independent read-back.

### Requirement: Reliable Tempo List Stepping, Global Tracks Toggle, and Control Bar Customization
Tempo List slider writes SHALL re-fetch stale AXSlider handles across steps; `set_global_tracks` SHALL recognize Logic 11.2.2's `Track > Global Tracks > Global Tracks` menu item; and `control_bar_customize` SHALL support `View > Customize Control Bar and Display…`.

#### Scenario: Tempo, global tracks, and control bar tools live verification
- **WHEN** `set_tempo`, `add_tempo_change`, `set_global_tracks`, `set_count_in`, and `set_autopunch` run on the scratch project
- **THEN** each change lands and confirms via fresh AX read-back.

### Requirement: Resilient Main Window Lookup
`ensure_tracks_window_main` SHALL retry transiently empty `AXWindows` queries and fall back to `AXMainWindow` or `AXFocusedWindow` before raising `Logic Pro main window not found`.

#### Scenario: Transient AXWindows miss while Logic is busy
- **WHEN** `ensure_tracks_window_main` is called immediately after a UI state change and the first `AXWindows` read returns empty
- **THEN** it retries with short backoff and returns the Tracks window instead of raising `RuntimeError`

### Requirement: Between-Case Verifier State Isolation
The live verifier runner SHALL close leftover menus, sheets, and stray non-Tracks windows after any failed case as well as before each case so failures do not cascade.

#### Scenario: Failing case leaves stray UI behind
- **WHEN** a verification case fails without timing out
- **THEN** the runner runs scratch-safe UI recovery before starting the next case

### Requirement: Non-Intrusive Smart Tempo Reading
`_read_smart` SHALL read popup control values from `AXValue`/`ui.display` first and SHALL only open a popup menu if the displayed value is empty.

#### Scenario: Reading Smart Tempo settings in Logic 11.2.2
- **WHEN** `set_smart_tempo` reads settings before and after an edit
- **THEN** it reads `AXValue` directly without opening unrelated popup menus and completes well within timeout

### Requirement: Single-Attempt Control Bar Customize Panel Open
`control_bar_customize._open_panel` SHALL NOT open the display popup fallback when `View > Customize Control Bar and Display…` has already opened the panel.

#### Scenario: Autopunch reveals hidden punch locators
- **WHEN** `set_autopunch` opens the Customize Control Bar panel via the View menu
- **THEN** it proceeds directly to the opened panel without invoking the display popup fallback

### Requirement: Mastering Assistant AX Compatibility
`mastering._read_control` SHALL parse comma-repeated `Character` values from `AXValue` without opening a popup menu, and `_analysis_state` SHALL recognize `Reanalyze` exposed as an `AXCheckBox`.

#### Scenario: Reading Mastering Assistant settings in Logic 11.2.2
- **WHEN** `get_mastering_assistant` or `set_mastering_assistant` reads `Character` with `AXValue='Transparent, Transparent'`
- **THEN** it returns `'Transparent'` directly without raising `PopupMenuError`

### Requirement: Realistic Mastering Assistant Verification Timeout
The set_mastering_assistant live verification case SHALL allow 50 seconds to complete its 7 sequential read/dry-run/write/restore calls without timing out.

#### Scenario: Running set_mastering_assistant verification case
- **WHEN** set_mastering_assistant runs on the scratch project
- **THEN** all read, dry-run, write, and restore calls complete within the case timeout and pass

### Requirement: Source Project Integrity Guard on Save As
save_project_as and save_copy_as SHALL snapshot the open source project's ProjectData files before saving and SHALL fail verification if any source ProjectData file changes size or mtime.

#### Scenario: Saving a project under a new path
- **WHEN** save_project_as saves an open project to a new destination path
- **THEN** the destination .logicx exists, Logic switches to the destination, and the source project's ProjectData files are verified unchanged

### Requirement: Direct AXMenu Selection for Project Sample Rate
set_project_sample_rate SHALL read and select the target sample rate from the Sample Rate AXPopUpButton's direct AXMenu child when available, avoiding app-wide AX walks.

#### Scenario: Changing project sample rate in Logic 11.2.2
- **WHEN** set_project_sample_rate is called with a supported rate such as 48000
- **THEN** it opens the Sample Rate popup, selects the matching menu item directly, verifies the new AXValue, and closes Project Settings within a few seconds

### Requirement: Control Bar Popover Discovery for Customize Control Bar
control_bar_customize._panels SHALL inspect direct children of the Control Bar AXGroup for AXPopover and AXSheet elements.

#### Scenario: Revealing Autopunch locators via Customize Control Bar
- **WHEN** View > Customize Control Bar and Display opens an AXPopover attached to the Control Bar AXGroup
- **THEN** find_panel locates the popover and toggles the requested checkbox via pure AX

### Requirement: Non-Occluded Plugin Slot Removal
_remove_plugin_via_ax SHALL close open floating plugin windows before opening the target slot's list menu so newly inserted plugins can be removed reliably via AX without falling back to MCU.

#### Scenario: Removing a plugin whose floating window is open
- **WHEN** remove_plugin is called immediately after insert_chromaglow leaves the ChromaGlow window open
- **THEN** _remove_plugin_via_ax closes the floating window, opens the slot list menu, selects No Plug-in, and verifies removal via AX

### Requirement: Logic 11.2.2 Cycle Key Command Title Matching
midi_keycmds.resolve_command_spec SHALL resolve "toggle_cycle", "Cycle Mode", and "Toggle Cycle Mode" to Logic Pro 11.2.2's "Toggle Cycle Mode" command title.

#### Scenario: Binding and running Cycle Mode key command
- **WHEN** bind_key_command or run_key_command is called with "Cycle Mode" or "Toggle Cycle Mode"
- **THEN** it resolves to "Toggle Cycle Mode", binds/fires via MIDI CC on Channel 16, and toggles Cycle state in Logic Pro 11.2.2

### Requirement: Pure-AX Event List Route for Region Move and Trim
region_ops.move_region and region_ops.trim_region SHALL use Window > Open Event List at the Region level (via Leave Folder) when Region Inspector Position/Length controls are not exposed in Logic Pro 11.2.2, setting exact Bar/Beat/Division/Tick AXSliders with row refetch and closing the Event List window afterward.

#### Scenario: Moving and trimming a region in Logic Pro 11.2.2
- **WHEN** move_region or trim_region is called with confirm=True on a selected region
- **THEN** the region's Position and/or Length is updated via the Event List AXSliders, verified from the region's Tracks-area start_bar/end_bar, and the Event List window is closed

### Requirement: Realistic Live-Verify Timeouts for Plugin Removal and Neural Plugin Insertion
The verification harness SHALL allocate timeout_s >= 45s for remove_plugin (which includes setup insertion and removal) and timeout_s >= 120s for insert_chromaglow (which loads and removes Logic Pro's ChromaGlow plugin).

#### Scenario: Running remove_plugin and insert_chromaglow live verification
- **WHEN** remove_plugin and insert_chromaglow are executed via logic_studio_mcp.verify
- **THEN** both cases complete insertion, verification, and cleanup within their configured timeouts

### Requirement: Instrument Slot Detection with Loaded Default Instrument
instruments.find_instrument_slot SHALL identify a software instrument track's Instrument slot even when a default instrument (such as E-Piano) is already loaded and the AXGroup AXDescription shows the instrument name rather than "Instrument".

#### Scenario: Replacing default E-Piano with Retro Synth on a software instrument track
- **WHEN** insert_instrument_plugin is called on a newly created software instrument track with confirm=True
- **THEN** find_instrument_slot identifies the loaded Instrument slot, replaces it via the slot popup menu, and verifies the new instrument name

### Requirement: Relocate Imported MIDI Regions Landed on Existing Non-Target Tracks
midi_compose._import_midi_live SHALL detect when Logic Pro places an imported MIDI region onto an existing non-target track (e.g. GM Device 1) without creating a new track, cut the newly added region from that lane via AX, and paste it onto the requested target track at the requested bar/beat.

#### Scenario: Importing or creating a MIDI region on a software instrument track when GM Device tracks exist
- **WHEN** import_midi_file or create_midi_region is called with track_name and confirm=True
- **THEN** the imported region ends up on track_name at the requested position with no net region count change on any other track

### Requirement: Automatic Unbypass Before Mastering Assistant Analysis
mastering.analyze_mastering_assistant SHALL detect when Mastering Assistant is bypassed (Plug-in On/Off AXCheckBox value 0) and enable it via AXPress before attempting to press Reanalyze when confirm=True.

#### Scenario: Running analyze_mastering_assistant while Mastering Assistant is bypassed
- **WHEN** analyze_mastering_assistant(confirm=True) is called while Mastering Assistant is bypassed on Output
- **THEN** the tool enables the plugin via its header Plug-in On/Off AXCheckBox, Reanalyze becomes enabled, analysis runs to completion, and updated parameters are read back

### Requirement: Param-Preserving Remove-and-Reinsert Fallback for reorder_plugin
advanced.reorder_plugin SHALL use remove-and-reinsert only when allow_reinsert is true and the held Mixer drag did not produce the requested order. The default allow_reinsert value SHALL be false, because re-insertion can lose plugin state that is not exposed through Controls view. When the fallback runs, it SHALL snapshot and restore AX-readable parameters and bypass state for affected slots and verify the final slot order.

#### Scenario: Reordering Channel EQ and Compressor on a track in Logic Pro 11.2.2
- **WHEN** reorder_plugin(track, from_slot=1, to_slot=2) is called and the held Mixer drag does not produce the requested order
- **THEN** plugins are removed and re-inserted only if allow_reinsert is true, and otherwise the order is left as the drag left it and the call reports failure

#### Scenario: Drag does not reach the requested order
- **WHEN** the held Mixer drag does not produce the requested order and allow_reinsert is false
- **THEN** reorder_plugin reports failure and does not remove or re-insert plugins

#### Scenario: Caller opts into reinsert
- **WHEN** the held Mixer drag does not produce the requested order and allow_reinsert is true
- **THEN** reorder_plugin removes and re-inserts the affected plugins, restores saved parameters and bypass state, and verifies the final order

### Requirement: Region Inspector Velocity Offset Label Matching
midi_compose SHALL match Logic Pro 11.2.2's "Velocity Offset" Region Inspector row label for velocity parameter reads and writes (set_region_velocity / get_region_midi_params / set_region_midi_params).

#### Scenario: Setting MIDI region velocity offset in Logic Pro 11.2.2
- **WHEN** set_region_velocity(track_name, offset=10, confirm=True) is called on a MIDI region
- **THEN** the "Velocity Offset" row in the Region Inspector is updated and read back as 10

### Requirement: Fast Exact Readback of Controls-View Slider Displays
plugins.set_plugin_param SHALL read a Controls-view slider's display string from the row slider that exposes AXValueDescription instead of reparsing the whole Controls table on every solver probe, while keeping exact display matching and writing AXValue to the same control as before.

#### Scenario: Setting a Channel EQ band gain by display value
- **WHEN** set_plugin_param is called for a Channel EQ band parameter with value_display
- **THEN** the solver reads each probe's display from the description slider, the final display equals the requested value exactly, and the call completes substantially faster than reparsing the table per probe

### Requirement: open_plugin Does Not Close an Already-Open Window on Generic Slot Labels
plugins.open_plugin SHALL recognize an already-open plugin window when the Mixer slot label is the generic "audio plug-in" and a numeric slot is requested, and SHALL reopen the window if pressing the insert's open button closed it.

#### Scenario: Consecutive set_plugin_param calls on the same numeric slot
- **WHEN** set_plugin_param is called twice in a row on Bass slot 1 while the Channel EQ window from the first call is still open
- **THEN** the second call reuses or reopens the Channel EQ window and completes instead of failing with "Plugin window ... did not open"

### Requirement: Open Plugin Windows Are Reused Only for Unique Plugin Names
plugins.open_plugin and plugins.get_plugin_params SHALL reuse an already-open plugin window only when the requested plugin's resolved name occurs exactly once on the track. When the same plugin is inserted more than once, they SHALL close the open plugin windows and open the requested slot, so reads and writes act on the requested instance.

#### Scenario: Back-to-back writes across several Channel EQ instances on Bass
- **WHEN** set_plugin_param and get_plugin_params alternate between Bass slot 1 (Channel EQ), "Channel EQ#2" (slot 7), slot 7, and the Pultec
- **THEN** each write changes only the requested instance and the following read-back of that slot equals the requested value exactly

### Requirement: Held Mixer drag is the primary reorder_plugin route
advanced.reorder_plugin SHALL reorder Audio FX plugins with a held left-button drag on the Mixer channel strip, and SHALL verify the result from a fresh plugin listing.

#### Scenario: Move a plugin up or down to a middle slot
- **WHEN** reorder_plugin is called with from_slot and to_slot on a track whose occupied Audio FX slots are contiguous
- **THEN** the held Mixer drag places the plugin at to_slot, the other plugins keep their relative order, and the fresh listing matches that order

#### Scenario: Move a plugin to the last slot
- **WHEN** reorder_plugin moves a plugin downward to the last occupied slot
- **THEN** adjacent held drags move it one slot at a time to the end without leaving an empty source slot

### Requirement: Hidden Insert Names Are Unknown
When an insert's name cannot be read, the system SHALL treat it as unknown rather than absent, and SHALL NOT insert a plugin until the names are readable.

#### Scenario: Mixer pane is too short
- **WHEN** inserts are described only as "audio plug-in" and the caller asks for a plugin that may already be there
- **THEN** the system makes the names readable or refuses, and adds no duplicate

### Requirement: Plugin Removal Never Acts on Another Channel
`remove_plugin` SHALL confirm that the addressed channel is the requested track immediately before writing, and MUST fail without writing if it is not.

#### Scenario: Fallback finds a different channel
- **WHEN** the Accessibility route fails and the fallback's current channel is not the requested track
- **THEN** the system returns an error and no channel changes

### Requirement: Plugin Parameters Are Not Swept During Playback
The system SHALL stop playback before a parameter write that steps through intermediate values.

#### Scenario: User presses play during an EQ change
- **WHEN** Logic is playing and the caller sets an EQ gain by displayed value
- **THEN** the system stops playback before it moves the control and reports that it did

### Requirement: Stock Plugin Names Match Exactly First
`insert_plugin` SHALL prefer an exact stock plugin name over a partial match from another vendor.

#### Scenario: Insert Limiter
- **WHEN** the caller inserts "Limiter" and a third-party plugin's name also contains "Limiter"
- **THEN** the system inserts Logic's own Limiter
