"""Qué agarra un clic en la línea de tiempo y qué recorte empieza (lógica sin Qt)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import EDGE_PX, HEADER_W, TimelineView  # noqa: E402
from pyedit import Project  # noqa: E402
from pyedit.project import TClip  # noqa: E402


class GrabTest(unittest.TestCase):
    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        self.c.project.clips = [
            TClip("a", "video", 0, 0.0, "x.mp4", 5.0, 9.0, 50.0),       # 0–4
            TClip("b", "video", 0, 4.0, "x.mp4", 20.0, 22.0, 50.0),     # 4–6, pegado a a
            TClip("c", "video", 0, 10.0, "x.mp4", 0.0, 2.0, 50.0),      # 10–12, con hueco antes
            TClip("tiny", "video", 1, 0.0, "x.mp4", 0.0, 0.1, 50.0),    # 0,1 s
        ]
        self.v = TimelineView(self.c)
        self.v.pps = 100.0
        self.v.set_viewport(1600, 400)
        self.y0 = self.v.row_top(0) + 25
        self.y1 = self.v.row_top(1) + 25

    def x(self, t):
        return self.v.x_of(t)

    def test_cut_picks_the_side_of_the_pointer(self):
        h = self.v.hit(self.x(4.0) - 3, self.y0)
        self.assertEqual((h.kind, h.clip_id), ("edge_r", "a"))            # dentro de a, cerca de su salida
        h = self.v.hit(self.x(4.0) + 3, self.y0)
        self.assertEqual((h.kind, h.clip_id), ("edge_l", "b"))
        h = self.v.hit(self.x(4.0), self.y0)                             # justo sobre el corte: la entrada del posterior
        self.assertEqual((h.kind, h.clip_id), ("edge_l", "b"))

    def test_outside_a_clip_still_reaches_its_edge(self):
        h = self.v.hit(self.x(10.0) - 4, self.y0)                        # en el hueco, a 4 px de la entrada de c
        self.assertEqual((h.kind, h.clip_id), ("edge_l", "c"))
        h = self.v.hit(self.x(10.0) - EDGE_PX - 3, self.y0)
        self.assertEqual(h.kind, "track")

    def test_narrow_clip_keeps_a_grabbable_middle(self):
        w = self.v.clip_rect(self.c.project.clip("tiny"))[2]
        self.assertAlmostEqual(w, 10.0)
        self.assertEqual(self.v.hit(self.x(0.05), self.y1).kind, "clip")      # el tercio central
        self.assertEqual(self.v.hit(self.x(0.0) + 1, self.y1).kind, "edge_l")
        self.assertEqual(self.v.hit(self.x(0.1) - 1, self.y1).kind, "edge_r")

    def test_trim_kind_by_tool_and_modifiers(self):
        v = self.v
        self.assertEqual(v.trim_kind("select", "a", "end", False, False), "trim")
        self.assertEqual(v.trim_kind("select", "a", "end", False, True), "ripple")
        self.assertEqual(v.trim_kind("select", "a", "end", True, True), "roll")
        self.assertEqual(v.trim_kind("select", "a", "start", True, True), "trim")     # no hay nada antes de a
        self.assertEqual(v.trim_kind("ripple", "b", "end", False, False), "ripple")
        self.assertEqual(v.trim_kind("rolling", "b", "start", False, False), "roll")
        self.assertEqual(v.trim_kind("rolling", "c", "start", False, False), "trim")
        self.assertEqual(v.trim_kind("rate", "b", "end", False, False), "stretch")
        for tool in ("razor", "slip", "slide", "track_forward", "hand"):
            self.assertEqual(v.trim_kind(tool, "b", "end", False, False), "")

    def test_press_drag_release_roll_and_undo(self):
        self.c.set_tool("rolling")
        x0 = self.x(4.0) - 3                                              # borde de salida de a
        self.v.press(x0, self.y0)
        self.assertEqual(self.v.mode, "roll")
        self.v.drag(x0 + 50, self.y0)                                      # +0,5 s
        a, b = self.c.project.clip("a"), self.c.project.clip("b")
        self.assertAlmostEqual(a.end, 4.5, places=2)
        self.assertAlmostEqual(b.start, 4.5, places=2)
        self.assertAlmostEqual(b.end, 6.0, places=2)
        self.v.release(x0 + 50, self.y0)
        self.c.undo()
        self.assertAlmostEqual(self.c.project.clip("a").end, 4.0)

    def test_press_drag_slide_and_stretch(self):
        self.c.set_tool("slide")
        self.v.press(self.x(5.0), self.y0)                                # cuerpo de b
        self.assertEqual(self.v.mode, "slide")
        self.v.drag(self.x(5.0) + 30, self.y0)
        self.assertAlmostEqual(self.c.project.clip("b").start, 4.3, places=2)
        self.assertAlmostEqual(self.c.project.clip("a").end, 4.3, places=2)
        self.v.release(0, 0)
        self.c.set_tool("rate")
        xe = self.x(12.0) - 2
        self.v.press(xe, self.y0)
        self.assertEqual(self.v.mode, "stretch")
        self.v.drag(xe + 100, self.y0)                                    # c pasa de 2 s a 3 s
        cc = self.c.project.clip("c")
        self.assertAlmostEqual(cc.duration, 3.0, places=1)
        self.assertAlmostEqual(cc.speed, 2.0 / 3.0, places=1)
        self.v.release(0, 0)

    def test_ctrl_on_edge_does_not_toggle_selection(self):
        self.c.select(["b"])
        self.v.press(self.x(6.0) - 2, self.y0, shift=False, ctrl=True)    # borde de salida de b con Ctrl = ripple
        self.assertEqual(self.v.mode, "ripple")
        self.assertIn("b", self.c.selection)
        self.v.release(0, 0)

    def test_slip_on_an_edge_acts_like_the_body(self):
        self.c.set_tool("slip")
        self.v.press(self.x(6.0) - 2, self.y0)
        self.assertEqual(self.v.mode, "slip")
        self.v.release(0, 0)


if __name__ == "__main__":
    unittest.main()
