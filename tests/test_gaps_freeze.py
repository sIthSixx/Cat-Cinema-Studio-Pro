import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit.project import Project, TClip  # noqa: E402


try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan lo que usa Qt
    HAVE_QT = False


def clip(project, cid, track, start, dur, kind="video"):
    c = TClip(cid, kind, track, start, "/x/a.mp4", 0.0, dur, src_len=100.0, name=cid)
    project.clips.append(c)
    return c


class GapTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.a = clip(self.p, "a", 0, 0.0, 2.0)
        self.b = clip(self.p, "b", 0, 5.0, 2.0)
        self.c = clip(self.p, "c", 0, 10.0, 1.0)

    def test_gap_at(self):
        self.assertEqual(self.p.gap_at(3.0, 0), (2.0, 5.0))
        self.assertIsNone(self.p.gap_at(1.0, 0))
        self.assertIsNone(self.p.gap_at(20.0, 0))

    def test_close_gap_moves_everything_after(self):
        self.assertAlmostEqual(self.p.close_gap(3.0, 0), 3.0)
        self.assertEqual((self.b.start, self.c.start), (2.0, 7.0))

    def test_close_gap_does_not_crash_into_other_tracks(self):
        other = clip(self.p, "o", 1, 1.0, 3.0)            # termina en 4: solo se puede cerrar 1 s... y 0 más allá
        late = clip(self.p, "l", 1, 6.0, 1.0)
        moved = self.p.close_gap(3.0, 0)
        self.assertAlmostEqual(moved, 2.0)                 # late (6) no puede pasar de 4 -> 2 s
        self.assertEqual(late.start, 4.0)
        self.assertEqual(self.b.start, 3.0)

    def test_locked_track_and_close_all(self):
        self.assertAlmostEqual(self.p.close_all_gaps(0), 3.0 + 3.0)
        self.assertEqual([c.start for c in (self.a, self.b, self.c)], [0.0, 2.0, 4.0])
        self.p.tracks[0].locked = True
        self.assertEqual(self.p.close_gap(3.0, 0), 0.0)


class FreezeTest(unittest.TestCase):
    def test_freeze_splits_and_pushes(self):
        p = Project()
        a = clip(p, "a", 0, 0.0, 10.0)
        tail = clip(p, "t", 0, 10.0, 2.0)
        with tempfile.TemporaryDirectory() as d:
            png = os.path.join(d, "f.png")
            open(png, "wb").write(b"x")
            cid = p.freeze_clip("a", 4.0, png, 3.0)
        still = p.clip(cid)
        self.assertEqual((still.kind, still.start, round(still.duration, 3)), ("image", 4.0, 3.0))
        parts = sorted((c for c in p.clips if c.kind == "video"), key=lambda c: c.start)
        self.assertEqual([(c.start, round(c.duration, 3)) for c in parts], [(0.0, 4.0), (7.0, 6.0), (13.0, 2.0)])
        self.assertEqual(tail.start, 13.0)
        self.assertIsNone(p.freeze_clip("a", 0.0, png, 3.0))


class SpeedTest(unittest.TestCase):
    def setUp(self):
        from editor.controller import Controller
        self.c = Controller()
        self.a = clip(self.c.project, "a", 0, 0.0, 4.0)
        self.b = clip(self.c.project, "b", 0, 4.0, 2.0)

    def test_ripple_speeds_up_and_pulls_following(self):
        self.c.set_speed("a", 2.0, True)
        self.assertEqual((self.a.duration, self.b.start), (2.0, 2.0))
        self.c.undo()
        a, b = self.c.project.clip("a"), self.c.project.clip("b")
        self.assertEqual((a.duration, b.start), (4.0, 4.0))

    def test_slowing_without_ripple_overwrites_next(self):
        self.c.set_speed("a", 0.5, False)
        self.assertEqual(self.a.duration, 8.0)
        self.assertNotIn(self.b, self.c.project.clips)      # quedó tapado por completo: se elimina, no se encima
        longer = clip(self.c.project, "d", 0, 8.0, 4.0)
        self.c.set_speed("a", 0.4, False)                    # 10 s: pisa 2 s del siguiente
        self.assertEqual((longer.start, round(longer.duration, 3)), (10.0, 2.0))

    def test_several_clips_with_ripple_in_one_undo_step(self):
        clip(self.c.project, "t", 0, 6.0, 1.0)
        self.assertEqual(self.c.set_speeds(["a", "b"], 2.0, True), 2)
        a, b, t = (self.c.project.clip(i) for i in "abt")
        self.assertEqual((a.start, a.duration, b.start, b.duration, t.start), (0.0, 2.0, 2.0, 1.0, 3.0))
        self.c.undo()                                         # un solo paso lo deja todo como estaba
        a, b, t = (self.c.project.clip(i) for i in "abt")
        self.assertEqual((a.duration, b.start, b.duration, t.start), (4.0, 4.0, 2.0, 6.0))


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class SpeedDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_speed_and_duration_are_linked(self):
        from editor.dialogs import SpeedDialog
        d = SpeedDialog(None, used=10.0, speed=1.0, fps=30.0)
        self.assertEqual(d.duration.text(), "00:00:10:00")
        d.spin.setValue(200.0)
        self.assertEqual(d.duration.text(), "00:00:05:00")
        d.duration.setText("2000")                            # 20 s -> 50 %
        self.assertTrue(d._from_duration())
        self.assertAlmostEqual(d.speed(), 0.5)
        d.duration.setText("1.15")                            # 1 s y 15 fotogramas = 1.5 s -> 666.7 %
        self.assertTrue(d._from_duration())
        self.assertAlmostEqual(d.speed(), 6.667, places=3)
        d.duration.setText("1")                               # 1 fotograma: más de 16x -> se queda en el límite
        self.assertTrue(d._from_duration())
        self.assertAlmostEqual(d.speed(), 16.0)
        self.assertEqual(d.duration.text(), "00:00:00:19")    # la duración real con el límite
        d.duration.setText("hola")
        self.assertFalse(d._from_duration())
        self.assertTrue(d.error.text())
        self.assertFalse(d.ripple.isChecked())


if __name__ == "__main__":
    unittest.main()
