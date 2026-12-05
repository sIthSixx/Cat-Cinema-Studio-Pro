import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import dock_logic as d  # noqa: E402


class WorkspacesTest(unittest.TestCase):
    def test_every_builtin_is_valid_and_has_the_core_panels(self):
        for name in d.WORKSPACES:
            tree = d.workspace(name)
            d.validate(tree)
            have = set(d.panels(tree))
            for core in ("source", "program", "timeline", "tools", "meters", "project"):
                if name == "Importar" and core == "program":
                    continue
                self.assertIn(core, have, f"{name} sin {core}")

    def test_editing_matches_the_premiere_layout(self):
        t = d.workspace("Edición")
        self.assertTrue(t["v"])                                          # arriba / abajo
        top, bottom = t["a"], t["b"]
        self.assertFalse(top["v"])
        monitors, right = top["a"], top["b"]
        self.assertEqual(d.panels(monitors)[:2], ["source", "controls"])
        self.assertIn("program", d.panels(monitors))
        self.assertIn("props", d.panels(right))
        self.assertEqual(d.panels(bottom)[:2], ["project", "browser"])
        self.assertEqual(d.panels(bottom)[-3:], ["tools", "timeline", "meters"])

    def test_all_pages_are_workspaces_and_factory_is_a_fresh_copy(self):
        for p in d.PAGES:
            self.assertIn(p, d.WORKSPACES)
        a = d.workspace("Edición")
        a["size"]["v"] = 0.1
        self.assertNotEqual(d.workspace("Edición")["size"]["v"], 0.1)

    def test_thin_columns_are_fixed(self):
        t = d.workspace("Edición")
        bottom_row = d.get(t, "b")["b"]                                  # Herramientas | (Secuencia | Medidores)
        self.assertEqual(bottom_row["size"]["mode"], "fixed_a")
        self.assertEqual(bottom_row["b"]["size"]["mode"], "fixed_b")


