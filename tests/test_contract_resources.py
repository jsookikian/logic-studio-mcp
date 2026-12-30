"""Offline tests for the outcome contract, targets, resources, doctor and offline project reading."""
from __future__ import annotations

import asyncio
import inspect
import json
import plistlib
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from logic_studio_mcp import outcome, targets, tool_status, resources, offline_project, doctor
from logic_studio_mcp import server as srv


def T(name):
    return srv.mcp._tool_manager._tools[name].fn


class ContractClassification(unittest.TestCase):
    def test_confirmed(self):
        b = outcome.classify_result("set_mute", {"verified": True, "before": 1, "after": 2}, {})
        self.assertEqual(b["status"], "confirmed")
        self.assertEqual((b["before"], b["after"]), (1, 2))

    def test_verified_false_is_unverified(self):
        self.assertEqual(outcome.classify_result("set_mute", {"verified": False}, {})["status"], "unverified")

    def test_no_readback_is_unverified(self):
        b = outcome.classify_result("set_pan", {"channel": 1}, {})
        self.assertEqual(b["status"], "unverified")
        self.assertFalse(b["retry_safe"])

    def test_error_is_failed(self):
        self.assertEqual(outcome.classify_result("set_pan", {"ok": False, "error": "nope"}, {})["status"], "failed")

    def test_dry_run_is_planned(self):
        b = outcome.classify_result("organize_session", {"dry_run": True, "plan": {}}, {"confirm": False})
        self.assertEqual(b["status"], "planned")
        self.assertFalse(b["write_attempted"])

    def test_timeout(self):
        b = outcome.classify_result("bounce_section", {"timed_out": True}, {})
        self.assertEqual(b["status"], "unverified")
        self.assertTrue(b["timed_out"])
        self.assertFalse(b["retry_safe"])

    def test_restore_not_proven_downgrades(self):
        b = outcome.classify_result("write_fader_ride", {"verified": True, "restored_mode": "Read", "restore_verified": False}, {})
        self.assertEqual(b["status"], "unverified")
        self.assertFalse(b["restored"]["proven"])


