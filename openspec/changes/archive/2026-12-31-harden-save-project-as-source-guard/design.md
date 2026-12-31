# Design
- Capture _project_data_stamp(source_path) -> list[(relpath, size, mtime_ns)] for all ProjectData files under source_path/Alternatives before invoking File > Save As... / Save a Copy As..., and verify equality afterward.
- In package_fingerprint, skip paths containing "Autosave" or ending in ".nosync".