class EditTest(unittest.TestCase):
    def setUp(self):
        self.t = d.hsplit(d.ratio(0.5), d.tabs(["project", "info", "history"], 1), d.vsplit(d.ratio(0.5), d.tabs(["source"]), d.tabs(["program"])))

    def test_close_keeps_the_visible_tab(self):
        t = d.close(self.t, "project")
        self.assertEqual(d.get(t, "a")["panels"], ["info", "history"])
        self.assertEqual(d.get(t, "a")["active"], 0)                     # «info» seguía a la vista
        t = d.close(self.t, "history")
        self.assertEqual(d.get(t, "a")["active"], 1)
        t = d.close(self.t, "info")                                      # la que se veía: pasa a la vecina
        self.assertEqual(d.get(t, "a")["panels"], ["project", "history"])
        self.assertEqual(d.get(t, "a")["active"], 1)

    def test_closing_the_last_panel_of_a_group_collapses_the_split(self):
        t = d.close(self.t, "source")
        self.assertEqual(d.get(t, "b"), d.tabs(["program"]))
        t = d.close(d.close(d.close(t, "project"), "info"), "history")
        self.assertEqual(t, d.tabs(["program"]))
        self.assertIsNone(d.close(d.tabs(["program"]), "program"))

    def test_original_is_not_modified(self):
        before = copy.deepcopy(self.t)
        d.close(self.t, "project")
        d.move(self.t, "project", "source", "left")
        d.open_panel(self.t, "effects")
        self.assertEqual(self.t, before)

    def test_open_goes_next_to_a_panel_or_to_the_first_group(self):
        t = d.open_panel(self.t, "effects", near="program")
        self.assertEqual(d.get(t, "bb")["panels"], ["program", "effects"])
        self.assertEqual(d.get(t, "bb")["active"], 1)
        t = d.open_panel(self.t, "effects")
        self.assertEqual(d.get(t, "a")["panels"][-1], "effects")
        t2 = d.open_panel(t, "project")                                  # ya abierto: solo se trae al frente
        self.assertEqual(d.get(t2, "a")["active"], 0)
        with self.assertRaises(KeyError):
            d.open_panel(self.t, "nada")
        self.assertEqual(d.open_panel(None, "program"), d.tabs(["program"]))

    def test_move_to_another_group_as_a_tab(self):
        t = d.move(self.t, "history", "source", "center")
        self.assertEqual(d.get(t, "a")["panels"], ["project", "info"])
        self.assertEqual(d.get(t, "ba")["panels"], ["source", "history"])
        self.assertEqual(d.get(t, "ba")["active"], 1)
        d.validate(t)

    def test_move_reorders_inside_the_group(self):
        t = d.move(self.t, "history", "project", "center", index=0)
        self.assertEqual(d.get(t, "a")["panels"], ["history", "project", "info"])
        self.assertEqual(d.get(t, "a")["active"], 0)

    def test_move_to_an_edge_splits_that_group(self):
        t = d.move(self.t, "info", "program", "bottom")
        sp = d.get(t, "bb")
        self.assertEqual((sp["t"], sp["v"]), ("split", True))
        self.assertEqual(sp["a"], d.tabs(["program"]))
        self.assertEqual(sp["b"], d.tabs(["info"]))
        t = d.move(self.t, "info", "program", "left")
        sp = d.get(t, "bb")
        self.assertEqual((sp["v"], d.panels(sp)), (False, ["info", "program"]))
        d.validate(t)
        self.assertEqual(sorted(d.panels(t)), sorted(d.panels(self.t)))

    def test_move_alone_onto_own_edge_is_a_noop(self):
        self.assertEqual(d.move(self.t, "source", "source", "top"), self.t)

    def test_dropping_a_panel_on_its_own_group_edge_splits_it_off(self):
        t = d.move(self.t, "info", "info", "right")
        self.assertEqual(d.panels(d.get(t, "a")), ["project", "history", "info"][:2] + ["info"])
        self.assertEqual(d.get(t, "a")["t"], "split")
        self.assertEqual(sorted(d.panels(t)), sorted(d.panels(self.t)))
        d.validate(t)

    def test_move_the_only_panel_of_a_group_collapses_its_old_place(self):
        t = d.move(self.t, "source", "project", "right")
        self.assertEqual(d.get(t, "b"), d.tabs(["program"]))
        self.assertEqual(d.panels(d.get(t, "a")), ["project", "info", "history", "source"])
        self.assertEqual(sorted(d.panels(t)), sorted(d.panels(self.t)))

    def test_maximized_shows_only_that_group(self):
        t = d.maximized(self.t, "history")
        self.assertEqual(t, {"t": "tabs", "panels": ["project", "info", "history"], "active": 2})
        self.assertEqual(self.t["a"]["active"], 1)

    def test_visible_panel(self):
        self.assertTrue(d.visible_panel(self.t, "info"))
        self.assertFalse(d.visible_panel(self.t, "project"))
        self.assertFalse(d.visible_panel(self.t, "effects"))


class SizesTest(unittest.TestCase):
    def test_sizes_for_each_mode(self):
        self.assertEqual(d.sizes_for(d.ratio(0.25), 1000), (250, 750))
        self.assertEqual(d.sizes_for(d.fixed_a(64), 1000), (64, 936))
        self.assertEqual(d.sizes_for(d.fixed_b(116), 1000), (884, 116))

    def test_minimums_and_tiny_areas(self):
        a, b = d.sizes_for(d.fixed_a(5000), 400)
        self.assertEqual((a, b), (340, 60))
        a, b = d.sizes_for(d.ratio(0.01), 400)
        self.assertEqual((a, b), (60, 340))
        a, b = d.sizes_for(d.ratio(0.5), 50)
        self.assertEqual(a + b, 50)
        self.assertEqual(d.sizes_for(d.ratio(0.5), 0), (0, 0))

    def test_dragging_a_handle_keeps_the_mode(self):
        t = d.workspace("Edición")
        r = d.set_size(t, "", 300, 1000)
        self.assertEqual(r["size"], {"mode": "ratio", "v": 0.3})
        path = "bb"                                                      # Herramientas | resto
        r = d.set_size(t, path, 80, 1000)
        sub = d.get(r, path)
        self.assertEqual(sub["size"], {"mode": "fixed_a", "v": 80.0})
        path = "bbb"                                                     # Secuencia | Medidores
        r = d.set_size(t, path, 880, 1000)
        self.assertEqual(d.get(r, path)["size"], {"mode": "fixed_b", "v": 120.0})
        self.assertEqual(t, d.workspace("Edición"))


