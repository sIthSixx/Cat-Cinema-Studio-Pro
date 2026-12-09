"""Anidar y capa de ajuste desde el controlador: un solo paso de deshacer, entrar a la secuencia anidada y volver
sin perder nada, guardar siempre el proyecto principal y no pegar una anidada dentro de sí misma."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import ADJUST_DEFAULT_DURATION, Controller  # noqa: E402
from pyedit import EditorError, Project  # noqa: E402
from pyedit.kinds import ADJUST, NEST, NEST_AUDIO  # noqa: E402
from pyedit.project import TClip, new_id  # noqa: E402


def clip(track, start, length, kind="video", path="a.mp4"):
    return TClip(id=new_id(), kind=kind, track=track, start=start, path=path, src_in=0.0, src_out=length,
                 src_len=10.0)


class Base(unittest.TestCase):
    def setUp(self):
        self.c = Controller()
        p = self.c.project
        self.v1 = clip(0, 0.0, 4.0)
        self.v2 = clip(1, 1.0, 2.0, path="b.mp4")
        self.a1 = clip(p.track_indices("audio")[0], 0.0, 4.0, kind="audio")
        p.clips += [self.v1, self.v2, self.a1]

    def layout(self, p=None):
        p = p or self.c.project
        return sorted((c.kind, c.track, round(c.start, 3), round(c.end, 3), c.path) for c in p.clips)


class Adjustment(Base):
    def test_goes_above_what_it_covers_and_uses_in_out(self):
        self.c.project.seq_in, self.c.project.seq_out = 1.0, 3.0
        adj = self.c.project.clip(self.c.add_adjustment_layer())
        self.assertEqual(adj.kind, ADJUST)
        self.assertEqual((adj.start, adj.end), (1.0, 3.0))
        self.assertGreater(adj.track, self.v2.track)
        self.assertEqual(self.c.selection, {adj.id})
        self.c.undo()
        self.assertFalse(any(c.kind == ADJUST for c in self.c.project.clips))

    def test_default_length_from_the_playhead(self):
        self.c.playhead = 6.0
        adj = self.c.project.clip(self.c.add_adjustment_layer())
        self.assertAlmostEqual(adj.start, 6.0)
        self.assertAlmostEqual(adj.duration, ADJUST_DEFAULT_DURATION)


class Nesting(Base):
    def test_nest_is_one_undo_step(self):
        before = self.layout()
        self.c.select([self.v1.id, self.v2.id, self.a1.id])
        ids = self.c.nest_selection("Escena")
        self.assertEqual(sorted(self.c.project.clip(i).kind for i in ids), [NEST, NEST_AUDIO])
        self.assertEqual(self.c.history()[1], "Anidar")
        self.c.undo()
        self.assertEqual(self.layout(), before)
        self.c.redo()
        self.assertEqual(len(self.c.project.clips), 2)

    def test_unnest_brings_everything_back_and_cleans_up(self):
        before = self.layout()
        self.c.select([self.v1.id, self.v2.id, self.a1.id])
        nest = self.c.nest_selection()[0]
        self.c.unnest_clip(nest)
        self.assertEqual(self.layout(), before)
        self.assertEqual(self.c.project.sequences, {})
        self.c.undo()                                         # Ctrl+Z vuelve a dejarlo anidado
        self.assertEqual(len(self.c.project.sequences), 1)

    def test_open_edit_and_come_back(self):
        self.c.select([self.v1.id, self.v2.id])
        nest = self.c.nest_selection("Escena")[0]
        outer_undo = len(self.c.history()[0])
        self.c.playhead = 2.0
        self.assertTrue(self.c.open_nest(nest))
        self.assertTrue(self.c.in_nest)
        self.assertEqual(self.c.sequence_path()[-1], "Escena")
        self.assertEqual(len(self.c.project.clips), 2)
        self.assertAlmostEqual(self.c.playhead, 2.0)
        inner = self.c.project
        with self.c.transaction("Borrar"):
            inner.clips = [c for c in inner.clips if c.path != "b.mp4"]
        self.c.undo()                                          # deshacer dentro de la anidada
        self.assertEqual(len(self.c.project.clips), 2)
        self.c.redo()
        self.assertEqual(len(self.c.project.clips), 1)
        self.assertTrue(self.c.close_nest())
        self.assertFalse(self.c.in_nest)
        self.assertEqual(self.c.history()[1], "Editar secuencia anidada")
        self.assertEqual(len(self.c.history()[0]), outer_undo + 1)
        seq = self.c.project.sequence(self.c.project.clip(nest).nest)
        self.assertEqual([c.path for c in seq.clips], ["a.mp4"])
        self.c.undo()                                          # lo hecho dentro se deshace de un golpe
        seq = self.c.project.sequence(self.c.project.clip(nest).nest)
        self.assertEqual(len(seq.clips), 2)

    def test_open_and_close_without_changes_adds_no_step(self):
        self.c.select([self.v1.id])
        nest = self.c.nest_selection()[0]
        steps = len(self.c.history()[0])
        self.c.open_nest(nest)
        self.c.close_nest()
        self.assertEqual(len(self.c.history()[0]), steps)

    def test_length_follows_the_inner_sequence(self):
        self.c.select([self.v1.id])
        nest = self.c.nest_selection()[0]
        self.c.open_nest(nest)
        with self.c.transaction("Añadir"):
            self.c.project.clips.append(clip(0, 4.0, 3.0))
        self.c.close_nest()
        self.assertAlmostEqual(self.c.project.clip(nest).src_len, 7.0)

    def test_save_inside_a_nest_saves_the_whole_project(self):
        self.c.select([self.v1.id, self.v2.id])
        nest = self.c.nest_selection()[0]
        self.c.open_nest(nest)
        with self.c.transaction("Borrar"):
            self.c.project.clips = self.c.project.clips[:1]
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "p.ccsp")
            self.c.save_project(path)
            q = Project.load(path)
        self.assertTrue(any(c.kind == NEST for c in q.clips))
        self.assertEqual(len(q.sequence(q.clip(nest).nest).clips), 1)
        self.assertTrue(self.c.in_nest)                        # guardar no te saca de la anidada

    def test_cannot_paste_a_nest_inside_itself(self):
        self.c.select([self.v1.id])
        nest = self.c.nest_selection()[0]
        self.c.select([nest])
        self.c.copy_selection()
        self.c.open_nest(nest)
        with self.assertRaises(EditorError):
            self.c.paste()
        self.c.close_nest()
        self.c.playhead = 20.0
        self.assertEqual(len(self.c.paste()), 1)               # fuera sí se puede: dos usos de la misma secuencia

    def test_new_project_leaves_the_nest(self):
        self.c.select([self.v1.id])
        nest = self.c.nest_selection()[0]
        self.c.open_nest(nest)
        self.c.new_project()
        self.assertFalse(self.c.in_nest)


class NestedSound(Base):
    def test_monitor_hears_the_clips_inside_a_nest(self):
        from editor.playback_logic import frame_at
        self.a1.src_in = 1.0
        self.c.select([self.v1.id, self.a1.id])
        nest = self.c.project.clip(next(i for i in self.c.nest_selection() if
                                        self.c.project.clip(i).kind == NEST_AUDIO))
        nest.start = 10.0
        nest.speed = 2.0
        nest.src_out = 2.0
        cues = frame_at(self.c.project, 10.5).audio
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].path, "a.mp4")
        self.assertAlmostEqual(cues[0].position, 2.0)          # 1.0 de entrada + 0.5 s a doble velocidad
        self.assertAlmostEqual(cues[0].speed, 2.0)
        self.assertIn("/", cues[0].key)
        self.c.project.set_props(nest.id, volume=0.5)
        self.assertAlmostEqual(frame_at(self.c.project, 10.5).audio[0].gain, 0.5)


if __name__ == "__main__":
    unittest.main()
