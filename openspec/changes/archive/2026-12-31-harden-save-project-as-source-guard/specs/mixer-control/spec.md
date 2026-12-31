## ADDED Requirements

### Requirement: Source Project Integrity Guard on Save As
save_project_as and save_copy_as SHALL snapshot the open source project's ProjectData files before saving and SHALL fail verification if any source ProjectData file changes size or mtime.

#### Scenario: Saving a project under a new path
- **WHEN** save_project_as saves an open project to a new destination path
- **THEN** the destination .logicx exists, Logic switches to the destination, and the source project's ProjectData files are verified unchanged
