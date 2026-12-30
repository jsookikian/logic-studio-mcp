"""Guarded, resumable stem export into a per-plan staging area, with a manifest.

Not yet live-verified.
"""
from __future__ import annotations

from .locale_strings import ui as _L

import json
import math
import re
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from . import audio_verify as av
from . import plan_store as store

LIVE_VERIFIED = False
MANIFEST = "export-manifest.json"


def normalize_format(value: str) -> str:
    v = str(value or "").strip().lower().lstrip(".")
    v = {"wave": "wav", "aif": "aiff", "m4a (apple aac)": "m4a", "aac": "m4a"}.get(v, v)
    if v not in av.FORMATS:
        raise ValueError(f"Unsupported format {value!r}; choose from {sorted(av.FORMATS)}")
    return v


def safe_name(name: str) -> str:
    s = re.sub(r'[\x00-\x1f/\\:]', "_", str(name)).strip().strip(".")
    s = s.encode("utf-8")[:150].decode("utf-8", errors="ignore")
    return s or "track"


def parse_range(value: Any) -> dict[str, int] | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        value = {"start_bar": value[0], "end_bar": value[1]}
    if not isinstance(value, dict) or set(value) != {"start_bar", "end_bar"}:
        raise ValueError("range must be {'start_bar': int, 'end_bar': int}, [start_bar, end_bar], or null")
    a, b = value["start_bar"], value["end_bar"]
    if any(isinstance(x, bool) or not isinstance(x, int) for x in (a, b)):
        raise ValueError("Range bars must be integers")
    if a < 1 or b <= a:
        raise ValueError("Range must start at bar >= 1 and end after it starts")
    return {"start_bar": a, "end_bar": b}


def _is_within(p: Path, parent: Path) -> bool:
    try:
        p.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def map_files(files: list[Path], tracks: list[str], all_tracks: list[str] | None = None) -> dict[str, Path]:
    """Map exported files to tracks by exact name, then by unambiguous delimited name components."""
    def n(s: str) -> str:
        return re.sub(r"\s+", " ", s).strip().casefold()

    universe = list(dict.fromkeys((all_tracks or []) + tracks))
    result: dict[str, Path] = {}
    remaining = list(files)
    for t in tracks:
        exact = [p for p in remaining if n(p.stem) in (n(t), n(safe_name(t)))]
        if len(exact) == 1:
            result[t] = exact[0]
            remaining.remove(exact[0])
        elif len(exact) > 1:
            raise ValueError(f"Several exported files match track {t!r}")

    candidates: dict[str, list[Path]] = {t: [] for t in tracks}
    owners: dict[Path, list[str]] = {}
    for p in remaining:
        stem = n(p.stem)
        hits = []
        for t in universe:
            for cand in {n(t), n(safe_name(t))}:
                if cand and re.search(r"(?:^|[\s_\-.])" + re.escape(cand) + r"(?:$|[\s_\-.])", stem):
                    hits.append(t)
                    break
        # Prefer the longest containing name, e.g. "Source 10" over "Source 1".
        if hits:
            longest = max(len(n(t)) for t in hits)
            hits = [t for t in hits if len(n(t)) == longest]
        owners[p] = hits
        for t in hits:
            if t in candidates:
                candidates[t].append(p)
    for t, ps in candidates.items():
        if len(ps) == 1 and len(owners[ps[0]]) == 1:
            result[t] = ps[0]
    return result


# ---------------------------------------------------------------------------
# Live adapter
# ---------------------------------------------------------------------------

def _bounded(b: Any, root: Any, depth: int = 12, budget: int = 4000, *, skip_browser: bool = True) -> list[Any]:
    out = []
    stack = [(root, 0)]
    deadline = time.monotonic() + 8
    skip = ("AXMenu", "AXBrowser", "AXOutline", "AXTable") if skip_browser else ("AXMenu",)
    while stack and budget > 0 and time.monotonic() < deadline:
        budget -= 1
        e, d = stack.pop()
        out.append(e)
        if d < depth and b.role(e) not in skip:
            stack.extend((c, d + 1) for c in reversed(b.children(e)))
    return out


def _labels(b: Any, e: Any) -> str:
    vals = [b.attr(e, "AXDescription"), b.attr(e, "AXTitle"), b.attr(e, "AXIdentifier")]
    linked = b.attr(e, "AXTitleUIElement")
    if linked is not None:
        vals.extend([b.attr(linked, "AXValue"), b.attr(linked, "AXTitle")])
    return " ".join(str(v) for v in vals if isinstance(v, str)).strip().casefold()


