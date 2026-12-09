"""Cat AI: de trazos a puntos, objetos separados, limpieza; y con los modelos instalados, recorte y seguimiento."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import catai, scratch, tracking  # noqa: E402
from pyedit.scratch import Stroke  # noqa: E402

from tests import test_scratch as ts  # noqa: E402
from tests.test_scratch import moving_object_video  # noqa: E402
from tests.test_tracking import textured_object_video  # noqa: E402


try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan lo que usa Qt
    HAVE_QT = False


@unittest.skipUnless(scratch.available(), "sin OpenCV")
class Prompts(unittest.TestCase):
    def test_points_follow_strokes_and_labels(self):
        pts, labels = catai.stroke_points([Stroke(0, "add", [(0.1, 0.5), (0.5, 0.5)]),
                                           Stroke(0, "sub", [(0.9, 0.9)])])
        self.assertEqual(int((labels == 1).sum()), 4)
        self.assertEqual(int((labels == 0).sum()), 1)
        self.assertAlmostEqual(float(pts[0, 0]), 0.1 * catai.Segmenter.SIZE, places=3)
        self.assertAlmostEqual(float(pts[3, 0]), 0.5 * catai.Segmenter.SIZE, places=3)

    def test_few_points_even_with_many_strokes(self):
        strokes = [Stroke(0, "add", [(0.1 + i * 0.05, 0.2), (0.1 + i * 0.05, 0.8)]) for i in range(10)]
        strokes += [Stroke(0, "sub", [(0.9, 0.1), (0.9, 0.9)])]
        pts, labels = catai.stroke_points(strokes)
        self.assertLessEqual(len(pts), 10)                    # la red se confunde con muchos clics
        self.assertGreaterEqual(int((labels == 0).sum()), 2)  # los de «quitar» no se pierden
        self.assertGreaterEqual(int((labels == 1).sum()), 6)

    def test_touching_strokes_are_one_object(self):
        cross = [Stroke(0, "add", [(0.7, 0.3), (0.7, 0.9)]), Stroke(0, "add", [(0.6, 0.6), (0.8, 0.6)])]
        apart = [Stroke(0, "add", [(0.2, 0.2), (0.2, 0.8)])]
        groups = catai.group_strokes(cross + apart + [Stroke(0, "sub", [(0.5, 0.5)])])
        self.assertEqual(sorted(len(g) for g in groups), [1, 2])

    def test_other_objects_are_not_negatives(self):
        a = [Stroke(0, "add", [(0.2, 0.5)])]
        b = [Stroke(0, "add", [(0.8, 0.5)])]
        _pts, labels = catai.object_prompt(a, [b], [Stroke(0, "sub", [(0.5, 0.1)])])
        self.assertEqual(list(labels), [1, 0])

    def test_clean_drops_tiny_islands(self):
        m = np.zeros((100, 100), np.uint8)
        m[20:80, 20:80] = 255
        m[2:4, 90:92] = 255
        out = catai.clean(m)
        self.assertEqual(int(out[3, 91]), 0)
        self.assertEqual(int(out[50, 50]), 255)


class BusyGpu(unittest.TestCase):
    """Si otra aplicación tiene la GPU a tope, Cat AI no se queda esperando: sigue con el procesador."""

    def test_slow_gpu_frames_switch_to_the_processor(self):
        seg = catai.Segmenter.__new__(catai.Segmenter)
        seg.device, seg._slow = "gpu", 0
        loads = []
        seg._load = lambda: loads.append(seg.device)
        self.assertFalse(seg.note_gpu_time(0.15))
        self.assertFalse(seg.note_gpu_time(4.0))              # uno lento suelto: puede ser un tirón
        self.assertFalse(seg.note_gpu_time(0.2))              # vuelve a ir bien: se olvida
        self.assertFalse(seg.note_gpu_time(4.0))
        self.assertTrue(seg.note_gpu_time(5.0))               # dos seguidos: al procesador
        self.assertEqual((seg.device, loads), ("cpu", ["cpu"]))
        self.assertFalse(seg.note_gpu_time(9.0))              # en el procesador ya no se mide


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class Credits(unittest.TestCase):
    def test_models_are_credited_with_their_license(self):
        self.assertTrue(catai.CREDITS)
        for name, lic, url in catai.CREDITS:
            self.assertTrue(name and lic and url.startswith("https://"))

    def test_about_lists_the_credits(self):
        from editor.dialogs import _credits_html
        html = _credits_html()
        for name, lic, _ in catai.CREDITS:
            self.assertIn(lic, html)
        self.assertIn("Cat AI", html)


@unittest.skipUnless(catai.available(), "Cat AI no está instalado (modelos en catai/segmenter)")
class WithModels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name

    @classmethod
    def tearDownClass(cls):
        catai.release()
        cls._tmp.cleanup()

    def test_rotoscope_follows_the_object(self):
        import cv2
        video = os.path.join(self.dir, "obj.mp4")
        truth = moving_object_video(video)
        job = scratch.new_job(video)
        job.strokes = [Stroke(0, "add", [(75 / 320, 80 / 180), (85 / 320, 100 / 180)])]
        folder = os.path.join(self.dir, "roto")
        self.assertEqual(catai.analyze(folder, job, 0, 0, 29, "forward"), 30)
        for i in (0, 15, 29):
            m = cv2.resize(scratch.mask_at(folder, i), (320, 180)) > 127
            t = truth[i] > 0
            self.assertGreater((m & t).sum() / (m | t).sum(), 0.9, i)

    def test_only_the_painted_objects_and_hands_in_front(self):
        import cv2
        ts.ScratchChoices.setUpClass()
        try:
            c = ts.ScratchChoices
            job = scratch.new_job(c.video)
            job.strokes = [Stroke(0, "add", [(60 / 320, 70 / 180)]), Stroke(0, "add", [(175 / 320, 55 / 180)])]
            folder = os.path.join(self.dir, "dos")
            catai.analyze(folder, job, 0, 0, 23, "forward")
            for i in (0, 12, 23):
                m = cv2.resize(scratch.mask_at(folder, i), (320, 180)) > 127
                both = c.a[i] | c.b[i]
                self.assertGreater((m & both).sum() / (m | both).sum(), 0.85, i)
                self.assertLess((m & c.c[i]).sum() / c.c[i].sum(), 0.02, i)
            # una mano pasa por delante: no se pega a la máscara
            job = scratch.new_job(c.occl)
            job.strokes = [Stroke(0, "add", [(150 / 320, 90 / 180), (170 / 320, 90 / 180)])]
            folder = os.path.join(self.dir, "mano")
            catai.analyze(folder, job, 0, 0, 23, "forward")
            for i in range(8, 24, 3):
                m = cv2.resize(scratch.mask_at(folder, i), (320, 180)) > 127
                self.assertLess((m & c.hand[i]).sum() / c.hand[i].sum(), 0.08, i)
        finally:
            ts.ScratchChoices.tearDownClass()

    def test_tracking_keeps_subpixel_precision(self):
        video = os.path.join(self.dir, "tex.mp4")
        truth = textured_object_video(video)
        cx, cy = truth[0]
        out = tracking.track_ai(video, 0, 0, 39, (cx, cy, 56 / 320, 56 / 180), "forward")
        worst = max(max(abs(out[i].cx - truth[i][0]) * 320, abs(out[i].cy - truth[i][1]) * 180) for i in out)
        self.assertLess(worst, 0.5)


if __name__ == "__main__":
    unittest.main()
