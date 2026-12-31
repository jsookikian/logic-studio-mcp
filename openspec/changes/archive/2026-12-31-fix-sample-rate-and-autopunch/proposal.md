# Proposal: Fix set_project_sample_rate Timeout and set_autopunch Control Bar Popover Lookup

## Why
1. set_project_sample_rate timed out at 40s inside popup_menu.py's app-wide AX walk even though the Sample Rate AXPopUpButton exposes its AXMenu as a direct AXChildren child in ~0.3s.
2. set_autopunch failed with "Customize Control Bar and Display window did not appear" because Logic 11.2.2 attaches the Customize Control Bar AXPopover as a child of the Control Bar AXGroup rather than a direct child of the Tracks AXWindow, and its verifier case still had timeout_s=15.0.

## What Changes
- project_files.py: in set_project_sample_rate, short-circuit if already at target rate, and open the Sample Rate AXPopUpButton directly to read/press its direct AXMenu child before falling back to pm.select_popup_path.
- control_bar_customize.py: include AXPopover/AXSheet children of the Control Bar AXGroup in _panels(b).
- verify/cases_global_auto.py: raise set_autopunch timeout_s from 15.0 to 35.0.
