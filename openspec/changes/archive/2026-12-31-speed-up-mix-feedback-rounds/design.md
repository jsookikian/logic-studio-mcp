# Design

## Profile (quick-sample log, 193 calls, 1124 s of tool time)
- bounce_section: 51 calls, 750 s, about 14.7 s average for a 10-bar sample (6.0 s for 2 bars). Largest share.
- set_plugin_param: 34 calls, 274 s, 8.1 s average. Numeric-slot calls on Logic plugins took 1.9-9.3 s; name-addressed UAD calls took 18-19 s; later Channel EQ calls through set_plugin_param took about 10 s.
- set_channel_eq_band: 9 calls, 35 s, 3.9 s average.
- toggle_plugin_bypass: 6 calls, 24 s, 3.9 s average.
- insert_plugin: 3 calls, 20 s.
- save_project: 23 calls, 12 s, 0.5 s average.
- inspect_session: 61 calls, 6 s, 0.1 s average.

## Findings from live profiling (before changes)
- set_plugin_param on Keys Channel EQ: 12.10 s cold, 7.37 s warm. The plugin window was opened about twice per call (about 2.9 s each). The postcondition ran after the tool closed the window it opened, so it reopened the window through get_plugin_params (about 2.9 s).
- Name lookup on strips whose Mixer labels are generic "audio plug-in" (Bass) opened each slot's plugin window to read its name: get_plugin_params Bass "UAD Pultec" 12.17 s, versus 1.35 s by slot 4. set_plugin_param by name 24.91 s, versus 2.87 s by slot.
- bounce_section 10 bars (136-146): 17.3, 17.0, 18.2, 18.4 s. During rendering, AX checks of the progress dialog took about 0.7-1.1 s each, and locale detection from the menu bar took about 2-3 s when its 10 s cache expired.
- save_project (0.5 s) and inspect_session (0.1 s) are not significant.

## Decisions
- Keep plugin windows open between plugin reads and writes (keep_plugin_windows on get_plugin_params and set_plugin_param), so the next call on the same plugin reuses the open window and the postcondition reads the still-open window (postcondition about 0.3 s instead of about 2.9 s).
- Resolve generic Mixer labels from TouchOSC insert names (about 2.5 s) instead of opening each slot window (about 1 s per slot). An open plugin window makes TouchOSC fail to prove the selected track, and the failed attempt costs about 4.5 s, so plugin windows are closed before the TouchOSC lookup.
- Cache TouchOSC insert names per track for 120 s, keyed by the slot and bypass signature, and clear the cache on insert_plugin and remove_plugin. Without the cache, a repeated read of the same open plugin looked up names twice (7.0 s).
- Correctness fix found while testing window reuse: _match_open_plugin_window fell back to "the only open window on this track" even when its plugin differed, so get_plugin_params Bass "Channel EQ#3" returned the open UAD Pultec window. The fallback was removed; a window is reused only when its plugin name matches.
- Locale cache TTL raised from 10 s to 600 s.
- bounce_section waits for the output file first, then confirms the save panel and progress dialog closed, instead of polling AX dialogs while Logic renders.
- Not changed: solver probe cost inside set_plugin_param, and the TouchOSC track selection and walk-back (about 2.5 s) on a cold name lookup.

## Measured after changes
- Keys set_plugin_param: 6.29 s (+0.5 dB), 3.48 s and 2.42 s (back to 0.0 dB), versus 12.10 s cold and 7.37 s warm before.
- Bass set_plugin_param by name "UAD Pultec" (no value change): 4.4 s with another plugin window open, 0.57-1.17 s when the Pultec window was already open, versus 24.91 s before. An intermediate version took 19 s because the kept-open window broke the TouchOSC lookup.
- Bass get_plugin_params by name: 3.99 s cold, 0.32-0.44 s repeated, versus 12.17 s before.
- bounce_section 10 bars: 15.31, 15.21, 15.14 s, versus 17.0-18.4 s before (about 2.5 s saved). 2-bar bounce: 6.02 s, unchanged.
