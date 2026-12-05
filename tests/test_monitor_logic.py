import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import monitor_logic as ml  # noqa: E402


class TypedTimeTest(unittest.TestCase):
    def test_forms(self):
        p = ml.parse_typed_time
        self.assertEqual(p("00:00:10:00", 25), 250)
        self.assertEqual(p("1000", 25), 250)
        self.assertEqual(p("1.00", 25), 25)
        self.assertEqual(p("+15", 25, 100), 115)
        self.assertEqual(p("-1.00", 25, 100), 75)
        self.assertEqual(p("90", 30), 90)                       # los campos pueden desbordar
        self.assertEqual(p("12345", 25), (1 * 60 + 23) * 25 + 45)       # 00:01:23:45
        self.assertEqual(p("00;01;00;02", 29.97, 0), 1800)        # drop-frame: 1 min = 1800 fotogramas

    def test_errors(self):
        for bad in ("", "abc", "1:2:3:4:5", "00:xx:00:00"):
            with self.assertRaises(ValueError):
                ml.parse_typed_time(bad, 25)


class ViewHelpersTest(unittest.TestCase):
    def test_safe_rects_centered(self):
        a, t = ml.safe_rects(10, 20, 1000, 500)
        self.assertAlmostEqual(a[0], 10 + 50)
        self.assertAlmostEqual(a[2], 900)
        self.assertAlmostEqual(t[1], 20 + 50)
        self.assertAlmostEqual(t[3], 400)

    def test_loop_range(self):
        self.assertEqual(ml.loop_range(10.0, None, None), (0.0, 10.0))
        self.assertEqual(ml.loop_range(10.0, 2.0, 5.0), (2.0, 5.0))
        self.assertEqual(ml.loop_range(10.0, 2.0, None), (2.0, 10.0))
        self.assertEqual(ml.loop_range(10.0, 8.0, 3.0), (0.0, 10.0))          # rango inválido: toda la secuencia

    def test_still_width(self):
        self.assertEqual(ml.still_width(900, 1.0), 900)
        self.assertEqual(ml.still_width(2000, 1.0), 1280)
        self.assertEqual(ml.still_width(900, 0.25), 225)
        self.assertEqual(ml.still_width(100, 0.125), 160)


if __name__ == "__main__":
    unittest.main()


class FrameCacheTest(unittest.TestCase):
    def test_lru_and_nearest(self):
        from editor.monitor_logic import FrameCache
        c = FrameCache(3)
        for f in (10, 20, 30):
            c.put(f, 640, b"f%d" % f)
        self.assertEqual(c.get(10, 640), b"f10")            # 10 pasa a ser el más reciente
        c.put(40, 640, b"f40")                               # sale el 20, no el 10
        self.assertIsNone(c.get(20, 640))
        self.assertEqual(c.get(10, 640), b"f10")
        self.assertEqual(c.nearest(33, 640, 5), b"f30")
        self.assertIsNone(c.nearest(33, 640, 2))
        self.assertIsNone(c.nearest(33, 320, 50))            # otro ancho = otro fotograma
        c.clear()
        self.assertEqual(len(c), 0)


class ClockHoldTest(unittest.TestCase):
    def test_hold_freezes_and_release_resumes(self):
        from editor.sync_logic import PlayClock
        now = [100.0]
        c = PlayClock(lambda: now[0])
        c.start(5.0)
        now[0] = 101.0
        c.hold()
        now[0] = 104.0
        self.assertAlmostEqual(c.now(), 6.0)          # congelado en 6 s
        c.release()
        now[0] = 105.0
        self.assertAlmostEqual(c.now(), 7.0)
        c.hold(); c.stop(); self.assertFalse(c.held)
