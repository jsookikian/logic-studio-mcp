"""Apply a few mix changes and bounce one short sample, in one process.
Usage: quick_sample.py '<json>'
{"project": "name.logicx", "start": 76, "end": 84, "name": "drums1",
 "section": "Chorus 2" (instead of start/end; resolved from markers, else the audio section guess),
 "calls": [["set_fader_db", {"channel": 1, "track_name": "Bass", "db": -7}]],
 "save": true, "audio_dir": ...?}
After bouncing, compares the aligned difference signal and frequency bands with the previous sample of the same bar range.
"""
import json, os, subprocess, sys, time, wave, array, math
import numpy as np
sys.path.insert(0, os.path.expanduser(os.environ.get("LSM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))))
import logic_studio_mcp.server as srv

spec = json.loads(sys.argv[1])
T0 = time.time()
out_dir = os.path.expanduser("~/lsm-quick/samples"); os.makedirs(out_dir, exist_ok=True)
log = os.path.expanduser("~/lsm-quick/log.jsonl")
index = os.path.join(out_dir, "index.jsonl")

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
    with open(log, "a") as f:
        f.write(json.dumps({"ts": time.strftime("%FT%T"), "tool": tool, "args": kw, "ok": ok, "status": st,
                            "s": round(time.time()-t0, 1), "error": r.get("error")}, default=str) + "\n")
    print(f"{'ok ' if ok else 'ERR'} {tool} {json.dumps(kw)} -> {st or ''} {r.get('error') or ''}", flush=True)
    if not ok: die(f"{tool} failed")
    return r

def previous_sample(start, end, current):
    cands = []
    if os.path.exists(index):
        for l in open(index):
            try: d = json.loads(l)
            except Exception: continue
            if d.get("start") == start and d.get("end") == end: cands.append(d["wav"])
    # older samples: recover ranges from the quick-sample log's bounce_section calls
    if os.path.exists(log):
        for l in open(log):
            try: d = json.loads(l)
            except Exception: continue
            a = d.get("args") or {}
            p = a.get("output_path")
            if d.get("tool") == "bounce_section" and d.get("ok") and p and os.path.dirname(p) == out_dir \
                    and a.get("start_bar") == start and a.get("end_bar") == end:
                cands.append(p)
    cands = [c for c in dict.fromkeys(cands) if c != current and os.path.exists(c)]
    return max(cands, key=os.path.getmtime) if cands else None

s = T("inspect_session", include_markers=False)
path = (s.get("project") or {}).get("project_path") or ""
if os.path.basename(path.rstrip("/")) != spec["project"]: die(f"open project is {path!r}")
solo = [t.get("name") for t in s.get("tracks", []) if t.get("solo")]
if solo: die(f"soloed tracks: {solo}")

if spec.get("section") and (spec.get("start") is None or spec.get("end") is None):
    from logic_studio_mcp.section_resolve import resolve_section
    from logic_studio_mcp.audio_audit import audit_session_audio
    mk = T("list_markers").get("markers") or []
    audio_sections, song_end, song_last = None, None, None
    names = {str(m.get("name", "")).strip().lower() for m in mk}
    if not any(spec["section"].strip().lower() in n for n in names):
        au = audit_session_audio(project=path, audio_dir=spec.get("audio_dir"), use_logic=False)
        audio_sections, song_end = au.get("audio_sections"), au.get("recommended_end_bar")
        song_last = int(au["last_audio_s"] / au["sec_per_bar"]) + 1
    try:
        sec = resolve_section(spec["section"], mk, audio_sections, song_end, song_last)
    except ValueError as e:
        die(str(e))
    spec["start"], spec["end"] = sec["start"], sec["end"]
    print(f"SECTION {sec['section']} bars {sec['start']}-{sec['end']} (from {sec['source']})")
if spec.get("start") is None or spec.get("end") is None: die("give start/end bars or a section")

for tool, kw in spec.get("calls", []):
    T(tool, **kw)
if spec.get("calls") and spec.get("save", True): T("save_project")
wav = os.path.join(out_dir, f"{spec['name']}_{time.strftime('%H%M%S')}.wav")
T("bounce_section", start_bar=spec["start"], end_bar=spec["end"], output_path=wav, normalize="Off")
tmp = wav[:-4] + "_16.wav"
subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16", wav, tmp], check=True)
with wave.open(tmp) as w:
    if w.getsampwidth() != 2: die("expected 16-bit")
    a = array.array("h", w.readframes(w.getnframes()))[::7]
    secs = w.getnframes()/w.getframerate()
rms = 20*math.log10(math.sqrt(sum(x*x for x in a)/len(a))/32768 + 1e-9)
if rms < -60: die(f"sample is silent ({rms:.0f} dBFS)")
os.remove(tmp)
m4a = wav[:-4] + ".m4a"
subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "256000", wav, m4a], check=True)
print(f"SAMPLE {m4a} {secs:.1f}s rms {rms:.1f} dBFS")

prev = previous_sample(spec["start"], spec["end"], wav)
if prev:
    try:
        from logic_studio_mcp.sample_compare import compare_samples, format_comparison
        comparison_start = time.time()
        comparison = compare_samples(prev, wav)
        print(format_comparison(comparison, f"{os.path.basename(prev)} (bars {spec['start']}-{spec['end']})"))
        print(f"comparison {time.time()-comparison_start:.2f}s")
    except Exception as e:
        print(f"WARNING: sample comparison failed; change not checked: {type(e).__name__}: {e}")
else:
    print(f"VS PREVIOUS: no earlier sample of bars {spec['start']}-{spec['end']}")
with open(index, "a") as f:
    f.write(json.dumps({"ts": time.strftime("%FT%T"), "name": spec["name"], "start": spec["start"], "end": spec["end"],
                        "section": spec.get("section"), "wav": wav}) + "\n")
print(f"elapsed {time.time()-T0:.1f}s")
