"""Zero-keystroke Logic Pro 11.2.2 Bounce engine using macOS Accessibility (PyObjC)."""
from __future__ import annotations

from .locale_strings import ui as _L, read_ax as _locale_ax

import shutil
import time
import wave
from pathlib import Path
from typing import Any

import AppKit
import ApplicationServices as AS
from Foundation import NSNumber


DEFAULT_BOUNCE_DIRS = [
    Path.home() / "Music" / "Logic" / "Bounces",
]


def _attr(el: Any, name: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _locale_ax(el, name, val, AS) if err == 0 else None


def _children(el: Any) -> list[Any]:
    return list(_attr(el, "AXChildren") or [])


def _press(el: Any) -> int:
    from .master_guard import safe_ax_perform
    return safe_ax_perform(el, "AXPress")


def _set_attr(el: Any, name: str, value: Any) -> int:
    from .master_guard import safe_ax_set_attr
    return safe_ax_set_attr(el, name, value)


def _find_descendant(el: Any, predicate: Any, max_depth: int = 6, _depth: int = 0) -> Any | None:
    if predicate(el):
        return el
    if _depth >= max_depth:
        return None
    for ch in _children(el):
        found = _find_descendant(ch, predicate, max_depth, _depth + 1)
        if found is not None:
            return found
    return None


def _get_logic_app() -> tuple[Any, Any]:
    from .logic_app import find_running_logic_app
    _a = find_running_logic_app()
    apps = [_a] if _a is not None else []
    if not apps:
        raise RuntimeError("Logic Pro is not running")
    app = apps[0]
    app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    time.sleep(0.2)
    el = AS.AXUIElementCreateApplication(app.processIdentifier())
    try:
        AS.AXUIElementSetMessagingTimeout(el, 2.5)
    except Exception:
        pass
    return app, el


def _find_bounce_window(app_el: Any) -> Any | None:
    for w in list(_attr(app_el, "AXWindows") or []):
        title = _attr(w, "AXTitle") or ""
        ident = _attr(w, "AXIdentifier") or ""
        if _L("Bounce") in title and ident != "save-panel":
            return w
    return None


def _find_save_panel(app_el: Any) -> Any | None:
    for w in list(_attr(app_el, "AXWindows") or []):
        if (_attr(w, "AXIdentifier") or "") == "save-panel":
            return w
    return None


def _find_progress_window(app_el: Any) -> Any | None:
    for w in list(_attr(app_el, "AXWindows") or []):
        subrole = _attr(w, "AXSubrole") or ""
        title = (_attr(w, "AXTitle") or "").lower()
        if subrole == "AXDialog" and (_L("bounc") in title or _L("export") in title or _L("progress") in title):
            return w
        for ch in _children(w):
            if _attr(ch, "AXRole") == "AXProgressIndicator":
                return w
    return None


def _cancel_any_modal(app_el: Any) -> None:
    """Safely dismiss any open Bounce or Save dialog via AXPress Cancel (zero keystrokes)."""
    for finder in (_find_save_panel, _find_bounce_window):
        win = finder(app_el)
        if win is not None:
            btn = _find_descendant(
                win,
                lambda e: _attr(e, "AXRole") == "AXButton"
                and ((_attr(e, "AXTitle") or "") == _L("Cancel") or (_attr(e, "AXIdentifier") or "") == "CancelButton"),
                max_depth=3,
            )
            if btn is not None:
                _press(btn)
                time.sleep(0.25)


def _select_popup(pb: Any, target: str) -> str:
    """Select an item from an AXPopUpButton using AXPress / AXShowMenu (zero keystrokes)."""
    cur = _attr(pb, "AXValue")
    if cur == target:
        return str(cur)

    for action in ("AXPress", "AXShowMenu"):
        AS.AXUIElementPerformAction(pb, action)
        time.sleep(0.18)
        menus = [c for c in _children(pb) if _attr(c, "AXRole") == "AXMenu"]
        if not menus:
            continue
        items = _children(menus[0])
        matched = None
        for mi in items:
            if (_attr(mi, "AXTitle") or "") == target:
                matched = mi
                break
        if matched is not None:
            _press(matched)
            time.sleep(0.15)
            new_val = _attr(pb, "AXValue")
            if new_val == target:
                return str(new_val)
            # Some Logic popups need a second press if the menu just focused
            AS.AXUIElementPerformAction(pb, action)
            time.sleep(0.18)
            menus2 = [c for c in _children(pb) if _attr(c, "AXRole") == "AXMenu"]
            if menus2:
                for mi in _children(menus2[0]):
                    if (_attr(mi, "AXTitle") or "") == target:
                        _press(mi)
                        time.sleep(0.15)
                        break
            new_val = _attr(pb, "AXValue")
            if new_val == target:
                return str(new_val)
        else:
            # Close menu without changing value
            for mi in items:
                if (_attr(mi, "AXTitle") or "") == cur:
                    _press(mi)
                    time.sleep(0.1)
                    break
            avail = [_attr(mi, "AXTitle") for mi in items]
            raise ValueError(f"Popup item {target!r} not found; available: {avail}")

    raise RuntimeError(f"Failed to set popup to {target!r} (still {_attr(pb, 'AXValue')!r})")


def _parse_time_group(grp: Any) -> tuple[int, int, int, int]:
    val = str(_attr(grp, "AXValue") or "")
    parts = [int(p) for p in val.strip().split("	") if p.strip().lstrip("-").isdigit()][:4]
    if len(parts) != 4:
        raise RuntimeError(f"Unexpected Logic time group format: {val!r}")
    return parts[0], parts[1], parts[2], parts[3]


def _set_time_group(grp: Any, target_bar: int, target_beat: int = 1) -> tuple[int, int, int, int]:
    """Set a Logic Pro Start/End segmented AXGroup to exact (target_bar, target_beat, 1, 1) with zero keystrokes.

    Logic Pro 11.2.2's segmented AXSlider behaves as:
      - AXIncrement / AXDecrement on seg0 = +/-10 bars per call (~0.3 ms each)
      - AXUIElementSetAttributeValue(segN, 'AXValue', cur +/- 1) = +/-1 unit per call
    """
    from .master_guard import assert_time_group, safe_ax_perform
    sliders = assert_time_group(grp, "_set_time_group")
    seg0, seg1, seg2, seg3 = sliders[0], sliders[1], sliders[2], sliders[3]

    # 1. Coarse bar movement (+/-10 bars via AXIncrement / AXDecrement)
    for _ in range(1000):
        cur_bar, _, _, _ = _parse_time_group(grp)
        diff = target_bar - cur_bar
        if abs(diff) < 10:
            break
        steps = abs(diff) // 10
        action = "AXIncrement" if diff > 0 else "AXDecrement"
        prev_bar = cur_bar
        for _ in range(min(steps, 100)):
            safe_ax_perform(seg0, action)
        new_bar, _, _, _ = _parse_time_group(grp)
        if new_bar == prev_bar:
            break  # clamped

    # 2. Fine bar movement (+/-1 bar via AXValue = cur +/- 1 bar in Logic ticks)
    PER_BEAT = 4123168604160  # 960 << 32
    PER_BAR = PER_BEAT * 4
    for _ in range(40):
        cur_bar, _, _, _ = _parse_time_group(grp)
        diff = target_bar - cur_bar
        if diff == 0:
            break
        cur_raw = int(_attr(seg0, "AXValue"))
        _set_attr(seg0, "AXValue", NSNumber.numberWithLongLong_(cur_raw + (PER_BAR if diff > 0 else -PER_BAR)))
        new_bar, _, _, _ = _parse_time_group(grp)
        if new_bar == cur_bar:
            break  # clamped

    # 3. Beat, division, tick alignment to (target_beat, 1, 1)
    step_map = {1: PER_BEAT, 2: PER_BEAT // 4, 3: 1 << 32}
    for seg, idx, want in ((seg1, 1, target_beat), (seg2, 2, 1), (seg3, 3, 1)):
        step_val = step_map[idx]
        for _ in range(30):
            cur_tuple = _parse_time_group(grp)
            diff = want - cur_tuple[idx]
            if diff == 0:
                break
            cur_raw = int(_attr(seg, "AXValue"))
            _set_attr(seg, "AXValue", NSNumber.numberWithLongLong_(cur_raw + (step_val if diff > 0 else -step_val)))
            if _parse_time_group(grp)[idx] == cur_tuple[idx]:
                break

    return _parse_time_group(grp)


def _snapshot_files(dirs: list[Path]) -> dict[Path, tuple[float, int]]:
    snap: dict[Path, tuple[float, int]] = {}
    for d in dirs:
        if d.is_dir():
            for p in d.iterdir():
                if p.is_file():
                    st = p.stat()
                    snap[p] = (st.st_mtime, st.st_size)
    return snap


def _wav_render_complete(path: Path) -> bool | None:
    """True when a WAV bounce has its final size, False while Logic is still writing it.

    Logic writes the header up front, appends audio, optionally extends the data for
    Include Audio Tail, and finally appends metadata chunks (LGWV, bext, ...).
    Before that last append the file size equals the RIFF size + 8 and also equals the
    end of the data chunk. After it, the file size still equals the RIFF size + 8 but is
    larger than the end of the data chunk. Returns None when the header cannot be read.
    """
    import struct
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        size = path.stat().st_size
    except OSError:
        return None
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return None
    riff_size = struct.unpack("<I", head[4:8])[0]
    if size != riff_size + 8 or size <= 1024:
        return False
    i = 12
    data_end = None
    while i + 8 <= len(head):
        cid = head[i:i + 4]
        sz = struct.unpack("<I", head[i + 4:i + 8])[0]
        if cid == b"data":
            data_end = i + 8 + sz
            break
        i += 8 + sz + (sz & 1)
    if data_end is None:
        return None
    return size > data_end


def _logic_dialog_windows() -> list[str] | None:
    """On-screen Logic Pro dialog window names via CoreGraphics (fast while Logic renders), or None."""
    try:
        import Quartz
    except Exception:
        return None
    try:
        info = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    except Exception:
        return None
    names = []
    for w in info:
        from .logic_app import is_logic_process_name
        if is_logic_process_name(w.get("kCGWindowOwnerName")) and int(w.get("kCGWindowLayer") or 0) != 0:
            names.append(str(w.get("kCGWindowName") or ""))
    return names


def _wait_for_new_bounce(
    dirs: list[Path],
    before: dict[Path, tuple[float, int]],
    expected_stem: str,
    ext: str,
    timeout_s: float = 120.0,
) -> Path:
    deadline = time.time() + timeout_s
    candidate: Path | None = None
    last_size = -1
    stable_since = 0.0

    while time.time() < deadline:
        # Check exact expected filename first, then any newly created/updated file with matching ext
        for d in dirs:
            if not d.is_dir():
                continue
            exact = d / f"{expected_stem}{ext}"
            if exact.is_file():
                st = exact.stat()
                prev = before.get(exact)
                if prev is None or st.st_mtime > prev[0]:
                    candidate = exact
                    break
            for p in d.iterdir():
                if p.is_file() and p.suffix.lower() == ext.lower():
                    st = p.stat()
                    prev = before.get(p)
                    if prev is None or st.st_mtime > prev[0]:
                        candidate = p
                        break
            if candidate is not None:
                break

        if candidate is not None and candidate.is_file():
            size = candidate.stat().st_size
            complete = _wav_render_complete(candidate) if ext.lower() == ".wav" else None
            if complete:
                return candidate
            if complete is None and size > 0 and size == last_size:
                if time.time() - stable_since >= 0.5:
                    return candidate
            elif size != last_size:
                last_size = size
                stable_since = time.time()
        time.sleep(0.05 if ext.lower() == ".wav" else 0.2)

    raise TimeoutError(f"Timed out waiting for bounced {ext} file in {[str(d) for d in dirs]}")


def _read_wav_meta(path: Path) -> dict[str, Any]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.getnframes()
        return {
            "sample_rate": sr,
            "channels": ch,
            "bit_depth": sw * 8,
            "duration_s": round(frames / sr, 3) if sr else 0.0,
        }


DELIVERY_AUTO_THRESHOLD_BYTES = 100 * 1024 * 1024


def create_delivery_m4a(
    wav_path: str | Path,
    output_path: str | Path | None = None,
    bitrate: int = 320000,
) -> dict[str, Any]:
    """Convert a rendered audio file to a 320 kbps AAC .m4a delivery copy via macOS afconvert."""
    import subprocess
    src = Path(wav_path).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"Source audio file not found for delivery copy: {src}")
    dst = Path(output_path).expanduser() if output_path else src.with_suffix(".m4a")
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["/usr/bin/afconvert", "-f", "m4af", "-d", "aac", "-b", str(int(bitrate)), str(src), str(dst)]
    cp = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=180)
    if cp.returncode != 0 or not dst.is_file() or dst.stat().st_size < 1024:
        raise RuntimeError(f"afconvert failed (rc={cp.returncode}): {(cp.stderr or cp.stdout).strip()}")
    return {
        "path": str(dst),
        "size_bytes": dst.stat().st_size,
        "format": "m4a",
        "codec": "aac",
        "bitrate": int(bitrate),
    }