class LiveExporter:
    def context(self) -> dict[str, Any]:
        from . import appearance, session_audit
        from .plugins import _get_logic_app
        from .save import get_open_project
        info = get_open_project()
        identity = store.project_identity(info)
        _, app = _get_logic_app(activate=False)
        tracks = [session_audit.header_name(appearance._attr(h, "AXDescription"))
                  for h in appearance._track_headers(app)]
        meta: dict[str, Any] = {}
        if info.get("project_path"):
            try:
                meta = session_audit.read_metadata(Path(info["project_path"]))
            except Exception:
                meta = {}
        return {"identity": identity, "tracks": tracks, "dirty": info.get("dirty"),
                "sample_rate": int(meta["SampleRate"]) if meta.get("SampleRate") else None,
                "bpm": float(meta["BeatsPerMinute"]) if meta.get("BeatsPerMinute") else None,
                "numerator": int(meta.get("SongSignatureNumerator") or 4),
                "denominator": int(meta.get("SongSignatureDenominator") or 4)}

    def fingerprint(self) -> dict[str, Any]:
        from .history import get_undo_status
        from .save import get_open_project
        info = get_open_project()
        out: dict[str, Any] = {"identity": store.project_identity(info)}
        try:
            u = get_undo_status()
            out["undo"] = [u.get("undo_title"), u.get("can_undo"), u.get("redo_title"), u.get("can_redo")]
        except Exception:
            out["undo"] = None
        if info.get("project_path"):
            p = Path(info["project_path"])
            stamps = []
            for f in sorted((p / "Alternatives").glob("*/ProjectData")):
                st = f.stat()
                stamps.append([f.parent.name, st.st_size, st.st_mtime_ns])
            out["saved"] = stamps
        out["dirty"] = info.get("dirty")
        return out

    def begin(self, plan: dict[str, Any]) -> dict[str, Any]:
        from . import file_ops as fo, regions
        from .appearance import _track_headers, selected_tracks
        b, app = fo._app()
        if fo._dialogs(b):
            raise RuntimeError("Logic has an open dialog; close it before exporting")
        state: dict[str, Any] = {"selected": selected_tracks(), "cycle": None}
        if plan.get("range"):
            ctrl, lcd = regions._get_control_bar_and_lcd(app)
            mode = next((c for c in b.children(lcd) if b.role(c) == "AXPopUpButton"
                         and b.attr(c, "AXDescription") == _L("Display Mode")), None)
            original_mode = str(b.attr(mode, "AXValue") or "") if mode is not None else ""
            try:
                if original_mode != _L("Custom"):
                    regions._set_display_mode(lcd, _L("Custom"))
                    time.sleep(0.2)
                left, right = regions._find_cycle_locators(lcd)

                def read(g: Any) -> list[int]:
                    vals = {str(b.attr(k, "AXDescription") or ""): b.attr(k, "AXValue") for k in b.children(g)}
                    return [int(round(float(vals.get(k) if vals.get(k) is not None else 1)))
                            for k in ("bar", "beat", "division", "tick")]

                cycle = next((c for c in b.children(ctrl) if b.role(c) == "AXCheckBox"
                              and b.attr(c, "AXTitle") == _L("Cycle")), None)
                state["cycle"] = {"left": read(left), "right": read(right),
                                  "enabled": bool(b.attr(cycle, "AXValue")) if cycle is not None else None}
            finally:
                if original_mode and original_mode != _L("Custom"):
                    regions._set_display_mode(lcd, original_mode)
            r = plan["range"]
            try:
                result = regions.set_cycle_range(r["start_bar"], r["end_bar"], enabled=True)
                if not result.get("verified"):
                    raise RuntimeError("Could not verify the export cycle range")
            except BaseException:
                self.end(state)
                raise
        return state

    def end(self, state: dict[str, Any]) -> dict[str, Any]:
        from . import file_ops as fo, regions, session_audit
        from .appearance import _track_headers
        b, app = fo._app()
        report: dict[str, Any] = {}
        try:
            from .architecture import _select_headers as _arch_select_headers, selected_tracks as _arch_selected_tracks
            want_sel = list(state.get("selected") or [])
            if want_sel:
                _arch_select_headers(app, want_sel)
                cur_sel = _arch_selected_tracks()
                report["selection_restored"] = {x.lower() for x in cur_sel} == {x.lower() for x in want_sel}
            else:
                hs = _track_headers(app)
                if hs:
                    b.set_attr(b.attr(hs[0], "AXParent"), "AXSelectedChildren", [])
                report["selection_restored"] = True
        except Exception as exc:
            report["selection_restored"] = False
            report["selection_error"] = str(exc)
        cyc = state.get("cycle")
        if cyc:
            try:
                ctrl, lcd = regions._get_control_bar_and_lcd(app)
                mode = next((c for c in b.children(lcd) if b.role(c) == "AXPopUpButton"
                             and b.attr(c, "AXDescription") == _L("Display Mode")), None)
                original = str(b.attr(mode, "AXValue") or "") if mode is not None else ""
                try:
                    if original != _L("Custom"):
                        regions._set_display_mode(lcd, _L("Custom"))
                        time.sleep(0.2)
                    left, right = regions._find_cycle_locators(lcd)
                    right_bars = [k for k in b.children(right) if b.attr(k, "AXDescription") == _L("bar")]
                    cur_right = int(round(float(b.attr(right_bars[0], "AXValue")))) if right_bars else 1
                    order = [(right, cyc["right"]), (left, cyc["left"])]
                    if cyc["right"][0] <= cur_right:
                        order.reverse()
                    ok = True
                    for g, vals in order:
                        regions._set_lcd_locator(g, vals[0], vals[1])
                        fields = {str(b.attr(k, "AXDescription") or ""): k for k in b.children(g)}
                        for k, v in zip(("bar", "beat", "division", "tick"), vals):
                            if k in fields:
                                if int(round(float(b.attr(fields[k], "AXValue")))) != v:
                                    b.set_attr(fields[k], "AXValue", float(v))
                                ok = ok and int(round(float(b.attr(fields[k], "AXValue")))) == v
                    cycle = next((c for c in b.children(ctrl) if b.role(c) == "AXCheckBox"
                                  and b.attr(c, "AXTitle") == _L("Cycle")), None)
                    if cycle is not None and cyc["enabled"] is not None:
                        if bool(b.attr(cycle, "AXValue")) != cyc["enabled"]:
                            b.perform(cycle, "AXPress")
                        ok = ok and bool(b.attr(cycle, "AXValue")) == cyc["enabled"]
                    report["cycle_restored"] = ok
                finally:
                    if original and original != _L("Custom"):
                        regions._set_display_mode(lcd, original)
            except Exception as exc:
                report["cycle_restored"] = False
                report["cycle_error"] = str(exc)
        return report

    def _set_destination(self, b: Any, dlg: Any, dest: Path) -> None:
        from . import file_ops as fo

        def current_is_dest() -> bool:
            for n in [dlg] + _bounded(b, dlg, 3):
                for attr in ("AXURL", "AXDocument"):
                    v = b.attr(n, attr)
                    if v is None:
                        continue
                    s = str(v.absoluteString()) if hasattr(v, "absoluteString") else str(v)
                    p = unquote(urlparse(s).path) if s.startswith("file://") else s
                    try:
                        if p.startswith("/") and Path(p).resolve() == dest.resolve():
                            return True
                    except OSError:
                        pass
            return False

        if current_is_dest():
            return
        nodes = _bounded(b, dlg, 14)
        field = next((n for n in nodes if b.role(n) in ("AXTextField", "AXComboBox")
                      and str(b.attr(n, "AXIdentifier") or "") == "PathTextField"), None)
        if field is not None:
            b.set_attr(field, "AXValue", str(dest))
            b.perform(field, "AXConfirm")
            time.sleep(0.4)
            got = str(b.attr(field, "AXValue") or "")
            if current_is_dest() or (got.startswith("/") and Path(got).expanduser().resolve() == dest.resolve()):
                return
        nav = fo.navigate_save_panel_dir(b, dlg, dest)
        if nav.get("navigated"):
            time.sleep(0.25)
            return
        # A visible browser row for this uniquely named staging folder.
        row = fo._find_named_row(b, dlg, dest.name)
        if row is not None:
            target = row
            if b.role(row) == "AXCell":
                parent = b.attr(row, "AXParent")
                if parent is not None and b.role(parent) == "AXRow":
                    target = parent
            b.set_attr(target, "AXSelected", True)
            time.sleep(0.3)
            if current_is_dest():
                return
        # Navigate through the folder popup when it lists the destination itself.
        for n in nodes:
            if b.role(n) == "AXPopUpButton" and any(x in _labels(b, n) for x in ("where", "destination", "folder")):
                try:
                    from . import popup_menu as pm
                    pm.select_popup_path(b, n, [dest.name], verify=False)
                except Exception:
                    continue
                time.sleep(0.3)
                if current_is_dest():
                    return
        raise RuntimeError("Could not select and verify the export destination without keystrokes; export cancelled")

    def _configure(self, b: Any, dlg: Any, plan: dict[str, Any]) -> None:
        from . import popup_menu as pm
        nodes = _bounded(b, dlg, 14)
        popups = [n for n in nodes if b.role(n) in ("AXPopUpButton", "AXMenuButton")]

        def set_popup(e: Any, target: str) -> None:
            if str(b.attr(e, "AXValue") or "").casefold() == target.casefold():
                return
            pm.select_popup_path(b, e, [target], verify=False)
            time.sleep(0.2)
            got = str(b.attr(e, "AXValue") or "")
            if got.casefold() != target.casefold():
                raise RuntimeError(f"Export setting did not change to {target!r} (read back {got!r})")

        format_popup = next((e for e in popups if "file type" in _labels(b, e) or "file format" in _labels(b, e)), None)
        if format_popup is None:
            known = {"wave", "wav", "aiff", "caf", "mp3", "m4a", "m4a: apple aac", "flac", "apple m4a"}
            format_popup = next((e for e in popups if str(b.attr(e, "AXValue") or "").casefold() in known), None)
        if format_popup is None:
            raise RuntimeError("File Type control not found in export dialog")
        wanted = av.FORMATS[plan["format"]]["logic"]
        cur = str(b.attr(format_popup, "AXValue") or "")
        aliases = {"wav": {"wav", "wave"}, "aiff": {"aif", "aiff"}}.get(plan["format"], {plan["format"]})
        if cur.casefold() not in aliases:
            menu = pm.read_popup(b, format_popup)
            choices = [it["title"] for it in menu["items"] if not it["has_submenu"]]
            match = next((c for c in choices if c.casefold() in aliases | {wanted.casefold()}), None)
            if match is None and plan["format"] == "m4a":
                match = next((c for c in choices if "m4a" in c.casefold()), None)
            if match is None:
                raise RuntimeError(f"Export format {wanted!r} is unavailable; choices: {choices}")
            set_popup(format_popup, match)

        if plan.get("bit_depth") is not None:
            nodes = _bounded(b, dlg, 14)
            bit = next((e for e in nodes if b.role(e) == "AXPopUpButton" and (
                "bit depth" in _labels(b, e) or re.fullmatch(r"\d+[- ]bit.*", str(b.attr(e, "AXValue") or ""), re.I))), None)
            if bit is None:
                raise RuntimeError("Bit Depth control not found in export dialog")
            menu = pm.read_popup(b, bit)
            choices = [it["title"] for it in menu["items"] if not it["has_submenu"]]
            match = next((c for c in choices if re.search(r"\b" + str(plan["bit_depth"]) + r"\b", c)
                          and "float" not in c.casefold()), None)
            if match is None:
                raise RuntimeError(f"Bit depth {plan['bit_depth']} is unavailable")
            set_popup(bit, match)

        nodes = _bounded(b, dlg, 14)
        range_popup = next((n for n in nodes if b.role(n) == "AXPopUpButton"
                            and re.search(r"(^|\s)range:?(\s|$)", _labels(b, n))), None)
        if range_popup is None:
            range_popup = next((n for n in nodes if b.role(n) == "AXPopUpButton"
                                and any(tok in str(b.attr(n, "AXValue") or "").casefold()
                                        for tok in ("trim silence", "cycle", "project end", "extend file length"))), None)
        cycle_boxes = [n for n in nodes if b.role(n) == "AXCheckBox" and "cycle" in _labels(b, n)]
        if range_popup is not None:
            items = pm.read_popup(b, range_popup)["items"]
            titles = [i["title"] for i in items if not i["has_submenu"]]
            if plan.get("range"):
                match = next((t for t in titles if "cycle" in t.casefold()), None)
            else:
                match = next((t for t in titles if "project end" in t.casefold() or "end of project" in t.casefold()), None)
                if match is None:
                    match = next((t for t in titles if "project" in t.casefold() and "cycle" not in t.casefold()), None)
            if match is None:
                raise RuntimeError(f"Requested export range is unavailable; choices: {titles}")
            set_popup(range_popup, match)
        elif cycle_boxes:
            self._checkbox(b, cycle_boxes[0], bool(plan.get("range")))
        elif plan.get("range"):
            raise RuntimeError("Export dialog exposes no cycle-range control")

        for key, label in (("include_audio_tail", "include audio tail"),
                           ("bypass_effects", "bypass effect plug-ins")):
            if plan.get(key) is not None:
                cb = next((n for n in _bounded(b, dlg, 14) if b.role(n) == "AXCheckBox"
                           and label.replace("-", "") in _labels(b, n).replace("-", "")), None)
                if cb is None:
                    raise RuntimeError(f"Export option {label!r} not found")
                self._checkbox(b, cb, bool(plan[key]))
        # Do not add exported stems back into the user's project.
        add = next((n for n in _bounded(b, dlg, 14) if b.role(n) == "AXCheckBox"
                    and "project audio" in _labels(b, n)), None)
        if add is not None:
            self._checkbox(b, add, False)

    @staticmethod
    def _checkbox(b: Any, cb: Any, value: bool) -> None:
        if bool(b.attr(cb, "AXValue")) != value:
            b.perform(cb, "AXPress")
            time.sleep(0.15)
        if bool(b.attr(cb, "AXValue")) != value:
            raise RuntimeError("Export checkbox did not change")

    def export(self, plan: dict[str, Any], track: str | None, staging: Path) -> dict[str, Any]:
        from . import file_ops as fo, popup_menu as pm, session_audit
        from .appearance import _track_headers
        from .bounce import _find_progress_window

        b, app = fo._app()
        if fo._dialogs(b):
            raise RuntimeError("Logic has an open dialog; close it before exporting")
        mb = b.attr(app, "AXMenuBar")
        # Choose the actual menu command; single-track titles include the selection count.
        mode = "single" if track is not None and plan.get("mode", "per_track") == "per_track" else "all"
        if mode == "single":
            from .architecture import _select_headers as _arch_select_headers, selected_tracks as _arch_selected_tracks
            _arch_select_headers(app, [track])
            cur_sel = _arch_selected_tracks()
            if [x.lower() for x in cur_sel] != [track.lower()]:
                raise RuntimeError(f"Could not select only track {track!r}")

        file_menu, _ = fo._menu_bar_item(b, [_L("File"), _L("Export")])
        target = None
        if file_menu is not None:
            subs = b.children(file_menu)
            if not subs or not b.children(subs[0]):
                b.perform(file_menu, "AXPress")
                time.sleep(0.2)
                subs = b.children(file_menu)
            items = b.children(subs[0]) if subs else []
            for it in items:
                title = pm.norm(b.title(it)).rstrip(".").strip()
                if mode == "single" and re.fullmatch(r"(1|selected) tracks? as audio files?|export track as audio file", title):
                    target = it
                    break
                if mode == "all" and title == "all tracks as audio files":
                    target = it
                    break
            if target is None and mode == "single" and plan.get("fallback_all", True):
                target = next((it for it in items if pm.norm(b.title(it)).rstrip(".").strip() == "all tracks as audio files"), None)
                if target is not None:
                    mode = "all"
        if target is None or b.attr(target, "AXEnabled") is False:
            fo._close_menu_bar(b)
            raise RuntimeError("The requested File > Export command is unavailable")
        del mb
        b.perform(target, "AXPress")
        dlg = fo._wait_dialog(b)
        if dlg is None:
            fo._close_menu_bar(b)
            raise RuntimeError("Export dialog did not appear")
        try:
            self._configure(b, dlg, plan)
            self._set_destination(b, dlg, staging)
            pressed = fo._press_button(b, dlg, [_L("Save"), _L("Export"), _L("OK")])
            if pressed is None:
                raise RuntimeError("Save/Export button not found in export dialog")
        except BaseException:
            fo._cancel_dialog(b, dlg)
            raise

        deadline = time.monotonic() + float(plan.get("timeout_s", 300))
        last: tuple = ()
        stable = 0
        idle_empty = 0
        while time.monotonic() < deadline:
            files = sorted(p for p in staging.iterdir() if p.is_file() and p.suffix.lower() in fo.AUDIO_EXTS)
            signature = tuple((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in files)
            busy = bool(fo._dialogs(b)) or _find_progress_window(app) is not None
            if files and not busy and signature == last:
                stable += 1
                if stable >= 2:
                    return {"files": [str(p) for p in files], "mode": mode}
            else:
                stable = 0
            if not files and not busy:
                idle_empty += 1
                if idle_empty >= 12:
                    raise RuntimeError(f"Export finished without writing any audio files for track={track!r} (no regions in range?)")
            else:
                idle_empty = 0
            last = signature
            time.sleep(0.5)
        raise TimeoutError(f"Export did not finish within {plan.get('timeout_s', 300)} seconds")


def _adapter() -> Any:
    return LiveExporter()


# ---------------------------------------------------------------------------
# Planning and running
# ---------------------------------------------------------------------------

def _existing(p: Path) -> dict[str, Any] | None:
    if p.is_symlink():
        raise ValueError(f"Refusing to use symbolic-link destination: {p}")
    if p.exists():
        if not p.is_file():
            raise ValueError(f"Destination is not a file: {p}")
        return {"sha256": store.sha256(p), "size": p.stat().st_size}
    return None


def export_plan(range: dict[str, Any] | list[int] | None = None, tracks: list[str] | None = None,
                format: str = "wav", folder: str = "", *, sample_rate: int | None = None,
                bit_depth: int | None = None, allow_silent: list[str] | bool = False,
                overwrite: bool = False, include_audio_tail: bool = False,
                bypass_effects: bool | None = None, expected_duration_s: float | None = None,
                duration_tolerance_s: float = 0.15, mode: str = "per_track",
                timeout_s: float = 300.0) -> dict[str, Any]:
    rng = parse_range(range)
    fmt = normalize_format(format)
    if not folder or not str(folder).strip():
        raise ValueError("folder is required")
    dest = Path(folder).expanduser()
    if not dest.is_absolute():
        raise ValueError("folder must be an absolute path or start with ~")
    dest = dest.resolve()
    if dest.exists() and not dest.is_dir():
        raise ValueError("folder exists and is not a directory")
    if any(part.lower().endswith(".logicx") for part in dest.parts):
        raise ValueError("Export outside Logic project bundles")
    if mode not in ("per_track", "all"):
        raise ValueError("mode must be 'per_track' or 'all'")
    if sample_rate is not None and (isinstance(sample_rate, bool) or int(sample_rate) != sample_rate or sample_rate <= 0):
        raise ValueError("sample_rate must be a positive integer")
    if bit_depth is not None:
        if bit_depth not in (16, 20, 24, 32) or fmt in ("mp3", "m4a"):
            raise ValueError("bit_depth must be 16, 20, 24 or 32 for an uncompressed or lossless format")
    for label, val in (("duration_tolerance_s", duration_tolerance_s), ("timeout_s", timeout_s)):
        if not math.isfinite(float(val)) or float(val) < 0 or (label == "timeout_s" and float(val) == 0):
            raise ValueError(f"Invalid {label}")
    if expected_duration_s is not None and (not math.isfinite(float(expected_duration_s)) or expected_duration_s <= 0):
        raise ValueError("expected_duration_s must be positive")

    ad = _adapter()
    ctx = ad.context()
    available = list(ctx["tracks"])
    if tracks is not None:
        if not isinstance(tracks, list) or not tracks:
            raise ValueError("tracks must be a non-empty list of track names, or null for all tracks")
        chosen = list(tracks)
    else:
        chosen = [t for t in available if t.strip().casefold() not in
                  ("master", "stereo out", "stereo output")]
    if not chosen:
        raise ValueError("No tracks to export")
    if len(set(chosen)) != len(chosen):
        raise ValueError("tracks contains duplicates")
    counts = Counter(available)
    for t in chosen:
        if counts[t] != 1:
            raise ValueError(f"Track {t!r} " + ("was not found" if counts[t] == 0 else "is ambiguous; rename duplicate tracks first"))
    silent = set(chosen) if allow_silent is True else set(allow_silent or [])
    unknown_silent = sorted(silent - set(chosen))
    if unknown_silent:
        raise ValueError(f"allow_silent contains tracks that are not being exported: {unknown_silent}")

    project_sr = ctx.get("sample_rate")
    if sample_rate is not None and project_sr is not None and int(sample_rate) != int(project_sr) and fmt not in ("mp3",):
        raise ValueError(f"Logic track export uses the project sample rate ({project_sr} Hz); requested {sample_rate} Hz")
    sr = int(sample_rate or project_sr) if (sample_rate or project_sr) else None

    warnings = []
    duration = expected_duration_s
    duration_source = "caller" if duration is not None else None
    if duration is None and rng:
        bpm = ctx.get("bpm")
        if bpm:
            beats = (rng["end_bar"] - rng["start_bar"]) * ctx.get("numerator", 4)
            duration = beats * (4.0 / ctx.get("denominator", 4)) * 60.0 / bpm
            duration_source = "saved project tempo and time signature"
            warnings.append("Expected duration uses the saved project tempo; tempo changes require expected_duration_s.")
        else:
            warnings.append("Project tempo is unknown; files will only be checked for consistent positive durations.")
    elif duration is None:
        warnings.append("Full-project export: files will be checked for consistent positive durations.")
    if sr is None:
        raise ValueError("Project sample rate is unknown; pass sample_rate")
    if not ctx["identity"].get("path"):
        warnings.append("Project is untitled; identity is based on its window title.")

    pid = store.new_id("export")
    files = []
    blockers = []
    names: set[str] = set()
    for i, t in enumerate(chosen, 1):
        base = safe_name(t)
        name = base + av.FORMATS[fmt]["ext"]
        if name.casefold() in names:
            name = f"{base}_{i}" + av.FORMATS[fmt]["ext"]
        names.add(name.casefold())
        p = dest / name
        old = _existing(p)
        if old and not overwrite:
            blockers.append(f"{name} already exists; create a new plan with overwrite=True to back it up and replace it")
        files.append({"track": t, "file": name, "path": str(p), "status": "pending",
                      "attempts": 0, "existing": old, "backup": None, "allow_silent": t in silent})
    manifest = dest / MANIFEST
    if manifest.exists():
        try:
            prior = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"Existing {MANIFEST} is unreadable; choose another folder") from exc
        if prior.get("plan_id") and not overwrite:
            blockers.append(f"{MANIFEST} already belongs to another export; choose another folder or use overwrite=True")
    plan = {
        "schema": 1, "plan_id": pid, "status": "planned", "created": time.time(),
        "project": ctx["identity"], "fingerprint": ad.fingerprint(), "range": rng,
        "format": fmt, "folder": str(dest), "manifest": str(manifest), "sample_rate": sr,
        "bit_depth": bit_depth, "include_audio_tail": bool(include_audio_tail),
        "bypass_effects": bypass_effects, "duration_s": duration, "duration_source": duration_source,
        "duration_tolerance_s": float(duration_tolerance_s), "mode": mode,
        "fallback_all": True, "overwrite": bool(overwrite), "timeout_s": float(timeout_s),
        "all_tracks": available, "files": files, "blockers": blockers, "warnings": warnings,
        "live_verified": LIVE_VERIFIED,
    }
    store.save(pid, "export", plan)
    return {"ok": not blockers, "dry_run": True, **plan}


