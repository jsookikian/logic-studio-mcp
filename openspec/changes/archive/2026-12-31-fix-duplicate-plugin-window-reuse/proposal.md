# Proposal: Do Not Reuse an Open Plugin Window When the Plugin Name Is Duplicated on the Track

## Why
Proving the open_plugin fix from 564fd7d on a fresh F Minor bench copy, 12 back-to-back mixed Bass writes did not all land on the requested plugin. Writes and reads addressed to Channel EQ#2 (slot 7), Channel EQ (slot 1), or numeric slots 1 and 7 sometimes read or edited a different Channel EQ instance, while each call still reported verified. Example: set_plugin_param Bass "Channel EQ#2" Peak 1 Gain +1.0 changed slot 1's Peak 1 Gain, and set_plugin_param Bass "Channel EQ" Peak 2 Gain -1.0 changed slot 7.

Cause: Logic keeps one plugin window per track in Single link mode, and an open plugin window identifies its plugin only by name. open_plugin and the get_plugin_params reuse path treated any open window on the track whose plugin name matched as the requested plugin. Bass has Channel EQ in slots 1, 7 and 9, so a window left open on one Channel EQ was reused for a request aimed at another. 564fd7d made this more likely for numeric slots by resolving the generic "audio plug-in" label to the real plugin name before matching open windows.

## What Changes
- New helper _open_window_reuse_is_safe: an already-open window is reused only when the target plugin's resolved name occurs exactly once on the track. Generic labels are resolved through the cached or live TouchOSC insert names; if they cannot be resolved, reuse is not considered safe.
- open_plugin: when a matching open window exists but the name is duplicated, close the plugin windows and open the requested slot fresh, so the press cannot toggle the target closed.
- get_plugin_params: when the matching open window's plugin name is duplicated on the track, do not reuse it; close and reopen the requested slot.
- Plugins whose name is unique on the track keep the existing reuse fast path, including the 564fd7d generic-label handling.

## Rejected Alternatives
- Reverting the open_plugin part of 564fd7d: unnecessary, because the regression is wrong-instance reuse, and the same-slot consecutive case still works with this fix.
- Identifying the instance from the window: the plugin window exposes no slot index.
