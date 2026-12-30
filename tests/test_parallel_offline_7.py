"""Evidence-based offline tests for parallel-offline-7 key command & automation fixes."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from logic_studio_mcp import automation_ext as au
from logic_studio_mcp import history
from logic_studio_mcp import midi_keycmds as kc
from logic_studio_mcp import project_ui as ui
from test_global_mastering_recording import Backend, El, menu_entry, menubar


class TestMidiAssignmentDetection(unittest.TestCase):
    def test_rejects_keyboard_shortcuts_and_accepts_midi_assignments(self):
        for bad in (None, "", "⌃⌘E", "⌘Z", "Shift-A", "Space"):
            self.assertFalse(kc._is_midi_assignment(bad), f"should reject {bad!r}")
        for good in ("CC 25", "CC 20", "CC20", "MIDI Ch. 16 CC 20", "BF 14", "Control Change 20"):
            self.assertTrue(kc._is_midi_assignment(good), f"should accept {good!r}")

    def test_run_key_command_flags_stale_keyboard_shortcut_as_unverified(self):
        with tempfile.TemporaryDirectory() as td:
            cat_path = Path(td) / "bindings.json"
            cat = kc.KeyCommandCatalog(path=cat_path)
            cat.upsert_binding("open_automation_event_list", cc=20, verified=True, ax_assignment="⌃⌘E")
            cat.upsert_binding("pause", cc=25, verified=True, ax_assignment="CC 25")

            res_stale = kc.run_key_command("Open Automation Event List", confirm=False, catalog_path=cat_path)
            res_midi = kc.run_key_command("Pause", confirm=False, catalog_path=cat_path)
            self.assertFalse(res_stale["binding_verified"])
            self.assertTrue(res_midi["binding_verified"])


class TestAutomationEventListMidiRoute(unittest.TestCase):
    def test_open_event_list_uses_verified_midi_binding(self):
        ael_win = El("AXWindow", title="proj - Automation Event List")
        b = Backend(windows=[El("AXWindow", title="proj - Tracks")], menubar=menubar({}))

        def fake_try(cmd_id, verifier=None):
            b.ws.append(ael_win)
            return mock.Mock(sent=True, verified=True)

        fake_cat = mock.Mock()
        fake_cat.get_binding.return_value = {"id": "open_automation_event_list", "cc": 20, "verified": True, "ax_assignment": "CC 20"}
        with mock.patch.object(kc, "KeyCommandCatalog", return_value=fake_cat),              mock.patch.object(kc, "try_run_key_command_route", side_effect=fake_try) as tr:
            win = au._open_event_list(b, "LSMV A")
        self.assertIs(win, ael_win)
        tr.assert_called_once()

    def test_open_event_list_skips_stale_keyboard_shortcut_binding(self):
        b = Backend(windows=[El("AXWindow", title="proj - Tracks")], menubar=menubar({}))
        fake_cat = mock.Mock()
        fake_cat.get_binding.return_value = {"id": "open_automation_event_list", "cc": 20, "verified": True, "ax_assignment": "⌃⌘E"}
        with mock.patch.object(kc, "KeyCommandCatalog", return_value=fake_cat),              mock.patch.object(kc, "try_run_key_command_route") as tr,              mock.patch.object(au, "_lane", return_value=None):
            win = au._open_event_list(b, "LSMV A")
        self.assertIsNone(win)
        tr.assert_not_called()


class TestDeleteAllTrackAutomationStaleMenuFallback(unittest.TestCase):
    def _run_delete(self, undo_before: str, undo_after: str, still_enabled: bool):
        del_item = menu_entry("Delete All Automation on Selected Track")
        vis_item = menu_entry("Delete Visible Automation on Selected Track")
        mb = menubar({"Mix": {"Delete Automation": [del_item, vis_item]}})
        b = Backend(windows=[El("AXWindow", title="proj - Tracks")], menubar=mb)

        def fake_press_menu(backend, paths):
            if not still_enabled:
                del_item.a["AXEnabled"] = False
                vis_item.a["AXEnabled"] = False

        undo_seq = iter([{"undo_title": undo_before}, {"undo_title": undo_after}])
        with mock.patch.object(ui, "connect", return_value=b),              mock.patch.object(au, "_header", return_value=(El("AXGroup"), "LSMV A")),              mock.patch.object(ui, "select_track", return_value=(El("AXGroup"), "LSMV A")),              mock.patch("logic_studio_mcp.appearance.selected_tracks", return_value=["LSMV A"]),              mock.patch.object(ui, "press_menu", side_effect=fake_press_menu),              mock.patch.object(au, "_lane_points", return_value=[]),              mock.patch.object(history, "get_undo_status", side_effect=lambda: next(undo_seq)):
            return au.delete_all_track_automation("LSMV A", confirm=True)

    def test_succeeds_via_undo_confirmation_when_closed_mix_menu_stays_enabled(self):
        res = self._run_delete("Undo Renaming", "Undo Delete All Automation", still_enabled=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])

    def test_fails_when_menu_stays_enabled_and_undo_did_not_change(self):
        res = self._run_delete("Undo Renaming", "Undo Renaming", still_enabled=True)
        self.assertFalse(res["ok"])
        self.assertFalse(res["verified"])


if __name__ == "__main__":
    unittest.main()
