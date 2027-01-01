# Tasks

## 1. Safety first
- [x] 1.1 Stop playback before any plugin parameter sweep, and refuse if it restarts
- [x] 1.2 Confirm the channel name before the `remove_plugin` MCU fallback writes, or remove the fallback
- [x] 1.3 Report the text, buttons and owning app of a blocking dialog
- [x] 1.4 Never press a button that lowers security settings; cancel and report
- [x] 1.5 Investigate the unexplained solo, Latch and plugin change: log every outgoing MCU message with its target, then try to reproduce with the daemon on and off (logging added; reproduction not attempted)

## 2. Logic 13 support
- [x] 2.1 Add one resolver for bundle ID, process name and version, and remove the hard-coded values
- [x] 2.2 Fix the transport display lookup
- [x] 2.3 Fix track selection and remove the unlimited recursion
- [x] 2.4 Accept five-part bounce time fields
- [x] 2.5 Switch plugin windows to Controls view through the `AXMenuButton`
- [x] 2.6 Fix `rename_marker`
- [x] 2.7 Add Logic 13 results to `docs/TOOL_STATUS.md`

## 3. Import
- [x] 3.1 Select files through Go to Folder and find the accept button in a fresh copy of the panel
- [x] 3.2 Import several files at one position in one step
- [x] 3.3 Warn when "Copy audio files into project" is off
- [x] 3.4 Detect split-stereo names and report duplicate stereo files
- [x] 3.5 Do not choose "Convert File" on a sample rate mismatch without asking

## 4. Inserts and sends
- [x] 4.1 Treat "audio plug-in" as unknown, make the Mixer taller, and refuse if names stay hidden
- [x] 4.2 Prefer exact stock plugin names over partial third-party matches
- [x] 4.3 Make `add_track_send` faster and confirm its result

## 5. Bouncing and analysis
- [x] 5.1 Set and read back the save folder, and return the real path
- [x] 5.2 Report soloed tracks before bouncing
- [x] 5.3 Batch bounce named ranges with a state check before each one
- [x] 5.4 Make `track_mapping` return an error when it matches no files

## 6. Verification
- [ ] 6.1 Check each fix live on Logic 13
- [x] 6.2 Check that Logic 11.2.2 still works
