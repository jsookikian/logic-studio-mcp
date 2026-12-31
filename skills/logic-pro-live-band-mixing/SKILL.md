---
name: Logic Pro Live-Band Mixing
description: Use when mixing, critiquing, automating, or batch-bouncing live band rehearsals in Logic Pro 11.2.2 using ~/logic-studio-mcp with real mix-engineer ears.
---
# Logic Pro Live-Band Mixing (Logic Pro 11.2.2 + `logic-studio-mcp`)

This skill is the single source for mixing preferences and approach. Rules for how `logic-studio-mcp` controls Logic and how it is developed (safety, control routes, verification, tool usage, Logic quirks) live only in `AGENTS.md` in the repo. Read that file in the checkout you're working in before driving Logic, and don't copy its rules here.

Per-instrument thinking lives in these skills; load the ones that apply: Mix Drums (Live Band), Mix Bass (Live Band), Mix Guitars (Live Band), Mix Lead Vocals (Live Band), Mix Vocal Harmonies (Live Band), Mix Keys (Live Band). They describe ideas and decisions, not presets.

## How a pro works
Work like an experienced mix engineer, not a preset loader. Listen, decide what each source needs and why, choose tools for their character, and set them by ear and by watching meters (gain reduction, level into tape). Typical ranges are only a sense of scale. The mix has to **actually sound good**; correct-looking settings or hitting numbers is not enough. The user's ears decide: send short samples, and say plainly when a judgment rests only on measurements.

## Preferences
- **Hi-fi approach:** aim for the ultra hi-fi approach heard on Steely Dan's Aja (the approach, not a literal reference match): clarity, depth, natural dynamics, nothing harsh or smeared. Include tape in that sound with the UAD Ampex and Studer, and say so if tape is dropped.
- **Fresh session:** to mix a tune, move its audio into a fresh session and mix from there.
- **Delivery:** about -14 to -15 LUFS, about -1 dBTP on every delivered file (including lossy copies), 0 clips, and the whole song through the end of its last sound and reverb tail.
- **Owls By Day:** a reusable template with drums in a Summing Track Stack and a vocal bus/stack for Main, Drum and Bass Vocals. Template processing is a starting point to question, not a decision already made.
- **Track colors and icons:** calm, matched to each instrument and its group. Never red. Keep existing coloring when it's already nice.
- **UAD DSP:** use what a polished mix needs; keep DSP use under about 80%. A real UAD plate (EMT 140) is fine when the DSP is available.

## Rules for every live-band mix
- **Audit first.** Check every track for missing audio, clipping, bleed and noise, and paired mics for polarity and timing. Name the song's sections with musical terms (Intro, Verse, Chorus, Bridge, Interlude, Jam, Solo, Outro) and mark them. Tell the user right away about missing or damaged sources.
- **Fix problems at the source.** Repair or augment clipped or damaged audio before compensating with EQ or compression; prefer augmenting to replacing when the live performance matters.
- **Plan from the brief.** Translate the artist's goal into a short plan: tonal balance, dynamics, depth, width, and each instrument's role.
- **Static balance before processing.** Faders and pans first. In a live room, the overheads and room mics are the drum foundation.
- **One purpose per processor.** Every active plugin has a reason you could state. Remove or deliberately reset inherited template processing that has none. Write down why any track is muted.
- **Judge whole channels.** Don't boost and cut the same range, or stack compressors, without a specific reason. Watch for top-end boosts piling up across tracks and the mix bus.
- **Look at your own earlier moves first.** When the user names a problem (mud, harshness, weak drums), check whether a previous decision caused it, and undo or reduce it before adding something new.
- **Diagnose before reaching for tone.** Translate a vague note into its likely cause first. "Needs definition" on a busy part usually means tightness (less low bloom, attack-friendly compression), not more treble or an amp sim. If the user says a direction isn't the fix, drop that whole direction and undo its moves.
- **Boost only what exists.** Check the source's content before EQ boosts; when a boost measures as no change, stop stacking and change approach rather than going bigger.
- **Trust no plugin until it changes the render.** Confirm any newly inserted plugin with an on/off bounce. Demo or unauthorized plugins (e.g. UAD) can pass audio untouched; check the plugin's own GUI for a demo or disabled banner, then use a native substitute.
- **One change at a time, level-matched.** Don't combine moves that can cancel each other, and never send a change without confirming it actually changed the sound.
- **Revert fast.** When the user prefers the previous version, restore it exactly and move on; don't defend the change.
- **Gain staging.** Set compressors by observed gain reduction and tape by the level going into it. Fix track levels before the inserts, not only with faders afterward.
- **Bleed is part of the arrangement.** Tame it with region level between phrases; go easy on heavy compression, bright boosts and reverb on open mics.
- **Shared, filtered effect returns** instead of insert reverbs. Confirm a requested effect really exists (ChromaVerb has no plate type; use a real plate when possible) and that its send and return are audible.
- **Measurements are a guide.** Use them to find candidates and verify, compared against level-matched references and several sections; one spectral number is never a verdict.
- **Mix bus:** gentle unifying processing, then one final limiter whose ceiling is predictable. Leave the Master fader alone (see AGENTS.md).
- **Keep the song alive.** Preserve dynamics between sections with rides on vocals, solos and bleed; verify any automation on the rendered audio.
- **Cap rabbit holes.** If a plugin or tool problem takes more than a few minutes, tell the user, pick a working substitute, and investigate later.
- **Be honest.** Tell the user whenever a requested element is left out, substituted, or not yet verified.

## Standard Workflow
1. **Map:** run `get_open_project`, then `track_mapping`. Confirm which take or tune the user means (often the last take). If unsure, send 2–3 s preview clips from spots with real signal.
2. **Move:** bring the chosen take's audio into a fresh session.
3. **Audit:** run the session audio audit (`audit_session_audio`), write section markers, fix what can be fixed at the source, and report what can't.
4. **Plan and balance:** a short written plan, then a static balance.
5. **Process with purpose:** per-instrument skills, shared returns, mix bus last. Record why each move was made.
6. **Sample loop:** iterate with the Quick Mix Sample loop on the most relevant section until the user approves.
7. **Review:** for a significant mix, write out the chain with the reason for each decision and have an independent reviewer critique it before calling it done.
8. **Deliver:** offline full bounce (Normalize Off) through the end of the last audio plus the tail, confirm the ending fades to silence, then a high-bitrate compressed copy. Upload only where the user asked. Park the playhead and close plugin windows.
