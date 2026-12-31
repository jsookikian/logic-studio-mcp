"""Verification cases: take extraction (extract_take.py).

A tiny scratch source project package is built on disk from generated tones (never opened in Logic).
Extraction into a new project uses a throwaway copy of the scratch project as the template, so no
user template is touched, and the scratch project is restored afterwards.
"""
from __future__ import annotations

import plistlib
import shutil
import time
from pathlib import Path

from . import cases_support as cs
from .audio import audio_stats, write_tone
from .cases_core import case
from .model import Ctx, check


def _source(ctx: Ctx) -> Path:
    src = ctx.run_dir / "extract_source" / "LSMV Extract Source.logicx"
    if src.exists():
        shutil.rmtree(src)
    media = src / "Media" / "Audio Files"
    media.mkdir(parents=True)
    (src / "Alternatives" / "000").mkdir(parents=True)
    files = []
    for name, freq in ((ctx.track_a, 440.0), (ctx.track_b, 660.0)):
        p = write_tone(media / f"{name}.wav", seconds=20.0, freq=freq)
        files.append(f"Audio Files/{p.name}")
    meta = {"BeatsPerMinute": 120.0, "SongSignatureNumerator": 4, "SongSignatureDenominator": 4,
            "SampleRate": 48000, "AudioFiles": files}
    (src / "Alternatives" / "000" / "MetaData.plist").write_bytes(plistlib.dumps(meta))
    return src


def _wavs(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*.wav")) if folder.exists() else []


@case("extract_take_audio", order=86, requires=("tracks",), destructive=True)
def c_extract_audio(ctx: Ctx) -> None:
    src = _source(ctx)
    src_before = cs.package_fingerprint(src)
    out = cs.temp_dir(ctx, "extract_audio")
    kw = dict(start_bar=3, end_bar=5, output_dir=str(out), source_project_path=str(src), method="slice",
              pre_roll_bars=1, post_roll_bars=1)
    dry = ctx.call("extract_take_audio", confirm=False, **kw)
    cs.expect_dry(dry, "extract_take_audio", not _wavs(out))
    res = ctx.call("extract_take_audio", confirm=True, **kw)
    files = _wavs(out)
    ctx.note("files", [f.name for f in files])
    cs.expect_write(res, "extract_take_audio", len(files) == 2)
    check(len(files) == 2, f"expected 2 extracted WAVs, found {[f.name for f in files]}; result {res.get('plan', {}).get('blockers')}")
    # bars 2..6 at 120 bpm 4/4 = 4 bars = 8 s
    lengths = set()
    for f in files:
        st = audio_stats(f)
        check(st.get("readable") and not st.get("silent"), f"{f.name} unreadable or silent: {st}")
        check(abs(float(st.get("duration_s") or 0) - 8.0) < 0.01, f"{f.name} duration {st.get('duration_s')} s, expected 8.0 s")
        lengths.add(st.get("duration_s"))
    check(len(lengths) == 1, "extracted files have different lengths")
    check(cs.package_fingerprint(src) == src_before, "source project package was modified")


@case("extract_take_to_new_project", order=91, requires=("tracks",), destructive=True, timeout_s=400)
def c_extract_new(ctx: Ctx) -> None:
    src = _source(ctx)
    d = cs.temp_dir(ctx, "extract_new")
    tpl = cs.copy_package(ctx.scratch, d / "LSMV Template Copy.logicx")
    tpl_before = cs.package_fingerprint(tpl)
    new = d / "LSMV Extracted.logicx"
    kw = dict(start_bar=3, end_bar=5, new_project_path=str(new), template=str(tpl), source_project_path=str(src),
              method="slice", keep_inputs=True)
    try:
        dry = ctx.call("extract_take_to_new_project", confirm=False, **kw)
        cs.expect_dry(dry, "extract_take_to_new_project", not new.exists() and cs.front_is_scratch(ctx))
        res = ctx.call("extract_take_to_new_project", confirm=True, allow_closing_dirty=True, **kw)
        time.sleep(1.0)
        st = cs.front()
        wavs = _wavs(new)
        lanes = {n: len(cs.regions(n)) for n in (ctx.track_a, ctx.track_b)} if cs.front_is(new) else {}
        ctx.note("extract_new", {"front": st, "wavs": [w.name for w in wavs], "regions": lanes,
                                 "imports": res.get("imports"), "inputs": res.get("inputs"), "validation": (res.get("phase1") or {}).get("validation"), "error": res.get("error")})
        opened = cs.front_is(new)
        cs.expect_write(res, "extract_take_to_new_project", opened)
        check(new.exists(), "new project package was not created")
        check(opened, f"new extracted project is not front: {st}; error {res.get('error')}")
        check(len(wavs) >= 2, f"extracted WAVs missing in new project: {wavs}")
        check(all(v >= 1 for v in lanes.values()), f"matching tracks have no imported region: {lanes}")
        inputs = res.get("inputs") or {}
        check(inputs.get("unchanged") is not False, f"track inputs changed during extraction: {inputs}")
        check(cs.package_fingerprint(tpl) == tpl_before, "template copy was modified")
    finally:
        cs.restore_scratch(ctx)
