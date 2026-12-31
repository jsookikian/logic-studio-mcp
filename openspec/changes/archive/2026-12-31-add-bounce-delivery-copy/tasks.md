# Tasks

- [x] Add `create_delivery_m4a` and `delivery_copy` option (`False`, `True`/`"always"`, `"auto"`) to `bounce_section` in `bounce.py` and `server.py`
- [x] Live-verify `bounce_section(..., delivery_copy=True)` on `_lsm_verify_scratch.logicx` and confirm both WAV and 320 kbps AAC `.m4a` exist and decode cleanly via `afinfo`
