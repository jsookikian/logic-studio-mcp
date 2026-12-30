"""Offline tests for session audit, cleanup, guarded export, support and packaging."""
from __future__ import annotations

import contextlib
import io
import json
import os
import plistlib
import struct
import sys
import tempfile
import types
import unittest
import wave
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from logic_studio_mcp import (audio_verify, cli, locale_strings, plan_store,
                              session_audit, session_cleanup, stem_export, support)


def write_wav(path: Path, seconds: float = 1.0, sr: int = 8000, silent: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        n = int(seconds * sr)
        w.writeframes(struct.pack("<" + "h" * n, *([0] * n if silent else [1000, -1000] * (n // 2) + [0] * (n % 2))))


def write_aiff(path: Path, seconds: float = 1.0, sr: int = 8000) -> None:
    n = int(seconds * sr)
    # 80-bit extended sample rate
    exp = sr.bit_length() - 1
    ext = struct.pack(">HQ", 16383 + exp, sr << (63 - exp))
    comm = struct.pack(">hIh", 1, n, 16) + ext
    data = b"\x00" * 8 + struct.pack(">" + "h" * n, *([1200, -1200] * (n // 2) + [0] * (n % 2)))
    body = b"AIFF" + b"COMM" + struct.pack(">I", len(comm)) + comm + b"SSND" + struct.pack(">I", len(data)) + data
    path.write_bytes(b"FORM" + struct.pack(">I", len(body)) + body)


INFO = {"open": True, "project_path": None, "title": "Test Project", "dirty": True}


def strip(i, name, **kw):
    base = {"index": i, "name": name, "kind": "audio", "has_header": True, "header_index": i,
            "region_count": 1, "muted": False, "hidden": False, "input": "Input 1",
            "output": "Stereo Output", "fader_db": -6.0, "plugins": [], "sends": []}
    base.update(kw)
    return base


def snapshot():
    strips = [
        strip(0, "Source A", muted=True, fader_db=2.0,
              plugins=[{"name": "Compressor", "slot": 1, "bypassed": True}],
              sends=[{"index": 1, "bus": "Bus 9", "level_db": -10.0, "bypassed": False}]),
        strip(1, "Empty", region_count=0, input="No Input"),
        strip(2, "Aux Return", kind="aux", input="Bus 3", hidden=True),
        strip(3, "Duplicate", hidden=True, peak_db=0.5),
        strip(4, "Duplicate"),
        strip(5, "Heavy", plugins=[{"name": f"Effect {i}", "slot": i + 1, "bypassed": False} for i in range(6)]),
        strip(6, "Master", kind="master", fader_db=3.0),
    ]
    return {"project": {"path": None, "title": "Test Project", "dirty": True},
            "identity_info": dict(INFO), "strips": strips,
            "headers": [{"index": s["index"], "name": s["name"]} for s in strips],
            "audio_files": [{"name": "gone.wav", "reference": "Audio Files/gone.wav", "status": "missing"}],
            "routing_complete": True, "unavailable": []}


class TempState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"LOGIC_MCP_STATE_DIR": str(self.root / "state")})
        self.env.start()
        self.home = mock.patch("pathlib.Path.home", return_value=self.root / "home")
        self.home.start()

    def tearDown(self):
        self.home.stop()
        self.env.stop()
        self.tmp.cleanup()


class AuditTests(TempState):
    def test_all_categories_reported(self):
        snap = snapshot()
        snap["audio_files"].append({"name": "offline.wav", "reference": "/Volumes/Missing/offline.wav",
                                    "status": "offline"})
        report = session_audit.analyze(snap)
        for c in session_audit.CATEGORIES:
            self.assertGreaterEqual(report["counts"][c], 1, c)
        master = [f for f in report["findings"] if f.get("track") == "Master"]
        self.assertTrue(master and all(f["protected"] for f in master))

    def test_unknown_routing_is_not_reported_as_orphan(self):
        snap = snapshot()
        snap["strips"][2]["input"] = None
        report = session_audit.analyze(snap)
        self.assertEqual(report["counts"]["orphan_send"], 0)
        self.assertFalse(report["complete"])
        self.assertEqual(report["counts"]["no_input"], 1)

    def test_connected_bus_is_not_unused(self):
        snap = snapshot()
        snap["strips"][0]["output"] = "Bus > Bus 3"
        report = session_audit.analyze(snap)
        self.assertEqual(report["counts"]["unused_aux"], 0)

    def test_audio_reference_resolution(self):
        p = self.root / "Test.logicx"
        meta = p / "Alternatives" / "000" / "MetaData.plist"
        meta.parent.mkdir(parents=True)
        write_wav(p / "Media" / "Audio Files" / "ok.wav", seconds=0.01)
        offline = "/Volumes/logic-mcp-test-volume-does-not-exist/a.wav"
        meta.write_bytes(plistlib.dumps({
            "AudioFiles": ["Audio Files/ok.wav", "Audio Files/missing.wav", offline],
            "UnusedAudioFiles": [],
        }))
        refs = {r["name"]: r["status"] for r in session_audit.audio_references(p)}
        self.assertEqual(refs, {"ok.wav": "ok", "missing.wav": "missing", "a.wav": "offline"})

    def test_plan_selection_and_repairs(self):
        snap = snapshot()
        p = self.root / "Test.logicx"
        p.mkdir()
        snap["project"]["path"] = str(p)
        search = self.root / "search"
        write_wav(search / "gone.wav", seconds=0.01)
        report = session_audit.analyze(snap)
        fixes, manual = session_cleanup.build_fixes(snap, report, inputs={"Empty": "Input 2"},
                                                    search_dirs=[str(search)])
        actions = {f["action"] for f in fixes}
        self.assertTrue({"rename", "restore_audio", "mute", "hide", "power", "send_bypass",
                         "plugin_bypass", "fader", "input", "freeze"} <= actions)
        self.assertNotIn("delete", actions)
        self.assertFalse(any(f["selected"] for f in fixes))
        self.assertFalse(any(f.get("track") == "Master" for f in fixes))
        fixes2, _ = session_cleanup.build_fixes(snap, report, include_deletions=True)
        self.assertTrue(any(f["action"] == "delete" and not f["reversible"] for f in fixes2))


class FakeCleanup:
    def __init__(self, snap):
        self.snap = snap
        self.info = dict(INFO)

    def project(self):
        return dict(self.info)

    def _key(self, f):
        return f["id"]

    def read(self, f):
        return self.values.setdefault(f["id"], f["before"])

    def write(self, f, value):
        self.values[f["id"]] = value


class CleanupTests(TempState):
    def setUp(self):
        super().setUp()
        self.snap = snapshot()
        self.ad = FakeCleanup(self.snap)
        self.ad.values = {}
        self.patches = [
            mock.patch.object(session_audit, "collect", return_value=self.snap),
            mock.patch.object(session_cleanup, "_adapter", return_value=self.ad),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        super().tearDown()

    def test_dry_run_apply_and_undo(self):
        plan = session_cleanup.plan_session_cleanup()
        pid = plan["plan_id"]
        chosen = [f["id"] for f in plan["fixes"] if f["action"] in ("plugin_bypass", "mute")][:2]
        self.assertEqual(len(chosen), 2)
        dry = session_cleanup.apply_session_cleanup(pid, fix_ids=chosen)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(self.ad.values, {})
        none = session_cleanup.apply_session_cleanup(pid, confirm=True)
        self.assertFalse(none["ok"])
        result = session_cleanup.apply_session_cleanup(pid, confirm=True, fix_ids=chosen)
        self.assertTrue(result["ok"], result)
        for f in plan["fixes"]:
            if f["id"] in chosen:
                self.assertEqual(self.ad.values[f["id"]], f["after"])
            else:
                self.assertNotIn(f["id"], self.ad.values)
        undone = session_cleanup.undo_session_cleanup(pid, confirm=True)
        self.assertTrue(undone["ok"], undone)
        for f in plan["fixes"]:
            if f["id"] in chosen:
                self.assertEqual(self.ad.values[f["id"]], f["before"])

    def test_stale_state_and_wrong_project(self):
        plan = session_cleanup.plan_session_cleanup()
        f = next(x for x in plan["fixes"] if x["action"] == "fader")
        self.ad.values[f["id"]] = -20.0
        result = session_cleanup.apply_session_cleanup(plan["plan_id"], confirm=True, fix_ids=[f["id"]])
        self.assertEqual(result["results"][0]["status"], "stale")
        self.assertEqual(self.ad.values[f["id"]], -20.0)
        self.ad.info["title"] = "Another Project"
        with self.assertRaises(RuntimeError):
            session_cleanup.apply_session_cleanup(plan["plan_id"], confirm=True, fix_ids=[f["id"]])

    def test_unverified_write_stops(self):
        plan = session_cleanup.plan_session_cleanup()
        ids = [f["id"] for f in plan["fixes"][:3]]
        with mock.patch.object(self.ad, "write", return_value=None):
            result = session_cleanup.apply_session_cleanup(plan["plan_id"], confirm=True, fix_ids=ids)
        self.assertFalse(result["ok"])
        self.assertEqual(result["results"][0]["status"], "unverified")
        self.assertEqual(len(result["not_attempted"]), 2)

    def test_restore_audio_and_undo(self):
        src = self.root / "source.wav"
        dest = self.root / "project" / "source.wav"
        write_wav(src, seconds=0.01)
        fix = {"action": "restore_audio", "params": {"source": str(src), "destination": str(dest),
                                                   "sha256": plan_store.sha256(src)}}
        live = session_cleanup.LiveCleanup()
        live.write(fix, True)
        self.assertTrue(live.read(fix))
        live.write(fix, False)
        self.assertFalse(live.read(fix))
        self.assertTrue(src.exists())


class FakeExporter:
    def __init__(self):
        self.identity = {"path": None, "title": "Test Project"}
        self.calls = []
        self.fail = set()
        self.mode = "per_track"
        self.revision = 0
        self.silent = set()
        self.sr = {}

    def context(self):
        return {"identity": dict(self.identity), "tracks": ["Source A", "Source B"],
                "dirty": False, "sample_rate": 8000, "bpm": 120, "numerator": 4, "denominator": 4}

    def fingerprint(self):
        return {"identity": dict(self.identity), "revision": self.revision}

    def begin(self, plan):
        return {}

    def end(self, state):
        return {"selection_restored": True}

    def export(self, plan, track, staging):
        self.calls.append(track)
        if track in self.fail:
            raise RuntimeError("simulated interruption")
        tracks = ["Source A", "Source B"] if self.mode == "all" else [track]
        out = []
        for t in tracks:
            if plan["format"] == "aiff":
                p = staging / f"{t}.aiff"
                write_aiff(p, 2.0)
            else:
                p = staging / f"{t}.wav"
                write_wav(p, 2.0, sr=self.sr.get(t, 8000), silent=t in self.silent)
            out.append(str(p))
        return {"files": out, "mode": "all" if self.mode == "all" else "single"}


class ExportTests(TempState):
    def setUp(self):
        super().setUp()
        self.ad = FakeExporter()
        p = mock.patch.object(stem_export, "_adapter", return_value=self.ad)
        p.start()
        self.addCleanup(p.stop)
        self.dest = self.root / "exports"

    def plan(self, **kw):
        return stem_export.export_plan(range={"start_bar": 1, "end_bar": 2}, folder=str(self.dest), **kw)

    def test_dry_run_and_verified_export(self):
        plan = self.plan()
        self.assertTrue(plan["ok"])
        dry = stem_export.export_run(plan["plan_id"])
        self.assertTrue(dry["dry_run"])
        self.assertEqual(self.ad.calls, [])
        self.assertFalse(self.dest.exists())
        result = stem_export.export_run(plan["plan_id"], confirm=True)
        self.assertTrue(result["ok"], result)
        manifest = json.loads((self.dest / stem_export.MANIFEST).read_text())
        self.assertEqual({f["file"]: f["track"] for f in manifest["files"]},
                         {"Source A.wav": "Source A", "Source B.wav": "Source B"})

    def test_resume_keeps_verified_files(self):
        plan = self.plan()
        self.ad.fail.add("Source B")
        first = stem_export.export_run(plan["plan_id"], confirm=True)
        self.assertFalse(first["ok"])
        self.ad.fail.clear()
        self.ad.calls.clear()
        resumed = stem_export.export_resume(plan["plan_id"], confirm=True)
        self.assertTrue(resumed["ok"], resumed)
        self.assertEqual(self.ad.calls, ["Source B"])

    def test_resume_reexports_corrupt_file(self):
        plan = self.plan()
        stem_export.export_run(plan["plan_id"], confirm=True)
        (self.dest / "Source A.wav").unlink()
        self.ad.calls.clear()
        result = stem_export.export_resume(plan["plan_id"], confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.ad.calls, ["Source A"])

    def test_silence_and_sample_rate_fail(self):
        self.ad.silent.add("Source A")
        plan = self.plan(tracks=["Source A"])
        result = stem_export.export_run(plan["plan_id"], confirm=True)
        self.assertFalse(result["ok"])
        self.assertIn("silent", result["errors"][0]["error"])
        self.assertFalse((self.dest / "Source A.wav").exists())
        self.ad.silent.clear()
        self.ad.sr["Source A"] = 16000
        result = stem_export.export_resume(plan["plan_id"], confirm=True)
        self.assertFalse(result["ok"])
        self.assertIn("Sample rate", result["errors"][0]["error"])

    def test_existing_files_and_backup(self):
        write_wav(self.dest / "Source A.wav", 0.1)
        original = (self.dest / "Source A.wav").read_bytes()
        blocked = self.plan(tracks=["Source A"])
        self.assertFalse(blocked["ok"])
        self.assertFalse(stem_export.export_run(blocked["plan_id"], confirm=True)["ok"])
        plan = self.plan(tracks=["Source A"], overwrite=True)
        self.assertTrue(stem_export.export_run(plan["plan_id"], confirm=True)["ok"])
        stored = plan_store.load(plan["plan_id"], "export")
        self.assertEqual(Path(stored["files"][0]["backup"]).read_bytes(), original)

    def test_project_guard(self):
        plan = self.plan()
        self.ad.identity["title"] = "Other"
        with self.assertRaises(RuntimeError):
            stem_export.export_run(plan["plan_id"], confirm=True)
        self.ad.identity["title"] = "Test Project"
        self.ad.revision = 1
        self.assertTrue(stem_export.export_run(plan["plan_id"], confirm=True)["project_changed"])

    def test_all_mode_mapping_and_resume_staging(self):
        self.ad.mode = "all"
        self.ad.silent.add("Source A")
        plan = self.plan()
        first = stem_export.export_run(plan["plan_id"], confirm=True)
        self.assertFalse(first["ok"])
        self.assertEqual(len(self.ad.calls), 1)
        self.ad.silent.clear()
        # The staged second file remains; the first track is exported again.
        self.ad.mode = "per_track"
        self.ad.calls.clear()
        result = stem_export.export_resume(plan["plan_id"], confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.ad.calls, ["Source A"])
        self.assertEqual(result["files"][1]["status"], "verified")

    def test_mapping_prefers_longest_name(self):
        files = [Path("Project_Source 1.wav"), Path("Project_Source 10.wav")]
        mapped = stem_export.map_files(files, ["Source 1", "Source 10"])
        self.assertEqual(mapped["Source 1"], files[0])
        self.assertEqual(mapped["Source 10"], files[1])

    def test_audio_verification_formats_and_duration(self):
        aiff = self.root / "a.aiff"
        write_aiff(aiff)
        expected = {"format": "aiff", "sample_rate": 8000, "duration_s": 1.0, "bit_depth": 16}
        self.assertTrue(audio_verify.verify_file(aiff, expected)["ok"])
        bad = audio_verify.verify_file(aiff, {**expected, "duration_s": 3.0})
        self.assertFalse(bad["checks"]["duration"])
        wav = self.root / "a.wav"
        write_wav(wav)
        wav.write_bytes(wav.read_bytes()[:-100])
        self.assertFalse(audio_verify.verify_file(wav, {**expected, "format": "wav"})["ok"])

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            stem_export.export_plan(range=[3, 2], folder=str(self.dest))
        with self.assertRaises(ValueError):
            self.plan(tracks=["Unknown"])
        with self.assertRaises(ValueError):
            plan_store.load("../../etc/passwd", "export")


class SupportTests(TempState):
    def test_redaction(self):
        r = support.Redactor()
        home = str(Path.home())
        text = r.text(f"{home}/Music /Users/anotherperson/a person@example.com password=hunter2")
        self.assertNotIn("anotherperson", text)
        self.assertNotIn(home, text)
        self.assertNotIn("person@example.com", text)
        self.assertNotIn("hunter2", text)

    def test_bundle_is_redacted_and_complete(self):
        logs = plan_store.state_dir() / "logs"
        logs.mkdir(parents=True)
        (logs / "server.log").write_text("opened /Users/anotherperson/Music token=abc123\n")
        out = self.root / "support.zip"
        with mock.patch.object(support, "diagnostics", return_value={"source": "test", "checks": []}):
            result = support.support_bundle(str(out))
        self.assertTrue(result["ok"])
        with zipfile.ZipFile(out) as z:
            names = set(z.namelist())
            self.assertTrue({"versions.json", "tools.json", "diagnostics.json", "traces.json",
                             "logs/recent.log", "manifest.json"} <= names)
            content = "\n".join(z.read(n).decode("utf-8") for n in names)
            self.assertNotIn("anotherperson", content)
            self.assertNotIn("abc123", content)
            tools = {t["name"] for t in json.loads(z.read("tools.json"))}
            self.assertIn("audit_session", tools)
        with self.assertRaises(FileExistsError):
            support.support_bundle(str(out))


class LocaleAndCliTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"LOGIC_MCP_LOCALE": "en"})
        self.env.start()
        locale_strings.detect(refresh=True)

    def tearDown(self):
        self.env.stop()
        locale_strings.detect(refresh=True)

    def test_every_referenced_string_exists(self):
        import ast
        count = 0
        for p in (ROOT / "src" / "logic_studio_mcp").glob("*.py"):
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_L"
                        and n.args and isinstance(n.args[0], ast.Constant)):
                    count += 1
                    self.assertIn(n.args[0].value, locale_strings.STRINGS, p.name)
        self.assertGreater(count, 100)

    def test_localized_ax_reads_preserve_user_names(self):
        locale_strings.set_locale("de")
        api = types.SimpleNamespace(AXUIElementCopyAttributeValue=lambda el, name, _: (0, el))
        self.assertEqual(locale_strings.read_ax("AXMenuBarItem", "AXTitle", "Ablage", api), "File")
        self.assertEqual(locale_strings.read_ax("AXLayoutItem", "AXDescription", "Ablage", api), "Ablage")
        self.assertEqual(locale_strings.read_ax("AXTextField", "AXValue", "Sichern", api), "Sichern")
        self.assertTrue(locale_strings.exact("Ablage", "File"))
        from logic_studio_mcp import popup_menu
        self.assertTrue(popup_menu._seg_matches("Exporter", "Export", False) is False)
        locale_strings.set_locale("fr")
        self.assertTrue(popup_menu._seg_matches("Exporter", "Export", False))
        locale_strings.set_locale("en")
        self.assertEqual(locale_strings.read_ax("AXMenuBarItem", "AXTitle", "Ablage", api), "Ablage")

    def test_reads_actual_menu_bar_titles(self):
        app = types.SimpleNamespace(processIdentifier=lambda: 1)
        apps = types.SimpleNamespace(runningApplicationsWithBundleIdentifier_=lambda _: [app])
        trees = {
            ("app", "AXMenuBar"): "bar",
            ("bar", "AXChildren"): ["file", "edit"],
        }
        api = types.SimpleNamespace(
            AXUIElementCreateApplication=lambda _: "app",
            AXUIElementCopyAttributeValue=lambda el, name, _: (0, trees.get((el, name))))
        with mock.patch.dict("sys.modules", {
            "AppKit": types.SimpleNamespace(NSRunningApplication=apps),
            "ApplicationServices": api,
        }):
            trees[("file", "AXTitle")] = "File"
            trees[("edit", "AXTitle")] = "Edit"
            self.assertEqual(locale_strings._detect_from_menu_bar(), "en")
            trees[("file", "AXTitle")] = "Ablage"
            trees[("edit", "AXTitle")] = ""
            self.assertEqual(locale_strings._detect_from_menu_bar(), "de")

    def test_detection_from_menu_bar_and_preferences(self):
        env = os.environ.pop("LOGIC_MCP_LOCALE", None)
        try:
            with mock.patch.object(locale_strings.sys, "platform", "darwin"), \
                 mock.patch.object(locale_strings, "_detect_from_menu_bar", return_value="fr"):
                self.assertEqual(locale_strings.detect(refresh=True)["locale"], "fr")
            with mock.patch.object(locale_strings.sys, "platform", "darwin"), \
                 mock.patch.object(locale_strings, "_detect_from_menu_bar", return_value=None), \
                 mock.patch.object(locale_strings, "_preferred_languages", return_value=["de"]):
                self.assertEqual(locale_strings.detect(refresh=True)["locale"], "de")
        finally:
            if env is not None:
                os.environ["LOGIC_MCP_LOCALE"] = env
        self.assertEqual(locale_strings.normalize_locale("zh_CN"), "zh-Hans")

    def test_cli_doctor_delegates(self):
        mod = types.ModuleType("logic_studio_mcp.doctor")
        mod.doctor = lambda: {"status": "fail", "checks": []}
        mod.format_report = lambda r: "doctor report: " + r["status"]
        real_find = cli.importlib.util.find_spec
        real_import = cli.importlib.import_module
        with mock.patch.object(cli.importlib.util, "find_spec",
                               side_effect=lambda n, *a: object() if n == "logic_studio_mcp.doctor" else real_find(n, *a)), \
             mock.patch.object(cli.importlib, "import_module",
                               side_effect=lambda n, *a: mod if n == "logic_studio_mcp.doctor" else real_import(n, *a)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cli.main(["doctor", "--strict"])
            self.assertEqual(code, 1)
            self.assertIn("doctor report: fail", buf.getvalue())

    def test_cli_help_and_unknown(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--help"]), 0)
            self.assertEqual(cli.main(["unknown"]), 2)


class CollectorTests(TempState):
    def test_passive_collection_from_accessibility_tree(self):
        from logic_studio_mcp import appearance, architecture, plugins, popup_menu, regions, routing, save

        def el(role, children=(), **attrs):
            e = {"AXRole": role, "AXChildren": list(children), **attrs}
            for c in e["AXChildren"]:
                c["AXParent"] = e
            return e

        class Backend:
            def __init__(self, app):
                self.app = app
            def attr(self, e, name):
                return e.get(name) if e is not None else None
            def children(self, e):
                return self.attr(e, "AXChildren") or []
            def role(self, e):
                return self.attr(e, "AXRole") or ""
            def rect(self, e):
                return (0, e.get("y", 0), 10, 10)
            def perform(self, *a, **k):
                raise AssertionError("Passive audit must not press controls")

        s = el("AXLayoutItem", [
            el("AXTextField", AXDescription="name", AXValue="Source A"),
            el("AXCheckBox", AXDescription="mute", AXValue="on"),
            el("AXStaticText", AXDescription="volume fader level", AXTitle="1.5"),
            el("AXButton", y=10, AXDescription="Input 1"),
            el("AXButton", y=20, AXDescription="Stereo Output"),
        ])
        layout = el("AXLayoutArea", [s])
        mixer = el("AXGroup", [layout], AXDescription="Mixer")
        header = el("AXLayoutItem", AXDescription="Audio track “Source A”")
        win = el("AXWindow", [mixer])
        lane = el("AXLayoutArea", AXDescription="Track “Source A”")
        app = el("AXApplication")

        patches = [
            mock.patch.object(module, "_attr", side_effect=lambda e, name: e.get(name) if e is not None else None)
            for module in (appearance, plugins, architecture)
        ] + [
            mock.patch.object(save, "get_open_project", return_value=dict(INFO)),
            mock.patch.object(plugins, "_get_logic_app", return_value=(None, app)),
            mock.patch.object(plugins, "_get_main_window", return_value=win),
            mock.patch.object(plugins, "_get_strip_plugins", return_value=[]),
            mock.patch.object(routing, "_get_strip_sends", return_value=[]),
            mock.patch.object(appearance, "_track_headers", return_value=[header]),
            mock.patch.object(regions, "_track_lanes", return_value=[("Source A", lane)]),
            mock.patch.object(regions, "_lane_regions", return_value=[]),
            mock.patch.object(popup_menu, "AXBackend", Backend),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        snap = session_audit.collect(deep_io=False)
        a = snap["strips"][0]
        self.assertEqual(a["name"], "Source A")
        self.assertTrue(a["muted"])
        self.assertEqual(a["input"], "Input 1")
        self.assertEqual(a["region_count"], 0)
        report = session_audit.analyze(snap)
        for c in ("muted_track", "over_level", "empty_track"):
            self.assertEqual(report["counts"][c], 1, c)



if __name__ == "__main__":
    unittest.main()
