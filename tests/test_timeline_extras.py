"""Línea de tiempo: línea de volumen arrastrable y altura de pistas (lógica sin Qt)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import CLIP_HEAD_H, HEADER_W, MAX_TRACK_H, MIN_TRACK_H, TimelineView  # noqa: E402
from pyedit import Project, motion  # noqa: E402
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


class VolumeKeyframeTests(unittest.TestCase):
    """La línea de volumen admite keyframes desde la propia línea de tiempo (como en los editores profesionales)."""

    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        self.c.project.clips = [TClip("a", "audio", 3, 0.0, "x.wav", 0.0, 10.0, 20.0)]
        self.v = TimelineView(self.c)
        self.v.pps = 60.0
        self.v.set_viewport(1200, 400)

    def clip(self):
        return self.c.project.clip("a")

    def x_at(self, t):
        return self.v.x_of(t)

    def test_ctrl_click_adds_a_key_and_one_undo_step(self):
        x = self.x_at(2.0)
        y = self.v.volume_line_y(self.clip(), x)
        self.v.press(x, y, ctrl=True)
        self.assertEqual(self.v.mode, "volume_key")
        self.v.release(x, y)
        self.assertEqual([round(k[0], 2) for k in motion.keys(self.clip(), "volume")], [2.0])
        self.c.undo()
        self.assertFalse(motion.is_animated(self.clip(), "volume"))

    def test_drag_a_key_changes_value_and_time_between_neighbours(self):
        for t, v in ((2.0, 1.0), (5.0, 1.0)):
            motion.add_key(self.clip(), "volume", t, v)
        x, y = self.x_at(5.0), self.v.volume_y_of(self.clip(), 1.0)
        h = self.v.hit(x, y)
        self.assertEqual((h.kind, h.key_t), ("volume", 5.0))
        self.assertEqual(self.v.cursor_for(x, y), "move")
        self.v.press(x, y)
        self.v.drag(x + 60, y + 1000)                      # 1 s a la derecha y al fondo: silencio
        self.v.release(x + 60, y + 1000)
        ks = motion.keys(self.clip(), "volume")
        self.assertEqual([(round(k[0], 2), k[1]) for k in ks], [(2.0, 1.0), (6.0, 0.0)])
        # no puede saltar por encima del keyframe anterior
        x, y = self.x_at(6.0), self.v.volume_y_of(self.clip(), 0.0)
        self.v.press(x, y)
        self.v.drag(x - 600, y)
        self.v.release(x - 600, y)
        self.assertGreater(motion.keys(self.clip(), "volume")[1][0], 2.0)

    def test_dragging_the_curve_moves_every_key_together(self):
        for t, v in ((1.0, 0.5), (4.0, 1.0)):
            motion.add_key(self.clip(), "volume", t, v)
        x = self.x_at(2.5)
        y = self.v.volume_line_y(self.clip(), x)
        self.assertEqual(self.v.hit(x, y).kind, "volume")
        self.assertIsNone(self.v.hit(x, y).key_t)
        self.v.press(x, y)
        _, cy, _, ch = self.v.clip_rect(self.clip())
        step = (ch - CLIP_HEAD_H) / 2.0 * 0.25            # +0.25 de volumen
        self.v.drag(x, y - step)
        self.v.release(x, y - step)
        self.assertEqual([round(k[1], 2) for k in motion.keys(self.clip(), "volume")], [0.75, 1.25])

    def test_ctrl_click_on_a_key_removes_it(self):
        motion.add_key(self.clip(), "volume", 3.0, 1.0)
        motion.add_key(self.clip(), "volume", 6.0, 0.5)
        x, y = self.x_at(6.0), self.v.volume_y_of(self.clip(), 0.5)
        self.v.press(x, y, ctrl=True)
        self.v.release(x, y)
        self.assertEqual([k[0] for k in motion.keys(self.clip(), "volume")], [3.0])


class TrackSolo(unittest.TestCase):
    """El solo es de las pistas de audio (escuchar una aislada); una pista de video se oculta con su ojo."""

    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        self.v = TimelineView(self.c)
        self.v.set_viewport(1200, 400)

    def test_video_tracks_have_no_solo_button(self):
        from editor.timeline_logic import track_buttons
        self.assertNotIn("solo", track_buttons("video"))
        self.assertIn("solo", track_buttons("audio"))
        bx, by, _, _ = self.v.button_rect(0, "solo")
        self.assertNotEqual(self.v.hit(bx + 3, by + 3).button, "solo")      # en la de video ahí no hay botón
        bx, by, _, _ = self.v.button_rect(3, "solo")
        self.assertEqual(self.v.hit(bx + 3, by + 3).button, "solo")         # en la de audio sí

    def test_solo_only_counts_for_audio(self):
        p = self.c.project
        self.c.toggle_track(0, "solo")
        self.assertFalse(p.tracks[0].solo)                                   # en video no hace nada
        p.tracks[0].solo = True                                              # un proyecto antiguo con solo en video
        self.assertTrue(p.track_active(1))                                   # no deja ocultas las demás
        self.c.toggle_track(3, "solo")
        self.assertTrue(p.track_active(3))
        self.assertFalse(p.track_active(4))                                  # en audio sí aísla


class ClipActionsByKind(unittest.TestCase):
    """El clic derecho sobre un clip solo ofrece lo que se le puede hacer (un texto no se estabiliza…)."""

    def test_an_action_appears_only_on_the_kinds_it_applies_to(self):
        from editor.timeline_logic import clip_action_applies
        self.assertTrue(clip_action_applies(None, {"text"}))                 # sin tipos: va en todos
        self.assertTrue(clip_action_applies("", {"audio"}))
        self.assertTrue(clip_action_applies("video", {"video"}))
        self.assertFalse(clip_action_applies("video", {"audio"}))
        self.assertFalse(clip_action_applies("video,image", {"text"}))
        self.assertTrue(clip_action_applies("video,image", {"text", "image"}))


if __name__ == "__main__":
    unittest.main()