class WrappedTools(unittest.TestCase):
    def setUp(self):
        outcome.reset_guard()
        outcome.set_probe("preflight_enabled", lambda: False)

    def tearDown(self):
        outcome.set_probe("preflight_enabled", None)
        for n in ("accessibility", "logic_running", "open_project", "blocking_dialog"):
            outcome.set_probe(n, None)
        outcome.reset_guard()

    def test_all_mutating_tools_wrapped_and_keys_kept(self):
        tools = srv.mcp._tool_manager._tools
        wrapped = [n for n, t in tools.items() if getattr(t.fn, "__outcome_wrapped__", False)]
        self.assertIn("set_mute", wrapped)
        self.assertIn("rename_track", wrapped)
        self.assertGreater(len(wrapped), 60)
        fake = mock.Mock(return_value={"verified": True, "mute": True})
        w = outcome.wrap_mutating_tool("set_mute", fake)
        res = w(channel=1, mute=True)
        self.assertTrue(res["mute"])
        # set_mute is a core mixing write: the shared layer fresh-reads Logic afterwards. Offline no
        # Logic state can be observed, so the mocked "verified" flag alone must not confirm it.
        self.assertEqual(res["outcome"]["status"], "unverified")
        self.assertEqual(res["postcondition"]["status"], "unverified")
        fake.assert_called_once_with(channel=1, mute=True)

    def test_target_params_in_schema(self):
        t = srv.mcp._tool_manager._tools["set_track_color"]
        self.assertIn("target_ref", t.parameters["properties"])
        self.assertIn("expected_name", t.parameters["properties"])
        self.assertNotIn("target_ref", t.parameters.get("required", []))
        sig = inspect.signature(T("set_mute"))
        self.assertEqual(sig.parameters["target_ref"].kind, inspect.Parameter.KEYWORD_ONLY)

    def test_read_tools_not_given_outcome(self):
        self.assertFalse(outcome.is_mutating_tool("list_markers"))
        self.assertFalse(outcome.is_mutating_tool("reload_server"))

    def test_refusals(self):
        outcome.set_probe("preflight_enabled", lambda: True)
        outcome.set_probe("accessibility", lambda: True)
        outcome.set_probe("logic_running", lambda: True)
        outcome.set_probe("blocking_dialog", lambda: None)
        outcome.set_probe("open_project", lambda: {"running": True, "open": False})
        called = mock.Mock(return_value={"verified": True})
        w = outcome.wrap_mutating_tool("set_solo", called)
        res = w(channel=1, solo=True)
        self.assertEqual(res["outcome"]["status"], "refused")
        self.assertEqual(res["outcome"]["refusal"]["code"], "no_project_open")
        self.assertFalse(res["outcome"]["write_attempted"])
        called.assert_not_called()

        outcome.set_probe("open_project", lambda: {"running": True, "open": True})
        outcome.set_probe("blocking_dialog", lambda: "dialog 'Save'")
        self.assertEqual(w(channel=1, solo=True)["outcome"]["refusal"]["code"], "blocking_dialog")
        outcome.set_probe("blocking_dialog", lambda: None)
        outcome.set_probe("accessibility", lambda: False)
        self.assertEqual(w(channel=1, solo=True)["outcome"]["refusal"]["code"], "permission_missing")
        called.assert_not_called()

    def test_timeout_blocks_writes_until_read(self):
        w = outcome.wrap_mutating_tool("set_playhead", mock.Mock(return_value={"timed_out": True}))
        res = w(bar=3)
        self.assertTrue(res["outcome"]["state_unknown"])
        nxt = outcome.wrap_mutating_tool("set_mute", mock.Mock(return_value={"verified": True}))
        blocked = nxt(channel=1, mute=True)
        self.assertEqual(blocked["outcome"]["refusal"]["code"], "writes_blocked_unknown_state")
        reader = outcome.wrap_read_tool("list_markers", mock.Mock(return_value={"markers": []}))
        reader()
        ok = nxt(channel=1, mute=True)
        self.assertIsNone(ok["outcome"]["refusal"])
        # Core mixing writes are confirmed only by a fresh read of Logic, which offline tests cannot make.
        self.assertEqual(ok["outcome"]["status"], "unverified")

    def test_timeout_exception_marks_unknown(self):
        w = outcome.wrap_mutating_tool("set_playhead", mock.Mock(side_effect=TimeoutError("AX timed out")))
        with self.assertRaises(TimeoutError):
            w(bar=1)
        self.assertTrue(outcome.guard_status()["unknown"])

    def test_track_mapping_read_only_call(self):
        w = outcome.wrap_mutating_tool("track_mapping", mock.Mock(return_value={"takes": []}))
        res = w(create_markers=False)
        self.assertEqual(res["outcome"]["write_attempted"], False)


TRACKS = [
    {"index": 1, "name": "Kick", "plugins": ["Channel EQ"]},
    {"index": 2, "name": "Audio 1", "plugins": []},
    {"index": 3, "name": "Audio 1", "plugins": ["Compressor"]},
    {"index": 4, "name": "Bass", "plugins": []},
]


