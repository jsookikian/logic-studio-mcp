# Design

## Decision
Reuse an open plugin window only if the requested plugin name is unique among the track's inserts. Otherwise close plugin windows and press the requested insert, which opens exactly that instance.

## Reasons
- The window title and plugin label carry the track and plugin name, not the slot.
- Closing first means the subsequent press opens the target rather than toggling an open target closed.
- Uniqueness is computed from resolved insert names, so generic Mixer labels do not hide duplicates.

## Cost
When a plugin name is duplicated, each open costs a close plus open (about 3.6-3.8 s observed for Channel EQ) instead of a raise. Correctness takes priority over that saving.
