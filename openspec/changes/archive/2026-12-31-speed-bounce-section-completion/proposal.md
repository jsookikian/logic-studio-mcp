# Proposal: Detect WAV Bounce Completion From the File Header

## Why
A 10-bar bounce_section (bars 136-146, 20 s of audio) on the F Minor bench copy took about 17.2-17.5 s inside bounce_section, and about 17.4-17.7 s as a logged tool call. Phase timing:
- Activating Logic: about 0.2 s.
- Opening the Bounce dialog: about 1.9 s, which is Logic opening the dialog.
- Setting options and the Start/End bars: about 0.7 s. Options were already correct and were not rewritten.
- OK to the save panel, filename, and Bounce: about 1.0 s.
- Logic's offline render: about 12.7 s for 20 s of audio (about 1.6x real time; mode is Offline).
- After the file reached its final size: about 0.8-0.9 s.

The file wait returned too early. Logic pauses about 1 s after writing the initial 40 KB header, and the 0.5 s stable-size check treated that pause as completion (observed returning at 40 KB or 324 KB). The following Accessibility checks of the progress dialog then ran while Logic was rendering, where each query takes about 0.6-1.1 s, and they noticed the dialog closing late.

## What Changes
- For .wav output, _wait_for_new_bounce treats the file as complete only when the file size equals the RIFF chunk size + 8 and the file is larger than the end of the data chunk. That is true only after Logic appends its trailing metadata chunks (LGWV, ResU, cue, LIST, bext). It is not true during the initial header pause, and not true while Include Audio Tail extends the data, because the size then differs from the declared RIFF size.
- Poll every 0.05 s instead of 0.2 s.
- When the WAV header proves completion, return without the Accessibility progress-dialog confirmation. The file is already final and has been moved only after that.
- Non-WAV formats and unreadable headers keep the previous stable-size wait and dialog confirmation. Dialog confirmation for those uses CoreGraphics window listing, which stays fast while Logic renders, and falls back to Accessibility if CoreGraphics is unavailable.
- No bounce option that affects sound is changed: mode, normalize, sample rate, bit depth, dither, and Include Audio Tail stay as requested.

## Rejected Alternatives
- Stable size for longer than 1.2 s: safe, but adds more delay after completion than it saves.
- Waiting for the progress dialog to close via CoreGraphics: correct, but Logic closes that dialog about 0.5 s after the file is final, so it saved nothing.
- Changing time-group stepping: Start/End setup is about 0.6 s and already uses 10-bar increments.
