## ADDED Requirements

### Requirement: Pure-AX Event List Route for Region Move and Trim
region_ops.move_region and region_ops.trim_region SHALL use Window > Open Event List at the Region level (via Leave Folder) when Region Inspector Position/Length controls are not exposed in Logic Pro 11.2.2, setting exact Bar/Beat/Division/Tick AXSliders with row refetch and closing the Event List window afterward.

#### Scenario: Moving and trimming a region in Logic Pro 11.2.2
- **WHEN** move_region or trim_region is called with confirm=True on a selected region
- **THEN** the region's Position and/or Length is updated via the Event List AXSliders, verified from the region's Tracks-area start_bar/end_bar, and the Event List window is closed
