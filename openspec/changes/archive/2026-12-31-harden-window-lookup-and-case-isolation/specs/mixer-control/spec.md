## ADDED Requirements

### Requirement: Resilient Main Window Lookup
`ensure_tracks_window_main` SHALL retry transiently empty `AXWindows` queries and fall back to `AXMainWindow` or `AXFocusedWindow` before raising `Logic Pro main window not found`.

#### Scenario: Transient AXWindows miss while Logic is busy
- **WHEN** `ensure_tracks_window_main` is called immediately after a UI state change and the first `AXWindows` read returns empty
- **THEN** it retries with short backoff and returns the Tracks window instead of raising `RuntimeError`

### Requirement: Between-Case Verifier State Isolation
The live verifier runner SHALL close leftover menus, sheets, and stray non-Tracks windows after any failed case as well as before each case so failures do not cascade.

#### Scenario: Failing case leaves stray UI behind
- **WHEN** a verification case fails without timing out
- **THEN** the runner runs scratch-safe UI recovery before starting the next case
