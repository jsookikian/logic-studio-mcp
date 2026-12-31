# Design

## Context

See proposal.md. The baseline classifier labels each bar mainly by overall level and vocal presence. Logic's Marker List text editor follows the playhead, not only the selected marker row, so writing after selecting a row can edit a different marker.

## Goals / Non-Goals

**Goals:** Use names a musician would use when asking for a section; make every marker rename affect exactly one marker; detect meaningful differences between previews while ignoring normal variation between repeated renders.

**Non-Goals:** Automatically applying mix changes based on the measurement; scoring mixes with machine learning; renaming markers that the user created intentionally.

## Decisions

### 1. Use a standard section vocabulary

Use Intro, Verse N, Chorus N, Bridge, Interlude, Jam, Solo, and Outro. Number repeated sections such as verses and choruses, and leave a section unnumbered when it occurs only once at the start or end, such as Intro and Outro. Distinguish sections using vocal intensity, band energy, repetition, and whether a single instrument leads. Live performances often contain jams and interludes that are neither solos nor quiet breaks.

**Alternative rejected:** Keeping the existing Intro, Verse, Chorus, Solo, Break, and Outro labels, which are all numbered and classify most instrumental passages as solos.

### 2. Address markers by timeline position and confirm the editor before writing

Move the playhead to the requested marker, select the marker row at that position, and confirm that the editor shows that marker's current name before writing. Afterwards, read all markers and compare them by position. If any other marker changed, report failure.

**Alternative rejected:** Continuing to select by row index and retrying after mismatches. Retries can spread incorrect names to other markers.

### 3. Repair existing markers explicitly

After the rename fix is verified, compare existing section markers with the intended section map, correct only the incorrect ones, read them back, and save with confirmation. Record the markers before repairing so they can be restored.

**Alternative rejected:** Deleting all markers and recreating them. That would lose any intentional marker and changes more of the project than necessary.

### 4. Compare the residual between aligned previews

Align the two preview files, subtract one from the other, and measure the residual energy relative to the signal, overall and across short time windows and narrower frequency bands. Calibrate the threshold against repeated renders with no change and against previews containing known audible changes. Reuse previews that were already rendered. The exact calibrated thresholds will be recorded here when calibration is complete.

**Alternative rejected:** Raising or lowering the existing 0.75 dB threshold on the six broad bands. A broad band still hides narrow, stereo, phase, or time-varying changes, and the threshold is not tied to the difference between identical renders.

## Risks / Trade-offs

- Non-deterministic processing such as tape or modulation can create a residual even without a mix change. → Include repeated unchanged renders in calibration.
- Section classification remains an estimate. → Preserve existing user markers and allow manual correction.
- Repairing markers changes the user's project. → Back up or record the previous markers, verify by read-back, and save only with confirmation.

## Open Questions

- What numerical thresholds result from calibrating the residual-signal check?