class Targets(unittest.TestCase):
    def test_refs(self):
        rows = targets.annotate_tracks(TRACKS)
        self.assertEqual(rows[1]["occurrence"], 1)
        self.assertEqual(rows[2]["occurrence"], 2)
        self.assertFalse(rows[1]["name_unique"])
        self.assertEqual(targets.parse_ref(rows[2]["target_ref"])["name"], "Audio 1")

    def test_resolve_same_index(self):
        rows = targets.annotate_tracks(TRACKS)
        r = targets.resolve_ref(rows[3]["target_ref"], rows)
        self.assertEqual(r["name"], "Bass")
        self.assertFalse(r["moved_since_ref"])

    def test_resolve_moved_unique_name(self):
        rows = targets.annotate_tracks(TRACKS)
        ref = rows[3]["target_ref"]
        shifted = targets.annotate_tracks([{"index": 1, "name": "New", "plugins": []}] + TRACKS)
        r = targets.resolve_ref(ref, shifted)
        self.assertEqual(r["name"], "Bass")
        self.assertEqual(r["index"], 5)
        self.assertTrue(r["moved_since_ref"])

    def test_duplicate_shift_uses_fingerprint_or_refuses(self):
        rows = targets.annotate_tracks(TRACKS)
        ref = rows[2]["target_ref"]  # second Audio 1 with Compressor
        shifted = [{"index": 1, "name": "Audio 1", "plugins": ["Compressor"]},
                   {"index": 2, "name": "Kick", "plugins": ["Channel EQ"]},
                   {"index": 3, "name": "Audio 1", "plugins": []}]
        r = targets.resolve_ref(ref, shifted)
        self.assertEqual(r["index"], 1)

    def test_missing_and_malformed(self):
        with self.assertRaises(outcome.Refusal) as cm:
            targets.resolve_ref("garbage", targets.annotate_tracks(TRACKS))
        self.assertEqual(cm.exception.code, "invalid_target_ref")
        rows = targets.annotate_tracks(TRACKS)
        with self.assertRaises(outcome.Refusal) as cm:
            targets.resolve_ref(rows[0]["target_ref"], targets.annotate_tracks(TRACKS[1:]))
        self.assertEqual(cm.exception.code, "target_not_found")

    def test_expected_name(self):
        rows = targets.annotate_tracks(TRACKS)
        self.assertEqual(targets.check_expected_name("Bass", "Bass", rows)["index"], 4)
        with self.assertRaises(outcome.Refusal) as cm:
            targets.check_expected_name("Bass", "Kick", rows)
        self.assertEqual(cm.exception.code, "target_identity_mismatch")
        with self.assertRaises(outcome.Refusal) as cm:
            targets.check_expected_name("Audio 1", "Audio 1", rows)
        self.assertEqual(cm.exception.code, "ambiguous_target")

    def test_wrapper_resolves_target_ref(self):
        outcome.set_probe("preflight_enabled", lambda: False)
        rows = targets.annotate_tracks(TRACKS)
        calls = []

        def fake(track_name: str, new_name: str):
            calls.append({"track_name": track_name, "new_name": new_name})
            return {"verified": True}

        w = outcome.wrap_mutating_tool("rename_track", fake)
        with mock.patch.object(targets, "read_tracks", return_value=rows):
            res = w(track_name="Bass", new_name="Bass DI", target_ref=rows[3]["target_ref"])
        self.assertEqual(calls, [{"track_name": "Bass", "new_name": "Bass DI"}])
        self.assertEqual(res["outcome"]["target"]["name"], "Bass")
        with mock.patch.object(targets, "read_tracks", return_value=rows):
            res = w(track_name="Audio 1", new_name="X", target_ref=rows[1]["target_ref"])
        self.assertEqual(res["outcome"]["refusal"]["code"], "ambiguous_target")
        outcome.set_probe("preflight_enabled", None)

    def test_mcu_expected_name(self):
        bank = [{"channel": 1, "name": "Kick"}, {"channel": 2, "name": "Gtr2"}]
        self.assertEqual(targets.check_mcu_expected_name(2, "Guitar 2", bank)["mcu_channel"], 2)
        with self.assertRaises(outcome.Refusal):
            targets.check_mcu_expected_name(1, "Bass", bank)


class Resources(unittest.TestCase):
    def test_registered(self):
        uris = set(srv.mcp._resource_manager._resources)
        for u in resources.RESOURCE_URIS:
            self.assertIn(u, uris)
        self.assertEqual(set(srv.mcp._resource_manager._templates), set(resources.TEMPLATE_URIS))

    def test_catalog_statuses(self):
        cat = resources.tools_catalog()
        by = {r["tool"]: r for r in cat["tools"]}
        self.assertFalse(by["create_marker"]["live_verified"])
        self.assertTrue(by["set_mute"]["live_verified"])
        self.assertTrue(by["set_mute"]["accepts_target_ref"])
        self.assertIsNone(by["doctor"]["live_verified"])
        json.dumps(cat)

    def test_read_catalog_resource(self):
        async def go():
            return await srv.mcp._resource_manager._resources["logic://tools/catalog"].read()
        text = asyncio.run(go())
        self.assertIn("tool_count", text)

    def test_plugins_installed(self):
        out = resources.plugins_installed()
        self.assertIn("plugins", out)

    def test_idempotent_registration(self):
        self.assertEqual(resources.register_resources(srv.mcp), [])