def find_soloed_tracks(app_el: Any) -> list[str]:
    """Return names of any soloed channel strips in Logic's Mixer via AX."""
    soloed: list[str] = []
    try:
        from .plugins import _get_mixer_layout_area
        area = _get_mixer_layout_area(app_el)
        for strip in _children(area):
            strip_name = None
            is_solo = False
            for ch in _children(strip):
                role = str(_attr(ch, "AXRole") or "")
                desc = str(_attr(ch, "AXDescription") or _attr(ch, "AXTitle") or "").strip().lower()
                if role == "AXTextField" and desc == "name":
                    strip_name = str(_attr(ch, "AXValue") or "").strip()
                elif role in ("AXButton", "AXCheckBox") and desc == "solo":
                    val = _attr(ch, "AXValue")
                    if isinstance(val, str):
                        is_solo = val.strip().lower() in ("on", "true", "1", "yes")
                    else:
                        is_solo = bool(val)
            if is_solo:
                soloed.append(strip_name or str(_attr(strip, "AXDescription") or "Unknown"))
    except Exception:
        pass
    return soloed


def _read_save_panel_folder(save_panel: Any, extra_dirs: list[Path] | None = None) -> tuple[str | None, Path | None]:
    """Read back the current folder shown in Logic's NSSavePanel (PathTextField or where popup)."""
    pf = _find_descendant(
        save_panel,
        lambda e: _attr(e, "AXRole") in ("AXTextField", "AXComboBox")
        and (_attr(e, "AXIdentifier") or "") == "PathTextField",
        max_depth=6,
    )
    if pf is not None:
        v = str(_attr(pf, "AXValue") or "").strip()
        if v:
            p = Path(v).expanduser()
            return v, (p if p.is_dir() else None)
    wp = _find_descendant(
        save_panel,
        lambda e: _attr(e, "AXRole") == "AXPopUpButton"
        and (_attr(e, "AXIdentifier") or "") in ("where popup", "WherePopup"),
        max_depth=6,
    )
    if wp is not None:
        label = str(_attr(wp, "AXValue") or _attr(wp, "AXTitle") or "").strip()
        if label:
            home = Path.home()
            candidates: list[Path] = [
                *(extra_dirs or []),
                home / "Music" / "Logic" / "Bounces",
                home / "Music" / "Logic",
                home / "Desktop",
                home / "Documents",
                home / "Downloads",
                home / "Music",
                home,
            ]
            for c in candidates:
                if c.is_dir() and c.name.lower() == label.lower():
                    return label, c
            return label, None
    return None, None


