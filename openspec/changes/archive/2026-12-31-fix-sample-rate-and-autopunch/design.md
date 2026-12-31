# Design
- Direct AXPopUpButton -> AXMenu child selection avoids app-wide AX tree walks and completes sample-rate switches in ~2s.
- Scanning Control Bar's direct children for AXPopover/AXSheet locates Customize Control Bar and Display without keyboard shortcuts or mouse clicks.
