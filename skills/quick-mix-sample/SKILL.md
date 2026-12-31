---
name: Quick Mix Sample
description: Use when the user gives feedback on a Logic Pro mix or asks for a quick sample bounce, to make the change and return a short clip fast.
---
# Quick Mix Sample

A fast feedback loop for mixing in Logic Pro. The goal is to get a short clip back to the user within a minute or two. Their ears decide; don't substitute analysis.

Mixing taste lives in the logic-pro-live-band-mixing skill. Tool and safety rules live in `AGENTS.md` in the `logic-studio-mcp` checkout.

## Loop
1. **Pick one section.** Use about 15–20 seconds where the thing being discussed is clearly playing (for example a chorus for the full mix, a fill for toms). Reuse the same bars on every round unless the user points somewhere else or asks for another section. If the project has no section markers, use the audit's section map.
2. **Make only the requested change.** Turn the note into one to three direct moves. Before choosing values, read the current setting so you don't stack on a boost (a "muddy bass" may just be a low-mid boost to undo). If the note is vague ("more", "less", "a teeny bit"), scale the move to the words: clearly audible for "more", about 1–1.5 dB for "a bit". Don't re-audit the session, add solo or diagnostic bounces, or start extra mixing passes.
3. **Apply and bounce in one command.** On the studio Mac run:
   `~/logic-studio-mcp/.venv/bin/python ~/logic-studio-mcp/scripts/mix/quick_sample.py '<json>'`
   Example: `{"project":"Song.logicx","start":76,"end":86,"name":"drums2","calls":[["set_fader_db",{"channel":1,"track_name":"Bass","db":-7}]]}`
   It checks the open project and for stray solos, applies the calls, saves, bounces, rejects silence, and prints the path of an `.m4a`. It stops at the first failed call. It uses the `src` of the checkout it lives in; set `LSM_SRC` to use another checkout. Samples and the log go to `~/lsm-quick/`. Run simple changes directly instead of handing them off.
4. **Check the change is audible.** If the helper warns that no band moved much compared with the previous sample of those bars, find out why (moves cancelling, wrong track, bypassed plugin) and fix it before sending.
5. **Send the clip** with one sentence saying what changed. Skip measurements and reports.
6. **Wait for feedback**, then repeat.

## Full bounce after approval
When the user approves, bounce the whole song with `~/logic-studio-mcp/scripts/mix/full_bounce.py`, which finds the true end of the audio, includes the reverb tail, and checks that the ending fades to silence. Then deliver where they asked. When replacing an earlier version on a shared drive, move the old versions to trash rather than deleting them permanently.

## Guardrails
- Back up the project once at the start of a feedback session, not on every round.
- Remember the current value of each control you touch so the next round and any undo are immediate.
- If a tool fails, say so right away instead of disappearing into debugging. If it can't be fixed in a minute, hand the fix off and tell the user.
- Bounce the full song only after the user approves the sample.
