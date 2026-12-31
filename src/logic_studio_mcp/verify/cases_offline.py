"""Verification cases for offline analysis and Universal Audio read-only tools."""
from __future__ import annotations

from typing import Any

from .audio import audio_stats, write_tone
from .cases_core import case
from .model import Ctx, SkipCase, check


def _files(ctx: Ctx) -> tuple[str, str]:
    a = write_tone(ctx.path("fixtures", "lsmv_an_a.wav"), seconds=5.0, freq=440.0, amplitude=0.25)
    b = write_tone(ctx.path("fixtures", "lsmv_an_b.wav"), seconds=5.0, freq=440.0, amplitude=0.1)
    return str(a), str(b)


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


@case("analyze_mix", order=3)
def c_analyze(ctx: Ctx) -> None:
    a, b = _files(ctx)
    res = ctx.call("analyze_mix", path=a, compare_to=b)
    ctx.note("analysis", res)
    st = audio_stats(a)
    check(_num(res.get("duration_s")) and abs(res["duration_s"] - st["duration_s"]) < 0.1,
          f"duration {res.get('duration_s')} != file duration {st['duration_s']}")
    lufs = res.get("integrated_lufs")
    check(_num(lufs) and -40 < lufs < 0, f"integrated_lufs implausible for a -12 dBFS tone: {lufs}")
    check(res.get("sample_rate") == 48000, f"sample_rate {res.get('sample_rate')} != 48000")
    check(res.get("channels") == 2, "channels != 2")
    err = ctx.call_expect_error("analyze_mix", path=str(ctx.run_dir / "missing.wav"))
    check(err, "missing file did not error")


@case("mono_check", order=3)
def c_mono(ctx: Ctx) -> None:
    a, _ = _files(ctx)
    res = ctx.call("mono_check", audio_path=a)
    ctx.note("mono", res)
    check(isinstance(res, dict) and res, "empty result")
    txt = str(res).lower()
    check("corr" in txt or "mono" in txt, f"no correlation/mono metric: {list(res)}")
    corr = None
    for k, v in res.items():
        if "corr" in k.lower() and _num(v):
            corr = v
    if corr is not None:
        check(corr > 0.95, f"identical L/R tone should be fully correlated, got {corr}")


@case("ab_reference", order=3)
def c_ab(ctx: Ctx) -> None:
    a, b = _files(ctx)
    res = ctx.call("ab_reference", mix_path=a, reference_path=b, match_lufs=True)
    ctx.note("ab", res)
    check(isinstance(res, dict) and res, "empty result")
    nums = [v for v in _walk_nums(res)]
    check(nums, "no numeric metrics in A/B result")


