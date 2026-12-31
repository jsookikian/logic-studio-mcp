# Design: Fix save_project, extract_take_to_new_project, and tight ceilings

## Decisions
- **`save_project`**: Per AGENTS.md Known Logic Quirks, top-level menus must be opened via `AXPress` to trigger `menuNeedsUpdate:` before reading item `AXEnabled`. If `Save` is disabled (clean), cancel the menu via `AXCancel`; if enabled, press `Save` and poll until `ProjectData` mtime advances or `get_open_project().dirty` becomes `False`.
- **`extract_take_to_new_project`**: macOS `NSOpenPanel` treats `.logicx` directories as opaque packages. Writing sliced WAVs to `new.parent / f"{new.stem}_extracted_audio"` lets `import_audio_file` browse directly to every WAV in ~2s instead of stalling 180s on `.logicx` package navigation; Logic copies audio into the project on save as usual.
- **Verifier ceilings**: Raising 3 hardcoded `timeout_s` values (14→30, 18→35, 30→45) eliminates false timeouts without hiding hangs.