def _persist(plan: dict[str, Any], manifest: bool = True) -> None:
    store.save(plan["plan_id"], "export", plan)
    if manifest:
        mapping = {
            "schema": 1, "plan_id": plan["plan_id"], "status": plan["status"],
            "project": plan["project"], "range": plan["range"], "format": plan["format"],
            "sample_rate": plan["sample_rate"], "folder": plan["folder"],
            "files": [{k: f.get(k) for k in ("file", "path", "track", "status", "attempts", "sha256",
                                            "verification", "source_file", "backup", "error")}
                      for f in plan["files"]],
            "live_verified": LIVE_VERIFIED,
        }
        store.write_json(Path(plan["manifest"]), mapping)


def _valid_completed(plan: dict[str, Any], f: dict[str, Any]) -> bool:
    p = Path(f["path"])
    if not f.get("sha256") or not p.is_file() or p.is_symlink():
        return False
    if store.sha256(p) != f["sha256"]:
        return False
    return bool(av.verify_file(p, plan, silence_allowed=f["allow_silent"])["ok"])


def _publish(plan: dict[str, Any], f: dict[str, Any], src: Path) -> None:
    dest = Path(f["path"])
    verification = av.verify_file(src, plan, silence_allowed=f["allow_silent"])
    f["verification"] = verification
    if not verification["ok"]:
        raise ValueError("; ".join(verification["errors"]))
    # Without a known range length, keep every stem aligned to the first verified stem.
    duration = verification["audio"]["duration_s"]
    if plan.get("duration_s") is None:
        ref = plan.get("reference_duration_s")
        if ref is not None and abs(duration - ref) > max(plan["duration_tolerance_s"], 0.25 if plan["format"] in ("mp3", "m4a") else 0):
            f["verification"]["ok"] = False
            f["verification"]["checks"]["duration"] = False
            raise ValueError(f"Duration {duration:.3f}s differs from other exported stems ({ref:.3f}s)")
        if ref is None:
            plan["reference_duration_s"] = duration
    current = _existing(dest)
    if current is not None:
        if not plan["overwrite"] or current != f.get("existing"):
            raise RuntimeError(f"Destination changed or already exists: {dest.name}")
    digest = store.sha256(src)
    f.update({"status": "publishing", "sha256": digest, "source_file": src.name})
    _persist(plan)
    if current is not None:
        backup = store.unique_backup_dir("stem-export") / dest.name
        store.move_into(dest, backup)
        f["backup"] = str(backup)
        _persist(plan)
    try:
        store.move_into(src, dest)
    except BaseException:
        if f.get("backup") and not dest.exists() and Path(f["backup"]).exists():
            store.move_into(Path(f["backup"]), dest)
        raise
    final = av.verify_file(dest, plan, silence_allowed=f["allow_silent"])
    f["verification"] = final
    if not final["ok"] or store.sha256(dest) != digest:
        raise RuntimeError("Published file failed verification")
    f["status"] = "verified"
    f.pop("error", None)


