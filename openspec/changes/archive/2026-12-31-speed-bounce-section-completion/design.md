# Design

## Decision
Use the WAV header as the completion signal. Logic updates the RIFF size when it appends trailing metadata, which is the last write. The file is final when size == RIFF size + 8 and size > end of the data chunk.

## Reasons
- The previous stable-size rule fired during the initial header pause.
- Accessibility dialog checks during rendering are slow and lag behind the file.
- The header rule also holds for Include Audio Tail, verified by a tail bounce that kept its 21.615 s duration.

## Limits
Most of the remaining time is Logic's offline render (about 12.7 s) and Logic opening the Bounce dialog and save panel (about 2.9 s). Those are not overhead we control.