def _walk_nums(x: Any):
    if _num(x):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _walk_nums(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk_nums(v)


@case("check_phase_alignment", order=3)
def c_phase(ctx: Ctx) -> None:
    import numpy as _np
    from scipy.io import wavfile as _wf
    sr = 48000
    t = _np.arange(sr * 3, dtype=_np.float64) / sr
    # Non-periodic broadband chirp + deterministic noise (pure sine waves have ambiguous periodic lags every 1/f)
    rng = _np.random.default_rng(42)
    sig = 0.5 * _np.sin(2 * _np.pi * (80.0 + 600.0 * t) * t) + 0.3 * rng.standard_normal(len(t))
    pa = ctx.path("fixtures", "lsmv_phase_a.wav")
    pb = ctx.path("fixtures", "lsmv_phase_b.wav")
    pa.parent.mkdir(parents=True, exist_ok=True)
    _wf.write(pa, sr, _np.clip(sig * 0.25, -1, 1).astype(_np.float32))
    _wf.write(pb, sr, _np.clip(sig * 0.12, -1, 1).astype(_np.float32))
    a, b = str(pa), str(pb)
    res = ctx.call("check_phase_alignment", file_a=a, file_b=b)
    ctx.note("phase", res)
    check(isinstance(res, dict) and res, "empty result")
    zcorr = res.get("zero_lag_correlation")
    if isinstance(zcorr, dict) and _num(zcorr.get("full_band")):
        check(zcorr["full_band"] > 0.95, f"identical-timing files zero_lag_correlation={zcorr['full_band']}")
    delay = None
    for k in ("best_lag_ms", "lag_ms", "delay_ms"):
        if _num(res.get(k)):
            delay = res[k]
            break
    if delay is None and isinstance(res.get("full_band"), dict):
        fb = res["full_band"]
        if _num(fb.get("best_lag_ms")):
            delay = fb["best_lag_ms"]
        elif _num(fb.get("same_polarity_lag_samples")):
            delay = fb["same_polarity_lag_samples"] / 48.0
    if delay is not None:
        check(abs(delay) < 0.5, f"identical-timing files reported delay {delay}")
    pol = str(res).lower()
    check("invert" not in pol or "false" in pol or "not" in pol, f"identical files reported inversion: {res}")


@case("list_uad_dsp_usage", order=3)
def c_uad_usage(ctx: Ctx) -> None:
    res = ctx.call("list_uad_dsp_usage", tracks_plugins={"LSMV A": ["Channel EQ"]}, sharc_cores=6)
    ctx.note("uad", res)
    check(isinstance(res, dict) and res, "empty result")
    err = ctx.call_expect_error("list_uad_dsp_usage", tracks_plugins={}, sharc_cores=0)
    ctx.note("zero_cores", err)


@case("suggest_native_swap", order=3)
def c_swap(ctx: Ctx) -> None:
    res = ctx.call("suggest_native_swap", plugin_name="UA 1176")
    ctx.note("swap", res)
    check(isinstance(res, dict) and res, "empty result")


def _apollo_connected(res: Any) -> bool:
    return isinstance(res, dict) and res.get("connected") is True


@case("get_apollo_status", order=3, needs_apollo=True)
def c_apollo(ctx: Ctx) -> None:
    res = ctx.call("get_apollo_status")
    ctx.note("apollo", res)
    check(isinstance(res, dict) and "connected" in res, f"connected flag missing: {res}")
    if not _apollo_connected(res):
        raise SkipCase(f"UA Mixer Engine / Apollo not reachable: {res.get('error')}")
    check(res.get("devices") or res.get("device") or res.get("apollo"), f"connected but no device info: {list(res)}")


@case("get_apollo_monitor_state", order=3, needs_apollo=True)
def c_apollo_mon(ctx: Ctx) -> None:
    st = ctx.call("get_apollo_status")
    if not _apollo_connected(st):
        raise SkipCase("UA Mixer Engine / Apollo not reachable")
    res = ctx.call("get_apollo_monitor_state", device=0)
    ctx.note("monitor", res)
    check(isinstance(res, dict) and res.get("connected") is True, f"monitor state not connected: {res}")
    check(res.get("read_only") in (True, None), "monitor state not marked read-only")


@case("explain_last_failure", order=4)
def c_explain_last_failure(ctx: Ctx) -> None:
    from .diagnose import write_failure_bundle
    tmp_runs = ctx.path("diag_test_runs")
    tmp_run = tmp_runs / "20260101-000000"
    write_failure_bundle(
        tmp_run,
        "dummy_case",
        {"tool": "dummy_case", "status": "fail", "error": "observed 1 != 2", "calls": []},
        capture_live=False,
    )
    res = ctx.call("explain_last_failure", case_name="dummy_case", runs_dir=str(tmp_runs))
    ctx.note("bundle", res.get("bundle_dir"))
    check(res.get("found") is True, f"bundle not found: {res}")
    check(res.get("case") == "dummy_case", f"unexpected case: {res.get('case')}")
    check("dummy_case" in str(res.get("summary_md") or ""), "summary_md missing case name")


@case("audit_session_audio", order=3)
def c_audit_session_audio(ctx: Ctx) -> None:
    import math
    import struct
    import wave
    from pathlib import Path

    d = Path(ctx.path("fixtures", "lsmv_audit"))
    d.mkdir(parents=True, exist_ok=True)
    sr = 48000

    def write(name: str, samples: list[float]) -> None:
        with wave.open(str(d / f"{name}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(b"".join(struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767)) for v in samples))

    n = sr * 20
    kick = [0.0] * n
    for k in range(4, 20, 2):
        for i in range(int(0.08 * sr)):
            kick[k * sr + i] = 0.8 * math.sin(2 * math.pi * 60 * i / sr) * math.exp(-i / (0.02 * sr))
    shift = 96  # second mic is 2 ms early
    sub = [0.5 * kick[i + shift] if i + shift < n else 0.0 for i in range(n)]
    write("Kick", kick)
    write("Sub-Kick", sub)
    write("Lead Vocal", [0.2 * math.sin(2 * math.pi * 440 * i / sr) for i in range(n)])
    write("Rack Tom", [0.0] * n)
    res = ctx.call("audit_session_audio", audio_dir=str(d), project=None, use_logic=False, bpm=120)
    ctx.note("audit", {k: res.get(k) for k in ("clipped", "pairs", "recommended_end_bar", "summary")})
    silent = [f["name"] for f in res.get("files", []) if f.get("silent")]
    check("Rack Tom" in silent, f"silent file not flagged: {silent}")
    pair = next((p for p in res.get("pairs", []) if {p["a"], p["b"]} == {"Kick", "Sub-Kick"}), None)
    check(pair is not None, "Kick/Sub-Kick pair not detected")
    if pair:
        check(abs(pair["offset_samples"]) >= 60, f"offset too small: {pair}")
    check(isinstance(res.get("recommended_end_bar"), int), "no recommended_end_bar")
