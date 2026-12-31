# Design
- Zero keyboard shortcuts, zero mouse clicks: pure AX menu (Window > Open Event List), AXPress on Leave Folder, AXSelectedRows[0] cell 2 (Position) / cell 5 (Length) Segment 0..3 AXSliders, stepped via global_tracks._set_slider_number with row-refetch so table re-sorting never invalidates the slider handle.
- Always closes the Event List window in a finally block.
