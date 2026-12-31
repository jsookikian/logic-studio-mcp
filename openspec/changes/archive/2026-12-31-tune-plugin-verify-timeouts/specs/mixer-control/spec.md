## ADDED Requirements

### Requirement: Realistic Live-Verify Timeouts for Plugin Removal and Neural Plugin Insertion
The verification harness SHALL allocate timeout_s >= 45s for remove_plugin (which includes setup insertion and removal) and timeout_s >= 120s for insert_chromaglow (which loads and removes Logic Pro's ChromaGlow plugin).

#### Scenario: Running remove_plugin and insert_chromaglow live verification
- **WHEN** remove_plugin and insert_chromaglow are executed via logic_studio_mcp.verify
- **THEN** both cases complete insertion, verification, and cleanup within their configured timeouts
