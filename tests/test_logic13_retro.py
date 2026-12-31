"""Offline unit tests for Logic 13 live-session retro fixes (tasks 1.1-5.4)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from logic_studio_mcp import dialogs, file_ops, logic_app, master_guard, mcu, plugins, regions


class TestAppResolver(unittest.TestCase):
    def test_known_bundle_ids_include_logic11_and_logic13(self) -> None:
        ids = logic_app.known_bundle_ids()
        self.assertIn("com.apple.logic10", ids)
        self.assertIn("com.apple.mobilelogic", ids)
        self.assertTrue(logic_app.is_logic_bundle_id("com.apple.logic10"))
        self.assertTrue(logic_app.is_logic_bundle_id("com.apple.mobilelogic"))
        self.assertTrue(logic_app.is_logic_process_name("Logic Pro"))
        self.assertTrue(logic_app.is_logic_process_name("Logic Pro Creator Studio"))
        self.assertFalse(logic_app.is_logic_bundle_id("com.apple.finder"))

    def test_resolve_running_creator_studio(self) -> None:
        fake_url = mock.Mock()
        fake_url.path.return_value = "/Applications/Logic Pro Creator Studio.app"
        fake_app = mock.Mock()
        fake_app.bundleIdentifier.return_value = "com.apple.mobilelogic"
        fake_app.localizedName.return_value = "Logic Pro Creator Studio"
        fake_app.processIdentifier.return_value = 4242
        fake_app.bundleURL.return_value = fake_url

        with mock.patch.object(logic_app, "find_running_logic_app", return_value=fake_app),              mock.patch.object(logic_app, "_read_bundle_plist", return_value={
                 "CFBundleShortVersionString": "13.0.1",
                 "CFBundleDisplayName": "Logic Pro Creator Studio",
             }):
            info = logic_app.resolve_logic_app()
        self.assertEqual(info.bundle_id, "com.apple.mobilelogic")
        self.assertEqual(info.process_name, "Logic Pro Creator Studio")
        self.assertEqual(info.app_menu_title, "Logic Pro")
        self.assertEqual(info.version, "13.0.1")
        self.assertEqual(info.major_version, 13)
        self.assertTrue(info.running)
        self.assertEqual(info.source, "running")

    def test_open_logic_command_uses_bundle_id(self) -> None:
        fake_info = logic_app.LogicAppInfo(bundle_id="com.apple.mobilelogic", process_name="Logic Pro Creator Studio")
        with mock.patch.object(logic_app, "resolve_logic_app", return_value=fake_info):
            cmd = logic_app.open_logic_command("/tmp/song.logicx")
        self.assertEqual(cmd, ["open", "-b", "com.apple.mobilelogic", "/tmp/song.logicx"])


class TestSecurityAndBlockingDialogs(unittest.TestCase):
    def test_security_downgrade_detection_and_button_guard(self) -> None:
        info = {
            "owner_app": "CoreServicesUIAgent",
            "kind": "dialog",
            "title": "Security Settings",
            "text": ["Lower Logic Pro security settings to load ThirdPartyAU?"],
            "buttons": ["Lower Security", "Cancel"],
            "security_downgrade": True,
        }
        self.assertTrue(dialogs.is_security_downgrade_dialog(info["title"], info["text"], info["buttons"]))
        self.assertTrue(dialogs.is_security_lowering_button("Lower Security", info))
        self.assertTrue(dialogs.is_security_lowering_button("Allow", info))
        self.assertTrue(dialogs.is_security_lowering_button("OK", info))
        self.assertFalse(dialogs.is_security_lowering_button("Cancel", info))
        desc = dialogs.format_blocking_dialog(info)
        self.assertIn("CoreServicesUIAgent", desc)
        self.assertIn("Lower Security", desc)
        self.assertIn("ThirdPartyAU", desc)


class TestMcuMessageDecoder(unittest.TestCase):
    def test_decode_solo_latch_fader_vpot(self) -> None:
        names = ["Kick", "Snare", "Bass", "Vox"]
        d_solo = mcu.decode_mcu_message(bytes([0x90, 0x0A, 0x7F]), names)
        self.assertEqual(d_solo["action"], "solo")
        self.assertEqual(d_solo["channel"], 3)
        self.assertEqual(d_solo["channel_name"], "Bass")
        self.assertTrue(d_solo["pressed"])

        d_latch = mcu.decode_mcu_message(bytes([0x90, 0x4E, 0x7F]), names)
        self.assertEqual(d_latch["action"], "auto_latch")

        d_fader = mcu.decode_mcu_message(bytes([0xE1, 0x00, 0x40]), names)
        self.assertEqual(d_fader["action"], "fader")
        self.assertEqual(d_fader["channel"], 2)
        self.assertEqual(d_fader["channel_name"], "Snare")

        d_vpot = mcu.decode_mcu_message(bytes([0xB0, 0x10, 0x43]), names)
        self.assertEqual(d_vpot["action"], "vpot_turn")
        self.assertEqual(d_vpot["channel"], 1)
        self.assertEqual(d_vpot["delta"], -3)


class TestLogic13Layouts(unittest.TestCase):
    def test_five_slider_bounce_time_group_accepted(self) -> None:
        # Logic 13 End time group has 5 AXSlider children; first 4 keep their meaning.
        kids = [f"s{i}" for i in range(5)]
        attrs = {
            "grp": {"AXRole": "AXGroup", "AXValue": "\t10\t1\t1\t1\t0", "AXChildren": kids},
        }
        for i, k in enumerate(kids):
            attrs[k] = {"AXRole": "AXSlider", "AXDescription": f"seg{i}"}

        def fake_attr(el, name):
            return attrs.get(el, {}).get(name)

        segs = master_guard.assert_time_group("grp", "test", attr_fn=fake_attr)
        self.assertEqual(len(segs), 4)
        self.assertEqual(segs, ["s0", "s1", "s2", "s3"])

    def test_transport_display_in_axtoolbar(self) -> None:
        tree = {
            "win": {"AXRole": "AXWindow", "AXChildren": ["tb"]},
            "tb": {"AXRole": "AXToolbar", "AXDescription": "", "AXChildren": ["grp1"]},
            "grp1": {"AXRole": "AXGroup", "AXDescription": "Transport Display", "AXChildren": []},
        }
        with mock.patch.object(regions, "_get_main_window", return_value="win"),              mock.patch.object(regions, "_attr", side_effect=lambda e, a: tree.get(e, {}).get(a)),              mock.patch.object(regions, "_children", side_effect=lambda e: tree.get(e, {}).get("AXChildren", [])):
            cb, lcd = regions._get_control_bar_and_lcd("app")
        self.assertEqual(cb, "tb")
        self.assertEqual(lcd, "grp1")

    def test_exact_stock_plugin_matching_prefers_stock_limiter(self) -> None:
        items = ["fab", "stock"]
        titles = {"fab": "FabFilter Pro-L 2 Limiter", "stock": "Limiter"}
        with mock.patch.object(plugins, "_attr", side_effect=lambda e, a: titles.get(e) if a == "AXTitle" else None):
            self.assertEqual(plugins._match_menu_item(items, "Limiter", exact_only=True), "stock")
            self.assertIsNone(plugins._match_menu_item(["fab"], "Limiter", exact_only=True))
            self.assertEqual(plugins._match_menu_item(["fab"], "Limiter", exact_only=False), "fab")

        paths = plugins._build_plugin_menu_paths("Limiter", "Stereo")
        self.assertEqual(paths[0][0], "EQ")
        self.assertIn(["Dynamics", "Limiter", "Stereo"], paths)
        # Stock categories come before top-level [raw]
        self.assertLess(paths.index(["Dynamics", "Limiter", "Stereo"]), paths.index(["Limiter"]))

    def test_hidden_insert_names_detected(self) -> None:
        self.assertTrue(plugins._has_hidden_insert_names([{"slot": 1, "name": "audio plug-in"}]))
        self.assertFalse(plugins._has_hidden_insert_names([{"slot": 1, "name": "Channel EQ"}]))


class TestImportAndTrackMapping(unittest.TestCase):
    def test_split_stereo_detection(self) -> None:
        res = file_ops.detect_split_stereo_files([
            "/tmp/OH.L.wav",
            "/tmp/OH.R.wav",
            "/tmp/Kick.wav",
            "/tmp/Keys_L.wav",
            "/tmp/Keys_R.wav",
        ])
        self.assertEqual(len(res["split_stereo_pairs"]), 2)
        self.assertEqual(len(res["warnings"]), 2)

    def test_track_mapping_zero_matched_files_returns_error(self) -> None:
        from logic_studio_mcp import track_mapping as tm

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "Empty.logicx"
            aud = proj / "Media" / "Audio Files"
            aud.mkdir(parents=True)
            (aud / "weird_name_without_take.wav").write_bytes(b"RIFF")
            with mock.patch.object(tm, "resolve_active_project_path", return_value=proj),                  mock.patch.object(tm, "_read_project_bpm", return_value=120.0),                  mock.patch.object(tm, "_safe_list_markers", return_value=[]),                  mock.patch.object(tm, "_read_reference_track_regions_ax", return_value=(None, [])):
                out = tm.track_mapping(project_path=str(proj))
            self.assertFalse(out["ok"])
            self.assertEqual(out["matched_files"], 0)
            self.assertIn("error", out)
            self.assertIn("weird_name_without_take.wav", out["unmatched_audio_files"])


if __name__ == "__main__":
    unittest.main()