class Doctor(unittest.TestCase):
    def test_report_shape(self):
        rep = doctor.doctor()
        self.assertEqual(rep["schema"], "logic_studio_mcp_doctor.v1")
        ids = {c["id"] for c in rep["checks"]}
        for cid in ("system.macos_version", "permissions.accessibility", "midi.logicmcp_port",
                    "logic.mcu_control_surface", "uad.mixer_engine", "python.dependencies", "config.file"):
            self.assertIn(cid, ids)
        for c in rep["checks"]:
            self.assertIn(c["status"], ("pass", "warn", "fail", "skip"))
        text = doctor.format_report(rep)
        self.assertIn("doctor", text)

    def test_cli(self):
        from logic_studio_mcp.__main__ import main
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["doctor", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["schema"], "logic_studio_mcp_doctor.v1")


class OfflineProject(unittest.TestCase):
    def _make(self, root: Path) -> Path:
        b = root / "Song.logicx"
        (b / "Resources").mkdir(parents=True)
        alt = b / "Alternatives" / "000"
        (alt / "Project File Backups" / "00").mkdir(parents=True)
        (alt / "Project File Backups" / "00" / "ProjectData").write_bytes(b"x")
        (alt / "ProjectData").write_bytes(b"\x00binary")
        audio = b / "Media" / "Audio Files"
        audio.mkdir(parents=True)
        with wave.open(str(audio / "Track A.wav"), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(b"\x00\x00" * 2 * 48000)
        with (b / "Resources" / "ProjectInformation.plist").open("wb") as fh:
            plistlib.dump({"LastSavedFrom": "Logic Pro 11.2.2", "VariantNames": {"0": "Song"}}, fh)
        with (alt / "MetaData.plist").open("wb") as fh:
            plistlib.dump({
                "BeatsPerMinute": 98.0, "SampleRate": 48000, "SongSignatureNumerator": 3,
                "SongSignatureDenominator": 4, "SongKey": "F", "SongGenderKey": "minor",
                "NumberOfTracks": 5, "AudioFiles": ["Audio Files/Track A.wav", "Audio Files/Missing.wav"],
                "UnusedAudioFiles": [],
            }, fh)
        return b

    def test_reads_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            b = self._make(Path(d))
            before = sorted(p.stat().st_mtime_ns for p in b.rglob("*"))
            r = offline_project.offline_read_project(str(b))
            after = sorted(p.stat().st_mtime_ns for p in b.rglob("*"))
            self.assertEqual(before, after)
            self.assertTrue(r["ok"])
            self.assertEqual(r["tempo_bpm"], 98.0)
            self.assertEqual(r["time_signature"], "3/4")
            self.assertEqual(r["key"], "F")
            self.assertEqual(r["track_count"], 5)
            self.assertEqual(r["audio_files"][0]["duration_sec"], 1.0)
            self.assertEqual(r["missing_audio_files"], ["Audio Files/Missing.wav"])
            self.assertEqual(r["alternatives"][0]["name"], "Song")
            self.assertEqual(len(r["alternatives"][0]["backups"]), 1)
            self.assertTrue(r["not_parseable"])

    def test_missing(self):
        r = offline_project.offline_read_project("/nonexistent/Nope.logicx")
        self.assertFalse(r["ok"])


class Registry(unittest.TestCase):
    def test_status(self):
        self.assertFalse(tool_status.status_for("organize_session")["live_verified"])
        self.assertTrue(tool_status.status_for("undo")["live_verified"])


if __name__ == "__main__":
    unittest.main()

