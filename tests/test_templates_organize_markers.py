"""Unit tests for template creation, session organization and marker management (pure logic only; no Logic UI)."""
from __future__ import annotations

import os
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from logic_studio_mcp import marker_edit as me
from logic_studio_mcp import organize as org
from logic_studio_mcp import save as save_mod
from logic_studio_mcp import templates as tpl


def _make_project(root: Path, name: str, tracks: int = 12) -> Path:
    p = root / f"{name}.logicx"
    alt = p / "Alternatives" / "000"
    alt.mkdir(parents=True)
    (alt / "MetaData.plist").write_bytes(plistlib.dumps({"NumberOfTracks": tracks, "AudioFiles": ["a", "b"]}))
    (alt / "ProjectData").write_bytes(b"data")
    return p


class TestConfigResolution(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.cfg = Path(self.td.name) / "cfg"
        self.patches = [
            mock.patch.object(save_mod, "CONFIG_DIR", self.cfg),
            mock.patch.dict(os.environ, {}, clear=False),
        ]
        for p in self.patches:
            p.start()
        os.environ.pop(save_mod.TEMPLATE_ENV_VAR, None)

    def tearDown(self) -> None:
        for p in self.patches:
            p.stop()
        self.td.cleanup()

    def test_generic_fallback(self) -> None:
        self.assertEqual(save_mod.resolve_default_template(), save_mod.GENERIC_TEMPLATE_PATH)
        self.assertTrue(save_mod.GENERIC_TEMPLATE_PATH.endswith("Rehearsal Mix.logicx"))

    def test_toml_config(self) -> None:
        self.cfg.mkdir()
        (self.cfg / "config.toml").write_text('default_template = "~/Templates/Band Rehearsal.logicx"\n')
        self.assertEqual(save_mod.resolve_default_template(), "~/Templates/Band Rehearsal.logicx")

    def test_json_config(self) -> None:
        self.cfg.mkdir()
        (self.cfg / "config.json").write_text('{"default_template": "~/Templates/Band Rehearsal.logicx"}')
        self.assertEqual(save_mod.resolve_default_template(), "~/Templates/Band Rehearsal.logicx")

    def test_env_wins(self) -> None:
        self.cfg.mkdir()
        (self.cfg / "config.toml").write_text('default_template = "~/from-file.logicx"\n')
        os.environ[save_mod.TEMPLATE_ENV_VAR] = "~/from-env.logicx"
        self.assertEqual(save_mod.resolve_default_template(), "~/from-env.logicx")

    def test_invalid_config_falls_back(self) -> None:
        self.cfg.mkdir()
        (self.cfg / "config.toml").write_text("not = = toml")
        self.assertEqual(save_mod.resolve_default_template(), save_mod.GENERIC_TEMPLATE_PATH)


class TestTemplatePlan(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.src = _make_project(self.root, "Band Rehearsal")
        self.tdir = self.root / "Project Templates"
        self.tdir.mkdir()

    def tearDown(self) -> None:
        self.td.cleanup()

    def plan(self, **kw):
        args = dict(
            template_name="Band Mix Template",
            source_project_path=str(self.src),
            open_state={"open": False},
            template_dir=self.tdir,
            work_dir=self.root / "work",
        )
        args.update(kw)
        return tpl.build_template_plan(**args)

    def test_name_validation(self) -> None:
        self.assertEqual(tpl.normalize_template_name(" Band Mix.logicx "), "Band Mix")
        for bad in ("", "  ", "../x", "a/b", "a:b", ".hidden"):
            with self.assertRaises(ValueError):
                tpl.normalize_template_name(bad)

    def test_basic_plan(self) -> None:
        p = self.plan()
        self.assertTrue(p["can_proceed"], p["blockers"])
        self.assertEqual(p["output_path"], str(self.tdir / "Band Mix Template.logicx"))
        self.assertFalse(p["output_exists"])
        self.assertEqual(p["source_summary"]["number_of_tracks"], 12)
        self.assertTrue(p["working_copy_path"].endswith("Band Rehearsal.logicx"))

    def test_default_source_is_open_project(self) -> None:
        p = self.plan(source_project_path=None, open_state={"open": True, "project_path": str(self.src), "title": "Band Rehearsal", "dirty": False})
        self.assertEqual(p["source_project_path"], str(self.src))
        self.assertTrue(p["source_is_open_project"])
        self.assertEqual(p["reopen_after"], str(self.src))

    def test_no_source(self) -> None:
        p = self.plan(source_project_path=None, open_state={"open": False})
        self.assertFalse(p["can_proceed"])

    def test_dirty_open_project_blocks_unless_opt_in(self) -> None:
        st = {"open": True, "project_path": str(self.src), "title": "Band Rehearsal", "dirty": True}
        self.assertFalse(self.plan(open_state=st)["can_proceed"])
        self.assertTrue(self.plan(open_state=st, allow_unsaved_changes=True)["can_proceed"])
        st_unknown = dict(st, dirty=None)
        self.assertFalse(self.plan(open_state=st_unknown)["can_proceed"])

    def test_existing_template_requires_overwrite(self) -> None:
        _make_project(self.tdir, "Band Mix Template")
        p = self.plan()
        self.assertTrue(p["output_exists"])
        self.assertFalse(p["can_proceed"])
        p2 = self.plan(overwrite=True)
        self.assertTrue(p2["can_proceed"])
        self.assertTrue(p2["would_overwrite"])
        self.assertIsNotNone(p2["backup_path"])

    def test_dry_run_changes_nothing(self) -> None:
        before = sorted(str(x) for x in self.root.rglob("*"))
        with mock.patch.object(save_mod, "get_open_project", return_value={"open": False}), \
             mock.patch.object(tpl, "TEMPLATE_DIR", self.tdir), \
             mock.patch.object(tpl, "WORK_DIR", self.root / "work"), \
             mock.patch.object(save_mod, "open_project", side_effect=AssertionError("must not open")), \
             mock.patch.object(save_mod, "close_project_without_saving", side_effect=AssertionError("must not close")):
            res = tpl.create_template_from_project("Band Mix Template", source_project_path=str(self.src), confirm=False)
        self.assertTrue(res["dry_run"])
        self.assertEqual(before, sorted(str(x) for x in self.root.rglob("*")))

    def test_confirm_with_blocker_does_nothing(self) -> None:
        _make_project(self.tdir, "Band Mix Template")
        with mock.patch.object(save_mod, "get_open_project", return_value={"open": False}), \
             mock.patch.object(tpl, "TEMPLATE_DIR", self.tdir), \
             mock.patch.object(tpl, "WORK_DIR", self.root / "work"), \
             mock.patch.object(save_mod, "open_project", side_effect=AssertionError("must not open")):
            res = tpl.create_template_from_project("Band Mix Template", source_project_path=str(self.src), confirm=True)
        self.assertFalse(res["ok"])
        self.assertFalse((self.root / "work").exists())


class TestOrganize(unittest.TestCase):
    def test_classification(self) -> None:
        cases = {
            "Kick In": ("drums", "deep"),
            "Snare Top": ("drums", "deep"),
            "OH": ("drums", "light"),
            "Overhead L": ("drums", "light"),
            "Room": ("drums", "light"),
            "Tom 2": ("drums", "main"),
            "Bass DI": ("bass", "main"),
            "Guitar 1": ("guitars", "main"),
            "Gtr 2": ("guitars", "main"),
            "Lead Guitar": ("guitars", "lead"),
            "Keys": ("keys", "main"),
            "Lead Vox": ("vocals", "lead"),
            "Backing Vocals": ("vocals", "backing"),
            "Bass Vocal": ("vocals", "backing"),
            "Drum Vocal": ("vocals", "backing"),
            "Reverb Return": ("fx", "fx"),
            "Tambourine": ("other", "main"),
            "Master": ("skip", "system"),
            "Stereo Out": ("skip", "system"),
        }
        for name, (g, role) in cases.items():
            c = org.classify_track(name)
            self.assertEqual((c["group"], c["role"]), (g, role), name)

    def test_palette_never_red(self) -> None:
        for k, v in org.DEFAULT_PALETTE.items():
            self.assertFalse(org._is_red_spec(v), k)
        self.assertTrue(org._is_red_spec("red"))
        self.assertTrue(org._is_red_spec("1,0"))

    def test_color_state(self) -> None:
        self.assertEqual(org.color_state(None), "unknown")
        self.assertEqual(org.color_state((128, 128, 128)), "default")
        self.assertEqual(org.color_state((220, 30, 30)), "red")
        self.assertEqual(org.color_state((40, 160, 60)), "colored")

    def _rows(self, spec, mode="respect"):
        tracks = [{"name": n, "color_rgb": c} for n, c in spec]
        return {r["track"]: r for r in org.plan_colors(tracks, color_mode=mode)}

    def test_respect_keeps_consistent_groups(self) -> None:
        rows = self._rows([
            ("Kick", (200, 140, 60)), ("Snare Top", (190, 130, 55)),
            ("Bass", (30, 50, 160)),
            ("Guitar 1", (40, 160, 60)), ("Guitar 2", (50, 170, 70)),
        ])
        for n in ("Kick", "Snare Top", "Bass", "Guitar 1", "Guitar 2"):
            self.assertEqual(rows[n]["action"], "keep", (n, rows[n]["reason"]))

    def test_respect_recolors_red_and_default(self) -> None:
        rows = self._rows([("Kick", (220, 30, 30)), ("Snare Top", (120, 120, 120)), ("Bass", (30, 50, 160))])
        self.assertEqual(rows["Kick"]["action"], "change")
        self.assertIn("red", rows["Kick"]["reason"])
        self.assertEqual(rows["Snare Top"]["action"], "change")
        self.assertEqual(rows["Bass"]["action"], "keep")

    def test_respect_recolors_inconsistent_member(self) -> None:
        rows = self._rows([
            ("Guitar 1", (40, 160, 60)), ("Guitar 2", (50, 170, 70)), ("Guitar 3", (40, 80, 200)),
        ])
        self.assertEqual(rows["Guitar 1"]["action"], "keep")
        self.assertEqual(rows["Guitar 2"]["action"], "keep")
        self.assertEqual(rows["Guitar 3"]["action"], "change")

    def test_respect_groups_not_distinct(self) -> None:
        rows = self._rows([("Bass", (40, 160, 60)), ("Guitar 1", (45, 165, 65))])
        self.assertEqual(rows["Bass"]["action"], "change")
        self.assertEqual(rows["Guitar 1"]["action"], "change")

    def test_fill_missing_and_recolor_all(self) -> None:
        spec = [("Guitar 1", (40, 80, 200)), ("Kick", (120, 120, 120))]
        fm = self._rows(spec, "fill_missing")
        self.assertEqual(fm["Guitar 1"]["action"], "keep")
        self.assertEqual(fm["Kick"]["action"], "change")
        ra = self._rows(spec, "recolor_all")
        self.assertEqual(ra["Guitar 1"]["action"], "change")
        self.assertEqual(ra["Guitar 1"]["color"], org.DEFAULT_PALETTE["guitars"])

    def test_master_never_changed(self) -> None:
        rows = self._rows([("Master", (220, 30, 30))], "recolor_all")
        self.assertEqual(rows["Master"]["action"], "keep")

    def test_session_plan_stacks(self) -> None:
        plan = org.build_session_plan(["Kick", "Snare Top", "OH", "Bass", "Guitar 1", "Lead Vox", "Backing Vox"])
        names = {s["name"]: s["tracks"] for s in plan["stacks"]}
        self.assertEqual(names["Drums"], ["Kick", "Snare Top", "OH"])
        self.assertEqual(names["Vocals"], ["Lead Vox", "Backing Vox"])
        plan2 = org.build_session_plan(["Kick", "Snare Top", "Drum Bus"])
        self.assertEqual(plan2["stacks"], [])

    def test_invalid_mode(self) -> None:
        with self.assertRaises(ValueError):
            org.plan_colors([], color_mode="nope")


class TestMarkers(unittest.TestCase):
    MARKERS = [
        {"index": 1, "name": "Take 1", "bar": 5, "beat": 1},
        {"index": 2, "name": "Take 2", "bar": 40, "beat": 1},
        {"index": 3, "name": "Bridge", "bar": 80, "beat": 3},
        {"index": 4, "name": "Take 3", "bar": 120, "beat": 1},
    ]

    def test_resolve(self) -> None:
        self.assertEqual(me.resolve_marker(self.MARKERS, 2)["name"], "Take 2")
        self.assertEqual(me.resolve_marker(self.MARKERS, "3")["name"], "Bridge")
        self.assertEqual(me.resolve_marker(self.MARKERS, "bridge")["index"], 3)
        self.assertEqual(me.resolve_marker(self.MARKERS, "brid")["index"], 3)
        with self.assertRaises(ValueError):
            me.resolve_marker(self.MARKERS, "Take")  # ambiguous substring
        with self.assertRaises(ValueError):
            me.resolve_marker(self.MARKERS, 9)
        with self.assertRaises(ValueError):
            me.resolve_marker(self.MARKERS, "nope")

    def test_delete_selection(self) -> None:
        sel = me.select_markers_for_delete(self.MARKERS, ["Bridge"])
        self.assertEqual([m["index"] for m in sel], [3])
        sel = me.select_markers_for_delete(self.MARKERS, start_bar=40, end_bar=80)
        self.assertEqual([m["index"] for m in sel], [2, 3])
        sel = me.select_markers_for_delete(self.MARKERS, [1], start_bar=120)
        self.assertEqual([m["index"] for m in sel], [1, 4])
        with self.assertRaises(ValueError):
            me.select_markers_for_delete(self.MARKERS)
        with self.assertRaises(ValueError):
            me.select_markers_for_delete(self.MARKERS, start_bar=90, end_bar=10)

    def test_bulk_create_plan(self) -> None:
        plan = me.plan_bulk_create(self.MARKERS, [{"bar": 40, "name": "dup"}, {"bar": 60.4, "name": "New"}, {"bar": 60}])
        self.assertIn("skip", plan[0])
        self.assertEqual(plan[1]["bar"], 60)
        self.assertNotIn("skip", plan[1])
        self.assertIn("skip", plan[2])
        with self.assertRaises(ValueError):
            me.plan_bulk_create(self.MARKERS, [{"name": "x"}])

    def test_items_from_track_mapping(self) -> None:
        tm = {"takes": [{"take": 1, "active_start_bar": 10.2}, {"take": 2, "active_start_bar": None}, {"take": None, "region_name": "Jam", "active_start_bar": 50}]}
        self.assertEqual(me.items_from_track_mapping(tm), [{"bar": 10, "name": "Take 1"}, {"bar": 50, "name": "Jam"}])

    def test_bulk_delete_dry_run(self) -> None:
        app, window = object(), object()
        with mock.patch("logic_studio_mcp.plugins._get_logic_app", return_value=(object(), app)) as get_app, \
             mock.patch.object(me, "_open_marker_list", return_value=(window, False)) as opened, \
             mock.patch.object(me, "_close_if_needed") as closed, \
             mock.patch.object(me, "_snapshot", return_value=self.MARKERS) as snapshot, \
             mock.patch.object(me, "delete_marker", side_effect=AssertionError("must not delete")):
            res = me.delete_markers(start_bar=40, end_bar=80, confirm=False)
        get_app.assert_called_once_with(activate=True)
        opened.assert_called_once_with(app)
        snapshot.assert_called_once_with(window)
        closed.assert_called_once_with(window, False, app)
        self.assertTrue(res["dry_run"])
        self.assertEqual([m["index"] for m in res["would_delete"]], [2, 3])


if __name__ == "__main__":
    unittest.main()
