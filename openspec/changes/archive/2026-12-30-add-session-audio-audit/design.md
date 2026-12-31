# Design

> Retrospective record: this change documents work completed before OpenSpec was adopted. Reasons are reconstructed from the commits, code comments, and project retrospective; rejected alternatives describe options not taken.

## Context

Commit `cc858ab`, implementing `src/logic_studio_mcp/audio_audit.py`. Rendering a full mix takes several minutes, whereas source files can be read directly from disk.

## Decisions

### 1. Analyze source files on disk, read in parallel.

Source recordings reveal recording problems without rendering, and are faster to read than a full bounce.

**Alternative rejected:** Bouncing and analyzing every track in Logic. It would tie up Logic and repeat rendering work.

### 2. Keep the audit read-only by default, with alignment recommendations only.

Alignment and polarity are mixing decisions that should be listened to before applying. The only optional write is marker creation, and existing in-song markers are preserved because they may be intentional.

**Alternative rejected:** Automatically correcting delay and polarity during the audit, or regenerating all markers. Either could overwrite intentional edits.

### 3. Measure paired microphones with 40-150 Hz cross-correlation and check 60-second windows.

Low-frequency alignment is where paired drum microphones most strongly reinforce or cancel. The median across windows makes the estimate less sensitive to one unusual passage.

**Alternative rejected:** Using a single broadband measurement or listening alone, which is slower and misses small timing offsets.

### 4. Prefer existing markers and otherwise estimate sections from per-bar vocal and overall levels.

Markers give the caller stable names for passages such as a chorus. A simple per-bar estimate works on recorded instrument groups without adding a model dependency.

**Alternative rejected:** Leaving sections unmarked and finding them manually for every preview, or adding machine-learning section detection.

### 5. Ignore markers beyond the end of the audio.

Stale markers left after the song would distort the section map and extend a full bounce. They are reported rather than deleted.

**Alternative rejected:** Deleting out-of-range markers automatically, which would destroy user data during an audit.

## Risks / Trade-offs

- Audio-estimated labels are rough; the initial classifier uses names such as Break and does not distinguish jams or bridges. → Replaced by the open change `improve-sections-markers-and-change-detection`.
- Marker renaming was unreliable. → The audit retries and verifies every marker; the underlying rename is addressed by the same open change.
- Timing analysis assumes a constant tempo. → Callers can supply tempo and meter.
