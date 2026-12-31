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

After the rename fix is verified, rename existing section markers that remain at the correct positions. Where the revised analysis creates different section boundaries, remove only obsolete markers from the original generated set and create markers at the new boundaries. Preserve all unrelated markers, record the markers beforehand, read back afterwards, and save only with confirmation.

**Alternative rejected:** Deleting all markers and recreating them. That would lose intentional markers.

### 4. Compare the residual between aligned previews

Align the two preview files within 100 ms, subtract them, and measure the difference energy relative to the average energy of both signals. Also report six broad-band deltas and the five largest 1/3-octave moves, keeping stereo channels separate. Reuse existing renders.

A level change of at least 0.5 dB overall, 0.75 dB in a broad band, or 1.0 dB in a relevant 1/3-octave band counts as a change. Otherwise, warn below -35 dB residual. Also warn for a residual below -10 dB when at least 65% of core bands have residual changes above -22 dB, median local envelope change is at least 0.2 dB, and broad bands move less than 0.5 dB. Warn in no other case.

Calibration: an audible bass EQ change measured -23.1 dB and did not warn; the first drum-fattening pass measured -15.85 dB with distributed fluctuations and did warn; an unchanged re-bounce measured -39.4 dB and warned. The distributed-fluctuation rule is needed because that drum pass had a larger raw residual than the bass change.

**Alternative rejected:** Using only a single residual threshold. No single threshold separates all of these calibration pairs. Changing only the old broad-band threshold would retain its blind spots.

### 5. Require exact fader read-back

Remove the Inspector's 0.12 dB stopping tolerance and require the displayed value to equal the target. Stop with a failure if the control oscillates across the target.

**Alternative rejected:** Widening tolerances. The repository rules require exact values.

## Risks / Trade-offs

- Non-deterministic processing such as tape or modulation can create a residual even without a mix change. → Include repeated unchanged renders in calibration.
- Section classification remains an estimate. → Preserve existing user markers and allow manual correction.
- Repairing markers changes the user's project. → Back up or record the previous markers, verify by read-back, and save only with confirmation.

