"""Seguimientos guardados en el video y textos vinculados a ellos: el texto se mueve con el objeto (la mano, una
cara…), en la vista previa y en el render."""
import unittest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan este archivo
    raise unittest.SkipTest("PySide6 no está instalado")

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from editor import controls_logic  # noqa: E402
from editor.command_api import CommandAPI  # noqa: E402
from editor.controller import Controller  # noqa: E402
from editor.track_overlay import (TrackOverlay, pack_samples, project_tracks, store_track,  # noqa: E402
                                  unpack_samples)
from pyedit import motion, tracking  # noqa: E402
from pyedit.project import Project, TClip, render_project  # noqa: E402
from test_effects import FAST_V, make_color, rgb_frame  # noqa: E402

app = QApplication.instance() or QApplication([])


class TextMotion(unittest.TestCase):
    def test_text_has_position_and_scale_rows(self):
        t = TClip(id="t", kind="text", track=1, start=0.0, src_out=2.0, text="Hola")
        self.assertEqual([r.key for r, _c in controls_logic.rows_for(t)], ["pos", "scale", "opacity"])
        self.assertEqual(motion.props_for("text"), ["pos_x", "pos_y", "scale", "opacity"])

    def test_render_moves_the_text_with_its_keyframes(self):
        with tempfile.TemporaryDirectory() as d:
            bg = os.path.join(d, "negro.mp4")
            make_color(bg, "black", w=320, h=180, seconds=2.0)
            p = Project(width=320, height=180)
            p.clips.append(TClip(id="bg", kind="video", track=0, start=0.0, path=bg, src_out=2.0, src_len=2.0))
            t = TClip(id="tx", kind="text", track=1, start=0.0, src_out=2.0, text="O", size=40, color="red",
                      box=False)
            motion.add_key(t, "pos_x", 0.0, -0.3, "linear")
            motion.add_key(t, "pos_x", 2.0, 0.3, "linear")
            p.clips.append(t)
            out = os.path.join(d, "out.mp4")
            render_project(p, out, video_args=FAST_V)
            xs = []
            for when in (0.1, 1.9):
                f = rgb_frame(out, when)
                red = (f[..., 0] > 150) & (f[..., 1] < 90)
                xs.append(float(np.nonzero(red)[1].mean()))
            self.assertAlmostEqual(xs[0], 160 - 0.3 * 320 + 0.6 * 320 * 0.1 / 2.0, delta=10)
            self.assertGreater(xs[1] - xs[0], 150)                      # cruzó casi todo el cuadro


class SavedTracking(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.video = os.path.join(self.tmp.name, "mano.mp4")
        make_color(self.video, "gray", w=320, h=180, seconds=2.0)
        self.c = Controller()
        self.c.auto_sequence = True
        api = CommandAPI(self.c)
        api.call("insert_clip", {"path": self.video, "start": 0})
        self.vid = next(x for x in self.c.project.clips if x.kind == "video")
        for track, name in ((1, "Hola"), (2, "Mundo")):                 # dos textos, cada uno en su pista
            api.call("add_text", {"text": name, "start": 0.4, "duration": 1.0, "track": track})
        self.texts = [x for x in self.c.project.clips if x.kind == "text"]
        self.overlay = TrackOverlay(self.c, QWidget())
        # el objeto se mueve 0.2 del ancho a la derecha en 50 fotogramas (25 fps)
        self.samples = {f: tracking.Sample(0.3 + f * 0.004, 0.5, 1.0) for f in range(50)}

    def tearDown(self):
        self.tmp.cleanup()

    def test_pack_round_trip(self):
        import json
        raw = {np.int64(f): tracking.Sample(np.float32(s.cx), np.float32(s.cy), np.float32(s.scale))
               for f, s in self.samples.items()}                         # como llegan del seguimiento real
        json.dumps(pack_samples(raw))                                     # el proyecto se guarda en JSON
        back = unpack_samples(pack_samples(self.samples))
        self.assertEqual(sorted(back), sorted(self.samples))
        self.assertAlmostEqual(back[49].cx, self.samples[49].cx, places=5)

    def test_tracking_is_saved_with_the_project(self):
        self.c.edit_motion(lambda p: store_track(p, p.clip(self.vid.id), self.samples, 25.0, 10))
        data = self.c.project.to_dict()
        again = Project.from_dict(data)
        [(clip, entry)] = project_tracks(again)
        self.assertEqual(clip.id, self.vid.id)
        self.assertEqual(entry["name"], "Seguimiento 1")
        self.assertEqual(entry["ref"], 10)

    def test_several_texts_follow_the_same_tracking(self):
        self.c.edit_motion(lambda p: store_track(p, p.clip(self.vid.id), self.samples, 25.0, 10))
        [(clip, entry)] = project_tracks(self.c.project)
        steps = len(self.c.history_labels()) if hasattr(self.c, "history_labels") else None
        linked, skipped = self.overlay.link([t.id for t in self.texts] + [self.vid.id], clip.id, entry["id"])
        self.assertEqual((linked, skipped), (2, 0))                     # el propio video no se vincula a sí mismo
        for t in self.texts:
            t = self.c.project.clip(t.id)
            self.assertTrue(motion.is_animated(t, "pos_x"))
            # el texto empieza en 0.4 s (fotograma 10 = donde se marcó): ahí no se ha movido; 1 s después, +0.1
            self.assertAlmostEqual(motion.value_at(t, "pos_x", 0.0), 0.0, places=3)
            self.assertAlmostEqual(motion.value_at(t, "pos_x", 1.0), 25 * 0.004, delta=0.005)
        if steps is not None:
            self.assertEqual(len(self.c.history_labels()), steps + 1)  # un solo paso de deshacer
        self.c.undo()
        self.assertFalse(any(motion.is_animated(self.c.project.clip(t.id), "pos_x") for t in self.texts))

    def test_text_outside_the_video_is_skipped(self):
        self.c.edit_motion(lambda p: store_track(p, p.clip(self.vid.id), self.samples, 25.0, 10))
        [(clip, entry)] = project_tracks(self.c.project)
        CommandAPI(self.c).call("add_text", {"text": "Lejos", "start": 30, "duration": 1.0})
        far_id = next(x.id for x in self.c.project.clips if x.kind == "text" and x.text == "Lejos")
        self.assertEqual(self.overlay.link([far_id], clip.id, entry["id"]), (0, 1))


if __name__ == "__main__":
    unittest.main()
