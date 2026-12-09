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
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)   # Windows: un FFmpeg recién matado aún tiene el archivo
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


class EditingTest(unittest.TestCase):
    """Arrastrar un valor (escala, posición, color…): el visor se actualiza todo el rato y sin saltos hacia atrás."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.src = os.path.join(cls.tmp.name, "t.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25",
                        "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.src], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self):
        from pyedit import probe
        p = Project(width=320, height=180, fps=25)
        p.insert_media(self.src, probe(self.src), 0, 0.0)
        return p

    def test_an_older_value_never_replaces_a_newer_one(self):
        srv = FrameServer()
        a, b, c = Frame(2, 2, b"a" * 12), Frame(2, 2, b"b" * 12), Frame(2, 2, b"c" * 12)
        srv._preview(5, a, revision=3, notify=False)
        srv._preview(6, b, revision=2, notify=False)           # llegó tarde (de un valor anterior)
        self.assertIs(srv.latest[1], a)
        srv._preview(7, c, revision=4, notify=False)
        self.assertEqual(srv.latest[0], 7)

    def test_editing_window_only_after_content_changes(self):
        p = self.project()
        srv = FrameServer()
        srv.configure(p, 0.5, 1)
        self.assertFalse(srv.editing())                         # la primera vez no es «arrastrar»
        srv.configure(p, 0.5, 2)
        self.assertTrue(srv.editing())                          # cambió el contenido: se está arrastrando un valor
        srv.configure(p, 0.25, 3)
        self.assertFalse(srv.editing())                         # cambió el tamaño del visor: no
        srv.configure(p, 0.25, 4)
        self.assertTrue(srv.editing())
        srv._edit_until = time.monotonic() - 0.01
        self.assertFalse(srv.editing())                         # pasado el plazo, vuelve a lo normal
        srv.shutdown()

    def test_requests_while_editing_are_single_frames_in_parallel(self):
        from pyedit import framesrv
        p = self.project()
        srv = FrameServer()
        srv.configure(p, 0.5, 1)
        srv.configure(p, 0.5, 2)                                # modo edición
        for n in (0, 20, 40):
            srv.request(n)
        with srv._lock:
            starting = [j for j in srv._bursts if not j.done]
            self.assertLessEqual(len(starting), framesrv.EDIT_PARALLEL)
            self.assertTrue(all(j.count == 1 for j in starting))  # de uno en uno: llega antes
            wanted = srv._wanted
        self.assertIn(wanted, (None, 40))
        self.assertTrue(wait(lambda: srv.get(40) is not None or (srv.latest and srv.latest[0] == 40)))
        srv.shutdown()

    def test_still_frames_are_pixel_identical(self):
        """El fotograma fijo (ffv1, sin pérdida) da exactamente la misma imagen que decodificar el original."""
        from pyedit import build_render_command
        p = self.project()
        stills = []

        def still(clip):
            out = os.path.join(self.tmp.name, f"s{len(stills)}.mkv")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{clip.src_in:.3f}", "-i", clip.path,
                            "-frames:v", "1", "-an", "-sn", "-c:v", "ffv1", out], check=True)
            stills.append(out)
            return out

        def render(**kw):
            with tempfile.TemporaryDirectory() as work:
                cmd, _ = build_render_command(p, "pipe:1", work, scale=0.5, in_out=(0.4, 0.44), stream="video", **kw)
                return subprocess.run(cmd, cwd=work, capture_output=True, check=True).stdout

        plain = render()
        fixed = render(stills=still)
        self.assertEqual(len(stills), 1)
        self.assertEqual(len(plain), 160 * 90 * 3)
        self.assertEqual(plain, fixed)

    def test_second_request_of_the_same_frame_prepares_a_still(self):
        p = self.project()
        srv = FrameServer()
        srv.configure(p, 0.5, 1)
        clip = p.clips[0]
        self.assertIsNone(srv._still_for(clip))                 # primera vez: nada
        self.assertIsNone(srv._still_for(clip))                 # segunda: se prepara en segundo plano
        self.assertTrue(wait(lambda: srv._still_for(clip) is not None, 15))
        path = srv._still_for(clip)
        self.assertTrue(os.path.isfile(path))
        folder = srv._still_dir
        srv.shutdown()
        self.assertFalse(os.path.exists(folder))                # al cerrar no deja nada