def _recover(plan: dict[str, Any], f: dict[str, Any]) -> bool:
    if f["status"] not in ("verified", "publishing"):
        return False
    if _valid_completed(plan, f):
        f["status"] = "verified"
        f.pop("error", None)
        return True
    if f["status"] == "publishing":
        # Publication may have stopped after moving the old file to backup.
        dest = Path(f["path"])
        if not dest.exists() and f.get("backup") and Path(f["backup"]).exists():
            store.move_into(Path(f["backup"]), dest)
            f["backup"] = None
    p = Path(f["path"])
    if p.exists() and f.get("sha256") and p.is_file() and store.sha256(p) == f["sha256"]:
        backup = store.unique_backup_dir("stem-export-invalid") / p.name
        store.move_into(p, backup)
        f["existing"] = None
    f["status"] = "pending"
    f.pop("sha256", None)
    return False


def _collect_staged(plan: dict[str, Any], result: dict[str, Any], track: str) -> dict[str, Path]:
    files = [Path(p) for p in result["files"]]
    if result["mode"] == "single":
        if len(files) != 1:
            raise RuntimeError(f"Expected one exported file for {track!r}, found {len(files)}")
        return {track: files[0]}
    pending = [f["track"] for f in plan["files"] if f["status"] != "verified"]
    return map_files(files, pending, plan["all_tracks"])


