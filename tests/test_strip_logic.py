"""Lógica de la línea de tiempo reutilizable (sin Qt): zoom adaptativo, casillas de miniaturas, zoom/pan, rango y ratón."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import strip_logic as sl  # noqa: E402
from pyedit.media import strip_layout  # noqa: E402


class Detail(unittest.TestCase):
    def test_solid_when_far_out_small_or_short(self):
        self.assertEqual(sl.detail_level(60, 600, 40), "full")
        self.assertEqual(sl.detail_level(2, 600, 40), "solid")          # muy alejado
        self.assertEqual(sl.detail_level(60, 20, 40), "solid")          # clip angosto
        self.assertEqual(sl.detail_level(60, 600, 8), "solid")          # pista muy baja

    def test_threshold_edges(self):
        self.assertEqual(sl.detail_level(sl.SOLID_MIN_PPS, sl.SOLID_MIN_CLIP_PX, sl.SOLID_MIN_BODY_PX), "full")
        self.assertEqual(sl.detail_level(sl.SOLID_MIN_PPS - 0.01, 500, 40), "solid")


class Tiles(unittest.TestCase):
    def setUp(self):
        self.lay = strip_layout(10.0)        # intervalo 0.5 s, 21 fotogramas

    def test_tiles_are_anchored_to_clip_start_and_cover_visible_range(self):
        plan = sl.tile_plan(100, 400, 0, 1000, 71.1, 0.0, 1.0, 40.0, self.lay)
        self.assertEqual(plan[0][0], 100)
        self.assertAlmostEqual(sum(w for _, w, _ in plan), 400, places=3)   # cubre exactamente el clip
        self.assertLessEqual(plan[0][2], 1)                                 # se muestrea el centro de cada casilla
        self.assertTrue(all(b >= a for (_, _, a), (_, _, b) in zip(plan, plan[1:])))

    def test_scrolling_does_not_shift_tile_positions(self):
        a = sl.tile_plan(-50, 600, 0, 300, 70, 0.0, 1.0, 40.0, self.lay)
        b = sl.tile_plan(-50, 600, 0, 600, 70, 0.0, 1.0, 40.0, self.lay)
        self.assertEqual(a, b[:len(a)])
        self.assertGreater(a[0][0], -50 - 1)                               # no dibuja casillas totalmente fuera

    def test_only_visible_tiles_are_generated(self):
        plan = sl.tile_plan(0, 100000, 5000, 5200, 70, 0.0, 1.0, 40.0, self.lay)
        self.assertLess(len(plan), 6)
        self.assertTrue(all(5000 - 70 <= x <= 5200 for x, _, _ in plan))

    def test_speed_and_src_in_pick_later_frames(self):
        slow = sl.tile_plan(0, 280, 0, 280, 70, 2.0, 1.0, 40.0, self.lay)
        fast = sl.tile_plan(0, 280, 0, 280, 70, 2.0, 2.0, 40.0, self.lay)
        self.assertGreater(fast[-1][2], slow[-1][2])
        self.assertGreaterEqual(slow[0][2], 4)                             # src_in = 2 s → ≥ fotograma 4

    def test_source_rect_grid(self):
        self.assertEqual(sl.tile_source_rect(self.lay, 0), (0, 0, 160, 90))
        cols = int(self.lay["cols"])
        self.assertEqual(sl.tile_source_rect(self.lay, cols + 1), (160, 90, 160, 90))

    def test_degenerate_inputs(self):
        self.assertEqual(sl.tile_plan(0, 0, 0, 100, 50, 0, 1, 40, self.lay), [])
        self.assertEqual(sl.tile_plan(0, 100, 0, 100, 0, 0, 1, 40, self.lay), [])


class View(unittest.TestCase):
    def setUp(self):
        self.v = sl.StripView(60.0, 600)

    def test_fit_and_mapping(self):
        self.assertAlmostEqual(self.v.pps, 10.0)
        self.assertAlmostEqual(self.v.x_of(30), 300)
        self.assertAlmostEqual(self.v.t_of(300), 30)

    def test_zoom_keeps_instant_under_cursor(self):
        t_before = self.v.t_of(200)
        self.v.zoom_at(200, 4.0)
        self.assertAlmostEqual(self.v.t_of(200), t_before, places=6)
        self.assertGreater(self.v.pps, 10.0)
        self.v.zoom_at(200, 0.01)                                           # no se aleja más de la duración
        self.assertAlmostEqual(self.v.view_len, 60.0)
        self.assertEqual(self.v.view_start, 0.0)

    def test_zoom_limits_and_pan_clamp(self):
        for _ in range(60):
            self.v.zoom_at(300, 2.0)
        self.assertLessEqual(self.v.pps, sl.StripView.MAX_PPS + 1e-6)
        self.v.pan_px(10 ** 9)
        self.assertLessEqual(self.v.view_start + self.v.view_len, 60.0 + 1e-9)
        self.v.pan_px(-10 ** 9)
        self.assertEqual(self.v.view_start, 0.0)

    def test_resize_keeps_scale(self):
        self.v.zoom_at(0, 3.0)
        pps = self.v.pps
        self.v.set_width(900)
        self.assertAlmostEqual(self.v.pps, pps, places=6)

    def test_ensure_visible_follows_playhead(self):
        self.v.zoom_at(0, 6.0)                                              # ~10 s visibles
        self.assertTrue(self.v.ensure_visible(40.0))
        self.assertTrue(self.v.view_start <= 40.0 <= self.v.view_start + self.v.view_len)
        self.assertFalse(self.v.ensure_visible(40.0))

    def test_ticks_are_spaced_and_labelled(self):
        ticks = self.v.ticks()
        majors = [t for t, m, lb in ticks if m]
        self.assertTrue(majors)
        gaps = {round(b - a, 6) for a, b in zip(majors, majors[1:])}
        self.assertEqual(len(gaps), 1)
        self.assertGreaterEqual(list(gaps)[0] * self.v.pps, 90 - 1e-6)
        self.assertTrue(all(lb for t, m, lb in ticks if m))
        self.assertEqual(sl.fmt_ruler(3725), "1:02:05")
        self.assertEqual(sl.fmt_ruler(65), "1:05")

    def test_marks_and_effective_range(self):
        self.assertIsNone(self.v.marks())
        self.v.set_marks(10, None)
        self.assertEqual(self.v.marks(), (10, 60))
        self.v.set_marks(None, 20)
        self.assertEqual(self.v.marks(), (0, 20))
        self.v.set_marks(-5, 999)
        self.assertEqual(self.v.marks(), (0, 60))


class Mouse(unittest.TestCase):
    def setUp(self):
        self.v = sl.StripView(60.0, 600)
        self.v.set_marks(10, 20)

    def test_click_and_scrub_seek(self):
        ev = self.v.press(450)
        self.assertEqual(ev, ("seek", 45.0))
        self.assertEqual(self.v.move(300), ("seek", 30.0))
        self.assertEqual(self.v.release(), "scrub")
        self.assertEqual(self.v.playhead, 30.0)

    def test_drag_in_and_out_handles_with_minimum_range(self):
        x_in = self.v.x_of(10)
        self.assertEqual(self.v.hit(x_in + 3), "in")
        self.v.press(x_in)
        self.assertEqual(self.v.move(self.v.x_of(5)), ("marks", 5.0, 20))
        self.v.move(self.v.x_of(50))                                        # no pasa de la salida
        self.assertLess(self.v.mark_in, self.v.mark_out)
        self.assertAlmostEqual(self.v.mark_in, 20 - sl.StripView.MIN_RANGE)
        self.v.release()
        self.v.press(self.v.x_of(20))
        self.v.move(self.v.x_of(100))
        self.assertEqual(self.v.mark_out, 60.0)                             # no pasa del final
        self.v.release()

    def test_drag_whole_range_on_range_bar(self):
        x = self.v.x_of(15)
        self.assertEqual(self.v.hit(x), "range")
        self.v.press(x, on_range_bar=True)
        ev = self.v.move(self.v.x_of(25))
        self.assertEqual(ev[0], "marks")
        self.assertAlmostEqual(ev[2] - ev[1], 10.0)                         # conserva la duración
        self.v.move(self.v.x_of(500))
        self.assertAlmostEqual(self.v.mark_out, 60.0)
        self.v.release()

    def test_click_inside_range_off_bar_just_seeks(self):
        self.assertEqual(self.v.press(self.v.x_of(15))[0], "seek")

    def test_right_drag_pans(self):
        self.v.zoom_at(0, 4.0)
        start = self.v.view_start
        self.v.press(300, "right")
        self.assertEqual(self.v.move(200), ("pan",))
        self.assertGreater(self.v.view_start, start)
        self.assertEqual(self.v.release(), "pan")

    def test_edge_autoscroll_while_dragging_a_handle(self):
        self.v.zoom_at(0, 6.0)
        self.v.set_marks(2, 5)
        before = self.v.view_start
        self.v.press(self.v.x_of(5))
        self.v.move(self.v.width - 2)
        self.assertGreater(self.v.view_start, before)

    def test_wheel_zoom_and_shift_pan(self):
        self.v.wheel(300, 120)
        self.assertGreater(self.v.pps, 10.0)
        start = self.v.view_start
        self.v.wheel(300, 120, shift=True)
        self.assertNotEqual(self.v.view_start, start)

    def test_empty_media(self):
        v = sl.StripView(0.0, 400)
        self.assertEqual(v.press(100), ("seek", 0.0))
        v.zoom_at(100, 3)
        self.assertEqual(v.view_start, 0.0)


if __name__ == "__main__":
    unittest.main()
