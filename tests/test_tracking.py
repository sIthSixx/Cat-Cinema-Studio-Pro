"""Seguimiento de movimiento (pyedit.tracking): precisión por debajo del píxel y simplificación de keyframes."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import scratch, tracking  # noqa: E402

from tests.test_scratch import moving_object_video  # noqa: E402

W, H = 320, 180


try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan lo que usa Qt
    HAVE_QT = False


def textured_object_video(path, n=40, w=320, h=180):
    """Un objeto con textura (como un cartel o una cara) que se mueve, gira y crece sobre un fondo distinto."""
    import subprocess
    import cv2
    import numpy as np
    rng = np.random.default_rng(7)
    bg = cv2.GaussianBlur((rng.random((h, w, 3)) * 255).astype(np.uint8), (0, 0), 2.5)
    obj = cv2.GaussianBlur((rng.random((60, 60, 3)) * 255).astype(np.uint8), (0, 0), 1.5)
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
                             "-r", "25", "-i", "-", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", path],
                            stdin=subprocess.PIPE)
    truth = []
    for i in range(n):
        cx, cy = 90.0 + i * 3.3, 80.0 + 25 * np.sin(i / 8)
        m = cv2.getRotationMatrix2D((30, 30), i * 0.8, 1.0 + i * 0.006)
        m[0, 2] += cx - 30
        m[1, 2] += cy - 30
        f = bg.copy()
        cv2.warpAffine(obj, m, (w, h), dst=f, borderMode=cv2.BORDER_TRANSPARENT)
        truth.append((cx / w, cy / h))
        proc.stdin.write(f.tobytes())
    proc.stdin.close()
    proc.wait()
    return truth


@unittest.skipUnless(scratch.available(), "sin OpenCV")
class Tracking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.video = os.path.join(cls._tmp.name, "obj.mp4")
        moving_object_video(cls.video)
        cls.textured = os.path.join(cls._tmp.name, "tex.mp4")
        cls.tex_truth = textured_object_video(cls.textured)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    @staticmethod
    def truth(i):
        import math
        return (80 + i * 4) / W, (90 + int(20 * math.sin(i / 6))) / H

    def test_textured_object_within_half_a_pixel(self):
        cx, cy = self.tex_truth[0]
        out = tracking.track(self.textured, 0, 0, 39, (cx, cy, 56 / W, 56 / H), "forward")
        self.assertEqual(sorted(out), list(range(40)))
        worst = max(max(abs(out[i].cx - self.tex_truth[i][0]) * W, abs(out[i].cy - self.tex_truth[i][1]) * H)
                    for i in out)
        self.assertLess(worst, 0.25)
        self.assertAlmostEqual(out[39].scale, 1.0 + 39 * 0.006, delta=0.03)
        # el giro se suma fotograma a fotograma y se queda algo corto: 2,75° aquí y 3,01° en el servidor Linux de GitHub
        self.assertAlmostEqual(out[39].angle, -39 * 0.8, delta=4.0)

    def test_plain_rotating_shape_is_not_lost(self):
        # Forma lisa sin textura que gira 90°: no hay detalles que seguir dentro; basta con no perderla.
        box = (80 / W, 90 / H, 80 / W, 100 / H)
        out = tracking.track(self.video, 0, 0, 29, box, "forward")
        self.assertEqual(sorted(out), list(range(30)))
        worst = max(max(abs(out[i].cx - self.truth(i)[0]) * W, abs(out[i].cy - self.truth(i)[1]) * H) for i in out)
        self.assertLess(worst, 8.0)

    def test_backward_from_the_middle(self):
        cx, cy = self.truth(20)
        out = tracking.track(self.video, 20, 0, 29, (cx, cy, 80 / W, 100 / H), "both")
        self.assertEqual(sorted(out), list(range(30)))
        self.assertLess(abs(out[0].cx - self.truth(0)[0]) * W, 1.5)

    def test_simplify_keeps_shape_with_few_keys(self):
        pts = [(i / 30, (i / 30) ** 2) for i in range(31)]
        few = tracking.simplify(pts, 0.002)
        self.assertLess(len(few), 20)
        self.assertEqual(few[0], pts[0])
        self.assertEqual(few[-1], pts[-1])


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class FollowKeys(unittest.TestCase):
    """Muestras del seguimiento -> keyframes del clip que sigue (o del que se estabiliza)."""

    @staticmethod
    def clip(start=0.0, src_in=0.0, speed=1.0, duration=4.0, scale=100.0):
        from types import SimpleNamespace
        return SimpleNamespace(start=start, src_in=src_in, speed=speed, duration=duration, opacity=1.0, volume=1.0,
                               motion={"scale": {"v": scale, "k": []}})

    def samples(self):
        return {f: tracking.Sample(0.5 + f * 0.01, 0.5 - f * 0.005, 1.0 + f * 0.1) for f in range(5)}

    def test_follow_moves_with_object_and_keeps_offset(self):
        from editor.track_overlay import follow_keys
        tracked, follower = self.clip(), self.clip(start=0.0)
        keys = follow_keys(self.samples(), 10.0, tracked, follower, 1920, 1080, 1920, 1080, (0.2, -0.1, 50.0), 0)
        self.assertEqual([round(t, 6) for t, _v in keys["pos_x"]], [0.0, 0.1, 0.2, 0.3, 0.4])
        self.assertAlmostEqual(keys["pos_x"][4][1], 0.2 + 0.04)
        self.assertAlmostEqual(keys["pos_y"][4][1], -0.1 - 0.02)
        self.assertAlmostEqual(keys["scale"][4][1], 50.0 * 1.4)

    def test_stabilize_is_the_inverse(self):
        from editor.track_overlay import follow_keys
        tracked = self.clip()
        keys = follow_keys(self.samples(), 10.0, tracked, tracked, 1920, 1080, 1920, 1080, (0.0, 0.0, 100.0), 0,
                           invert=True)
        self.assertAlmostEqual(keys["pos_x"][4][1], -0.04)
        self.assertAlmostEqual(keys["scale"][4][1], 100.0 / 1.4)

    def test_smooth_stabilize_keeps_the_pan_and_removes_the_shake(self):
        from editor.track_overlay import follow_keys
        tracked = self.clip(duration=10.0)
        # paneo lento a la derecha + temblor de ±0.004 fotograma a fotograma
        s = {f: tracking.Sample(0.3 + f * 0.002 + (0.004 if f % 2 else -0.004), 0.5) for f in range(100)}
        fixed = follow_keys(s, 10.0, tracked, tracked, 1920, 1080, 1920, 1080, (0.0, 0.0, 100.0), 0, invert=True)
        smooth = follow_keys(s, 10.0, tracked, tracked, 1920, 1080, 1920, 1080, (0.0, 0.0, 100.0), 0, invert=True,
                             smooth=1.0)
        self.assertLess(fixed["pos_x"][80][1], -0.15)                    # fijo: deshace todo el paneo
        middle = [v for _t, v in smooth["pos_x"][10:90]]
        self.assertLess(max(abs(v) for v in middle), 0.006)               # suave: solo el temblor
        self.assertEqual([v for _t, v in smooth["scale"]], [100.0] * 100) # sin recorte, la escala no cambia

    def test_crop_zooms_just_enough_to_hide_the_borders(self):
        from editor.track_overlay import MAX_CROP_ZOOM, follow_keys
        tracked = self.clip(duration=10.0)
        s = {f: tracking.Sample(0.5 + (0.01 if f % 2 else -0.01), 0.5) for f in range(20)}
        keys = follow_keys(s, 10.0, tracked, tracked, 1920, 1080, 1920, 1080, (0.0, 0.0, 100.0), 0, invert=True,
                           smooth=1.0, crop=True)
        shift = max(abs(v) for _t, v in keys["pos_x"])
        zoom = keys["scale"][0][1] / 100.0
        self.assertAlmostEqual(zoom, 1 + 2 * shift, places=6)
        big = {f: tracking.Sample(0.5 + 0.4 * (f % 2), 0.5) for f in range(20)}
        keys = follow_keys(big, 10.0, tracked, tracked, 1920, 1080, 1920, 1080, (0.0, 0.0, 100.0), 0, invert=True,
                           crop=True)
        self.assertAlmostEqual(keys["scale"][0][1], 100.0 * MAX_CROP_ZOOM)  # nunca más del máximo

    def test_times_follow_clip_trim_speed_and_letterbox(self):
        from editor.track_overlay import follow_keys
        # Video recortado (empieza en el segundo 2 del archivo), a doble velocidad y escalado al 50 %; el clip que
        # sigue empieza 0.5 s después en la secuencia: los fotogramas anteriores a él se descartan.
        tracked = self.clip(start=1.0, src_in=2.0, speed=2.0, scale=50.0)
        follower = self.clip(start=1.5, duration=1.0)
        s = {f: tracking.Sample(0.5 + (f - 20) * 0.01, 0.5) for f in range(20, 45)}
        keys = follow_keys(s, 10.0, tracked, follower, 1440, 1080, 1920, 1080, (0.0, 0.0, 100.0), 30)
        times = [t for t, _v in keys["pos_x"]]
        self.assertAlmostEqual(times[0], 0.0)                          # fotograma 30 = 3.0 s -> secuencia 1.5 s
        self.assertAlmostEqual(times[-1], 0.7)                         # fotograma 44 = 4.4 s -> secuencia 2.2 s
        self.assertAlmostEqual(keys["pos_x"][-1][1], 0.14 * 1440 * 0.5 / 1920)


if __name__ == "__main__":
    unittest.main()
