# Proposal: Give Realistic Case Timeouts to remove_plugin and insert_chromaglow

## Why
- remove_plugin inserts a plugin as setup, removes it via AX menu, and verifies removal (~28s total), exceeding the 25s default case timeout.
- insert_chromaglow loads Logic's ChromaGlow neural saturation plugin and removes it in cleanup (~82s total), exceeding the 25s default case timeout.

## What Changes
- Set timeout_s=45.0 on @case("remove_plugin") in verify/cases_regions_plugins.py.
- Set timeout_s=120.0 on @case("insert_chromaglow") in verify/cases_global_auto.py.
- Live-verify both remove_plugin and insert_chromaglow on _lsm_verify_scratch.logicx.
