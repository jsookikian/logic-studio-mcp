# Proposal: Add a pre-mix session audio audit with section markers

## Why

In an earlier mix, clipped source audio, a track with no recording, misaligned paired microphones, and missing section markers were discovered only after mixing had started. A pre-mix audit finds these problems before processing decisions are made.

## What Changes

- Add the `audit_session_audio` MCP tool and a local command-line wrapper for analyzing recorded audio.
- Report missing and silent tracks, clipped files, and paired-microphone timing and polarity.
- Produce a section map from existing markers or from the audio, with optional creation of section markers.
- Recommend the end bar for a full bounce.

## Capabilities

### New Capabilities
- `session-audio-audit`: Audits a session's recorded audio before mixing to find missing, silent, clipped, or misaligned sources, and identifies the song's sections and ending.

### Modified Capabilities
None.

## Impact

Commit `cc858ab`, implementing `src/logic_studio_mcp/audio_audit.py`. Rendering a full mix takes several minutes, whereas source files can be read directly from disk.
