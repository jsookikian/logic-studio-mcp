"""Verification cases: session audit/cleanup, stem exports, support bundle, contract tools, doctor, offline read."""
from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path

from . import cases_support as cs
from . import observe as obs
from .audio import audio_stats
from .cases_core import case
from .model import Ctx, SkipCase, check

T = ("tracks",)


@case("audit_session", order=19, requires=T)
def c_audit(ctx: Ctx) -> None:
    names0 = cs.names()
    res = ctx.call("audit_session")
    check(isinstance(res, dict) and res.get("ok") is not False, f"audit_session failed: {res}")
    check(cs.names() == names0, "audit_session changed the track list")
    strips = [s["name"] for s in obs.mixer_strips()]
    ctx.note("audit", {"strip_count": res.get("strip_count"), "ax_strips": len(strips)})
    if res.get("strip_count") is not None:
        check(abs(int(res["strip_count"]) - len(strips)) <= 2,
              f"audit strip_count {res.get('strip_count')} far from AX mixer strip count {len(strips)}")
    findings = res.get("findings")
    check(findings is None or isinstance(findings, list), "findings is not a list")


def _plan(ctx: Ctx) -> dict:
    plan = ctx.call("plan_session_cleanup", select_reversible=True)
    check(isinstance(plan, dict) and plan.get("plan_id"), f"no plan_id: {plan}")
    return plan


@case("plan_session_cleanup", order=86, requires=T)
def c_plan_cleanup(ctx: Ctx) -> None:
    names0 = cs.names()
    strips0 = obs.mixer_strips()
    plan = _plan(ctx)
    ctx.note("plan", {"plan_id": plan.get("plan_id"), "fixes": len(plan.get("fixes") or [])})
    check(cs.names() == names0, "plan_session_cleanup changed tracks")
    check([s.get("mute") for s in obs.mixer_strips()] == [s.get("mute") for s in strips0],
          "plan_session_cleanup changed mute states")
    cs.expect_write(plan, "plan_session_cleanup", True, noop_ok=True)


def _state() -> tuple:
    return (tuple(cs.names()), tuple((s["name"], s.get("mute"), s.get("solo"), s.get("volume")) for s in obs.mixer_strips()))


@case("apply_session_cleanup", order=87, requires=T, destructive=True)
def c_apply_cleanup(ctx: Ctx) -> None:
    plan = _plan(ctx)
    pid = plan["plan_id"]
    s0 = _state()
    try:
        dry = ctx.call("apply_session_cleanup", plan_id=pid, confirm=False)
        cs.expect_dry(dry, "apply_session_cleanup", _state() == s0)
        res = ctx.call("apply_session_cleanup", plan_id=pid, confirm=True)
        time.sleep(0.5)
        s1 = _state()
        results = res.get("results") if isinstance(res, dict) else None
        applied = [r for r in (results or []) if r.get("status") == "applied"]
        ctx.note("apply", {"results": results, "changed": s1 != s0})
        if not results:
            check(s1 == s0, "cleanup with no selected fixes changed the session")
            cs.expect_write(res, "apply_session_cleanup", False, noop_ok=True)
        else:
            cs.expect_write(res, "apply_session_cleanup", s1 != s0, noop_ok=not applied)
        ctx.fixtures["cleanup_plan"] = pid
    finally:
        try:
            ctx.call("undo_session_cleanup", plan_id=pid, confirm=True)
        except Exception:
            pass


@case("undo_session_cleanup", order=88, requires=T, destructive=True)
def c_undo_cleanup(ctx: Ctx) -> None:
    plan = _plan(ctx)
    pid = plan["plan_id"]
    s0 = _state()
    ctx.call("apply_session_cleanup", plan_id=pid, confirm=True)
    s1 = _state()
    dry = ctx.call("undo_session_cleanup", plan_id=pid, confirm=False)
    cs.expect_dry(dry, "undo_session_cleanup", _state() == s1)
    res = ctx.call("undo_session_cleanup", plan_id=pid, confirm=True)
    s2 = _state()
    ctx.note("undo", {"before": s0, "applied": s1, "undone": s2})
    restored = s2 == s0
    cs.expect_write(res, "undo_session_cleanup", restored or s1 == s0, noop_ok=s1 == s0)
    check(restored, "session state not restored by undo_session_cleanup")


def _audio_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.suffix.lower() in (".wav", ".aif", ".aiff", ".caf", ".m4a", ".mp3"))


@case("export_plan", order=86, requires=("region",))
def c_export_plan(ctx: Ctx) -> None:
    d = cs.temp_dir(ctx, "export_plan")
    res = ctx.call("export_plan", tracks=[ctx.track_a], folder=str(d), range={"start_bar": 1, "end_bar": 3})
    ctx.note("plan", {k: res.get(k) for k in ("plan_id", "folder", "manifest", "ok")})
    check(res.get("plan_id"), f"export_plan returned no plan_id: {res}")
    check(not _audio_files(d), "export_plan wrote audio although it only plans")
    from .. import plan_store as _ps
    stored = _ps.load(res["plan_id"], "export")
    check(stored and stored.get("plan_id") == res["plan_id"], "export_plan did not persist plan in plan_store")
    manifest = res.get("manifest")
    if manifest:
        check(not Path(manifest).exists(), "export_plan wrote manifest file although it is a dry-run plan")
    ctx.fixtures["export_plan_id"] = res["plan_id"]
    cs.expect_write(res, "export_plan", True, noop_ok=True)


