"""Ámbitos de video (forma de onda, parada, histograma, vectorscopios): matemática de FilmCraft reescrita."""
import math
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import scopes_logic as sl  # noqa: E402


def flat(w, h, rgb):
    return sl.Signal.from_rgb24(w, h, bytes(rgb) * (w * h))


def bars(w=240, h=135):
    cols = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (128, 128, 128), (0, 0, 0)]
    row = b"".join(bytes(cols[x * 6 // w]) for x in range(w))
    return w, h, row * h


class SignalTest(unittest.TestCase):
    def test_decimation_is_nearest_sample(self):
        w, h, data = bars(960, 540)
        s = sl.Signal.from_rgb24(w, h, data)
        self.assertLessEqual(s.w, sl.MAX_W)
        self.assertLessEqual(s.h, sl.MAX_H)
        self.assertEqual(len(s), s.w * s.h)
        self.assertEqual(s.rgb[0], (1.0, 0.0, 0.0))                    # sin promediar: el rojo sigue siendo rojo puro

    def test_short_or_empty_data(self):
        self.assertEqual(len(sl.Signal.from_rgb24(10, 10, b"\x00" * 5)), 0)
        self.assertEqual(len(sl.Signal.from_rgb24(0, 10, b"")), 0)


class WaveformTest(unittest.TestCase):
    def test_flat_gray_lands_on_exact_row(self):
        s = flat(8, 4, (100, 100, 100))
        wf = sl.waveform(s, "rgb", sl.Params())
        for name in "RGB":
            g = wf.trace(name)
            for col in range(s.w):
                self.assertEqual(g.rows_in(col), [100])                 # 256 filas sobre [0,1]: el código c cae en la fila c
                self.assertEqual(g.at(col, 100), s.h)

    def test_luma_of_white_and_black(self):
        wf = sl.waveform(sl.Signal.from_rgb24(2, 1, bytes([255, 255, 255, 0, 0, 0])), "luma", sl.Params())
        g = wf.trace("Y")
        self.assertEqual(g.rows_in(0), [255])
        self.assertEqual(g.rows_in(1), [0])

    def test_matrix_changes_luma(self):
        s = flat(2, 2, (255, 0, 0))
        r709 = sl.waveform(s, "luma", sl.Params(space="rec709")).trace("Y").rows_in(0)[0]
        r601 = sl.waveform(s, "luma", sl.Params(space="rec601")).trace("Y").rows_in(0)[0]
        self.assertEqual(r709, round(0.2126 * 255))
        self.assertEqual(r601, round(0.299 * 255))

    def test_bars_columns(self):
        w, h, data = bars()
        s = sl.Signal.from_rgb24(w, h, data)
        g = sl.waveform(s, "rgb", sl.Params()).trace("R")
        self.assertEqual(g.rows_in(0), [255])                           # rojo
        self.assertEqual(g.rows_in(s.w // 6 + 2), [0])                  # verde: sin rojo
        self.assertEqual(g.rows_in(s.w * 4 // 6 + 2), [128])            # gris

    def test_yc_has_chroma_trace_around_luma(self):
        wf = sl.waveform(flat(2, 2, (255, 0, 0)), "yc", sl.Params())
        c = wf.trace("C")
        self.assertEqual(len(c.rows_in(0)), 2)                          # Y ± |CbCr|

    def test_unclamped_drops_out_of_range(self):
        p = sl.Params(clamp=False)
        self.assertEqual(p.range(), (-0.1, 1.1))
        self.assertIsNone(sl.row_of(1.2, -0.1, 1.1, 256))
        self.assertIsNotNone(sl.row_of(1.05, -0.1, 1.1, 256))


class ParadeTest(unittest.TestCase):
    def test_yuv_parade_centres_chroma(self):
        p = sl.parade(flat(2, 2, (128, 128, 128)), "yuv", sl.Params())
        self.assertEqual([t.name for t in p.traces], ["Y", "Cb", "Cr"])
        mid = p.trace("Cb").rows_in(0)[0]
        self.assertAlmostEqual(mid, 127.5, delta=1)

    def test_rgb_white_has_four_traces(self):
        self.assertEqual(len(sl.parade(flat(2, 2, (9, 9, 9)), "rgb_white", sl.Params()).traces), 4)


class HistogramTest(unittest.TestCase):
    def test_counts(self):
        h = sl.histogram(sl.Signal.from_rgb24(2, 2, bytes([255, 0, 0] * 3 + [0, 0, 0])), sl.Params())
        self.assertEqual(h.samples, 4)
        self.assertEqual(h.r[255], 3)
        self.assertEqual(h.r[0], 1)
        self.assertEqual(h.g[0], 4)
        self.assertEqual(sum(h.y), 4)

    def test_out_of_range_counted_and_clamped(self):
        s = sl.Signal(1, 1, [(1.5, -0.5, 0.5)])
        h = sl.histogram(s, sl.Params(clamp=True))
        self.assertEqual((h.above[0], h.below[1]), (1, 1))
        self.assertEqual((h.r[255], h.g[0]), (1, 1))
        h2 = sl.histogram(s, sl.Params(clamp=False))
        self.assertEqual(sum(h2.r), 0)


class VectorscopeTest(unittest.TestCase):
    def test_gray_is_centre(self):
        v = sl.vectorscope_yuv(flat(4, 4, (90, 90, 90)), sl.Params())
        c = v.size // 2
        self.assertEqual(v.at(c, c), 16)
        self.assertEqual(v.samples, 16)
        self.assertAlmostEqual(v.mean[0], 0.0, places=6)

    def test_red_lands_on_red_target_up_right(self):
        p = sl.Params()
        v = sl.vectorscope_yuv(flat(2, 2, (255, 0, 0)), p)
        t = sl.targets("rec709", 1.0)[0]
        self.assertEqual(t["name"], "R")
        cell = v.cell(t["cb"], t["cr"])
        self.assertEqual(v.at(*cell), 4)
        self.assertGreater(t["cr"], 0)                                   # el rojo está arriba

    def test_red_angle_about_103_for_709(self):
        self.assertAlmostEqual(sl.red_angle("rec709"), 103.0, delta=1.0)

    def test_hls_red_at_red_angle_and_gray_at_centre(self):
        red = sl.hls_point((1.0, 0.0, 0.0), "rec709")
        self.assertAlmostEqual(sl.angle_deg(*red), sl.red_angle("rec709"), places=4)
        self.assertAlmostEqual(math.hypot(*red), 0.5, places=6)
        self.assertEqual(sl.hls_point((0.4, 0.4, 0.4), "rec709"), (0.0, 0.0))
        v = sl.vectorscope_hls(flat(2, 2, (255, 0, 0)), sl.Params())
        self.assertEqual(v.samples, 4)

    def test_hue_order_counter_clockwise(self):
        red = sl.angle_deg(*sl.hls_point((1, 0, 0), "rec709"))
        yel = sl.angle_deg(*sl.hls_point((1, 1, 0), "rec709"))
        self.assertAlmostEqual((yel - red) % 360, 60.0, places=3)


class PaintTest(unittest.TestCase):
    def test_intensity_monotonic(self):
        a, b, c = (sl.intensity(n, 100.0, 1.0) for n in (0, 1, 100))
        self.assertEqual(a, 0.0)
        self.assertTrue(0.0 < b < c <= 1.0)
        self.assertLess(sl.intensity(5, 100.0, 0.55), sl.intensity(5, 100.0, 1.6))

    def test_grids_paint_highest_row_on_top_and_add_colours(self):
        from editor.scopes_logic import Grid
        r, g = Grid("R", 1, 4), Grid("G", 1, 4)
        r.data[3] = 50
        g.data[3] = 50
        w, h, px = sl.paint_grids([(r, (1, 0, 0)), (g, (0, 1, 0))], 50.0, 1.0)
        self.assertEqual((w, h), (1, 4))
        self.assertEqual(px[3], 255)                                      # la fila 3 (más alta) queda arriba (índice 0)
        self.assertEqual(px[0:3], bytes([255, 255, 0]))                   # R + G = amarillo
        self.assertEqual(px[4 * 3 + 3], 0)                                # la fila 0 (más baja) está vacía

    def test_vectorscope_paint_spreads_to_neighbours(self):
        v = sl.vectorscope_yuv(flat(2, 2, (255, 0, 0)), sl.Params(vector_size=31))
        n, _, px = sl.paint_vectorscope(v, (1, 1, 1), 1.0, True)
        lit = sum(1 for i in range(3, len(px), 4) if px[i])
        self.assertEqual(lit, 9)


class StateTest(unittest.TestCase):
    def test_toggle_keeps_one_and_orders(self):
        s = sl.ScopesState()
        self.assertFalse(s.toggle("waveform", False))                    # el último no se quita
        self.assertTrue(s.toggle("histogram", True))
        self.assertTrue(s.toggle("parade", True))
        self.assertEqual(s.shown, ["waveform", "parade", "histogram"])
        self.assertTrue(s.toggle("waveform", False))
        self.assertFalse(s.toggle("nope", True))

    def test_roundtrip_and_junk(self):
        s = sl.ScopesState()
        s.toggle("vectorscope_yuv", True)
        s.space, s.brightness, s.clamp, s.targets = "rec601", "bright", False, "100"
        t = sl.ScopesState.from_dict(s.to_dict())
        self.assertEqual(t.to_dict(), s.to_dict())
        self.assertEqual(sl.ScopesState.from_dict("x").to_dict(), sl.ScopesState().to_dict())
        self.assertEqual(sl.ScopesState.from_dict({"space": "zzz", "shown": ["x"]}).space, "rec709")
        self.assertAlmostEqual(t.gain(), 1.6)
        self.assertFalse(t.params().clamp)


class SpeedTest(unittest.TestCase):
    def test_full_signal_is_fast_enough_for_live_use(self):
        w, h, data = bars(1280, 720)
        t0 = time.time()
        s = sl.Signal.from_rgb24(w, h, data)
        sl.waveform(s, "rgb", sl.Params())
        sl.histogram(s, sl.Params())
        sl.vectorscope_yuv(s, sl.Params())
        self.assertLess(time.time() - t0, 3.0)


if __name__ == "__main__":
    unittest.main()
