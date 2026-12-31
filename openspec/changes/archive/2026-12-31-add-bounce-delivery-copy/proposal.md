# Add compressed AAC delivery copy option to bounce_section

## Why
Full-song 24-bit WAV bounces easily exceed the 100 MB file-transfer ceiling, and `ffmpeg` is not installed on the studio Mac. Callers need an opt-in (or automatic >100 MB) way to produce a shareable 320 kbps AAC `.m4a` alongside the full-resolution WAV using macOS's native `afconvert`.

## What Changes
- Add `create_delivery_m4a(wav_path, output_path=None, bitrate=320000)` in `src/logic_studio_mcp/bounce.py` using `/usr/bin/afconvert -f m4af -d aac -b 320000`.
- Add `delivery_copy: bool | str = False` to `bounce_section` (in `bounce.py` and `server.py`): `True` / `"always"` always produces an `.m4a` alongside the WAV; `"auto"` produces it automatically when the WAV exceeds 100 MiB; `False` leaves existing behavior unchanged.
- Always report `exceeds_100mb` on `bounce_section` results and include `delivery_copy` metadata (`path`, `size_bytes`, `format`, `codec`, `bitrate`) when generated.

## Impact
- `src/logic_studio_mcp/bounce.py`
- `src/logic_studio_mcp/server.py`
