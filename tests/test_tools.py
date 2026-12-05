import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit.project import Project, TClip  # noqa: E402


def proj():
    p = Project(width=64, height=36, fps=25)
    p.clips += [TClip(id="a", kind="video", track=0, start=0, path="a.mp4", src_in=1, src_out=4, src_len=10, link="L"),
                TClip(id="aa", kind="audio", track=3, start=0, path="a.mp4", src_in=1, src_out=4, src_len=10, link="L"),
                TClip(id="b", kind="video", track=0, start=3, path="b.mp4", src_in=0, src_out=2, src_len=5),
                TClip(id="c", kind="video", track=0, start=6, path="c.mp4", src_in=0, src_out=2, src_len=5)]
    return p


class RippleSlipTest(unittest.TestCase):
    def test_ripple_end_shorten_closes_gap_and_extend_pushes(self):
        p = proj()
        self.assertAlmostEqual(p.ripple_edge("b", "end", -1.0), -1.0)
        self.assertAlmostEqual(p.clip("b").duration, 1.0)
        self.assertAlmostEqual(p.clip("c").start, 5.0)                      # el siguiente se pegó
        self.assertAlmostEqual(p.ripple_edge("b", "end", 2.0), 2.0)         # alarga: empuja a c
        self.assertAlmostEqual(p.clip("c").start, 7.0)
        self.assertAlmostEqual(p.ripple_edge("b", "end", 99), 2.0)          # el archivo solo tiene 5 s: tope (src_len 5 − 3)
        self.assertEqual(p.clip("b").src_out, 5.0)

    def test_ripple_start_keeps_position_and_shifts_followers(self):
        p = proj()
        d = p.ripple_edge("b", "start", 0.5)
        self.assertAlmostEqual(d, 0.5)
        self.assertEqual(p.clip("b").start, 3.0)
        self.assertAlmostEqual(p.clip("b").src_in, 0.5)
        self.assertAlmostEqual(p.clip("c").start, 5.5)
        self.assertAlmostEqual(p.ripple_edge("b", "start", -5), -0.5)       # solo quedaba 0,5 s de material antes
        self.assertAlmostEqual(p.clip("c").start, 6.0)

    def test_ripple_moves_linked_audio_together_and_all_later_clips(self):
        p = proj()
        p.clips.append(TClip(id="late_a", kind="audio", track=3, start=3, path="x.wav", src_in=0, src_out=1, src_len=2))
        p.ripple_edge("a", "end", -1.0)
        self.assertAlmostEqual(p.clip("aa").duration, 2.0)
        self.assertAlmostEqual(p.clip("b").start, 2.0)
        self.assertAlmostEqual(p.clip("late_a").start, 2.0)                 # también en otras pistas

    def test_slip_changes_source_not_position(self):
        p = proj()
        d = p.slip("a", 2.0)
        self.assertEqual(d, 2.0)
        c = p.clip("a")
        self.assertEqual((c.start, c.duration, c.src_in, c.src_out), (0, 3, 3.0, 6.0))
        self.assertEqual((p.clip("aa").src_in, p.clip("aa").src_out), (3.0, 6.0))      # el audio enlazado acompaña
        self.assertEqual(p.slip("a", 99), 4.0)                              # tope: src_len 10
        self.assertEqual(p.clip("a").src_out, 10.0)
        self.assertEqual(p.slip("a", -99), -7.0)
        self.assertEqual(p.clip("a").src_in, 0.0)
        self.assertEqual(p.slip("nope", 1), 0.0)


if __name__ == "__main__":
    unittest.main()


class TimelineToolModesTest(unittest.TestCase):
    def setUp(self):
        from editor.controller import Controller
        from editor.timeline_logic import HEADER_W, RULER_H, TimelineView
        self.c = Controller()
        self.c.project = proj()
        self.v = TimelineView(self.c)
        self.v.set_viewport(1000, 300)
        self.HEADER_W, self.RULER_H = HEADER_W, RULER_H

    def xy(self, clip_id, frac=0.5):
        x, y, w, h = self.v.clip_rect(self.c.project.clip(clip_id))
        return x + w * frac, y + h / 2

    def test_track_forward_selects_clip_and_followers(self):
        self.c.set_tool("track_forward")
        x, y = self.xy("b")
        self.v.press(x, y)
        self.v.release(x, y)
        self.assertEqual(set(self.c.selection), {"b", "c"})

    def test_ripple_tool_drag_end_edge(self):
        self.c.set_tool("ripple")
        x, y, w, h = self.v.clip_rect(self.c.project.clip("b"))
        self.v.press(x + w - 1, y + h / 2)
        self.assertEqual(self.v.mode, "ripple")
        self.v.drag(x + w - 1 - self.v.pps * 1.0, y + h / 2)
        self.v.release(x + w - 1 - self.v.pps, y + h / 2)
        self.assertAlmostEqual(self.c.project.clip("b").duration, 1.0, places=1)
        self.assertAlmostEqual(self.c.project.clip("c").start, 5.0, places=1)
        self.c.undo()
        self.assertAlmostEqual(self.c.project.clip("c").start, 6.0)

    def test_slip_tool_drag_moves_source_only(self):
        self.c.set_tool("slip")
        x, y = self.xy("a")
        self.v.press(x, y)
        self.assertEqual(self.v.mode, "slip")
        self.v.drag(x - self.v.pps * 0.5, y)
        self.v.release(x - self.v.pps * 0.5, y)
        a = self.c.project.clip("a")
        self.assertEqual((a.start, round(a.duration, 3)), (0, 3.0))
        self.assertAlmostEqual(a.src_in, 1.5, places=1)

    def test_hand_pans_and_zoom_changes_scale(self):
        self.c.set_tool("hand")
        self.v.zoom(3.0)
        before = self.v.scroll_x
        x, y = 400.0, 100.0
        self.v.press(x, y)
        self.assertEqual(self.v.mode, "pan")
        self.v.drag(x - 80, y)
        self.v.release(x - 80, y)
        self.assertGreater(self.v.scroll_x, before)
        self.c.set_tool("zoom")
        pps = self.v.pps
        self.v.press(400.0, 100.0)
        self.assertGreater(self.v.pps, pps)
        self.v.press(400.0, 100.0, shift=True)
        self.assertAlmostEqual(self.v.pps, pps, delta=pps * 0.05)