@case("export_run", order=87, requires=("region",), destructive=True, timeout_s=400)
def c_export_run(ctx: Ctx) -> None:
    d = cs.temp_dir(ctx, "export_run")
    plan = ctx.call("export_plan", tracks=[ctx.track_a], folder=str(d), range={"start_bar": 1, "end_bar": 3})
    pid = plan["plan_id"]
    dry = ctx.call("export_run", plan_id=pid, confirm=False)
    cs.expect_dry(dry, "export_run", not _audio_files(d))
    res = ctx.call("export_run", plan_id=pid, confirm=True)
    files = _audio_files(d)
    ctx.note("files", [str(f) for f in files])
    cs.expect_write(res, "export_run", bool(files))
    check(files, f"export_run wrote no audio files in {d}")
    for f in files:
        st = audio_stats(f)
        check(st.get("readable") and not st.get("silent"), f"exported file {f.name} unreadable or silent: {st}")
    check(cs.front_is_scratch(ctx), "export_run left a different project front")


@case("export_resume", order=88, requires=("region",), destructive=True, timeout_s=400)
def c_export_resume(ctx: Ctx) -> None:
    d = cs.temp_dir(ctx, "export_resume")
    tone_b = ctx.fixtures.get("tone_b")
    if tone_b:
        has_bar1 = any(
            int(r.get("start_bar") or 0) <= 1 and int(r.get("end_bar") or 99) >= 2
            for r in (obs.track_regions(ctx.track_b) if hasattr(obs, "track_regions") else [])
        )
        if not has_bar1:
            ctx.call("import_audio_file", path=tone_b, track_name=ctx.track_b, bar=1, beat=1, confirm=True, sample_rate_mismatch="convert")
    plan = ctx.call("export_plan", tracks=[ctx.track_a, ctx.track_b], folder=str(d), range={"start_bar": 1, "end_bar": 3})
    pid = plan["plan_id"]
    dry = ctx.call("export_resume", plan_id=pid, confirm=False)
    cs.expect_dry(dry, "export_resume", not _audio_files(d))
    # simulate an interruption: nothing exported yet, resume should complete the plan
    res = ctx.call("export_resume", plan_id=pid, confirm=True)
    files = _audio_files(d)
    ctx.note("files", [str(f) for f in files])
    cs.expect_write(res, "export_resume", bool(files))
    check(files, "export_resume produced no audio files")
    again = ctx.call("export_resume", plan_id=pid, confirm=True)
    check(len(_audio_files(d)) == len(files), "second resume duplicated exported files")
    ctx.note("second_resume_ok", again.get("ok") if isinstance(again, dict) else None)


@case("support_bundle", order=19, destructive=True)
def c_support(ctx: Ctx) -> None:
    out = ctx.path("support", "lsmv-support.zip")
    if out.exists():
        out.unlink()
    dry = ctx.call("support_bundle", output_path=str(out), confirm=False)
    cs.expect_dry(dry, "support_bundle", not out.exists())
    res = ctx.call("support_bundle", output_path=str(out), confirm=True)
    cs.expect_write(res, "support_bundle", out.exists())
    check(out.exists() and zipfile.is_zipfile(out), "support bundle zip missing or invalid")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        blob = b"".join(z.read(n) for n in names if n.endswith((".json", ".txt", ".log", ".md")))
    ctx.note("bundle", names)
    home = str(Path.home())
    check(home.encode() not in blob, "support bundle contains the home directory path (not redacted)")
    user = Path.home().name
    check(f"/Users/{user}".encode() not in blob, "support bundle contains the user name path")


@case("inspect_session", order=19, requires=T)
def c_inspect(ctx: Ctx) -> None:
    res = ctx.call("inspect_session")
    tracks = res.get("tracks") or []
    ax = cs.names()
    got = [str(t.get("name")) for t in tracks]
    ctx.note("inspect", {"tool": got, "ax": ax})
    check(tracks, "inspect_session returned no tracks")
    check(all(t.get("target_ref") for t in tracks), "some tracks lack target_ref")
    check(len({t.get("target_ref") for t in tracks}) == len(tracks), "target_refs are not unique")
    check(set(n.lower() for n in got) >= set(n.lower() for n in ax if n), f"inspect_session tracks {got} miss AX headers {ax}")


@case("doctor", order=3)
def c_doctor(ctx: Ctx) -> None:
    res = ctx.call("doctor")
    checks = res.get("checks")
    check(isinstance(checks, list) and checks, f"doctor returned no checks: {res}")
    check(all("id" in c and "status" in c for c in checks), "doctor checks lack id/status")
    running = obs.open_project_state().get("running")
    logic = next((c for c in checks if "logic" in str(c.get("id")).lower() and "run" in str(c.get("id")).lower()), None)
    ctx.note("doctor", {"status": res.get("status"), "logic_check": logic, "running": running})
    if logic is not None and running:
        check(logic.get("status") in ("ok", "pass", "warn"), f"doctor says Logic not running while it is: {logic}")


@case("offline_read_project", order=4)
def c_offline(ctx: Ctx) -> None:
    res = ctx.call("offline_read_project", path=str(ctx.scratch))
    check(isinstance(res, dict) and res.get("ok") is not False, f"offline_read_project failed: {res}")
    meta = obs.project_metadata(ctx.scratch)
    ctx.note("offline", {k: res.get(k) for k in list(res)[:10]})
    text = json.dumps(res, default=str)
    if meta.get("SampleRate"):
        check(str(int(meta["SampleRate"])) in text, "offline read does not report the saved sample rate")
    err = ctx.call_expect_error("offline_read_project", path=str(ctx.run_dir / "missing.logicx"))
    check(err, "offline_read_project accepted a missing project")
