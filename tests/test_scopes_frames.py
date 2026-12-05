"""Ámbitos sobre un fotograma real: barras SMPTE → servidor de fotogramas (FFmpeg) → forma de onda / vectorscopio."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import scopes_logic as sl  # noqa: E402
from pyedit import Project, probe  # noqa: E402
from pyedit.framesrv import FrameServer  # noqa: E402
from pyedit.testmedia import make_bars_and_tone  # noqa: E402


class RealFrameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(cls.tmp.name, "bars.mp4")
        make_bars_and_tone(path, 2, 640, 360, 25)
        p = Project(width=640, height=360, fps=25)
        p.insert_media(path, probe(path), 0, 0.0)
        srv = FrameServer()
        srv.configure(p, 1.0, 1)
        srv.request(5)
        t = time.time()
        while srv.get(5) is None and time.time() - t < 30:
            time.sleep(0.02)
        cls.frame = srv.get(5)
        srv.shutdown()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_got_a_frame(self):
        self.assertIsNotNone(self.frame)
        self.assertEqual((self.frame.w, self.frame.h), (640, 360))

    def test_vectorscope_clusters_sit_on_the_colour_bar_hues(self):
        """Cada barra de color forma un racimo en el vectorscopio y su ángulo coincide con el de una marca (el tono no depende de la amplitud)."""
        sig = sl.Signal.from_rgb24(self.frame.w, self.frame.h, self.frame.data)
        v = sl.vectorscope_yuv(sig, sl.Params())
        self.assertGreater(v.samples, 0)
        c = v.size // 2
        angles = {t["name"]: sl.angle_deg(t["cb"], t["cr"]) for t in sl.targets("rec709", 0.75)}
        clusters = []
        for i, n in enumerate(v.data):
            x, y = i % v.size, i // v.size
            if n > v.samples * 0.01 and (abs(x - c) > 6 or abs(y - c) > 6):      # fuera del centro (grises)
                cb, cr = v.point(x, y)
                clusters.append(sl.angle_deg(cb, cr))
        self.assertGreaterEqual(len(clusters), 4)
        for ang in clusters:
            best = min(min(abs(ang - a), 360 - abs(ang - a)) for a in angles.values())
            self.assertLess(best, 8.0, f"racimo a {ang:.1f}° lejos de las marcas {angles}")

    def test_waveform_has_seven_steps_in_top_band(self):
        sig = sl.Signal.from_rgb24(self.frame.w, self.frame.h, self.frame.data)
        wf = sl.waveform(sig, "luma", sl.Params())
        g = wf.trace("Y")
        levels = set()
        for col in range(g.cols):
            rows = g.rows_in(col)
            if rows:
                levels.add(max(rows) // 8)
        self.assertGreater(len(levels), 5)                           # barras de luminancias distintas

    def test_histogram_totals(self):
        sig = sl.Signal.from_rgb24(self.frame.w, self.frame.h, self.frame.data)
        h = sl.histogram(sig, sl.Params())
        self.assertEqual(sum(h.r) + 0, h.samples)
        self.assertEqual(sum(h.y), h.samples)


if __name__ == "__main__":
    unittest.main()
