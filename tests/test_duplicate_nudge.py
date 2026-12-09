"""Duplicar con Alt + arrastrar (el original se queda, la copia se mueve) y empujar clips con Alt + flechas."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import TimelineView  # noqa: E402
from pyedit.project import TClip  # noqa: E402


def make():
    c = Controller()
    c.project.fps = 25.0
    c.project.clips = [TClip("v", "video", 0, 0.0, "x.mp4", 0.0, 2.0, 50.0, link="L"),
                       TClip("a", "audio", c.project.first_track("audio"), 0.0, "x.mp4", 0.0, 2.0, 50.0, link="L"),
                       TClip("b", "video", 0, 6.0, "x.mp4", 0.0, 2.0, 50.0)]
    return c


def view(c):
    v = TimelineView(c)
    v.width, v.height = 1200, 400
    return v


class AltDrag(unittest.TestCase):
    def test_alt_drag_leaves_the_original_and_moves_a_linked_copy(self):
        c = make()
        v = view(c)
        y = v.row_top(0) + v.track_h / 2
        x0, x1 = v.x_of(1.0), v.x_of(4.0)
        v.press(x0, y, alt=True)
        v.drag(v.x_of(2.0), y)
        v.drag(x1, y)
        v.release(x1, y)
        self.assertEqual(c.project.clip("v").start, 0.0)                 # el original no se mueve
        self.assertEqual(len(c.project.clips), 5)
        copies = [c.project.clip(i) for i in c.selection]
        self.assertEqual(sorted(x.kind for x in copies), ["audio", "video"])
        self.assertTrue(all(abs(x.start - 3.0) < 0.05 for x in copies), [x.start for x in copies])
        self.assertTrue(copies[0].link and copies[0].link == copies[1].link != "L")   # la copia, enlazada aparte
        c.undo()
        self.assertEqual(len(c.project.clips), 3)

    def test_plain_drag_still_moves(self):
        c = make()
        v = view(c)
        y = v.row_top(0) + v.track_h / 2
        v.press(v.x_of(1.0), y)
        v.drag(v.x_of(3.0), y)
        v.release(v.x_of(3.0), y)
        self.assertEqual(len(c.project.clips), 3)
        self.assertAlmostEqual(c.project.clip("v").start, 2.0, delta=0.05)

    def test_alt_click_without_moving_changes_nothing(self):
        c = make()
        v = view(c)
        y = v.row_top(0) + v.track_h / 2
        v.press(v.x_of(1.0), y, alt=True)
        v.release(v.x_of(1.0), y)
        self.assertEqual(len(c.project.clips), 3)


class Nudge(unittest.TestCase):
    def test_frames_and_linked_partner(self):
        c = make()
        c.select(["v"])
        self.assertTrue(c.nudge(5))
        self.assertAlmostEqual(c.project.clip("v").start, 0.2)
        self.assertAlmostEqual(c.project.clip("a").start, 0.2)            # el audio enlazado va con él
        c.nudge(-1)
        self.assertAlmostEqual(c.project.clip("v").start, 0.16)
        self.assertFalse(c.nudge(-100) and c.project.clip("v").start < 0)  # nunca antes del 0
        self.assertAlmostEqual(c.project.clip("v").start, 0.0)
        self.assertFalse(c.nudge(-1))                                      # ya está en 0: nada que hacer

    def test_locked_track_and_empty_selection(self):
        c = make()
        self.assertFalse(c.nudge(1))
        c.project.tracks[0].locked = True
        c.select(["b"])
        self.assertFalse(c.nudge(1))
        self.assertEqual(c.project.clip("b").start, 6.0)

    def test_one_undo_step(self):
        c = make()
        c.select(["b"])
        c.nudge(5)
        c.undo()
        self.assertEqual(c.project.clip("b").start, 6.0)


if __name__ == "__main__":
    unittest.main()
