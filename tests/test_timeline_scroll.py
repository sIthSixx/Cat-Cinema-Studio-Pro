"""Línea de tiempo: desplazamiento vertical (la regla queda fija) y ajuste de pistas (lógica sin Qt)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import GROUP_GAP, HEADER_W, MIN_TRACK_H, RULER_H, TimelineView  # noqa: E402
from pyedit import Project  # noqa: E402
from pyedit.project import TClip  # noqa: E402


def make(height):
    c = Controller(Project(width=640, height=360, fps=30))
    c.project.clips = [TClip("v1", "video", 0, 0.0, "x.mp4", 0.0, 5.0, 10.0),
                       TClip("a3", "audio", 5, 0.0, "x.wav", 0.0, 5.0, 10.0)]
    v = TimelineView(c)
    v.pps = 60.0
    v.set_viewport(1000, height)
    return c, v


class VerticalScroll(unittest.TestCase):
    def test_no_scroll_when_everything_fits(self):
        _, v = make(500)
        self.assertEqual(v.max_scroll_y(), 0.0)
        v.scroll_y_to(100)
        self.assertEqual(v.scroll_y, 0.0)

    def test_scroll_range_when_short(self):
        _, v = make(200)
        self.assertEqual(v.max_scroll_y(), v.content_height() - 200)
        v.scroll_y_to(10_000)
        self.assertEqual(v.scroll_y, v.max_scroll_y())
        v.scroll_y_to(-5)
        self.assertEqual(v.scroll_y, 0.0)

    def test_rows_move_but_ruler_does_not(self):
        c, v = make(200)
        top_before = v.row_top(0)
        v.scroll_y_to(40)
        self.assertAlmostEqual(v.row_top(0), top_before - 40)
        self.assertEqual(v.hit(300, RULER_H - 1).kind, "ruler")           # la regla sigue arriba
        self.assertEqual(v.hit(300, 5).kind, "ruler")

    def test_hit_follows_scrolled_rows(self):
        c, v = make(200)
        v.scroll_y_to(v.max_scroll_y())
        y = v.row_top(5) + v.track_h / 2                                   # A3, la de más abajo
        self.assertEqual(v.track_at_y(y), 5)
        hit = v.hit(HEADER_W + 100, y)
        self.assertEqual((hit.kind, hit.clip_id), ("clip", "a3"))
        self.assertEqual(v.hit(20, y).kind, "header")

    def test_row_under_the_ruler_cannot_be_clicked(self):
        _, v = make(200)
        v.scroll_y_to(60)
        self.assertEqual(v.track_at_y(RULER_H - 2), -1)

    def test_ensure_track_visible(self):
        _, v = make(200)
        self.assertTrue(v.ensure_track_visible(5))
        self.assertLessEqual(v.row_top(5) + v.track_h, v.height + 0.5)
        self.assertTrue(v.ensure_track_visible(2))                         # V3, arriba del todo
        self.assertGreaterEqual(v.row_top(2), RULER_H - 0.5)
        self.assertFalse(v.ensure_track_visible(2))

    def test_resizing_viewport_clamps_scroll(self):
        _, v = make(200)
        v.scroll_y_to(v.max_scroll_y())
        v.set_viewport(1000, 600)
        self.assertEqual(v.scroll_y, 0.0)

    def test_taller_tracks_keep_scroll_valid(self):
        _, v = make(300)
        v.set_track_height(120)
        v.scroll_y_to(v.max_scroll_y())
        v.set_track_height(40)
        self.assertLessEqual(v.scroll_y, v.max_scroll_y())

    def test_dragging_a_clip_to_another_track_while_scrolled(self):
        c, v = make(200)
        v.scroll_y_to(30)
        x = HEADER_W + 100
        y = v.row_top(0) + v.track_h / 2
        v.press(x, y)
        self.assertEqual(v.mode, "move")
        v.drag(x, v.row_top(1) + v.track_h / 2)                           # V2
        v.release(x, v.row_top(1) + v.track_h / 2)
        self.assertEqual(c.project.clip("v1").track, 1)


class FitTracks(unittest.TestCase):
    def test_fit_makes_everything_visible(self):
        _, v = make(420)
        v.fit_tracks()
        self.assertLessEqual(v.content_height(), 420)
        self.assertEqual(v.scroll_y, 0.0)

    def test_fit_respects_minimum_and_then_scrolls(self):
        c, v = make(150)
        for _ in range(4):
            c.add_track("video")
        v.fit_tracks()
        self.assertEqual(v.track_h, MIN_TRACK_H)
        self.assertGreater(v.max_scroll_y(), 0)

    def test_new_tracks_extend_the_content(self):
        c, v = make(300)
        before = v.content_height()
        c.add_track("audio")
        self.assertGreater(v.content_height(), before)
        idx = len(c.project.tracks) - 1
        self.assertIn(idx, v.display_order())
        self.assertEqual(v.display_order()[-1], idx)                       # la de audio nueva queda abajo del todo
        self.assertEqual(v.display_order()[0], c.project.track_indices("video")[-1])
        self.assertGreaterEqual(GROUP_GAP, 0)


if __name__ == "__main__":
    unittest.main()


class AutoFitCap(unittest.TestCase):
    def test_cap_limits_track_height_on_tall_screens(self):
        _, v = make(1000)
        v.fit_tracks(64.0)
        self.assertEqual(v.track_h, 64.0)

    def test_default_fits_six_tracks_in_a_normal_dock(self):
        _, v = make(300)                       # ~ lo que queda libre dentro del dock de la secuencia
        v.fit_tracks(64.0)
        self.assertLessEqual(v.content_height(), 300)
        self.assertEqual(v.max_scroll_y(), 0.0)
