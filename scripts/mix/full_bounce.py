"""Bounce the full song through its real ending, verify the tail, and make a 320 kbps .m4a.
Usage: full_bounce.py '<json>'
{"project": "Name.logicx", "name": "Mix_v10", "out_dir": "~/Music/Logic/Bounces"?,
 "end_bar": 306?, "audio_dir": ...?, "section": ...? (ignored for range; full song),
 "upload_folder_id": ... (ignored), "tail_s": 4?}
The end bar is computed from the audio (last audio + tail, rounded up) and the last marker,
whichever is later, unless end_bar is given. bounce end_bar is exclusive.
"""
import json, os, subprocess, sys, time, wave
import numpy as np
sys.path.insert(0, os.path.expanduser(os.environ.get("LSM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))))
import logic_studio_mcp.server as srv
from logic_studio_mcp.audio_audit import audit_session_audio, read_audio

spec = json.loads(sys.argv[1])
T0 = time.time()

def die(msg):
    print("STOPPED:", msg); sys.exit(1)

def T(tool, **kw):
    t0 = time.time()
    try:
        r = srv.mcp._tool_manager._tools[tool].fn(**kw)
    except Exception as e:
        r = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    r = r if isinstance(r, dict) else {"result": r}
    st = (r.get("outcome") or {}).get("status")
    ok = r.get("ok") is not False and not r.get("error") and st not in ("failed", "refused")
    print(f"{'ok ' if ok else 'ERR'} {tool} {json.dumps(kw)} -> {st or ''} {r.get('error') or ''} ({time.time()-t0:.1f}s)", flush=True)
    if not ok: die(f"{tool} failed")
    return r

s = T("inspect_session", include_markers=False)
path = (s.get("project") or {}).get("project_path") or ""
if os.path.basename(path.rstrip("/")) != spec["project"]: die(f"open project is {path!r}")
solo = [t.get("name") for t in s.get("tracks", []) if t.get("solo")]
if solo: die(f"soloed tracks: {solo}")

audit = audit_session_audio(project=path, audio_dir=spec.get("audio_dir"), use_logic=True, tail_s=float(spec.get("tail_s", 4.0)))
if not audit.get("ok"): die(f"audit failed: {audit.get('error')}")
markers = audit.get("markers") or []
audio_end_bar = audit["recommended_end_bar"]
import math
song_last_bar = int(math.ceil(audit["last_audio_s"] / audit["sec_per_bar"]))
in_song = [m for m in markers if int(m["bar"]) <= song_last_bar + 1]
outside = [m for m in markers if int(m["bar"]) > song_last_bar + 1]
if outside: print(f"NOTE ignoring {len(outside)} marker(s) past the audio end: {[(m['name'], m['bar']) for m in outside]}")
marker_end_bar = (max(int(m["bar"]) for m in in_song) + 1) if in_song else None
if spec.get("end_bar"):
    end_bar = int(spec["end_bar"]); how = "given"
else:
    end_bar = max(audio_end_bar, marker_end_bar or 0)
    how = f"auto (audio end bar {audio_end_bar}, last marker end {marker_end_bar})"
print(f"END_BAR {end_bar} {how}; last audio {audit['last_audio_s']} s; markers {len(markers)}", flush=True)

out_dir = os.path.expanduser(spec.get("out_dir", "~/Music/Logic/Bounces")); os.makedirs(out_dir, exist_ok=True)

def tail_stats(wav):
    x, sr = read_audio(wav)
    tail = x[-2 * sr:]
    rms = 20 * np.log10(np.sqrt(np.mean(tail ** 2)) + 1e-12)
    peak = 20 * np.log10(np.abs(tail).max() + 1e-12)
    # last moment above -60 dBFS in 100 ms blocks
    blk = sr // 10; m = len(x) // blk
    e = np.sqrt(np.mean(x[: m * blk].reshape(m, blk) ** 2, axis=1))
    act = np.nonzero(e > 10 ** (-60 / 20))[0]
    last = (act[-1] + 1) * 0.1 if len(act) else 0.0
    return len(x) / sr, float(rms), float(peak), float(last)

def bounce(end):
    wav = os.path.join(out_dir, f"{spec['name']}.wav")
    if os.path.exists(wav): os.remove(wav)
    T("bounce_section", start_bar=1, end_bar=end, output_path=wav, normalize="Off", timeout_s=3600.0)
    if not os.path.exists(wav): die(f"bounce file missing: {wav}")
    return wav

wav = bounce(end_bar)
dur, trms, tpeak, last = tail_stats(wav)
extended = False
if trms > -50.0:
    print(f"TAIL not silent: last 2 s rms {trms:.1f} dBFS; extending and re-bouncing once", flush=True)
    end_bar += max(2, int(np.ceil(4.0 / audit["sec_per_bar"])))
    wav = bounce(end_bar); extended = True
    dur, trms, tpeak, last = tail_stats(wav)

a = T("analyze_mix", path=wav)
lufs = a.get("integrated_lufs"); tp = a.get("true_peak_dbtp"); clips = a.get("clipped_samples")
m4a = wav[:-4] + ".m4a"
subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "320000", wav, m4a], check=True)
ok_tail = trms <= -50.0
print(json.dumps({"wav": wav, "m4a": m4a, "end_bar": end_bar, "extended": extended, "duration_s": round(dur, 2),
                 "tail_rms_dbfs": round(trms, 1), "tail_peak_dbfs": round(tpeak, 1), "tail_silent": ok_tail,
                 "last_audible_s": round(last, 1), "lufs": lufs, "true_peak_dbtp": tp, "clipped_samples": clips,
                 "elapsed_s": round(time.time() - T0, 1)}))
if not ok_tail:
    print("WARNING: ending still not silent after extending once")
