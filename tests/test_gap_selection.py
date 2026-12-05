"""Selección de huecos (FilmCraft): clic en un hueco lo selecciona; Mayús+Supr lo cierra; Supr a secas no toca nada."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import HEADER_W, TimelineView  # noqa: E402
from pyedit.project import TClip  # noqa: E402


def make():
    c = Controller()
    c.project.clips = [TClip("a", "video", 0, 0.0, "x.mp4", 0.0, 2.0, 50.0), TClip("b", "video", 0, 5.0, "x.mp4", 0.0, 2.0, 50.0)]
    return c


class GapSelectionTest(unittest.TestCase):
    def test_select_gap_and_clear_on_clip_selection(self):
        c = make()
        self.assertTrue(c.select_gap(0, 3.0))
        self.assertEqual(c.selected_gap(), (0, 2.0, 5.0))
        self.assertEqual(c.selection, set())
        c.select(["a"])
        self.assertIsNone(c.selected_gap())

    def test_no_gap_over_a_clip_or_after_the_last(self):
        c = make()
        self.assertFalse(c.select_gap(0, 1.0))
        self.assertFalse(c.select_gap(0, 9.0))
        self.assertFalse(c.select_gap(5, 3.0))
        self.assertIsNone(c.selected_gap())

    def test_plain_delete_does_nothing_but_ripple_closes(self):
        c = make()
        c.select_gap(0, 3.0)
        c.delete_selection()
        self.assertEqual(c.project.clip("b").start, 5.0)
        c.delete_selection(ripple=True)
        self.assertEqual(c.project.clip("b").start, 2.0)
        self.assertIsNone(c.selected_gap())
        c.undo()
        self.assertEqual(c.project.clip("b").start, 5.0)

    def test_locked_track_gap_is_not_closed(self):
        c = make()
        c.project.tracks[0].locked = True
        c.select_gap(0, 3.0)
        c.delete_selection(ripple=True)
        self.assertEqual(c.project.clip("b").start, 5.0)

    def test_gap_dropped_when_the_edit_changes_it(self):
        c = make()
        c.select_gap(0, 3.0)
        c.project.clip("b").start = 6.0
        self.assertIsNone(c.selected_gap())

    def test_leading_gap_selectable(self):
        c = make()
        c.project.clip("a").start = 1.0
        self.assertTrue(c.select_gap(0, 0.5))
        self.assertEqual(c.selected_gap(), (0, 0.0, 1.0))


class TimelineClickTest(unittest.TestCase):
    def test_click_on_gap_selects_it_and_click_on_clip_clears_it(self):
        c = make()
        v = TimelineView(c)
        v.width, v.height = 1200, 400
        x = v.x_of(3.0)
        y = v.row_top(0) + v.track_h / 2
        self.assertGreater(x, HEADER_W)
        v.press(x, y)
        v.release(x, y)
        self.assertEqual(c.selected_gap(), (0, 2.0, 5.0))
        cx = v.x_of(1.0)
        v.press(cx, y)
        v.release(cx, y)
        self.assertIsNone(c.selected_gap())
        self.assertEqual(c.selection, {"a"})


if __name__ == "__main__":
    unittest.main()
