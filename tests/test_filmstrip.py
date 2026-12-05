"""Tira de fotogramas (miniaturas a lo largo del clip) en la caché de medios — con FFmpeg real."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import media  # noqa: E402


class Layout(unittest.TestCase):
    def test_interval_and_count(self):
        lay = media.strip_layout(10.0)
        self.assertEqual(lay["interval"], 0.5)
        self.assertEqual(lay["count"], 21)
        self.assertGreaterEqual(lay["cols"] * lay["rows"], lay["count"])
        long = media.strip_layout(7200.0)
        self.assertEqual(long["count"], media.STRIP_MAX_FRAMES)
        self.assertAlmostEqual(long["interval"], 30.0)
        tiny = media.strip_layout(0.1)
        self.assertEqual(tiny["count"], 1)
        self.assertEqual(media.strip_layout(0)["count"], 1)

    def test_index_clamps(self):
        lay = media.strip_layout(10.0)
        self.assertEqual(media.strip_index(lay, -3), 0)
        self.assertEqual(media.strip_index(lay, 0.49), 0)
        self.assertEqual(media.strip_index(lay, 0.5), 1)
        self.assertEqual(media.strip_index(lay, 999), lay["count"] - 1)


class RealStrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        cls.video = str(cls.d / "v.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=25",
                        "-f", "lavfi", "-i", "sine=frequency=330", "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", cls.video], check=True)
        cls.audio = str(cls.d / "a.wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2",
                        cls.audio], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def wait(self, cache, path, what, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            if what(path):
                return True
            time.sleep(0.2)
        return False

    def test_strip_image_has_expected_size(self):
        out = str(self.d / "s.jpg")
        lay = media.extract_strip(self.video, out, 6.0)
        self.assertIsNotNone(lay)
        import cv2
        img = cv2.imread(out)
        self.assertEqual(img.shape[1], lay["cols"] * media.STRIP_TILE_W)
        self.assertEqual(img.shape[0], lay["rows"] * media.STRIP_TILE_H)
        # el primer y el último cuadro son distintos (testsrc cambia con el tiempo)
        a = img[:media.STRIP_TILE_H, :media.STRIP_TILE_W].astype(int)
        i = int(lay["count"]) - 2
        r, c = divmod(i, int(lay["cols"]))
        b = img[r * media.STRIP_TILE_H:(r + 1) * media.STRIP_TILE_H, c * media.STRIP_TILE_W:(c + 1) * media.STRIP_TILE_W].astype(int)
        self.assertGreater(abs(a - b).mean(), 1.0)

    def test_cache_generates_strip_in_background_and_persists(self):
        cache = media.MediaCache(str(self.d / "cache"))
        self.assertIsNone(cache.strip_layout(self.video))
        cache.request(self.video)
        self.assertTrue(self.wait(cache, self.video, cache.strip_layout))
        lay = cache.strip_layout(self.video)
        self.assertGreaterEqual(lay["count"], 12)
        self.assertTrue(os.path.isfile(cache.strip_path(self.video)))
        again = media.MediaCache(str(self.d / "cache"))              # otra sesión: sigue en disco
        self.assertEqual(again.strip_layout(self.video), lay)

    def test_audio_and_images_get_no_strip(self):
        cache = media.MediaCache(str(self.d / "cache2"))
        cache.request(self.audio)
        self.assertTrue(self.wait(cache, self.audio, cache.peaks))
        self.assertIsNone(cache.strip_layout(self.audio))


if __name__ == "__main__":
    unittest.main()


class Subscribers(unittest.TestCase):
    def test_each_subscriber_gets_every_update(self):
        with tempfile.TemporaryDirectory() as d:
            cache = media.MediaCache(d)
            a, b = cache.subscribe(), cache.subscribe()
            with cache._lock:
                cache._updates.append("x")
                for lst in cache._subs.values():
                    lst.append("x")
            self.assertEqual(cache.drain_for(a), ["x"])
            self.assertEqual(cache.drain_for(a), [])
            self.assertEqual(cache.drain_for(b), ["x"])          # b no perdió el aviso porque a ya lo leyó
            self.assertEqual(cache.drain_updates(), ["x"])       # y el consumidor original sigue funcionando
            cache.unsubscribe(a)
            self.assertEqual(cache.drain_for(a), [])
