"""Arrastre desde el monitor de origen: carga útil, modos, agarre y la inserción de solo video / solo audio / ambos."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import drag_logic as dl  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import EditorError  # noqa: E402


class Payload(unittest.TestCase):
    def test_round_trip(self):
        p = dl.DragPayload("/tmp/a b/ñ.mp4", "audio", 1.5, 4.0)
        q = dl.DragPayload.from_bytes(p.to_bytes())
        self.assertEqual(q, p)
        self.assertEqual(q.label, "Solo audio")

    def test_open_ended_and_defaults(self):
        q = dl.DragPayload.from_bytes(b'{"path": "x.mp4"}')
        self.assertEqual((q.mode, q.src_in, q.src_out), ("both", 0.0, None))

    def test_garbage_is_rejected_never_raises(self):
        bad = [b"", b"no json", b"[]", b'{"path": ""}', b'{"path": 3}', b'{"path": "x", "mode": "otro"}',
               b'{"path": "x", "in": 5, "out": 2}', b'{"path": "x", "in": "a"}', None]
        for data in bad:
            self.assertIsNone(dl.DragPayload.from_bytes(data), data)

    def test_negative_in_is_clamped(self):
        self.assertEqual(dl.DragPayload.from_bytes(b'{"path": "x", "in": -3, "out": 2}').src_in, 0.0)


class Modes(unittest.TestCase):
    def test_available_modes(self):
        self.assertEqual(dl.available_modes(True, True), {"video": True, "audio": True, "both": True})
        self.assertEqual(dl.available_modes(True, False), {"video": True, "audio": False, "both": False})
        self.assertEqual(dl.available_modes(False, True), {"video": False, "audio": True, "both": False})
        self.assertEqual(dl.available_modes(False, False, is_image=True), {"video": True, "audio": False, "both": False})

    def test_drop_components(self):
        self.assertEqual(dl.drop_components("both", True, True), ["video", "audio"])
        self.assertEqual(dl.drop_components("video", True, True), ["video"])
        self.assertEqual(dl.drop_components("audio", True, True), ["audio"])
        self.assertEqual(dl.drop_components("audio", True, False), [])
        self.assertEqual(dl.drop_components("both", True, False), ["video"])


class Grab(unittest.TestCase):
    def test_hold_then_move_starts_drag(self):
        g = dl.GrabDetector()
        g.press(10, 10, 0)
        self.assertFalse(g.move(40, 10, 100))                     # se movió pero aún no se mantuvo el clic
        self.assertTrue(g.tick(400))
        self.assertTrue(g.armed)
        self.assertFalse(g.move(12, 11, 450))                     # armado pero casi no se movió
        self.assertTrue(g.move(30, 10, 500))
        self.assertFalse(g.armed)                                 # se reinicia tras empezar el arrastre

    def test_short_click_is_a_click(self):
        g = dl.GrabDetector()
        g.press(0, 0, 0)
        self.assertTrue(g.release())

    def test_release_after_arming_is_not_a_click(self):
        g = dl.GrabDetector()
        g.press(0, 0, 0)
        g.tick(500)
        self.assertFalse(g.release())

    def test_move_without_press_does_nothing(self):
        self.assertFalse(dl.GrabDetector().move(100, 100, 1000))

    def test_tick_arms_only_once(self):
        g = dl.GrabDetector()
        g.press(0, 0, 0)
        self.assertTrue(g.tick(350))
        self.assertFalse(g.tick(900))


class InsertParts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.av = str(d / "av.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=25",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", cls.av], check=True)
        cls.v_only = str(d / "v.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=25", "-t", "2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.v_only], check=True)
        cls.img = str(d / "i.png")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x64", "-frames:v",
                        "1", cls.img], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ctl(self):
        c = Controller()
        c.auto_sequence = True
        return c

    def kinds(self, c, ids):
        return sorted(c.project.clip(i).kind for i in ids)

    def test_both_is_linked_and_in_sync(self):
        c = self.ctl()
        ids = c.insert_media(self.av, 0, 2.0, 1.0, 3.0)
        self.assertEqual(self.kinds(c, ids), ["audio", "video"])
        v, a = (c.project.clip(i) for i in ids)
        self.assertEqual((v.start, v.src_in, v.src_out), (a.start, a.src_in, a.src_out))
        self.assertTrue(v.link and v.link == a.link)

    def test_video_only(self):
        c = self.ctl()
        ids = c.insert_media(self.av, 0, 0.0, parts="video")
        self.assertEqual(self.kinds(c, ids), ["video"])
        self.assertEqual(c.project.clip(ids[0]).link, "")
        self.assertFalse([x for x in c.project.clips if x.kind == "audio"])

    def test_audio_only_then_video_later_stays_in_sync(self):
        c = self.ctl()
        a = c.insert_media(self.av, 0, 5.0, 1.0, 3.0, parts="audio")
        v = c.insert_media(self.av, 0, 5.0, 1.0, 3.0, parts="video")
        ca, cv = c.project.clip(a[0]), c.project.clip(v[0])
        self.assertEqual(ca.kind, "audio")
        self.assertEqual(ca.track in c.project.track_indices("audio"), True)
        self.assertEqual((ca.start, ca.src_in, ca.src_out), (cv.start, cv.src_in, cv.src_out))

    def test_missing_component_is_a_clear_error(self):
        c = self.ctl()
        with self.assertRaises(EditorError) as ctx:
            c.insert_media(self.v_only, 0, 0.0, parts="audio")
        self.assertIn("no tiene audio", str(ctx.exception))
        with self.assertRaises(EditorError):
            c.insert_media(self.img, 0, 0.0, parts="audio")
        with self.assertRaises(EditorError):
            c.insert_media(self.av, 0, 0.0, parts="otra")
        self.assertEqual(len(c.project.clips), 0)                   # el error no deja clips a medias

    def test_both_on_video_only_media_just_places_video(self):
        c = self.ctl()
        ids = c.insert_media(self.v_only, 0, 0.0)
        self.assertEqual(self.kinds(c, ids), ["video"])

    def test_undo_removes_whole_drop(self):
        c = self.ctl()
        c.insert_media(self.av, 0, 0.0, parts="both")
        c.undo()
        self.assertEqual(len(c.project.clips), 0)


if __name__ == "__main__":
    unittest.main()