class ValidateRepairTest(unittest.TestCase):
    def test_validate_rejects_bad_trees(self):
        for bad in (None, {}, {"t": "tabs", "panels": [], "active": 0}, {"t": "tabs", "panels": ["zzz"], "active": 0},
                    {"t": "tabs", "panels": ["project"], "active": 3},
                    d.hsplit(d.ratio(0.5), d.tabs(["project"]), d.tabs(["project"])),
                    {"t": "split", "v": False, "a": d.tabs(["project"]), "b": d.tabs(["info"]), "size": {"mode": "x", "v": 1}}):
            with self.assertRaises(ValueError):
                d.validate(bad)

    def test_repair_drops_unknown_and_repeated_and_collapses(self):
        messy = {"t": "split", "v": False,
                 "a": {"t": "tabs", "panels": ["project", "fantasma", "project"], "active": 9},
                 "b": {"t": "tabs", "panels": ["fantasma"], "active": 0},
                 "size": {"mode": "ratio", "v": 7}}
        fixed = d.repair(messy)
        self.assertEqual(fixed, d.tabs(["project"]))
        d.validate(fixed)
        messy2 = d.hsplit(d.ratio(5), d.tabs(["project"]), d.tabs(["info"]))
        fixed2 = d.repair(messy2)
        self.assertEqual(fixed2["size"], {"mode": "ratio", "v": 0.95})
        self.assertIsNone(d.repair("basura"))
        self.assertIsNone(d.repair({"t": "tabs", "panels": ["nada"], "active": 0}))

    def test_missing(self):
        self.assertEqual(d.missing(d.tabs(["project"]), ["project", "timeline"]), ["timeline"])


class SavedWorkspacesTest(unittest.TestCase):
    def test_names_and_layout_of(self):
        saved = {"Zeta": d.tabs(["project"]), "alfa": d.tabs(["program"]), "Color": d.tabs(["color"])}
        names = d.workspace_names(saved)
        self.assertEqual(names[:len(d.WORKSPACES)], list(d.WORKSPACES))
        self.assertEqual(names[len(d.WORKSPACES):], ["alfa", "Zeta"])
        self.assertEqual(d.layout_of("Color", saved), d.tabs(["color"]))          # tus cambios a uno de fábrica
        self.assertEqual(d.layout_of("Audio", saved), d.workspace("Audio"))
        self.assertEqual(d.layout_of("Zeta", saved), d.tabs(["project"]))
        self.assertEqual(d.layout_of("No existe", saved), d.workspace(d.DEFAULT_WORKSPACE))
        self.assertEqual(d.layout_of("Zeta", {"Zeta": {"t": "basura"}}), d.workspace(d.DEFAULT_WORKSPACE))

    def test_names_rename_delete(self):
        saved = {"Mío": d.tabs(["project"])}
        self.assertEqual(d.check_new_name("  Mi   otro ", saved), "Mi otro")
        for bad in ("", "   ", "edición", "mío"):
            with self.assertRaises(ValueError):
                d.check_new_name(bad, saved)
        out = d.rename(saved, "Mío", "Nuevo")
        self.assertEqual(list(out), ["Nuevo"])
        with self.assertRaises(ValueError):
            d.rename({"Color": d.tabs(["color"])}, "Color", "Otro")
        self.assertEqual(d.delete(saved, "Mío"), {})
        self.assertEqual(d.delete({"Color": d.tabs(["color"])}, "Color"), {})     # vuelve el original
        with self.assertRaises(ValueError):
            d.delete({}, "Color")


if __name__ == "__main__":
    unittest.main()
