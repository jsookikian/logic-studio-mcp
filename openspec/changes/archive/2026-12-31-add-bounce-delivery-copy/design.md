# Design: Compressed AAC delivery copy via afconvert

## Decisions
- Use macOS built-in `/usr/bin/afconvert -f m4af -d aac -b 320000 <src> <dst>` (zero external dependencies; `ffmpeg` is not installed on the studio Mac).
- Keep `delivery_copy=False` as the default so existing callers and quick-sample bounces pay zero extra overhead, while `delivery_copy=True` (or `"auto"` for >100 MiB WAVs) produces the `.m4a` alongside the WAV without overwriting or deleting the WAV.
- Verify the generated `.m4a` exists and is > 1 KB before returning; fail loudly if `afconvert` exits non-zero.
