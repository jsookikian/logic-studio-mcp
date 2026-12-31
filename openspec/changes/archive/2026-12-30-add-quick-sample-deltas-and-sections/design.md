# Design

> Retrospective record: this change documents work completed before OpenSpec was adopted. Reasons are reconstructed from the commits, code comments, and project retrospective; rejected alternatives describe options not taken.

## Context

Commit `cc858ab` added section resolution and documented the local helper. The helper lives outside the repository in `~/lsm-quick` and already applied changes and bounced one short sample in a single process.

## Decisions

### 1. Resolve section names from in-song markers first, then from the audio estimate only if there are no markers.

Markers reflect what is actually in the project. Exact matches win over partial matches so that a numbered section can still be selected precisely.

**Alternative rejected:** Always re-estimating sections from audio, which could disagree with markers the user corrected.

### 2. Compare only with the previous preview of the same bar range.

Different passages have different spectral content, so comparing them would not show the effect of the mix change. An index records each sample's range, with the call log as a fallback.

**Alternative rejected:** Comparing with the most recent preview regardless of range.

### 3. Measure six broad bands and warn when no band moves by 0.75 dB.

A combined set of edits once cancelled out, leaving every band nearly unchanged. Reusing the preview just rendered adds no extra bounce. Full measurements are printed so the caller can judge the direction of the change.

**Alternative rejected:** Rendering an additional verification bounce, or using machine-learning scoring, which was declined.

## Risks / Trade-offs

- Broad bands hide narrow EQ changes and changes in stereo image or dynamics. → The open change `improve-sections-markers-and-change-detection` replaces this with a calibrated residual-signal check.
- The helper lives outside version control. → It is documented in `AGENTS.md` and this spec.