def _run(plan_id: str, resume: bool, confirm: bool, allow_changed_project: bool = False) -> dict[str, Any]:
    with store.locked(plan_id, "export"):
        plan = store.load(plan_id, "export")
        ad = _adapter()
        fp = ad.fingerprint()
        if fp["identity"] != plan["project"]:
            raise RuntimeError("The open Logic project differs from the export plan; nothing was exported")
        if plan["blockers"]:
            return {"ok": False, "dry_run": not confirm, "plan_id": plan_id,
                    "blockers": plan["blockers"], "live_verified": LIVE_VERIFIED}
        if not resume and plan["status"] != "planned":
            raise RuntimeError("This export has already started; use export_resume")
        changed = fp != plan.get("resume_fingerprint", plan["fingerprint"])
        if not confirm:
            return {"ok": True, "dry_run": True, "plan_id": plan_id, "status": plan["status"],
                    "project_changed": changed,
                    "files": [{"track": f["track"], "path": f["path"], "status": f["status"]} for f in plan["files"]],
                    "live_verified": LIVE_VERIFIED}
        if changed and not allow_changed_project:
            return {"ok": False, "dry_run": False, "plan_id": plan_id, "project_changed": True,
                    "error": "The project changed since this export was planned or last interrupted. "
                             "Create a new plan, or pass allow_changed_project=True to continue.",
                    "live_verified": LIVE_VERIFIED}

        dest = Path(plan["folder"])
        dest.mkdir(parents=True, exist_ok=True)
        manifest = Path(plan["manifest"])
        if manifest.is_symlink():
            raise RuntimeError("Refusing to write through a symbolic-link manifest")
        if manifest.exists():
            prior = json.loads(manifest.read_text(encoding="utf-8"))
            if prior.get("plan_id") != plan_id:
                if not plan["overwrite"]:
                    raise RuntimeError("Another export owns the destination manifest")
                backup = store.unique_backup_dir("stem-export") / MANIFEST
                store.move_into(manifest, backup)

        plan["status"] = "running"
        _persist(plan)
        state = None
        restoration: dict[str, Any] = {}
        interrupted: BaseException | None = None
        batch: dict[str, Path] = {}
        errors = []
        try:
            for f in plan["files"]:
                if resume and _recover(plan, f):
                    _persist(plan)
                    continue
                current = ad.fingerprint()
                if current["identity"] != plan["project"]:
                    raise RuntimeError("The open project changed during export")
                if resume and f["track"] not in batch and f.get("staged"):
                    staged = Path(f["staged"])
                    if staged.is_file() and _is_within(staged, dest) and store.sha256(staged) == f.get("staged_sha256"):
                        batch[f["track"]] = staged
                    f.pop("staged", None)
                    f.pop("staged_sha256", None)
                if state is None and f["track"] not in batch:
                    state = ad.begin(plan)
                f["status"] = "exporting"
                f["attempts"] += 1
                _persist(plan)
                try:
                    if f["track"] in batch:
                        src = batch.pop(f["track"])
                    else:
                        staging = dest / f"_logic-export-{plan_id}" / uuid.uuid4().hex[:10]
                        staging.mkdir(parents=True, exist_ok=False)
                        result = ad.export(plan, f["track"], staging)
                        mapped = _collect_staged(plan, result, f["track"])
                        if f["track"] not in mapped:
                            raise RuntimeError(f"Could not identify the exported file for track {f['track']!r}")
                        src = mapped.pop(f["track"])
                        batch.update(mapped)
                        if result["mode"] == "all":
                            # Persist remaining mapped files so an interruption can reuse them.
                            for other in plan["files"]:
                                if other["track"] in batch:
                                    other["staged"] = str(batch[other["track"]])
                                    other["staged_sha256"] = store.sha256(batch[other["track"]])
                            _persist(plan)
                    _publish(plan, f, src)
                    f.pop("staged", None)
                    f.pop("staged_sha256", None)
                except Exception as exc:
                    f["status"] = "failed" if f["status"] != "publishing" else "publishing"
                    f["error"] = str(exc)
                    errors.append({"track": f["track"], "error": str(exc)})
                _persist(plan)
                if f["status"] != "verified":
                    # Stop on UI errors; resume will retry this and later tracks.
                    break
                # Reuse staged files from a full export on the following iterations.
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                interrupted = exc
            errors.append({"error": str(exc) or type(exc).__name__})
        finally:
            if state is not None:
                try:
                    restoration = ad.end(state)
                except Exception as exc:
                    restoration = {"error": str(exc)}
            complete = all(f["status"] == "verified" for f in plan["files"])
            plan["status"] = "completed" if complete else "interrupted"
            try:
                plan["resume_fingerprint"] = ad.fingerprint()
            except Exception:
                pass
            _persist(plan)
        if interrupted is not None:
            raise interrupted
        if plan["status"] == "completed":
            import shutil
            shutil.rmtree(dest / f"_logic-export-{plan_id}", ignore_errors=True)
        restored_ok = all(v is not False for k, v in restoration.items() if k.endswith("_restored")) and "error" not in restoration
        return {"ok": plan["status"] == "completed" and restored_ok, "dry_run": False,
                "plan_id": plan_id, "status": plan["status"], "manifest": plan["manifest"],
                "files": [{"track": f["track"], "file": f["file"], "path": f["path"],
                           "status": f["status"], "verification": f.get("verification"),
                           **({"error": f["error"]} if f.get("error") else {})} for f in plan["files"]],
                "errors": errors, "restoration": restoration, "live_verified": LIVE_VERIFIED}


def export_run(plan_id: str, confirm: bool = False) -> dict[str, Any]:
    return _run(plan_id, resume=False, confirm=confirm)


def export_resume(plan_id: str, confirm: bool = False, allow_changed_project: bool = False) -> dict[str, Any]:
    """Continue an export. Verified files whose checksum still matches are kept."""
    return _run(plan_id, resume=True, confirm=confirm, allow_changed_project=allow_changed_project)
