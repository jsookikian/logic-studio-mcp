# Design

## Findings on Logic Pro 13.0.1
These were observed live, except where marked.

- **App identity:** bundle ID `com.apple.mobilelogic`, process and app name "Logic Pro Creator Studio". The app menu title is still "Logic Pro".
- **Control bar:** now an `AXToolbar`. The display group is named "Transport Display", not "Control Bar".
- **Track headers:** writing `AXSelectedChildren` returns success and changes nothing. `AXSelected` is readable but not settable. A mouse click on the empty part of the header selects the track, and Command-click should extend the selection (not tested).
- **Bounce dialog:** the End time group can have five sliders, where 11.2.2 has four. The first four keep their meaning.
- **Open panel:** the file browser contains hundreds of AX nodes, so a walk with a node limit ends before it reaches the Open button. Command-Shift-G opens a sheet with a text field whose `AXValue` can be set. The Open button is enabled only once the file is really selected; it sometimes stayed disabled with "No audio file selected".
- **Mixer inserts:** when the Mixer pane is short, every insert is described as "audio plug-in". Dragging the pane taller brings the names back.
- **Plugin windows:** the view control is an `AXMenuButton`. A window opened in Editor view exposes no parameters until it is switched to Controls.
- **Send knobs:** `AXIncrement` moves in large steps (about 10 to 20 dB) and an `AXValue` write moves about 1 dB. The two together reach most values in a few calls. `add_track_send` took a median of 18 s.
- **Project assets:** "Copy audio files into project" was off in a new project.

## Decisions

### One app resolver
A single function returns the running Logic's bundle ID, process name and version. All modules use it. The order is: running app, then installed app, then an override in the local config.

### Selection by click, checked by read-back
Try the Accessibility route first and read `AXSelected`. If nothing changed, click the header. Before clicking, confirm that Logic is frontmost and that the element under the point belongs to Logic, so a click cannot land in another app. This follows the route order in `AGENTS.md`. The two selection helpers must not call each other.

### Unknown is not empty
A slot named "audio plug-in" means the name is unknown. Tools must not treat it as "plugin absent". Make the pane taller, or refuse.

### No blind fallback for destructive actions
A fallback that addresses a different channel is worse than an error. The MCU removal route should confirm the selected channel's name immediately before it writes, or not run.

### Report the real bounce path
Set the folder in the save panel and read it back. If that fails, look for the new file by name in the folder the panel showed.

### Fail early on interactive work
After two failed attempts at the same step, a tool should return manual instructions. In this session a drag and drop took the user minutes, after many failed automated attempts.

## Lessons for agents using the server
- Check the Logic version and edition before promising a workflow.
- Test one track before running a change on all of them.
- Ask the user to stay off the computer, and expect that they may still press play.
- Check for stray solos before every bounce. A quick look at the low end of the result catches a bounce with missing tracks.
- Compare mixes at matched loudness.
- Settings from one song do not carry to a whole night. Lead singers and keys changed between songs, and tracks muted for one song were needed in others.
- When the source files are named as split stereo (`.L` and `.R`), Logic can merge them into a stereo file on each track. Compare the files and mute the duplicate.

## Risks
- The same code must keep working on 11.2.2. Each fix needs a live check on both versions, or a clear note that one was not checked.
- Clicks depend on window layout.
