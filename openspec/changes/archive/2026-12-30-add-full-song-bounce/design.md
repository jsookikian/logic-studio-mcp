# Design

> Retrospective record: this change documents work completed before OpenSpec was adopted. Reasons are reconstructed from the commits, code comments, and project retrospective; rejected alternatives describe options not taken.

## Context

Commit `cc858ab` documented the helper. The helper itself lives outside the repository in the local `~/lsm-quick` directory and calls the repository's audit and bounce tools. `bounce_section` uses an exclusive end bar.

## Decisions

### 1. Derive the end from the last audio plus a 4-second tail, respecting later in-song markers.

The source audio identifies where the performance ends, and the tail leaves room for effect decay. An explicit end remains available as an override.

**Alternative rejected:** Asking the caller to enter the end bar each time, or bouncing a fixed duration. Manual ranges previously cut off the ending.

### 2. Check the last 2 seconds of the bounce already made and re-render only if needed.

This reuses the rendered file. A single extension of at least 2 bars or 4 seconds catches long effect tails without looping indefinitely.

**Alternative rejected:** Always rendering a long fixed tail, or re-rendering repeatedly until silent.

### 3. Render with normalization Off and convert to AAC with `afconvert`.

Keeping normalization off preserves the mix's levels. macOS includes `afconvert`, while ffmpeg is not installed on the studio computer. The smaller M4A is suitable for sharing and the WAV remains the full-quality file.

**Alternative rejected:** Uploading only the WAV, which exceeded the upload limit, or installing an additional audio converter.

### 4. Refuse a mismatched project or soloed tracks, and leave uploading to a separate step.

These checks prevent delivering the wrong project or an incomplete mix. Delivery and sharing remain an explicit action by the caller.

**Alternative rejected:** Automatically uploading every bounce.

## Risks / Trade-offs

- Reusing an output name deletes the existing WAV of that name. → Use a new name for each version.
- The helper is local and outside version control. → Its behavior is documented in `AGENTS.md` and this spec; moving it into the MCP would make it portable.
- One extension may not be enough for a very long tail. → The helper warns and reports `tail_silent: false`.
