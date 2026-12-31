# Design
- Read-only optimization: _desc_control is used only for reading AXValueDescription; AXValue writes remain on _control (the outer slider), which was verified to update the inner slider and its description.
- If the description slider is missing or stale, fall back to the previous full-table reparse.
