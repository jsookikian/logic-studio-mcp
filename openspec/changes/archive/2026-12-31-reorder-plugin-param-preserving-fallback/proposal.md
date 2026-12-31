# Proposal: Param-Preserving Remove-and-Reinsert Fallback for reorder_plugin

## Why
In Logic Pro 11.2.2, Audio FX insert slots expose no AX reorder actions (only bypass, open, list) and ignore synthetic Quartz CGEvent drags across all tested variants (center/edge drags, modifier keys, HID event source, Inspector strip, and standalone Mixer moved onto the primary display). As a result, reorder_plugin always left plugin order unchanged.

## What Changes
- Keep a single fast Quartz drag attempt in advanced.reorder_plugin, and when plugin order is unchanged, fall back to a param-preserving remove-and-reinsert sequence:
  1. Snapshot bypass state and all readable plugin parameters (via plugins.get_plugin_params) for every slot in the affected suffix [min(from_slot, to_slot)..N].
  2. Remove the affected suffix slots bottom-to-top via plugins.remove_plugin.
  3. Re-insert the plugins in the target order via plugins.insert_plugin.
  4. Restore any saved parameter values that differ from freshly inserted defaults (verifying read-back) and restore bypass state.
  5. Verify the resulting plugin order matches target_order exactly.
- Raise reorder_plugin verify case timeout_s to 90.0s in cases_regions_plugins.py.
- Document tradeoffs: re-insertion briefly interrupts audio on that track, resets any non-AX-exposed internal plugin state (e.g. custom IRs or sidechain routing not exposed via Controls view), and is slower than native drag (~20-45s) — safe for offline/stopped mixing workflows.
