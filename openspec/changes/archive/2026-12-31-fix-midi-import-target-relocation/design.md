# Design
- Uses lane-index diffing so duplicate track names (e.g. multiple "GM Device 1" tracks) are handled unambiguously.
- Uses pure-AX region selection + Edit > Cut + region_ops.paste_regions (zero keyboard shortcuts, zero mouse clicks), leaving other tracks' region counts untouched.
