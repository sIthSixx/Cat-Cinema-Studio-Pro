"""Caché de arrastre: imágenes pequeñas de toda la secuencia para que arrastrar el cabezal sea inmediato."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import Project, build_render_command, probe  # noqa: E402
from pyedit import scrubcache as sc  # noqa: E402


def jpeg(tag: bytes) -> bytes:
    return b"\xff\xd8" + tag + b"\xff\xd9"


def wait(cond, timeout=30.0):
    t = time.time()
    while time.time() - t < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


class PureTests(unittest.TestCase):
    def test_split_jpegs_keeps_the_incomplete_tail(self):
        buf = bytearray(b"basura" + jpeg(b"uno") + jpeg(b"dos") + b"\xff\xd8med")
        self.assertEqual(sc.split_jpegs(buf), [jpeg(b"uno"), jpeg(b"dos")])
        self.assertEqual(bytes(buf), b"\xff\xd8med")                  # la imagen a medias espera al resto
        buf += b"io\xff\xd9"
        self.assertEqual(sc.split_jpegs(buf), [jpeg(b"medio")])
        self.assertEqual(bytes(buf), b"")
        junk = bytearray(b"sin marcas")
        self.assertEqual(sc.split_jpegs(junk), [])
        self.assertEqual(bytes(junk), b"")

    def test_gentle_command_is_light(self):
        p = Project(width=1920, height=1080, fps=30)
        with tempfile.TemporaryDirectory() as work:
            src = os.path.join(work, "a.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=30",
                            "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", src], check=True)
            p.insert_media(src, probe(src), 0, 0.0)
            cmd, _ = build_render_command(p, "pipe:1", work, scale=0.2, in_out=(0.0, 1.0), stream="video")
        out = sc.gentle_command(cmd, 15.0)
        self.assertEqual(out[1:3], ["-filter_complex_threads", "1"])
        i = out.index("-i")
        self.assertEqual(out[out.index("-threads"):out.index("-threads") + 2], ["-threads", "1"])
        self.assertLess(out.index("-threads"), i)                    # un hilo por cada archivo que se decodifica
        self.assertIn("image2pipe", out)
        self.assertEqual(out[out.index("-c:v", i) + 1], "mjpeg")
        self.assertEqual(out[out.index("-r", i) + 1], "15.0000")
        self.assertNotIn("rawvideo", out)
        self.assertEqual(out[-1], cmd[-1])

    def test_changed_ranges_only_touch_what_changed(self):
        a = {"c1": {"start": 0.0, "src_in": 0.0, "src_out": 4.0, "speed": 1.0},
             "c2": {"start": 10.0, "src_in": 0.0, "src_out": 2.0, "speed": 2.0}}
        b = {"c1": dict(a["c1"]), "c2": dict(a["c2"], start=20.0)}
        self.assertEqual(sc.changed_ranges(a, a), [])
        self.assertEqual(sorted(sc.changed_ranges(a, b)), [(10.0, 11.0), (20.0, 21.0)])   # de dónde salió y adónde fue
        c = {"c1": dict(a["c1"], trans_in={"dur": 0.5})}
        self.assertIn((-0.5, 4.5), sc.changed_ranges({"c1": a["c1"]}, c))               # la transición mira al vecino
        self.assertEqual(sc.changed_ranges({}, {"c1": a["c1"]}), [(0.0, 4.0)])         # clip nuevo

    def test_touch_forgets_only_the_changed_span_and_sound_does_not_count(self):
        cache = sc.ScrubCache(rate=10.0)
        cache._ensure_thread = lambda: None                         # sin hilo: solo el estado
        p = Project(width=640, height=360, fps=30)
        with tempfile.TemporaryDirectory() as work:
            v = os.path.join(work, "v.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=160x90:r=30",
                            "-f", "lavfi", "-i", "sine", "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", v], check=True)
            info = probe(v)
            p.insert_media(v, info, 0, 0.0)
            p.insert_media(v, info, 0, 6.0)
        cache.touch(p)
        with cache._lock:
            cache.frames.update({k: b"x" for k in range(0, 121)})
        self.assertAlmostEqual(cache.coverage(), 1.0, places=2)
        visual = [c for c in p.clips if c.kind not in sc.SOUND]
        sound = [c for c in p.clips if c.kind in sc.SOUND]
        for c in sound:
            c.volume = 0.3                                          # el sonido no cambia la imagen
        cache.touch(p)
        self.assertEqual(len(cache.frames), 121)
        second = [c for c in visual if c.start >= 5.9][0]
        second.src_out = second.src_in + 3.0                       # se recorta el segundo clip
        cache.touch(p)
        self.assertIn(10, cache.frames)                             # el primero sigue intacto
        self.assertNotIn(70, cache.frames)
        self.assertIsNone(cache.get(7.0))
        self.assertEqual(cache.get(1.0), b"x")
        p.width = 1280                                              # cambio global: todo se rehace
        cache.touch(p)
        self.assertEqual(len(cache.frames), 0)

    def test_long_sequences_keep_the_budget(self):
        cache = sc.ScrubCache(rate=15.0, budget=1 << 20)
        cache._ensure_thread = lambda: None
        p = Project(width=640, height=360, fps=30)
        with tempfile.TemporaryDirectory() as work:
            v = os.path.join(work, "v.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=160x90:r=30",
                            "-t", "60", "-c:v", "libx264", "-pix_fmt", "yuv420p", v], check=True)
            p.insert_media(v, probe(v), 0, 0.0)
        cache.touch(p)
        self.assertLess(cache.rate, 15.0)                           # 60 s × 15 × 8 KB no caben en 1 MB
        self.assertGreaterEqual(cache.rate, 4.0)                    # pero nunca menos de 4 por segundo

    def test_missing_starts_at_the_playhead(self):
        cache = sc.ScrubCache(rate=10.0)
        cache._duration = 10.0
        cache.set_focus(5.0)
        self.assertEqual(cache._missing()[0], 50)
        with cache._lock:
            cache.frames.update({k: b"x" for k in range(50, 101)})
        self.assertEqual(cache._missing(), (0, 49))                 # después, lo de antes del cabezal
        with cache._lock:
            cache.frames.update({k: b"x" for k in range(0, 50)})
        self.assertIsNone(cache._missing())


class RealTests(unittest.TestCase):
    def test_builds_small_images_in_the_background(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            v = os.path.join(work, "v.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30",
                            "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", v], check=True)
            p = Project(width=640, height=360, fps=30)
            p.insert_media(v, probe(v), 0, 0.0)
            old_idle = sc.IDLE_S
            sc.IDLE_S = 0.05
            cache = sc.ScrubCache(rate=10.0, source=lambda: p)
            try:
                cache.touch(p)
                self.assertTrue(wait(lambda: cache.coverage() >= 1.0))
                img = cache.get(1.0)
                self.assertTrue(img.startswith(b"\xff\xd8") and img.endswith(b"\xff\xd9"))
                self.assertLess(len(img), 40 << 10)                 # pequeña
                cache.pause(True)                                   # reproduciendo: no compone nada
                with cache._lock:
                    cache.frames.clear()
                time.sleep(0.4)
                self.assertEqual(len(cache.frames), 0)
            finally:
                cache.shutdown()
                sc.IDLE_S = old_idle


if __name__ == "__main__":
    unittest.main()
