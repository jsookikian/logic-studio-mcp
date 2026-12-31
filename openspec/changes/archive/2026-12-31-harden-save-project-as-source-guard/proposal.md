# Proposal: Guard Source Project Integrity in save_project_as

## Why
save_project_as failed verification with "Save As modified the original scratch package". While File > Save As... does not overwrite the source project's ProjectData, _save_as did not verify that the source package's ProjectData remained untouched, and package_fingerprint included Logic's transient Autosave/*.nosync files which Logic creates or removes in the background on dirty sessions.

## What Changes
- Snapshot the source project's ProjectData (size and mtime) before File > Save As... / Save a Copy As... in project_files._save_as, and require source_unchanged=True for ok/verified.
- Exclude Logic's transient Autosave/ and *.nosync files from verify/cases_support.package_fingerprint while strictly checking every durable file in the .logicx package.
- Live-verify save_project_as and save_copy_as on _lsm_verify_scratch.logicx.
