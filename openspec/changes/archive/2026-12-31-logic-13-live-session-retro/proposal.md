# Proposal: Fix What a First Real Session on Logic Pro 13 Exposed (Retro)

## Why
The server was used for the first time on another person's studio Mac: Logic Pro 13.0.1 (Creator Studio edition, bundle ID `com.apple.mobilelogic`), macOS 27.2, a 19-track, two-take live recording. The session went from an empty project to a mixed, bounced song with a drum bus, parallel return, shared reverbs and pitch correction. It worked, but only after local patches, and the first hour went mostly to setup and import.

This change records what happened and proposes the fixes. Nothing here is implemented yet.

### What worked
- `set_plugin_param`: 479 of 580 calls were confirmed exactly, median 1.5 s. Many of the rest were values Logic cannot represent, such as 3.0:1 reading back as 2.9:1.
- `rename_track` 19 of 19, `save_project` 11 of 11, `create_aux_track` 4 of 4.
- `set_project_sample_rate` caught a 44.1 kHz default before 48 kHz audio was imported.
- `detect_tunes` found the same song boundaries on bass and guitar independently.
- Plugin settings read-back made it possible to check a whole mix against its plan.

### What failed
Counts come from the server log for this one session, so they include retries.

| Area | Result | Cause |
| --- | --- | --- |
| Finding Logic | No tool worked at first | `com.apple.logic10` and "Logic Pro" are hard-coded in about 15 files |
| `import_audio_file` | 0 of 12 verified; the user imported by hand | The open panel has no filename field, and the Open button was never found |
| Track selection | `rename_track` hung | Logic 13 ignores `AXSelectedChildren`, and `_select_headers` and `_ensure_selected` call each other without a limit |
| `bounce_section` | 19 of 20 reported failed, though most files were written | Logic saved to its last-used folder, not `output_path` |
| `insert_plugin` | 7 duplicate plugins on 3 tracks | A short Mixer pane hides insert names, so slots read as "audio plug-in" |
| `insert_plugin` "Limiter" | Inserted a third-party limiter instead of the stock one | Partial name match across vendors |
| `remove_plugin` | A plugin appeared on a different track right afterwards | Most likely the MCU fallback acted on the wrong channel after the AX route failed |
| Modal dialogs | 52 calls refused as `blocking_dialog` with an empty title | The dialog text and the app that owns it are not reported |
| `rename_marker` | 0 of 2 | The Marker List text editor was not found |
| `track_mapping` | Returned `stem_count: 0` with no error | The file index expects a different take naming |

### Not explained
One track was found soloed at least twice. It also had its compressor replaced by another plugin and its automation set to Latch. No tool call in the log did this, and the user confirmed nobody edited it by hand. The MCU daemon is the main suspect but this is not proven. One test bounce contained only that track before the solo was noticed.

### Safety
- Plugin parameters were changed while Logic was playing. The solver sweeps values, and channel meters reached +21 dB. A sweep of EQ gain is the likely cause, not a confirmed one.
- A third-party plugin made macOS ask to lower Logic's security settings. An agent must never accept that.

## What Changes
- Resolve the Logic app (bundle ID, process and menu names) in one place, and support both editions.
- Make track selection, transport display lookup and bounce time fields work on Logic 13.
- Import through the Go to Folder sheet, find the accept button in a fresh copy of the panel, and add a multi-file import.
- Refuse inserts when insert names are hidden, and match stock plugins before third-party ones.
- Remove the wrong-channel risk from the `remove_plugin` fallback.
- Report where a bounce was really saved, and check for solos first.
- Stop playback before sweeping plugin parameters.
- Report the text and owner of blocking dialogs, and never accept a security downgrade.

## Rejected Alternatives
- **Replacing the bundle ID everywhere.** This was the local workaround. It breaks Logic 11, so it should not be merged.
- **Longer timeouts for `bounce_section`.** The file was in another folder, so waiting longer would not have found it.
- **Retrying imports until one works.** This is what happened, and it cost the user more time than a drag and drop.

## Out of Scope
Mixing taste. That stays in the mixing skills.
