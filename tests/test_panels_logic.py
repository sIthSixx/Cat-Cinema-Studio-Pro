"""Lógica de los paneles nativos: Proyecto, Efectos, Marcadores, Historial, Información y ajustes del usuario."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

A = os.path.abspath          # rutas esperadas tal como las guarda el proyecto (en Windows llevan la unidad)

from editor import panels_logic as pl  # noqa: E402
from editor.controller import Controller  # noqa: E402
from editor.presets import PresetStore  # noqa: E402
from pyedit.core import MediaInfo  # noqa: E402
from pyedit.project import TClip  # noqa: E402


class ProjectPanel(unittest.TestCase):
    def setUp(self):
        self.c = Controller()
        self.c.add_media(["/m/boda.mp4", "/m/paisaje.mp4", "/m/musica.mp3"])
        self.a = self.c.new_bin("Tomas")
        self.b = self.c.new_bin("Cielos", self.a)
        self.c.move_media_to_bin(["/m/paisaje.mp4"], self.b)

    def test_root_and_nested_views(self):
        root = pl.project_view(self.c.project)
        self.assertEqual([b["name"] for b in root.bins], ["Tomas"])
        self.assertEqual(root.media, [A("/m/boda.mp4"), A("/m/musica.mp3")])
        self.assertEqual(root.crumbs, [("", "Proyecto")])
        inner = pl.project_view(self.c.project, self.b)
        self.assertEqual(inner.media, [A("/m/paisaje.mp4")])
        self.assertEqual([n for _, n in inner.crumbs], ["Proyecto", "Tomas", "Cielos"])

    def test_search_looks_everywhere(self):
        v = pl.project_view(self.c.project, "", "pais")
        self.assertEqual(v.media, [A("/m/paisaje.mp4")])
        self.assertEqual(pl.project_view(self.c.project, "", "tomas").bins[0]["id"], self.a)
        self.assertEqual(pl.count_text(pl.project_view(self.c.project, "", "boda")), "1 elemento")


class EffectsPanel(unittest.TestCase):
    def test_tree_structure_and_search(self):
        tree = pl.effects_tree(transitions=[("dissolve", "Fundido encadenado", "")])
        self.assertEqual([n.label for n in tree], ["Ajustes preestablecidos", "Efectos de audio", "Efectos de video",
                                                    "Transiciones de video"])
        leaves = [n for n in pl.flatten(tree) if n.kind == "effect"]
        self.assertIn("Clave de croma", [n.label for n in leaves])
        self.assertIn("Compresor", [n.label for n in leaves])
        found = pl.flatten(pl.effects_tree("desenfoque"))
        self.assertEqual(sorted(n.label for n in found if n.kind == "effect"),
                         ["Desenfoque de caja", "Desenfoque direccional", "Desenfoque gaussiano"])
        self.assertEqual(pl.effects_tree("zzzz"), [])

    def test_looks_listed_as_presets(self):
        looks = [n for n in pl.flatten(pl.effects_tree()) if n.kind == "look"]
        self.assertGreaterEqual(len(looks), 15)

    def test_user_presets_appear(self):
        tree = pl.effects_tree(user_presets=[{"name": "Mi voz", "media": "audio", "effects": []}])
        self.assertIn("Mi voz", [n.label for n in pl.flatten(tree)])


class Rows(unittest.TestCase):
    def test_marker_and_history_rows(self):
        c = Controller()
        c.set_playhead(2.0)
        c.add_marker("uno")
        rows = pl.marker_rows(c.project)
        self.assertEqual((rows[0].name, rows[0].color, rows[0].time_text), ("uno", "verde", "00:00:02:00"))
        self.assertEqual(pl.history_rows([], "Estado inicial", []), [("Estado inicial", "actual")])
        r = pl.history_rows(["A", "B"], "B", ["C"])
        self.assertEqual(r, [("Estado inicial", "hecho"), ("A", "hecho"), ("B", "actual"), ("C", "deshecho")])

    def test_info_rows(self):
        c = Controller()
        clip = TClip("v", "video", 0, 1.0, "/m/a.mp4", 0, 4, 10, name="a.mp4")
        c.project.clips.append(clip)
        c.edit_fx("v", "add", type="gaussian_blur")
        rows = dict(pl.clip_info(c.project, clip))
        self.assertEqual(rows["Tipo"], "Video")
        self.assertEqual(rows["Efectos"], "Desenfoque gaussiano")
        self.assertEqual(rows["Duración"], "00:00:04:00")
        m = dict(pl.media_info(c.project, "/no/existe.mp4", MediaInfo("/no/existe.mp4", 5.0, 1920, 1080, 30.0, True, True)))
        self.assertEqual(m["Resolución"], "1920×1080")
        self.assertEqual(m["Estado"], "No encontrado")
        s = dict(pl.sequence_info(c.project, 1.0))
        self.assertEqual(s["Clips"], "1")


class Presets(unittest.TestCase):
    def test_save_load_replace_remove(self):
        with tempfile.TemporaryDirectory() as d:
            c = Controller()
            c.project.clips.append(TClip("a", "audio", 3, 0.0, "x", 0, 2, 2))
            c.edit_fx("a", "add", type="audio_compressor")
            store = PresetStore(d)
            store.add_from_clip("Mi voz", c.project.clip("a"))
            store.add_from_clip("Mi voz", c.project.clip("a"))
            self.assertEqual(store.names(), ["Mi voz"])
            again = PresetStore(d)
            self.assertEqual(again.get("Mi voz")["effects"][0]["type"], "audio_compressor")
            self.assertEqual(again.get("Mi voz")["media"], "audio")
            self.assertTrue(again.remove("Mi voz"))
            self.assertEqual(PresetStore(d).names(), [])
            with self.assertRaises(ValueError):
                store.add_from_clip("", c.project.clip("a"))
            c.project.clips.append(TClip("v", "video", 0, 0.0, "x", 0, 2, 2))
            with self.assertRaises(ValueError):
                store.add_from_clip("vacío", c.project.clip("v"))

    def test_corrupt_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "presets.json"), "w").write("{{{")
            with self.assertLogs(level="ERROR"):
                self.assertEqual(PresetStore(d).items, [])


if __name__ == "__main__":
    unittest.main()
