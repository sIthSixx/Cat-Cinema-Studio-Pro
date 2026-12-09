"""Reencuadre automático: elegir el encuadre (caras grandes, grupos, continuidad), cámara estable (sin temblores,
cortes en saltos grandes, paneo suave en los pequeños) y aplicarlo al proyecto en un solo deshacer."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.command_api import CommandAPI, run_reframe  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import motion, reframe  # noqa: E402
from pyedit.reframe import Sample  # noqa: E402

VISIBLE = 0.32                         # un 16:9 llenando un 9:16 deja ver ~un tercio del ancho


class ChooseTest(unittest.TestCase):
    def test_single_face(self):
        [x] = reframe.targets([Sample(0, [(0.25, 0.08, 0.15, 0.9)])], VISIBLE)
        self.assertAlmostEqual(x, 0.25, delta=0.02)

    def test_edge_face_stays_inside(self):
        [x] = reframe.targets([Sample(0, [(0.03, 0.05, 0.1, 0.9)])], VISIBLE)
        self.assertAlmostEqual(x, VISIBLE / 2, delta=0.01)             # no se sale del video

    def test_big_face_wins_over_small_ones(self):
        faces = [(0.8, 0.12, 0.2, 0.9), (0.15, 0.03, 0.05, 0.9), (0.2, 0.03, 0.05, 0.9)]
        [x] = reframe.targets([Sample(0, faces)], VISIBLE)
        self.assertGreater(x, 0.6)

    def test_group_keeps_most_faces(self):
        faces = [(0.30, 0.04, 0.06, 0.9), (0.36, 0.04, 0.06, 0.9), (0.42, 0.04, 0.06, 0.9), (0.85, 0.04, 0.06, 0.9)]
        [x] = reframe.targets([Sample(0, faces)], VISIBLE)
        self.assertTrue(0.3 < x < 0.45, x)

    def test_nothing_to_follow(self):
        self.assertEqual(reframe.targets([Sample(0)], VISIBLE), [None])
        self.assertEqual(reframe._fill_gaps([None, 0.3, None]), [0.3, 0.3, 0.3])


class CameraTest(unittest.TestCase):
    def test_jitter_does_not_move_the_camera(self):
        times = [i / reframe.FPS for i in range(60)]
        vals = [0.4 + (0.03 if i % 2 else -0.03) for i in range(60)]
        shots = reframe.shots(times, vals, VISIBLE)
        self.assertEqual(len(shots), 1)
        self.assertAlmostEqual(shots[0].x, 0.4, delta=0.04)

    def test_big_jump_is_a_cut_small_one_a_pan(self):
        times = [i / reframe.FPS for i in range(80)]
        vals = [0.2] * 20 + [0.8] * 30 + [0.7] * 30            # salto grande a los 5 s, pequeño a los 12.5 s
        shots = reframe.shots(times, vals, VISIBLE)
        self.assertEqual([round(s.x, 2) for s in shots], [0.2, 0.8, 0.7])
        keys = reframe.keyframes(shots, VISIBLE, 20.0)
        self.assertEqual(keys[0], (0.0, 0.2, "hold"))
        self.assertEqual(keys[1][1:], (0.8, "hold"))           # corte: de 0.2 a 0.8 sin deslizar
        self.assertAlmostEqual(keys[1][0], 5.0, delta=0.6)
        self.assertEqual([k[2] for k in keys[2:]], ["bezier", "hold"])   # paneo suave
        self.assertAlmostEqual(keys[-1][0] - keys[-2][0], reframe.EASE, delta=0.05)

    def test_pace_decides_how_soon_the_camera_reframes(self):
        times = [i / reframe.FPS for i in range(80)]
        vals = [0.3] * 40 + [0.3 + 0.2 * VISIBLE] * 40          # un desplazamiento moderado a mitad del clip
        self.assertEqual(len(reframe.shots(times, vals, VISIBLE, "calm")), 1)
        self.assertEqual(len(reframe.shots(times, vals, VISIBLE, "normal")), 1)
        self.assertEqual(len(reframe.shots(times, vals, VISIBLE, "lively")), 2)
        self.assertEqual(reframe.shots(times, vals, VISIBLE, "nada"), reframe.shots(times, vals, VISIBLE))

    def test_short_shots_are_dropped(self):
        times = [i / reframe.FPS for i in range(40)]
        vals = [0.2] * 2 + [0.7] * 38                         # el primer encuadre duraría medio segundo
        shots = reframe.shots(times, vals, VISIBLE)
        self.assertEqual(len(shots), 1)
        self.assertEqual(shots[0].start, 0.0)


class ApplyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.src = str(Path(cls.tmp.name) / "caja.mp4")
        # una caja que se mueve a la izquierda los primeros 5 s y a la derecha los 5 siguientes (sin caras: el
        # reencuadre sigue el movimiento)
        move = "overlay=x='if(lt(t,5),40,250)+12*sin(t*7)':y=60:shortest=1"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=c=black:s=320x180:r=25:d=10", "-f", "lavfi", "-i", "color=c=white:s=36x60:r=25:d=10",
                        "-filter_complex", move, "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.src], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def vertical(self):
        c = Controller()
        c.auto_sequence = True
        api = CommandAPI(c)
        api.call("insert_clip", {"path": self.src, "start": 0})
        api.call("make_vertical", {"fill": True})
        return c, api

    def test_jobs_only_for_clips_wider_than_the_frame(self):
        c, _ = self.vertical()
        [job] = c.reframe_jobs([x.id for x in c.project.clips])
        self.assertAlmostEqual(job["visible"], (1080 / 1920) * (180 / 320), delta=0.02)
        c2 = Controller()
        c2.auto_sequence = True
        CommandAPI(c2).call("insert_clip", {"path": self.src, "start": 0})
        self.assertEqual(c2.reframe_jobs([x.id for x in c2.project.clips]), [])       # horizontal: nada

    def test_apply_is_one_undo_and_stays_inside(self):
        c, api = self.vertical()
        [job] = c.reframe_jobs([x.id for x in c.project.clips])
        clip = c.project.clip(job["id"])
        keys = [(0.0, 0.0, "hold"), (5.0, 1.0, "hold")]          # pedir los bordes: debe quedarse dentro
        c.apply_reframe({clip.id: (job, keys)})
        vals = [v for _, v, _ in motion.keys(clip, "pos_x")]
        limit = (job["wide"] - 1) / 2
        self.assertAlmostEqual(vals[0], limit, places=3)
        self.assertAlmostEqual(vals[1], -limit, places=3)
        c.undo()
        self.assertFalse(motion.is_animated(c.project.clip(job["id"]), "pos_x"))

    def test_follows_the_motion(self):
        c, api = self.vertical()
        if not (reframe.np is not None and reframe.cv2 is not None):
            self.skipTest("sin numpy/OpenCV")
        reframe_available = reframe.available
        reframe.available = lambda: True                     # el detector de caras no hace falta aquí
        try:
            result = run_reframe(api, None)
        finally:
            reframe.available = reframe_available
        self.assertEqual(result["reframed"], 1)
        clip = next(x for x in c.project.clips if x.kind == "video")
        ks = motion.keys(clip, "pos_x")
        self.assertGreaterEqual(len(ks), 2)
        self.assertGreater(ks[0][1], 0.2)                    # caja a la izquierda: el clip se corre a la derecha
        self.assertLess(ks[-1][1], -0.2)                     # y luego al revés
        self.assertAlmostEqual(ks[-1][0], 5.0, delta=1.2)


if __name__ == "__main__":
    unittest.main()
