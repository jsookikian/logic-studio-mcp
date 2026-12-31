# Proposal: Realistic Case Timeout for Mastering Assistant and Verify Remaining Not-Run Cases

## Why
set_mastering_assistant now passes both its confirmed write and restore calls (~4.8s each), but the verifier case runs 7 sequential calls (~31s total) against the default 25s timeout. Additionally, 11 project/key-command cases were marked not_run in the earlier full run and need live verification counts.

## What Changes
- Set timeout_s=50 on set_mastering_assistant in verify/cases_global_auto.py.
- Live-verify set_mastering_assistant and the 11 previously not_run cases on _lsm_verify_scratch.logicx.
