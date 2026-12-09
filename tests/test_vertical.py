"""Modo vertical: rellenar el cuadro sin bandas negras, convertir la secuencia a 9:16 con un solo deshacer y las
zonas que tapan las apps en el monitor."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import dock_logic as dl  # noqa: E402
from editor import monitor_logic as ml  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import motion, probe, render_project  # noqa: E402


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def column_means(video, t, w=90, h=160):
    """Brillo medio de la primera y la última fila del fotograma (para ver si hay bandas negras)."""
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{t}", "-i", video, "-frames:v", "1",
                          "-s", f"{w}x{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    return sum(out[:w]) / w, sum(out[-w:]) / w


class Zones(unittest.TestCase):
    def test_only_for_vertical_frames_and_inside_the_image(self):
        self.assertEqual(ml.app_zones(0, 0, 1920, 1080), [])
        zones = ml.app_zones(10, 20, 900, 1600)
        self.assertEqual(len(zones), 3)
        for x, y, w, h in zones:
            self.assertGreaterEqual(x, 10)
            self.assertGreaterEqual(y, 20)
            self.assertLessEqual(x + w, 910 + 1e-6)
            self.assertLessEqual(y + h, 1620 + 1e-6)

    def test_vertical_workspace_shows_the_program(self):
        self.assertIn("Vertical", dl.WORKSPACES)
        self.assertIn("program", str(dl.workspace("Vertical")))


class Fill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.dir = d
        ff("-f", "lavfi", "-i", "color=c=white:s=320x180:r=25:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           str(d / "h.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ctl(self):
        c = Controller()
        c.insert_media(str(self.dir / "h.mp4"), 0, 0.0)
        return c

    def video(self, c):
        return next(x for x in c.project.clips if x.kind == "video")

    def test_cover_scale_math(self):
        c = self.ctl()
        c.project.width, c.project.height = 1080, 1920
        k = c.cover_scale(self.video(c))
        self.assertAlmostEqual(k, 100 * (1920 / 180) / (1080 / 320), delta=1.5)    # ≈ 316 % (y un poco de margen)
        c.project.width, c.project.height = 640, 360                                # mismo formato: 100 %
        self.assertAlmostEqual(c.cover_scale(self.video(c)), 100.0)

    def test_make_vertical_is_one_undo_and_skips_animated_scale(self):
        c = self.ctl()
        w0, h0 = c.project.width, c.project.height
        self.assertEqual(c.make_vertical(), 1)
        self.assertEqual((c.project.width, c.project.height), (1080, 1920))
        self.assertGreater(motion.base_value(self.video(c), "scale"), 300)
        c.undo()
        self.assertEqual((c.project.width, c.project.height), (w0, h0))
        self.assertEqual(motion.base_value(self.video(c), "scale"), 100.0)
        motion.add_key(self.video(c), "scale", 0.0, 100.0)
        self.assertEqual(c.fill_frame([self.video(c).id]), 0)                       # escala animada: no se toca

    def test_render_has_no_black_bars(self):
        c = self.ctl()
        c.make_vertical(360, 640)
        out = str(self.dir / "v.mp4")
        render_project(c.project, out, preset="ultrafast", crf=30)
        self.assertEqual((probe(out).width, probe(out).height), (360, 640))
        top, bottom = column_means(out, 0.5)
        self.assertGreater(top, 200)
        self.assertGreater(bottom, 200)


if __name__ == "__main__":
    unittest.main()
