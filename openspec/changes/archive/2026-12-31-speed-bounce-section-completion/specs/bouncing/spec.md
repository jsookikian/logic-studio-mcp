## ADDED Requirements

### Requirement: WAV Bounce Completion Is Detected From the File Header
bounce_section SHALL treat a .wav bounce as complete only when the file size equals the RIFF chunk size + 8 and the file extends past the end of the data chunk, and SHALL NOT rely on a short stable-size interval that can fire during Logic's initial header pause. When that header check proves completion, bounce_section SHALL NOT wait on Accessibility dialog queries before moving the finished file.

#### Scenario: 10-bar WAV quick sample
- **WHEN** bounce_section bounces bars 136-146 to a .wav
- **THEN** the returned file has the same format, duration, and trailing metadata chunks as before, and the call does not spend the post-render Accessibility confirmation time

#### Scenario: Include Audio Tail
- **WHEN** bounce_section bounces with include_audio_tail=true
- **THEN** the completion check waits until the tail and trailing metadata are written, and the bounced duration still includes the tail
