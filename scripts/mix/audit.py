"""Audit the session audio. Usage: audit.py '<json>'
{"project": "Name.logicx"?, "audio_dir": "..."?, "pairs": [["Kick","Sub-Kick"]]?, "use_logic": true,
 "write_markers": false, "bpm": 120?}
"""
import json, os, sys, time
sys.path.insert(0, os.path.expanduser(os.environ.get("LSM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))))
from logic_studio_mcp.audio_audit import audit_session_audio

spec = json.loads(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].strip() else {}
t0 = time.time()
r = audit_session_audio(**spec)
elapsed = time.time() - t0
compact = {k: r.get(k) for k in ("ok", "error", "project", "audio_dir", "logic", "no_audio_tracks", "clipped", "pairs",
                                 "section_source", "sections", "audio_sections", "low_confidence_sections", "loudest_vocal_bars", "markers", "marker_write",
                                 "last_audio_s", "recommended_end_bar", "notes") if r.get(k) is not None}
compact["files"] = [{k: f[k] for k in ("name", "peak_dbfs", "rms_dbfs", "clipped_runs", "silent", "last_audio_s")} for f in r.get("files", [])]
compact["elapsed_s"] = round(elapsed, 2)
print(json.dumps(compact, default=str))
print(r.get("summary", ""))