def bounce_section(
    start_bar: int,
    end_bar: int,
    output_path: str | None = None,
    file_format: str = "wav",
    mode: str = "Offline",
    normalize: str = "Off",
    include_audio_tail: bool = False,
    start_beat: int = 1,
    end_beat: int = 1,
    bit_depth: str | None = None,
    sample_rate: str | None = None,
    timeout_s: float = 120.0,
    delivery_copy: bool | str = False,
    allow_solo: bool = False,
) -> dict[str, Any]:
    """Bounce a bar range from the open Logic Pro project. Refuses if tracks are soloed unless allow_solo=True."""
    if end_bar < start_bar or (end_bar == start_bar and end_beat <= start_beat):
        raise ValueError("end_bar/end_beat must be after start_bar/start_beat")

    fmt = file_format.lower().lstrip(".")
    if fmt not in ("wav", "aiff", "caf", "mp3"):
        raise ValueError("file_format must be one of: wav, aiff, caf, mp3")

    ext_map = {"wav": ".wav", "aiff": ".aif", "caf": ".caf", "mp3": ".mp3"}
    file_type_map = {"wav": "WAVE", "aiff": "AIFF", "caf": "CAF"}
    ext = ext_map[fmt]

    if output_path:
        dest_path = Path(output_path).expanduser()
        if dest_path.suffix.lower() != ext:
            dest_path = dest_path.with_suffix(ext)
        filename_stem = dest_path.stem
    else:
        dest_path = None
        filename_stem = f"bounce_{start_bar}_{end_bar}_{int(time.time())}"

    t_start = time.time()
    _, app_el = _get_logic_app()

    # Task 5.2: check for stray soloed tracks before bouncing
    soloed = find_soloed_tracks(app_el)
    if soloed and not allow_solo:
        raise ValueError(
            f"Refusing to bounce: soloed track(s) detected: {soloed}. "
            "Unsolo them first or pass allow_solo=True."
        )

    # Open File > Bounce > Project or Section… via AXPress
    menu_bar = _attr(app_el, "AXMenuBar")
    file_mbi = [m for m in _children(menu_bar) if _attr(m, "AXTitle") == _L("File")][0]
    bounce_mi = [m for m in _children(_children(file_mbi)[0]) if _attr(m, "AXTitle") == _L("Bounce")][0]
    proj_mi = [
        m for m in _children(_children(bounce_mi)[0])
        if (_attr(m, "AXTitle") or "").startswith(_L("Project or Section"))
    ][0]
    _press(proj_mi)

    # Wait for Bounce dialog
    bw = None
    for _ in range(30):
        bw = _find_bounce_window(app_el)
        if bw is not None:
            break
        time.sleep(0.1)
    if bw is None:
        raise RuntimeError("Logic Pro Bounce dialog did not open")

    try:
        # 1. Configure Destination checkboxes
        table = _find_descendant(bw, lambda e: _attr(e, "AXRole") == "AXTable", max_depth=3)
        if table is None:
            raise RuntimeError("Destination table not found in Bounce dialog")

        want_uncomp = fmt in ("wav", "aiff", "caf")
        want_mp3 = fmt == "mp3"
        for row in _children(table):
            if _attr(row, "AXRole") != "AXRow":
                continue
            cb = _find_descendant(row, lambda e: _attr(e, "AXRole") == "AXCheckBox", max_depth=2)
            if cb is None:
                continue
            desc = _attr(cb, "AXDescription") or ""
            cur = bool(_attr(cb, "AXValue"))
            if desc == _L("Uncompressed") and cur != want_uncomp:
                _press(cb)
                time.sleep(0.12)
            elif desc == _L("MP3") and cur != want_mp3:
                _press(cb)
                time.sleep(0.12)
            elif desc in (_L("M4A"), _L("Burn to CD / DVD")) and cur:
                _press(cb)
                time.sleep(0.12)

        # 2. Configure Uncompressed File Type / Bit Depth / Sample Rate
        if want_uncomp:
            opts_grp = [
                c for c in _children(bw)
                if _attr(c, "AXRole") == "AXGroup" and not isinstance(_attr(c, "AXValue"), str)
            ][0]
            for ch in _children(opts_grp):
                if _attr(ch, "AXRole") != "AXPopUpButton":
                    continue
                ident = _attr(ch, "AXIdentifier") or ""
                if ident == "_NS:773":  # File Type:
                    _select_popup(ch, file_type_map[fmt])
                elif ident == "_NS:810" and bit_depth:  # Bit Depth:
                    _select_popup(ch, bit_depth)
                elif ident == "_NS:835" and sample_rate:  # Sample Rate:
                    _select_popup(ch, sample_rate)

        # 3. Set Start and End bar/beat
        time_groups = [
            c for c in _children(bw)
            if _attr(c, "AXRole") == "AXGroup"
            and isinstance(_attr(c, "AXValue"), str)
            and _attr(c, "AXValue").startswith("\t")
        ]
        if len(time_groups) < 2:
            raise RuntimeError(f"Expected 2 time groups (Start/End), found {len(time_groups)}")
        start_grp, end_grp = time_groups[0], time_groups[1]

        _, _, _, _ = _parse_time_group(start_grp)
        cur_end_bar, _, _, _ = _parse_time_group(end_grp)

        # Order Start/End so neither clamps the other
        if end_bar > cur_end_bar:
            actual_end = _set_time_group(end_grp, end_bar, end_beat)
            actual_start = _set_time_group(start_grp, start_bar, start_beat)
        else:
            actual_start = _set_time_group(start_grp, start_bar, start_beat)
            actual_end = _set_time_group(end_grp, end_bar, end_beat)

        # 4. Set Mode, Normalize, and Include Audio Tail
        for ch in _children(bw):
            role = _attr(ch, "AXRole")
            ident = _attr(ch, "AXIdentifier") or ""
            title = _attr(ch, "AXTitle") or ""
            if role == "AXPopUpButton":
                if ident == "_NS:295":  # Mode:
                    _select_popup(ch, mode)
                elif ident == "_NS:710":  # Normalize:
                    _select_popup(ch, normalize)
            elif role == "AXCheckBox" and title == _L("Include Audio Tail"):
                if bool(_attr(ch, "AXValue")) != include_audio_tail:
                    _press(ch)
                    time.sleep(0.08)

        # 5. Click OK to open Save panel
        ok_btn = [c for c in _children(bw) if _attr(c, "AXRole") == "AXButton" and _attr(c, "AXTitle") == _L("OK")][0]
        _press(ok_btn)

        save_panel = None
        for _ in range(30):
            save_panel = _find_save_panel(app_el)
            if save_panel is not None:
                break
            time.sleep(0.1)
        if save_panel is None:
            raise RuntimeError("Logic Pro Save panel did not open after clicking OK")

        # Task 5.1: navigate Save panel to requested folder, read back the panel's folder, and watch all candidate dirs
        save_folder_nav: dict[str, Any] = {}
        extra_dirs: list[Path] = []
        if dest_path is not None:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            extra_dirs.append(dest_path.parent)
            try:
                from . import file_ops as _file_ops
                from . import popup_menu as _pm
                _b = _pm.LiveAXBackend(app_el)
                save_folder_nav = _file_ops.navigate_save_panel_dir(_b, save_panel, dest_path.parent)
            except Exception as _nav_exc:
                save_folder_nav = {"navigated": False, "error": str(_nav_exc)}
        try:
            from .save import get_open_project
            _pinfo = get_open_project(timeout_s=1.5)
            if isinstance(_pinfo, dict) and _pinfo.get("project_path"):
                _proj_b = Path(str(_pinfo["project_path"])) / "Bounces"
                if _proj_b.is_dir():
                    extra_dirs.append(_proj_b)
        except Exception:
            pass
        panel_label, panel_dir = _read_save_panel_folder(save_panel, extra_dirs=extra_dirs)
        if panel_dir is not None:
            extra_dirs.append(panel_dir)
        # Deduplicate watch_dirs: requested folder + read-back panel folder + project Bounces + defaults + common folders
        watch_dirs: list[Path] = []
        _seen_dirs: set[Path] = set()
        for _d in [
            *extra_dirs,
            *DEFAULT_BOUNCE_DIRS,
            Path.home() / "Desktop",
            Path.home() / "Documents",
            Path.home() / "Downloads",
        ]:
            try:
                _rd = _d.expanduser().resolve()
            except Exception:
                continue
            if _rd.is_dir() and _rd not in _seen_dirs:
                _seen_dirs.add(_rd)
                watch_dirs.append(_rd)
        before_snap = _snapshot_files(watch_dirs)

        # Set filename in saveAsNameTextField via AXValue (zero keystrokes)
        name_field = _find_descendant(
            save_panel,
            lambda e: _attr(e, "AXRole") == "AXTextField"
            and (_attr(e, "AXIdentifier") or "") == "saveAsNameTextField",
            max_depth=4,
        )
        if name_field is None:
            raise RuntimeError("saveAsNameTextField not found in Save panel")
        _set_attr(name_field, "AXValue", filename_stem)
        time.sleep(0.1)

        bounce_btn = _find_descendant(
            save_panel,
            lambda e: _attr(e, "AXRole") == "AXButton"
            and ((_attr(e, "AXIdentifier") or "") == "OKButton" or (_attr(e, "AXTitle") or "") == _L("Bounce")),
            max_depth=4,
        )
        if bounce_btn is None:
            raise RuntimeError("Bounce button not found in Save panel")
        _press(bounce_btn)

        # Wait for the bounced file to appear and stop growing. While Logic renders, Accessibility
        # queries stall for about 1 s each, so polling the file avoids that cost. Then confirm the
        # progress dialog has closed.
        deadline = time.time() + timeout_s
        bounced_file = _wait_for_new_bounce(watch_dirs, before_snap, filename_stem, ext, timeout_s=max(10.0, deadline - time.time()))
        header_complete = ext.lower() == ".wav" and _wav_render_complete(bounced_file) is True
        time.sleep(0.05)
        # Confirm the progress dialog has closed. CoreGraphics window listing stays fast while
        # Logic renders; Accessibility queries stall for about 1 s each during rendering.
        cg_deadline = min(deadline, time.time() + 10.0)
        used_cg = header_complete
        while not header_complete and time.time() < cg_deadline:
            dialogs = _logic_dialog_windows()
            if dialogs is None:
                break
            used_cg = True
            if not dialogs:
                break
            time.sleep(0.05)
        if not used_cg:
            while time.time() < deadline:
                if _find_save_panel(app_el) is None and _find_progress_window(app_el) is None:
                    break
                time.sleep(0.2)

        saved_by_logic_path = str(bounced_file)
        final_path = bounced_file
        if dest_path is not None and dest_path.resolve() != bounced_file.resolve():
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(bounced_file), str(dest_path))
            final_path = dest_path

        bounce_time_s = round(time.time() - t_start, 2)
        result: dict[str, Any] = {
            "path": str(final_path),
            "saved_by_logic_path": saved_by_logic_path,
            "save_panel_folder": panel_label,
            "save_folder_nav": save_folder_nav,
            "soloed_tracks": soloed,
            "size_bytes": final_path.stat().st_size,
            "format": fmt,
            "mode": mode,
            "normalize": normalize,
            "start": f"{actual_start[0]} {actual_start[1]} {actual_start[2]} {actual_start[3]}",
            "end": f"{actual_end[0]} {actual_end[1]} {actual_end[2]} {actual_end[3]}",
            "bounce_time_s": bounce_time_s,
        }
        if fmt == "wav":
            result.update(_read_wav_meta(final_path))
        exceeds_100mb = result["size_bytes"] > DELIVERY_AUTO_THRESHOLD_BYTES
        result["exceeds_100mb"] = exceeds_100mb
        want_delivery = (
            delivery_copy is True
            or (isinstance(delivery_copy, str) and delivery_copy.strip().lower() in ("always", "true", "1", "yes"))
            or (isinstance(delivery_copy, str) and delivery_copy.strip().lower() == "auto" and exceeds_100mb)
        )
        if want_delivery and fmt in ("wav", "aiff", "caf"):
            result["delivery_copy"] = create_delivery_m4a(final_path)
        return result
    except Exception:
        _cancel_any_modal(app_el)
        raise

