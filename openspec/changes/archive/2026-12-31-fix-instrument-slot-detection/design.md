# Design
- Preserve exact matching for "instrument" / "instrument slot*" / "instrument plugin" and explicit instrument_names first.
- Otherwise exclude known non-instrument strip AXGroups (automation, Bus/Send, Input/Output/Stereo Out, EQ, MIDI FX, Audio FX, Setting, Group) and return the candidate with smallest y coordinate (topmost slot on the channel strip).
