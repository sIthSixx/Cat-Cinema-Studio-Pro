"""Línea de tiempo: línea de volumen arrastrable y altura de pistas (lógica sin Qt)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import CLIP_HEAD_H, HEADER_W, MAX_TRACK_H, MIN_TRACK_H, TimelineView  # noqa: E402
from pyedit import Project  # noqa: E402
from pyedit.project import TClip  # noqa: E402


class VolumeLineTests(unittest.TestCase):
    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        self.c.project.clips = [
            TClip("a", "audio", 3, 0.0, "x.wav", 0.0, 10.0, 20.0),
            TClip("v", "video", 0, 0.0, "x.mp4", 0.0, 10.0, 20.0),
        ]
        self.v = TimelineView(self.c)
        self.v.pps = 60.0
        self.v.set_viewport(1200, 400)
        self.audio = self.c.project.clip("a")

    def point_on_line(self, vol=None):
        if vol is not None:
            self.audio.volume = vol
        x = HEADER_W + 200
        return x, self.v.volume_line_y(self.audio)

    def test_line_maps_volume_to_height(self):
        _, y100 = self.point_on_line(1.0)
        _, y200 = self.point_on_line(2.0)
        _, y0 = self.point_on_line(0.0)
        _, cy, _, ch = self.v.clip_rect(self.audio)
        top, bottom = cy + CLIP_HEAD_H, cy + ch
        self.assertAlmostEqual(y200, top)
        self.assertAlmostEqual(y0, bottom)
        self.assertAlmostEqual(y100, (top + bottom) / 2)

    def test_hit_only_on_the_line_of_audio_clips(self):
        x, y = self.point_on_line(1.0)
        self.assertEqual(self.v.hit(x, y).kind, "volume")
        self.assertEqual(self.v.hit(x, y + 12).kind, "clip")
        self.assertEqual(self.v.cursor_for(x, y), "vertical")
        self.assertEqual(self.v.hit(HEADER_W + 2, y).kind, "edge_l")      # los bordes tienen prioridad
        vx, _ = HEADER_W + 200, 0
        vy = self.v.row_top(0) + self.v.track_h / 2
        self.assertNotEqual(self.v.hit(vx, vy).kind, "volume")            # los clips de video no tienen línea

    def test_no_volume_hit_on_locked_track_or_with_razor(self):
        x, y = self.point_on_line(1.0)
        self.c.set_tool("razor")
        self.assertNotEqual(self.v.hit(x, y).kind, "volume")
        self.c.set_tool("select")
        self.c.project.tracks[3].locked = True
        self.assertNotEqual(self.v.hit(x, y).kind, "volume")

    def test_drag_changes_volume_with_one_undo_step(self):
        x, y = self.point_on_line(1.0)
        self.v.press(x, y)
        self.assertEqual(self.v.mode, "volume")
        self.v.drag(x, y - 10)
        up = self.c.project.clip("a").volume
        self.assertGreater(up, 1.0)
        self.assertIsNotNone(self.v.volume_readout)
        self.v.drag(x, y + 1000)
        self.assertEqual(self.c.project.clip("a").volume, 0.0)            # tope inferior
        self.v.drag(x, y - 1000)
        self.assertEqual(self.c.project.clip("a").volume, 2.0)            # tope superior
        self.v.release(x, y - 1000)
        self.assertIsNone(self.v.volume_readout)
        self.assertEqual(self.c.project.clip("a").volume, 2.0)
        self.c.undo()
        self.assertEqual(self.c.project.clip("a").volume, 1.0)

    def test_drag_snaps_to_100_percent(self):
        x, y = self.point_on_line(1.0)
        self.v.press(x, y)
        self.v.drag(x, y - 1)
        self.assertEqual(self.c.project.clip("a").volume, 1.0)
        self.v.release(x, y - 1)

    def test_escape_cancels(self):
        x, y = self.point_on_line(1.0)
        self.v.press(x, y)
        self.v.drag(x, y - 30)
        self.v.cancel()
        self.assertEqual(self.c.project.clip("a").volume, 1.0)
        self.assertIsNone(self.v.mode)


class TrackHeightTests(unittest.TestCase):
    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        self.v = TimelineView(self.c)

    def test_geometry_follows_height(self):
        before = self.v.content_height()
        self.v.set_track_height(100)
        self.assertGreater(self.v.content_height(), before)
        self.assertIsInstance(self.v.content_height(), int)
        top = self.v.row_top(self.v.display_order()[1])
        self.assertAlmostEqual(top - self.v.row_top(self.v.display_order()[0]), 100)
        mid = self.v.row_top(0) + 99
        self.assertEqual(self.v.track_at_y(mid), 0)

    def test_limits(self):
        self.v.set_track_height(1)
        self.assertEqual(self.v.track_h, MIN_TRACK_H)
        self.v.set_track_height(10_000)
        self.assertEqual(self.v.track_h, MAX_TRACK_H)
        self.v.zoom_tracks(0.0001)
        self.assertEqual(self.v.track_h, MIN_TRACK_H)


if __name__ == "__main__":
    unittest.main()
