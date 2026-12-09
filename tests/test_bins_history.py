"""Contenedores del panel Proyecto, marcadores con color/comentario, historial con nombres y mezcla de pistas."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

A = os.path.abspath          # rutas esperadas tal como las guarda el proyecto (en Windows llevan la unidad)

from editor.controller import Controller  # noqa: E402
from pyedit import EditorError, Project  # noqa: E402
from pyedit.project import TClip, build_render_command  # noqa: E402


class Bins(unittest.TestCase):
    def setUp(self):
        self.c = Controller()
        self.c.add_media(["/m/a.mp4", "/m/b.mp4", "/m/c.mp3"])

    def test_create_move_nested_and_breadcrumbs(self):
        a = self.c.new_bin("Tomas")
        b = self.c.new_bin("Día 1", a)
        self.c.move_media_to_bin(["/m/a.mp4"], b)
        p = self.c.project
        self.assertEqual(p.media_in(b), [A("/m/a.mp4")])
        self.assertEqual(p.media_in(""), [A("/m/b.mp4"), A("/m/c.mp3")])
        self.assertEqual([x["name"] for x in p.bin_ancestors(b)], ["Tomas", "Día 1"])
        self.assertEqual([x["id"] for x in p.bins_in("")], [a])
        self.c.move_media_to_bin(["/m/a.mp4"], "")
        self.assertEqual(p.media_in(b), [])

    def test_unique_names_and_rename_and_cycles(self):
        p = self.c.project
        a = self.c.new_bin("X")
        a2 = self.c.new_bin("X")
        self.assertEqual(p.bin_by_id(a2)["name"], "X 2")
        with self.assertRaises(EditorError):
            self.c.rename_bin(a, "  ")
        self.c.rename_bin(a, "Entrevistas")
        child = self.c.new_bin("hijo", a)
        with self.assertRaises(EditorError):
            self.c.move_bin_to(a, child)
        with self.assertRaises(EditorError):
            self.c.move_media_to_bin(["/m/a.mp4"], "no-existe")

    def test_delete_bin_moves_content_up(self):
        p = self.c.project
        a = self.c.new_bin("A")
        b = self.c.new_bin("B", a)
        self.c.move_media_to_bin(["/m/a.mp4"], b)
        self.c.delete_bin(b)
        self.assertEqual(p.media_in(a), [A("/m/a.mp4")])
        self.c.delete_bin(a)
        self.assertEqual(p.media_in(""), [A("/m/a.mp4"), A("/m/b.mp4"), A("/m/c.mp3")])
        self.assertEqual(p.bins, [])

    def test_bins_survive_undo_and_save(self):
        a = self.c.new_bin("Mi contenedor")
        self.c.move_media_to_bin(["/m/b.mp4"], a)
        self.c.project.clips.append(TClip("x", "video", 0, 0.0, "/m/a.mp4", 0, 2, 2))
        self.c.add_marker("m")
        self.c.undo()
        self.assertEqual(self.c.project.media_in(a), [A("/m/b.mp4")])           # el panel Proyecto no se deshace
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "p.ccsp")
            self.c.save_project(path)
            again = Project.load(path)
            self.assertEqual(again.media_in(a), [A("/m/b.mp4")])
            self.assertEqual(again.bins[0]["name"], "Mi contenedor")

    def test_remove_media_forgets_bin_entry_and_add_to_bin(self):
        a = self.c.new_bin("A")
        self.c.add_media(["/m/z.mp4"], bin_id=a)
        self.assertEqual(self.c.project.media_in(a), [A("/m/z.mp4")])
        self.c.remove_media("/m/z.mp4")
        self.assertNotIn(A("/m/z.mp4"), self.c.project.media_bin)

    def test_ensure_bin_is_idempotent(self):
        p = self.c.project
        self.assertEqual(p.ensure_bin("Tracks"), p.ensure_bin("Tracks"))
        self.assertEqual(len(p.bins), 1)


class Markers(unittest.TestCase):
    def test_edit_marker_fields(self):
        c = Controller()
        c.set_playhead(2.0)
        c.add_marker("uno")
        self.assertTrue(c.edit_marker(2.0, name="Entrada", color="rojo", comment="ojo aquí", dur=1.5))
        m = c.project.markers[0]
        self.assertEqual((m["name"], m["color"], m["comment"], m["dur"]), ("Entrada", "rojo", "ojo aquí", 1.5))
        self.assertTrue(c.edit_marker(2.0, t=5.0))
        self.assertEqual(c.project.markers[0]["t"], 5.0)
        self.assertFalse(c.edit_marker(99.0, name="x"))
        with self.assertRaises(KeyError):
            c.edit_marker(5.0, nada=1)
        c.undo()
        self.assertEqual(c.project.markers[0]["t"], 2.0)


class History(unittest.TestCase):
    def test_labels_and_jump(self):
        c = Controller()
        c.set_playhead(1.0)
        c.add_marker("a")
        c.set_playhead(2.0)
        c.add_marker("b")
        c.add_text(0.0)
        done, current, undone = c.history()
        self.assertEqual(done, ["Añadir marcador", "Añadir marcador", "Añadir texto"])
        self.assertEqual(current, "Añadir texto")
        c.history_jump(1)
        self.assertEqual(len(c.project.markers), 1)
        self.assertEqual(c.history()[2], ["Añadir marcador", "Añadir texto"])     # el primero es el siguiente en rehacerse
        c.history_jump(3)
        self.assertEqual(len(c.project.markers), 2)
        self.assertEqual(len(c.project.clips), 1)
        c.history_jump(0)
        self.assertEqual(c.project.markers, [])
        c.add_marker("nuevo")                       # una edición nueva descarta lo rehecho
        self.assertEqual(c.history()[2], [])

    def test_fx_edit_is_one_undo_step_with_label(self):
        c = Controller()
        c.project.clips.append(TClip("v", "video", 0, 0.0, "x.mp4", 0, 5, 5))
        eid = c.edit_fx("v", "add", type="gaussian_blur")
        self.assertEqual(c.history()[1], "Efectos")
        c.edit_fx("v", "set", fx_id=eid, key="radius", value=30)
        self.assertEqual(len(c.project.clip("v").effects), 1)
        c.undo()
        c.undo()
        self.assertEqual(c.project.clip("v").effects, [])

    def test_apply_effect_to_selection_respects_media(self):
        c = Controller()
        c.project.clips += [TClip("v", "video", 0, 0.0, "x.mp4", 0, 5, 5), TClip("a", "audio", 3, 0.0, "x.mp4", 0, 5, 5)]
        c.select(["v", "a"])
        self.assertEqual(c.apply_effect_to_selection("gaussian_blur"), ["v"])
        self.assertEqual(c.apply_effect_to_selection("audio_compressor"), ["a"])
        self.assertEqual(len(c.project.clip("a").effects), 1)


class Mixer(unittest.TestCase):
    def _cmd(self, p):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "x.wav")
            open(src, "wb").write(b"RIFF")
            for c in p.clips:
                c.path = src
            cmd, _ = build_render_command(p, os.path.join(d, "o.mp4"), d)
            return " ".join(cmd)

    def test_track_volume_pan_and_master_in_graph(self):
        p = Project()
        p.clips.append(TClip("a", "audio", 3, 0.0, "x", 0, 2, 2))
        base = self._cmd(p)
        self.assertNotIn("balance_out", base)
        p.tracks[3].volume = 0.5
        p.tracks[3].pan = -0.4
        p.master_volume = 0.8
        g = self._cmd(p)
        self.assertIn("volume=0.5000", g)
        self.assertIn("balance_out=-0.400", g)
        self.assertIn("volume=0.8000,alimiter", g)

    def test_controller_clamps(self):
        c = Controller()
        c.set_track_mix(3, volume=9, pan=-5)
        self.assertEqual((c.project.tracks[3].volume, c.project.tracks[3].pan), (4.0, -1.0))
        c.set_master_volume(-1)
        self.assertEqual(c.project.master_volume, 0.0)


if __name__ == "__main__":
    unittest.main()
