import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit.project import Project, TClip  # noqa: E402


def mk(p, cid, track, start, dur, src_in=0.0, src_len=100.0, kind="video", link="", speed=1.0):
    c = TClip(cid, kind, track, start, "/x/a.mp4", src_in, src_in + dur * speed, src_len=src_len, name=cid, link=link, speed=speed)
    p.clips.append(c)
    return c


class RollTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.a = mk(self.p, "a", 0, 0.0, 4.0, src_in=10.0)
        self.b = mk(self.p, "b", 0, 4.0, 3.0, src_in=20.0)

    def test_roll_moves_the_cut_and_keeps_total(self):
        d = self.p.roll("a", "end", 1.0)
        self.assertEqual(d, 1.0)
        self.assertEqual((self.a.duration, self.b.start, self.b.duration), (5.0, 5.0, 2.0))
        self.assertEqual(self.b.src_in, 21.0)                    # el contenido de b no se mueve en la secuencia
        self.assertEqual(self.b.end, 7.0)

    def test_roll_from_the_right_clip_and_negative(self):
        d = self.p.roll("b", "start", -2.0)
        self.assertEqual(d, -2.0)
        self.assertEqual((self.a.duration, self.b.start, self.b.src_in), (2.0, 2.0, 18.0))

    def test_roll_is_limited_by_handles_and_min_duration(self):
        self.b.src_in = 0.5                                       # b solo tiene 0.5 s de margen hacia atrás
        self.b.src_in = 0.5
        self.assertAlmostEqual(self.p.roll("a", "end", -3.0), -0.5)
        self.setUp()
        d = self.p.roll("a", "end", 100.0)
        self.assertLess(d, 3.0)                                   # b conserva al menos un fotograma
        self.assertGreater(self.b.duration, 0.03)

    def test_roll_without_neighbour_does_nothing(self):
        self.assertEqual(self.p.roll("a", "start", 1.0), 0.0)
        self.assertEqual(self.p.roll("b", "end", 1.0), 0.0)

    def test_roll_includes_linked_audio(self):
        p = Project()
        v1 = mk(p, "v1", 0, 0.0, 4.0, link="L1")
        v2 = mk(p, "v2", 0, 4.0, 4.0, link="L2")
        a1 = mk(p, "a1", 3, 0.0, 4.0, kind="audio", link="L1")
        a2 = mk(p, "a2", 3, 4.0, 4.0, kind="audio", link="L2")
        self.assertEqual(p.roll("v1", "end", 1.0), 1.0)
        self.assertEqual((a1.end, a2.start), (5.0, 5.0))
        self.assertEqual((v1.end, v2.start), (5.0, 5.0))


class SlideTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.a = mk(self.p, "a", 0, 0.0, 4.0, src_in=10.0)
        self.b = mk(self.p, "b", 0, 4.0, 2.0, src_in=50.0)
        self.c = mk(self.p, "c", 0, 6.0, 4.0, src_in=30.0)

    def test_slide_changes_neighbours_not_the_clip(self):
        d = self.p.slide("b", 1.0)
        self.assertEqual(d, 1.0)
        self.assertEqual((self.a.duration, self.b.start, self.b.duration, self.b.src_in), (5.0, 5.0, 2.0, 50.0))
        self.assertEqual((self.c.start, self.c.duration, self.c.src_in, self.c.end), (7.0, 3.0, 31.0, 10.0))

    def test_slide_limits(self):
        self.assertAlmostEqual(self.p.slide("b", 99.0), 4.0 - 0.04, places=1)
        self.setUp()
        self.assertGreater(self.p.slide("b", -99.0), -4.0)

    def test_slide_without_neighbours_moves_in_free_space(self):
        p = Project()
        x = mk(p, "x", 0, 2.0, 2.0)
        mk(p, "y", 0, 10.0, 2.0)
        self.assertEqual(p.slide("x", 3.0), 3.0)
        self.assertEqual(x.start, 5.0)
        self.assertEqual(p.slide("x", 100.0), 3.0)                # hasta tocar a y (10)
        self.assertEqual(p.slide("x", -100.0), 0.0)               # y, pegado a x, no tiene material antes de su entrada


class RateStretchTest(unittest.TestCase):
    def test_stretch_end_changes_speed_not_content(self):
        p = Project()
        a = mk(p, "a", 0, 0.0, 4.0, src_in=10.0)
        d = p.rate_stretch("a", "end", -2.0)
        self.assertEqual(d, -2.0)
        self.assertEqual((a.duration, a.speed, a.src_in, a.src_out), (2.0, 2.0, 10.0, 14.0))

    def test_stretch_start_keeps_the_end(self):
        p = Project()
        a = mk(p, "a", 0, 2.0, 4.0)
        d = p.rate_stretch("a", "start", -2.0)
        self.assertEqual((d, a.start, a.end, a.speed), (-2.0, 0.0, 6.0, 4.0 / 6.0))

    def test_stretch_is_limited_by_neighbour_and_speed(self):
        p = Project()
        a = mk(p, "a", 0, 0.0, 4.0)
        mk(p, "b", 0, 5.0, 1.0)
        self.assertEqual(p.rate_stretch("a", "end", 10.0), 1.0)    # el siguiente empieza en 5
        self.assertAlmostEqual(a.speed, 0.8)
        p2 = Project()
        a2 = mk(p2, "a", 0, 0.0, 4.0)
        p2.rate_stretch("a", "end", -100.0)
        self.assertAlmostEqual(a2.speed, 16.0)

    def test_stretch_linked_pair_keeps_one_speed(self):
        p = Project()
        v = mk(p, "v", 0, 0.0, 4.0, link="L")
        au = mk(p, "au", 3, 0.0, 4.0, kind="audio", link="L")
        mk(p, "x", 3, 5.0, 1.0, kind="audio")                      # el audio solo puede crecer 1 s
        d = p.rate_stretch("v", "end", 3.0)
        self.assertEqual(d, 1.0)
        self.assertEqual((v.speed, au.speed), (0.8, 0.8))


if __name__ == "__main__":
    unittest.main()
