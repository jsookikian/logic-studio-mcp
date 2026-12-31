# Tasks

## 1. Safety first
- [ ] 1.1 Stop playback before any plugin parameter sweep, and refuse if it restarts
- [ ] 1.2 Confirm the channel name before the `remove_plugin` MCU fallback writes, or remove the fallback
- [ ] 1.3 Report the text, buttons and owning app of a blocking dialog
- [ ] 1.4 Never press a button that lowers security settings; cancel and report
- [ ] 1.5 Investigate the unexplained solo, Latch and plugin change: log every outgoing MCU message with its target, then try to reproduce with the daemon on and off

## 2. Logic 13 support
- [ ] 2.1 Add one resolver for bundle ID, process name and version, and remove the hard-coded values
- [ ] 2.2 Fix the transport display lookup
- [ ] 2.3 Fix track selection and remove the unlimited recursion
- [ ] 2.4 Accept five-part bounce time fields
- [ ] 2.5 Switch plugin windows to Controls view through the `AXMenuButton`
- [ ] 2.6 Fix `rename_marker`
- [ ] 2.7 Add Logic 13 results to `docs/TOOL_STATUS.md`

## 3. Import
- [ ] 3.1 Select files through Go to Folder and find the accept button in a fresh copy of the panel
- [ ] 3.2 Import several files at one position in one step
- [ ] 3.3 Warn when "Copy audio files into project" is off
- [ ] 3.4 Detect split-stereo names and report duplicate stereo files
- [ ] 3.5 Do not choose "Convert File" on a sample rate mismatch without asking

## 4. Inserts and sends
- [ ] 4.1 Treat "audio plug-in" as unknown, make the Mixer taller, and refuse if names stay hidden
- [ ] 4.2 Prefer exact stock plugin names over partial third-party matches
- [ ] 4.3 Make `add_track_send` faster and confirm its result

## 5. Bouncing and analysis
- [ ] 5.1 Set and read back the save folder, and return the real path
- [ ] 5.2 Report soloed tracks before bouncing
- [ ] 5.3 Batch bounce named ranges with a state check before each one
- [ ] 5.4 Make `track_mapping` return an error when it matches no files

## 6. Verification
- [ ] 6.1 Check each fix live on Logic 13
- [ ] 6.2 Check that Logic 11.2.2 still works
