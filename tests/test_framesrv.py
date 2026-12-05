import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import Project  # noqa: E402
from pyedit.framesrv import Frame, FrameServer, FrameStore, frame_size, preview_scale  # noqa: E402


class StoreTest(unittest.TestCase):
    def test_budget_lru_nearest_run(self):
        s = FrameStore(2 << 20)
        big = b"\0" * (1 << 20)
        s.put(1, Frame(2, 2, big)); s.put(2, Frame(2, 2, big))
        s.get(1)
        s.put(3, Frame(2, 2, big))                    # sale el 2 (el menos usado), no el 1
        self.assertTrue(s.has(1)); self.assertFalse(s.has(2)); self.assertTrue(s.has(3))
        s.put(10, Frame(2, 2, b"x"))                  # esto desaloja el 1 (el menos usado): la caché sigue dentro del presupuesto
        self.assertEqual(s.nearest(9, 3)[0], 10)
        self.assertIsNone(s.nearest(50, 3))
        t = FrameStore(); t.put(1, Frame(2, 2, b"a")); t.put(3, Frame(2, 2, b"b"))
        self.assertEqual(t.nearest(2, 1)[0], 1)       # empate 1 vs 3: gana el menor
        s2 = FrameStore(); [s2.put(i, Frame(2, 2, b"x")) for i in (5, 6, 7, 9)]
        self.assertEqual(s2.ready_run(5, 100), 3)

    def test_scale_helpers(self):
        self.assertEqual(preview_scale(1920, 960), 0.5)
        self.assertEqual(preview_scale(640, 4000), 1.0)
        self.assertEqual(preview_scale(1920, 10), 160 / 1920)
        p = Project(width=1920, height=1080, fps=30)
        self.assertEqual(frame_size(p, 0.5), (960, 540))


def wait(cond, timeout=20.0):
    t = time.time()
    while time.time() - t < timeout:
        if cond():
            return True
        time.sleep(0.02)
    return False


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.red = os.path.join(cls.tmp.name, "red.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=320x180:r=25",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", cls.red], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self):
        p = Project(width=320, height=180, fps=25)
        p.insert_media(self.red, None, 0, 0.0)
        return p

    def test_burst_and_exact_frame(self):
        from pyedit import probe
        p = Project(width=320, height=180, fps=25)
        p.insert_media(self.red, probe(self.red), 0, 0.0)
        srv = FrameServer()
        srv.configure(p, 0.5, 1)
        srv.request(10)
        self.assertTrue(wait(lambda: srv.get(10) is not None))
        f = srv.get(10)
        self.assertEqual((f.w, f.h), (160, 90))
        self.assertEqual(len(f.data), 160 * 90 * 3)
        r, g, b = f.data[:3]
        self.assertGreater(r, 200); self.assertLess(g, 60); self.assertLess(b, 60)     # rojo
        self.assertTrue(wait(lambda: srv.get(14) is not None))                          # la ráfaga trae los siguientes
        self.assertEqual(srv.nearest(500, 10), None)
        srv.shutdown()

    def test_stream_backpressure_and_revision(self):
        from pyedit import probe
        p = Project(width=320, height=180, fps=25)
        p.insert_media(self.red, probe(self.red), 0, 0.0)
        srv = FrameServer()
        srv.configure(p, 0.5, 1)
        srv.start_stream(0, lead=10)
        self.assertTrue(wait(lambda: srv.ready_ahead(0) >= 6))
        time.sleep(0.8)
        self.assertLess(srv.ready_ahead(0), 40)           # no se adelanta sin límite: FFmpeg espera
        srv.set_playhead(30)
        self.assertTrue(wait(lambda: srv.get(35) is not None))
        self.assertTrue(srv.configure(p, 0.5, 2))         # otra revisión: la caché se vacía
        self.assertEqual(len(srv.store), 0)
        srv.shutdown()

    def test_failure_reports(self):
        from pyedit import probe
        p = Project(width=320, height=180, fps=25)
        p.insert_media(self.red, probe(self.red), 0, 0.0)
        os.rename(self.red, self.red + ".x")
        try:
            errs = []
            srv = FrameServer(on_error=errs.append)
            srv.configure(p, 0.5, 1)
            srv.request(0)
            self.assertTrue(wait(lambda: srv.failures > 0 or errs, 10))
        finally:
            os.rename(self.red + ".x", self.red)


if __name__ == "__main__":
    unittest.main()


class GapTest(unittest.TestCase):
    def test_gap_is_black_not_error(self):
        from pyedit import probe
        tmp = tempfile.TemporaryDirectory()
        red = os.path.join(tmp.name, "r.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=320x180:r=25",
                        "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", red], check=True)
        p = Project(width=320, height=180, fps=25)
        p.insert_media(red, probe(red), 0, 5.0)           # el clip empieza en 5 s: de 0 a 5 s hay un hueco
        errs = []
        srv = FrameServer(on_error=errs.append)
        srv.configure(p, 0.5, 1)
        srv.request(10)
        self.assertTrue(wait(lambda: srv.get(10) is not None))
        self.assertEqual(set(srv.get(10).data), {0})
        self.assertEqual(errs, [])
        srv.shutdown()
        tmp.cleanup()
