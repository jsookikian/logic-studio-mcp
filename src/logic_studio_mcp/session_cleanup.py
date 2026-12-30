"""Planned, individually selectable session cleanup with verification and undo.

Not yet live-verified.
"""
from __future__ import annotations

from .locale_strings import ui as _L

import os
import shutil
import time
from collections import Counter
from pathlib import Path
from typing import Any

from . import plan_store as store
from . import session_audit as audit

LIVE_VERIFIED = False


def find_candidates(name: str, roots: list[Path], limit_entries: int = 20000) -> list[Path]:
    found: dict[str, Path] = {}
    seen = 0
    visited: set[str] = set()
    for root in roots:
        root = root.expanduser()
        if not root.is_dir():
            continue
        for base, dirs, files in os.walk(root):
            key = str(Path(base).resolve())
            if key in visited:
                dirs[:] = []
                continue
            visited.add(key)
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            seen += len(files) + len(dirs) + 1
            if name in files:
                p = (Path(base) / name).resolve()
                if p.is_file():
                    found[str(p)] = p
            if seen >= limit_entries:
                return list(found.values())
    return list(found.values())


def build_fixes(snapshot: dict[str, Any], report: dict[str, Any], *,
                inputs: dict[str, str] | None = None, search_dirs: list[str] | None = None,
                include_deletions: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    strips = snapshot.get("strips") or []
    by_index = {s.get("index"): s for s in strips}
    counts = Counter(audit.norm(s["name"]) for s in strips)
    used = {audit.norm(s["name"]) for s in strips}
    used.update(audit.norm(h["name"]) for h in snapshot.get("headers") or [])
    inputs = inputs or {}
    fixes: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    proj = (snapshot.get("project") or {}).get("path")

    def add(f: dict[str, Any], action: str, description: str, before: Any, after: Any,
            *, reversible: bool = True, manual_name: bool = False, **params: Any) -> None:
        s = by_index.get(f.get("strip_index")) if "strip_index" in f else None
        target = None
        if s is not None:
            target = {"name": s["name"], "index": s.get("index"), "header_index": s.get("header_index"),
                      "occurrence": sum(1 for x in strips if x.get("index", 0) < s.get("index", 0)
                                        and audit.norm(x["name"]) == audit.norm(s["name"]))}
        fixes.append({"id": f"fix{len(fixes) + 1}", "finding_id": f["id"], "category": f["category"],
                      "action": action, "track": f.get("track"), "target": target,
                      "description": description, "before": before, "after": after,
                      "reversible": reversible, "selected": False, "status": "pending", "params": params})

    for f in report["findings"]:
        c = f["category"]
        d = f.get("details") or {}
        s = by_index.get(f.get("strip_index")) if "strip_index" in f else None
        if f.get("protected") or (s is not None and audit.is_master(s["name"])):
            manual.append({"finding_id": f["id"], "reason": "Master is read-only."})
            continue

        if c == "duplicate_name":
            if s is None:
                manual.append({"finding_id": f["id"], "reason": "Duplicate track is not visible in the Mixer."})
                continue
            group = [x for x in strips if audit.norm(x["name"]) == audit.norm(s["name"])]
            for x in group[1:]:
                if x.get("header_index") is None:
                    manual.append({"finding_id": f["id"], "reason": f"Duplicate Mixer-only strip {x['name']!r} must be renamed manually."})
                    continue
                n = 2
                while audit.norm(f"{x['name']} {n}") in used:
                    n += 1
                new = f"{x['name']} {n}"
                used.add(audit.norm(new))
                add({**f, "strip_index": x["index"], "track": x["name"]}, "rename",
                    f"Rename duplicate {x['name']!r} to {new!r}.", x["name"], new)
            continue

        if c in ("missing_audio", "offline_audio"):
            if not proj:
                continue
            p = Path(proj)
            dest = p / "Media" / "Audio Files" / d["name"]
            roots = [Path(x).expanduser() for x in (search_dirs or [])]
            if not roots:
                roots = [p / "Media", p.parent / "Audio Files"]
            cands = find_candidates(d["name"], roots)
            if d.get("local_copy"):
                manual.append({"finding_id": f["id"], "reason": "A local copy exists; relink the absolute reference in Logic's Project Audio window.",
                               "candidates": [d["local_copy"]]})
                continue
            if Path(d["reference"]).is_absolute() or str(d["reference"]).startswith("file://"):
                manual.append({"finding_id": f["id"], "reason": "Relink this external reference in Logic's Project Audio window, or reconnect its volume.",
                               "candidates": [str(x) for x in cands]})
                continue
            # Restore to the location Logic expects for this relative reference.
            ref = Path(d["reference"])
            if len(ref.parts) > 1 and ref.parts[0] in ("Audio Files", "Media"):
                dest = (p / "Media" / ref) if ref.parts[0] == "Audio Files" else (p / ref)
            unique_content = {}
            for x in cands:
                try:
                    unique_content.setdefault(store.sha256(x), x)
                except OSError:
                    continue
            if len(unique_content) != 1 or dest.exists():
                manual.append({"finding_id": f["id"],
                               "reason": "No unique replacement file was found. Pass search_dirs to look elsewhere.",
                               "candidates": [str(x) for x in cands]})
                continue
            digest, source = next(iter(unique_content.items()))
            if c == "missing_audio" or c == "offline_audio":
                add(f, "restore_audio", f"Copy {source.name!r} into the project media folder.", False, True,
                    source=str(source), destination=str(dest), sha256=digest)
            continue

        if c == "unsaved":
            manual.append({"finding_id": f["id"], "reason": "Save the project yourself, or explicitly call save_project."})
            continue
        if c == "unused_bus":
            manual.append({"finding_id": f["id"], "reason": "Create a receiver or change the routing; individual orphan sends have their own fixes."})
            continue
        if s is None:
            manual.append({"finding_id": f["id"], "reason": "No channel strip target is available."})
            continue
        if counts[audit.norm(s["name"])] > 1:
            manual.append({"finding_id": f["id"], "reason": "Resolve the duplicate track names, then create a new cleanup plan."})
            continue

        name = s["name"]
        protected_output = audit.is_output(s)
        if c == "muted_track":
            add(f, "mute", f"Unmute {name!r}.", True, False)
        elif c == "hidden_track":
            add(f, "hide", f"Unhide {name!r}.", True, False)
        elif c == "empty_track" and not protected_output and s.get("has_header"):
            add(f, "power", f"Turn off empty track {name!r}, keeping it available for later.", True, False)
            if include_deletions:
                add(f, "delete", f"Delete empty track {name!r}.", True, False, reversible=False, category=c)
        elif c == "unused_aux":
            if not s.get("muted"):
                add(f, "mute", f"Mute unused aux {name!r}.", False, True)
            if include_deletions and s.get("region_count") in (0, None) and (
                    not s.get("has_header") or s.get("region_count") == 0):
                add(f, "delete", f"Delete unused aux {name!r}.", True, False, reversible=False, category=c)
        elif c == "orphan_send":
            snd = d["send"]
            if not snd.get("bypassed"):
                add(f, "send_bypass", f"Bypass orphan send {snd['index']} on {name!r}.", False, True,
                    send_index=snd["index"], bus=snd.get("bus"))
        elif c == "bypassed_plugin":
            add(f, "plugin_bypass", f"Enable {d['plugin']} on {name!r}.", True, False,
                slot=d["slot"], plugin=d["plugin"])
        elif c in ("over_level", "clipping"):
            if protected_output:
                manual.append({"finding_id": f["id"], "reason": "Lower the tracks feeding this output, or adjust the output manually."})
                continue
            level = audit.db(s.get("fader_db"))
            if level is None:
                manual.append({"finding_id": f["id"], "reason": "Fader level is not readable."})
                continue
            if any(x["action"] == "fader" and x["track"] == name for x in fixes):
                continue
            if c == "clipping":
                peak = d.get("peak_db")
                reduction = max(3.0, (float(peak) + 1.0) if peak is not None else 3.0)
                target_db = min(level - reduction, float(d.get("ceiling_db", 0.0)))
            else:
                target_db = float(d.get("ceiling_db", 0.0))
            target_db = max(-60.0, round(target_db, 1))
            if target_db < level:
                add(f, "fader", f"Lower {name!r} fader from {level:g} to {target_db:g} dB.", level, target_db)
        elif c == "no_input":
            if name in inputs and str(inputs[name]).strip():
                add(f, "input", f"Set input of {name!r} to {inputs[name]!r}.", s.get("input"), inputs[name])
            else:
                manual.append({"finding_id": f["id"], "reason": "Choose an input and pass inputs={track: input} to plan this fix."})
        elif c == "heavy_chain":
            if s.get("has_header") and not protected_output and not s.get("frozen"):
                add(f, "freeze", f"Freeze {name!r} to reduce processing load.", False, True)
            else:
                manual.append({"finding_id": f["id"], "reason": "This channel strip cannot be frozen here."})
    return fixes, manual


# ---------------------------------------------------------------------------
# Live adapter
# ---------------------------------------------------------------------------

class LiveCleanup:
    def project(self) -> dict[str, Any]:
        from .save import get_open_project
        return get_open_project()

    def _b(self) -> Any:
        from . import popup_menu as pm
        from .plugins import _get_logic_app
        _, app = _get_logic_app(activate=False)
        return pm.AXBackend(app)

    def _strips(self, b: Any) -> list[tuple[Any, str]]:
        from .architecture import _strip_name
        la = audit._mixer_passive(b)
        if la is None:
            raise RuntimeError("The Mixer is not visible")
        return [(e, str(_strip_name(e)).strip()) for e in b.children(la) if b.role(e) == "AXLayoutItem"]

    def _strip(self, b: Any, fix: dict[str, Any]) -> Any:
        t = fix["target"]
        name = t["name"]
        if fix["action"] == "rename":
            # Resolve through the exact track header so duplicate names are distinguishable.
            hs = self._header(b, fix)
            raise_if = hs is None
            if raise_if:
                raise RuntimeError("Track header not found")
        matches = [e for e, n in self._strips(b) if n == name]
        if len(matches) != 1:
            raise RuntimeError(f"Expected one channel strip named {name!r}, found {len(matches)}")
        return matches[0]

    def _header(self, b: Any, fix: dict[str, Any], deleting: bool = False) -> Any:
        from .appearance import _track_headers
        t = fix["target"]
        hs = _track_headers(b.app)
        names = [audit.header_name(b.attr(h, "AXDescription")) for h in hs]
        idx = t.get("header_index")
        if fix["action"] == "rename":
            if idx is None or idx >= len(hs):
                raise RuntimeError("Track header is no longer available")
            expected = t.get("header_state", t["name"])
            if names[idx] != expected:
                # The state reader calls this with either the original or renamed value.
                raise HeaderMismatch(names[idx])
            return hs[idx]
        matches = [h for h, n in zip(hs, names) if n == t["name"]]
        if len(matches) != 1:
            raise RuntimeError(f"Expected one track header named {t['name']!r}, found {len(matches)}")
        return matches[0]

    def _control(self, b: Any, parent: Any, labels: tuple[str, ...]) -> Any:
        for ch in b.children(parent):
            if audit.norm(b.attr(ch, "AXDescription")) in labels:
                return ch
        raise RuntimeError(f"Control {labels[0]!r} is not exposed")

    def read(self, fix: dict[str, Any]) -> Any:
        a = fix["action"]
        if a == "restore_audio":
            p = Path(fix["params"]["destination"])
            if not p.exists():
                return False
            return True if store.sha256(p) == fix["params"]["sha256"] else "different file"
        b = self._b()
        t = fix["target"]
        if a == "rename":
            from .appearance import _track_headers
            hs = _track_headers(b.app)
            idx = t["header_index"]
            if idx is None or idx >= len(hs):
                return None
            return audit.header_name(b.attr(hs[idx], "AXDescription"))
        if a == "delete":
            return any(n == t["name"] for _, n in self._strips(b))
        if a in ("power", "freeze", "hide"):
            from .advanced import _find_header_toggle
            h = self._header(b, fix)
            keys = {"power": ("on/off", "power", "track on"), "freeze": ("freeze",), "hide": ("hide",)}[a]
            btn = _find_header_toggle(h, keys)
            if btn is None:
                if a == "hide" and _hide_view_inactive(b):
                    return False
                if a in ("power", "freeze"):
                    return fix.get("_known", None)
                return None
            return audit._bool(b.attr(btn, "AXValue"))
        strip = self._strip(b, fix)
        if a == "mute":
            return audit._bool(b.attr(self._control(b, strip, (_L("mute"),)), "AXValue"))
        if a == "fader":
            el = self._control(b, strip, (_L("volume fader level"),))
            v = audit.db(b.attr(el, "AXTitle"))
            return v if v is not None else audit.db(b.attr(el, "AXValueDescription"))
        if a == "input":
            return audit.read_strip_io(b, strip, True).get("input")
        if a == "plugin_bypass":
            from .plugins import _get_strip_plugins
            p = fix["params"]
            for plug in _get_strip_plugins(strip):
                if plug["slot"] == p["slot"] and plug["name"] == p["plugin"]:
                    return bool(plug["bypassed"])
            raise RuntimeError("Plugin chain changed since the plan was made")
        if a == "send_bypass":
            from .routing import _get_strip_sends
            p = fix["params"]
            for snd in _get_strip_sends(strip):
                if snd["index"] == p["send_index"] and snd["bus"] == p["bus"]:
                    return bool(snd["bypassed"])
            raise RuntimeError("Send routing changed since the plan was made")
        raise ValueError(f"Unknown cleanup action {a}")

    def write(self, fix: dict[str, Any], value: Any) -> None:
        a = fix["action"]
        t = fix.get("target") or {}
        name = t.get("name")
        if name is not None and audit.is_master(name):
            raise ValueError("Master is read-only")
        if a == "restore_audio":
            p = fix["params"]
            dest = Path(p["destination"])
            if value:
                src = Path(p["source"])
                if store.sha256(src) != p["sha256"]:
                    raise RuntimeError("Replacement audio file changed since the plan was made")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with open(dest, "xb") as out, open(src, "rb") as inp:
                    shutil.copyfileobj(inp, out)
            else:
                if store.sha256(dest) != p["sha256"]:
                    raise RuntimeError("Restored audio file was modified; refusing to remove it")
                backup = store.unique_backup_dir("session-cleanup") / dest.name
                store.move_into(dest, backup)
            return

        b = self._b()
        if a == "rename":
            self._rename(b, fix, str(value))
            return
        if a == "hide":
            self._hide(b, fix, bool(value))
            return
        if a == "delete":
            from .architecture import _reject_master, delete_track
            _reject_master(name, also_stereo_out=True)
            snap = audit.collect(deep_io=True, inspect_hidden=False)
            report = audit.analyze(snap)
            if not any(f["category"] == fix["category"] and f.get("track") == name for f in report["findings"]):
                raise RuntimeError("The track is no longer empty or unused; deletion cancelled")
            delete_track(name, force=False)
            return

        if a in ("power", "freeze"):
            from . import advanced
            if a == "power":
                advanced.set_track_power(name, bool(value), restore_header_config=False)
            else:
                advanced.set_track_freeze(name, bool(value), restore_header_config=False)
            return
        if a == "input":
            from .track_io import set_track_input
            self._strip(b, fix)
            set_track_input(name, value, confirm=True)
            return

        strip = self._strip(b, fix)
        if a == "mute":
            el = self._control(b, strip, (_L("mute"),))
            if audit._bool(b.attr(el, "AXValue")) != bool(value):
                b.perform(el, "AXPress")
        elif a == "plugin_bypass":
            from .plugins import _get_strip_plugins
            p = fix["params"]
            plug = next((x for x in _get_strip_plugins(strip)
                         if x["slot"] == p["slot"] and x["name"] == p["plugin"]), None)
            if plug is None:
                raise RuntimeError("Plugin chain changed")
            if bool(plug["bypassed"]) != bool(value):
                b.perform(plug["_bypass_cb"], "AXPress")
        elif a == "send_bypass":
            from .routing import _get_strip_sends
            p = fix["params"]
            snd = next((x for x in _get_strip_sends(strip)
                        if x["index"] == p["send_index"] and x["bus"] == p["bus"]), None)
            if snd is None:
                raise RuntimeError("Send routing changed")
            if bool(snd["bypassed"]) != bool(value):
                b.perform(snd["_bypass_cb"], "AXPress")
        elif a == "fader":
            from . import routing
            mcu = routing._BOUND_MCU
            if mcu is None:
                raise RuntimeError("Mackie Control is not connected")
            moved = 0
            try:
                channel, moved = routing._locate_mcu_channel(mcu, name)
                mcu.set_fader_db(channel, float(value))
            finally:
                if moved:
                    routing._restore_mcu_view(mcu, moved)
        else:
            raise ValueError(f"Unknown cleanup action {a}")
        time.sleep(0.03)

    def _rename(self, b: Any, fix: dict[str, Any], value: str) -> None:
        from . import appearance
        t = fix["target"]
        hs = appearance._track_headers(b.app)
        idx = t["header_index"]
        h = hs[idx]
        current = audit.header_name(b.attr(h, "AXDescription"))
        if current not in (fix["before"], fix["after"]):
            raise RuntimeError("Track header changed before renaming")
        if audit.is_master(current) or audit.is_master(value):
            raise ValueError("Master is read-only")
        other = [audit.header_name(b.attr(x, "AXDescription")) for i, x in enumerate(hs) if i != idx]
        if value == fix["after"] and any(audit.norm(n) == audit.norm(value) for n in other):
            raise RuntimeError(f"Track name {value!r} is already in use")
        parent = b.attr(h, "AXParent")
        b.set_attr(parent, "AXSelectedChildren", [h])
        time.sleep(0.2)
        selected = [x for x in hs if b.attr(x, "AXSelected")]
        if len(selected) != 1 or selected[0] != h:
            raise RuntimeError("Could not select only the intended track for renaming")
        try:
            b.perform(appearance._menu_item(b.app, _L("Track"), _L("Rename Track")), "AXPress")
            field = None
            for _ in range(20):
                field = appearance._focused_rename_field(b.app)
                if field is not None:
                    break
                time.sleep(0.1)
            if field is None:
                raise RuntimeError("Rename editor did not open")
            if str(b.attr(field, "AXValue") or "").strip() != current:
                raise RuntimeError("Rename editor shows a different track; aborting")
            b.set_attr(field, "AXValue", value)
            if str(b.attr(field, "AXValue")) != value:
                raise RuntimeError("Track name edit did not stick")
            b.perform(field, "AXConfirm")
            time.sleep(0.4)
        finally:
            appearance._cancel_rename(b.app)

    def _hide(self, b: Any, fix: dict[str, Any], value: bool) -> None:
        from .file_ops import press_menu_bar_path

        def button() -> Any:
            try:
                h = self._header(b, fix)
            except RuntimeError:
                return None
            for ch in b.children(h):
                label = audit.norm(f"{b.attr(ch, 'AXDescription') or ''} {b.attr(ch, 'AXTitle') or ''}")
                if label.startswith(_L("hide")) and _L("view") not in label:
                    return ch
            return None

        btn = button()
        toggled = False
        try:
            if btn is None:
                r = press_menu_bar_path(b, [_L("Track"), _L("Toggle Hide View")])
                if not r.get("pressed"):
                    raise RuntimeError("Track > Toggle Hide View is unavailable")
                toggled = True
                time.sleep(0.2)
                btn = button()
            if btn is None:
                raise RuntimeError("Hide button is not exposed for this track")
            if audit._bool(b.attr(btn, "AXValue")) != value:
                b.perform(btn, "AXPress")
                time.sleep(0.2)
            if audit._bool(b.attr(btn, "AXValue")) != value:
                raise RuntimeError("Hide state did not change")
            fix["_hide_verified"] = value
        finally:
            if toggled:
                press_menu_bar_path(b, [_L("Track"), _L("Toggle Hide View")])
                time.sleep(0.2)


class HeaderMismatch(RuntimeError):
    pass


def _hide_view_inactive(b: Any) -> bool:
    return False


def _adapter() -> Any:
    return LiveCleanup()


def same(action: str, a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    if action == "fader":
        try:
            return abs(float(a) - float(b)) <= 0.25
        except (TypeError, ValueError):
            return False
    if action == "input":
        return audit.norm(audit.known_route(a)) == audit.norm(audit.known_route(b)) or (
            audit.bus_of(a) is not None and audit.bus_of(a) == audit.bus_of(b))
    return a == b


def _select(fixes: list[dict[str, Any]], ids: list[str] | None) -> list[dict[str, Any]]:
    if ids is None:
        return [f for f in fixes if f["selected"]]
    if len(set(ids)) != len(ids):
        raise ValueError("fix_ids contains duplicates")
    known = {f["id"]: f for f in fixes}
    bad = [i for i in ids if i not in known]
    if bad:
        raise ValueError(f"Unknown fix ids: {bad}")
    return [known[i] for i in ids]


def _public(plan: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in plan.items() if k != "layout"}
    out["fixes"] = [{k: v for k, v in f.items() if not k.startswith("_")} for f in plan["fixes"]]
    return out


def plan_session_cleanup(categories: list[str] | None = None, inputs: dict[str, str] | None = None,
                         search_dirs: list[str] | None = None, include_deletions: bool = False,
                         select_reversible: bool = False, deep_io: bool = True,
                         inspect_hidden: bool = False) -> dict[str, Any]:
    if categories is not None:
        bad = sorted(set(categories) - set(audit.CATEGORIES))
        if bad:
            raise ValueError(f"Unknown categories: {bad}")
    snap = audit.collect(deep_io=deep_io, inspect_hidden=inspect_hidden)
    report = audit.analyze(snap)
    if categories is not None:
        report["findings"] = [f for f in report["findings"] if f["category"] in categories]
    fixes, manual = build_fixes(snap, report, inputs=inputs, search_dirs=search_dirs,
                                include_deletions=include_deletions)
    for f in fixes:
        f["selected"] = bool(select_reversible and f["reversible"])
    pid = store.new_id("cleanup")
    plan = {"plan_id": pid, "project": store.project_identity(snap["identity_info"]),
            "created": time.time(), "status": "planned", "fixes": fixes, "manual": manual,
            "unavailable": report["unavailable"], "live_verified": LIVE_VERIFIED,
            "layout": {"strips": [s["name"] for s in snap["strips"]],
                       "headers": [h["name"] for h in snap["headers"]]}}
    store.save(pid, "cleanup", plan)
    out = _public(plan)
    out.update({"ok": True, "dry_run": True,
                "note": "Select fixes with apply_session_cleanup(plan_id, fix_ids=[...]). Nothing has changed."})
    return out


def _check_rename_layout(plan: dict[str, Any], adapter: Any, chosen: list[dict[str, Any]]) -> None:
    """Duplicate-name renames depend on header positions recorded in the plan."""
    if not any(f["action"] == "rename" for f in chosen) or not isinstance(adapter, LiveCleanup):
        return
    from .appearance import _track_headers
    b = adapter._b()
    current = [audit.header_name(b.attr(h, "AXDescription")) for h in _track_headers(b.app)]
    expected = list(plan["layout"]["headers"])
    for f in plan["fixes"]:
        if f["action"] == "rename" and f["status"] == "applied":
            i = f["target"]["header_index"]
            if i is not None and i < len(expected):
                expected[i] = f["after"]
    if current != expected:
        raise RuntimeError("Track list changed since the cleanup plan was made; create a new plan")


def _read(adapter: Any, fix: dict[str, Any]) -> Any:
    if fix["action"] in ("power", "freeze") and "_known" not in fix:
        fix["_known"] = fix["before"]
    v = adapter.read(fix)
    if fix["action"] == "hide" and v is None and "_hide_verified" in fix:
        return fix["_hide_verified"]
    return v


def apply_session_cleanup(plan_id: str, confirm: bool = False, fix_ids: list[str] | None = None) -> dict[str, Any]:
    adapter = _adapter()
    with store.locked(plan_id, "cleanup"):
        plan = store.load(plan_id, "cleanup")
        store.require_same_project(plan["project"], adapter.project())
        chosen = _select(plan["fixes"], fix_ids)
        # Non-destructive changes first; renames, then deletions, change names and positions.
        chosen = sorted(chosen, key=lambda f: (2 if f["action"] == "delete" else 1 if f["action"] == "rename" else 0))
        if not confirm:
            return {"ok": True, "dry_run": True, "plan_id": plan_id,
                    "fixes": [{k: v for k, v in f.items() if not k.startswith("_")} for f in chosen],
                    "available_fix_ids": [f["id"] for f in plan["fixes"] if f["status"] == "pending"],
                    "live_verified": LIVE_VERIFIED}
        if not chosen:
            return {"ok": False, "dry_run": False, "plan_id": plan_id, "error":
                    "No fixes selected. Pass fix_ids, or create the plan with select_reversible=True.",
                    "live_verified": LIVE_VERIFIED}
        _check_rename_layout(plan, adapter, chosen)
        results = []
        for f in chosen:
            if f["status"] != "pending":
                results.append({"id": f["id"], "status": f["status"], "skipped": True,
                                "reason": "This fix was already attempted; create a new plan to try again."})
                continue
            store.require_same_project(plan["project"], adapter.project())
            wrote = False
            try:
                if f["action"] == "hide":
                    # Hidden state was captured in the plan; _hide reads the actual button.
                    current = f["before"]
                else:
                    current = _read(adapter, f)
                if not same(f["action"], current, f["before"]):
                    f["status"] = "stale"
                    f["result"] = {"verified": False, "current": current,
                                   "error": "State changed since planning; skipped."}
                else:
                    f["status"] = "running"
                    store.save(plan_id, "cleanup", plan)
                    wrote = True
                    adapter.write(f, f["after"])
                    after = _read(adapter, f)
                    ok = same(f["action"], after, f["after"])
                    f["status"] = "applied" if ok else "unverified"
                    f["result"] = {"verified": ok, "after": after}
            except Exception as exc:
                f["status"] = "failed" if not wrote else "unverified"
                f["result"] = {"verified": False, "error": str(exc)}
            f.pop("_hide_verified", None)
            f.pop("_known", None)
            f["order"] = 1 + sum(1 for x in plan["fixes"] if "order" in x)
            store.save(plan_id, "cleanup", plan)
            results.append({"id": f["id"], "status": f["status"], **f["result"]})
            if f["status"] in ("unverified", "failed"):
                break
        plan["status"] = "applied" if all(r["status"] == "applied" for r in results) else "partial"
        store.save(plan_id, "cleanup", plan)
        attempted = {r["id"] for r in results}
        return {"ok": all(r["status"] == "applied" and not r.get("skipped") for r in results),
                "dry_run": False, "plan_id": plan_id, "results": results,
                "not_attempted": [f["id"] for f in chosen if f["id"] not in attempted],
                "saved_project": False, "live_verified": LIVE_VERIFIED}


def undo_session_cleanup(plan_id: str, confirm: bool = False, fix_ids: list[str] | None = None) -> dict[str, Any]:
    adapter = _adapter()
    with store.locked(plan_id, "cleanup"):
        plan = store.load(plan_id, "cleanup")
        store.require_same_project(plan["project"], adapter.project())
        candidates = [f for f in plan["fixes"] if f["status"] in ("applied", "unverified", "running")]
        if fix_ids is not None:
            available = {f["id"]: f for f in candidates}
            bad = [i for i in fix_ids if i not in available]
            if bad:
                raise ValueError(f"Fixes cannot be undone or were not applied: {bad}")
            candidates = [available[i] for i in fix_ids]
        candidates.sort(key=lambda f: f.get("order", 0), reverse=True)
        if not confirm:
            return {"ok": True, "dry_run": True, "plan_id": plan_id,
                    "fixes": [{"id": f["id"], "description": f["description"], "reversible": f["reversible"],
                               "restore": f["before"]} for f in candidates],
                    "live_verified": LIVE_VERIFIED}
        _check_rename_layout(plan, adapter, candidates)
        results = []
        for f in candidates:
            store.require_same_project(plan["project"], adapter.project())
            if not f["reversible"]:
                results.append({"id": f["id"], "status": "manual",
                                "reason": "Deleted tracks cannot be restored automatically. Use Logic's Undo History if no later edits intervene."})
                continue
            try:
                if f["action"] == "hide":
                    current = f["after"]
                else:
                    if f["action"] in ("power", "freeze"):
                        f["_known"] = f["after"]
                    current = _read(adapter, f)
                if not same(f["action"], current, f["after"]):
                    raise RuntimeError("Current state differs from the applied fix; refusing to overwrite a later change")
                adapter.write(f, f["before"])
                if f["action"] in ("power", "freeze"):
                    f["_known"] = f["before"]
                after = _read(adapter, f)
                for _ in range(6):
                    if same(f["action"], after, f["before"]):
                        break
                    time.sleep(0.04)
                    after = _read(adapter, f)
                if not same(f["action"], after, f["before"]):
                    raise RuntimeError("Undo could not be verified")
                f["status"] = "undone"
                results.append({"id": f["id"], "status": "undone", "verified": True})
            except Exception as exc:
                results.append({"id": f["id"], "status": "failed", "verified": False, "error": str(exc)})
                break
            finally:
                f.pop("_hide_verified", None)
                f.pop("_known", None)
                store.save(plan_id, "cleanup", plan)
        return {"ok": bool(results) and all(r["status"] == "undone" for r in results),
                "dry_run": False, "plan_id": plan_id, "results": results,
                "saved_project": False, "live_verified": LIVE_VERIFIED}
