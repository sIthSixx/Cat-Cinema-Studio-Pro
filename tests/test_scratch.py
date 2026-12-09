"""Scratching Cat (rotoscopia con seguimiento) y la clave de croma refinada: motor y render real con FFmpeg."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from pyedit import Project, render_project, scratch  # noqa: E402
from pyedit.project import TClip  # noqa: E402

from tests.test_effects import FAST_V, make_color, rgb_frame  # noqa: E402

W, H = 320, 180


def moving_object_video(path, n=30, w=320, h=180):
    """Fondo con textura y una elipse roja que se mueve; devuelve las máscaras reales."""
    import cv2
    rng = np.random.default_rng(3)
    bg = cv2.GaussianBlur((rng.random((h, w, 3)) * 255).astype(np.uint8), (0, 0), 4)
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
                             "-r", "25", "-i", "-", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", path],
                            stdin=subprocess.PIPE)
    truth = []
    for i in range(n):
        f = bg.copy()
        cx, cy = 80 + i * 4, 90 + int(20 * np.sin(i / 6))
        cv2.ellipse(f, (cx, cy), (32, 42), i * 3, 0, 360, (40, 40, 210), -1)
        m = np.zeros((h, w), np.uint8)
        cv2.ellipse(m, (cx, cy), (32, 42), i * 3, 0, 360, 255, -1)
        truth.append(m)
        proc.stdin.write(f.tobytes())
    proc.stdin.close()
    proc.wait()
    return truth


def write_video(path, frames, w=320, h=180):
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
                             "-r", "25", "-i", "-", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", path],
                            stdin=subprocess.PIPE)
    for f in frames:
        proc.stdin.write(f.tobytes())
    proc.stdin.close()
    proc.wait()


class ScratchCoverage(unittest.TestCase):
    """Cuánto del clip tiene máscara: si se analizó solo un trozo, el programa lo dice (el resto se ve entero)."""

    def test_clip_range_is_what_analyze_uses(self):
        fps = 30000 / 1001
        self.assertEqual(scratch.clip_range(0.622, 4.82, fps), (18, 144))      # el clip de la prueba real
        self.assertEqual(scratch.clip_range(0.0, 1.0, 25.0), (0, 24))
        self.assertEqual(scratch.clip_range(2.0, 2.0, 25.0), (50, 50))         # nunca al revés

    def test_coverage_counts_only_frames_of_the_clip(self):
        job = scratch.Job("x.mp4", 25.0, 320, 180, done=list(range(128, 150)))
        self.assertEqual(scratch.coverage(job, 18, 144), 17)                    # hacia delante desde 128: 17 de 127
        self.assertEqual(scratch.coverage(job, 128, 149), 22)
        self.assertEqual(scratch.coverage(job, 0, 10), 0)


@unittest.skipUnless(scratch.available(), "sin OpenCV")
class ScratchChoices(unittest.TestCase):
    """Lo que se recorta lo decide quien pinta: varios objetos a la vez, nada que no se pinte, y manos por delante."""

    @classmethod
    def setUpClass(cls):
        import cv2
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name
        rng = np.random.default_rng(5)
        bg = cv2.GaussianBlur((rng.random((H, W, 3)) * 255).astype(np.uint8), (0, 0), 4)
        frames, cls.a, cls.b, cls.c = [], [], [], []
        for i in range(24):
            f = bg.copy()
            ma, mb, mc = (np.zeros((H, W), np.uint8) for _ in range(3))
            for img, col in ((f, None), (ma, 255)):
                cv2.ellipse(img, (60 + i * 3, 70), (26, 34), 0, 0, 360, col or (40, 40, 210), -1)
            for img, col in ((f, None), (mb, 255)):
                cv2.rectangle(img, (150, 30 + i * 2), (200, 80 + i * 2), col or (40, 190, 40), -1)
            for img, col in ((f, None), (mc, 255)):
                cv2.circle(img, (270, 130), 24, col or (200, 160, 30), -1)
            frames.append(f)
            cls.a.append(ma > 0)
            cls.b.append(mb > 0)
            cls.c.append(mc > 0)
        cls.video = os.path.join(cls.dir, "tres.mp4")
        write_video(cls.video, frames)
        # una «mano» (barra azul) pasa por delante de un objeto rojo quieto
        frames, cls.obj, cls.hand = [], [], []
        for i in range(24):
            f = bg.copy()
            mo, mh = np.zeros((H, W), np.uint8), np.zeros((H, W), np.uint8)
            cv2.ellipse(f, (160, 90), (40, 55), 0, 0, 360, (60, 70, 200), -1)
            cv2.ellipse(mo, (160, 90), (40, 55), 0, 0, 360, 255, -1)
            if i >= 6:
                x = 60 + (i - 6) * 12
                cv2.rectangle(f, (x, 70), (x + 40, 110), (230, 170, 60), -1)
                cv2.rectangle(mh, (x, 70), (x + 40, 110), 255, -1)
            frames.append(f)
            cls.hand.append(mh > 0)
            cls.obj.append((mo > 0) & ~(mh > 0))
        cls.occl = os.path.join(cls.dir, "mano.mp4")
        write_video(cls.occl, frames)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def masks(self, video, strokes, name, last=23):
        import cv2
        folder = os.path.join(self.dir, name)
        job = scratch.new_job(video, "fast")
        job.strokes = strokes
        scratch.analyze(folder, job, 0, 0, last, "forward")
        return [cv2.resize(scratch.mask_at(folder, i), (W, H)) > 127 for i in range(last + 1)]

    @staticmethod
    def iou(m, t):
        return (m & t).sum() / max(1, (m | t).sum())

    def test_several_objects_and_only_the_painted_ones(self):
        out = self.masks(self.video, [scratch.Stroke(0, "add", [(60 / W, 70 / H)], radius=0.03),
                                      scratch.Stroke(0, "add", [(175 / W, 55 / H)], radius=0.03)], "dos")
        for i in (0, 12, 23):
            self.assertGreater(self.iou(out[i], self.a[i] | self.b[i]), 0.85, i)
            self.assertLess((out[i] & self.c[i]).sum() / self.c[i].sum(), 0.02, i)    # el que no se pintó, fuera

    def test_subtract_stroke_removes_one_object(self):
        # «quitar» manda sobre «añadir»: se pintan los dos objetos y luego se tacha uno
        out = self.masks(self.video, [scratch.Stroke(0, "add", [(60 / W, 70 / H)], radius=0.03),
                                      scratch.Stroke(0, "add", [(175 / W, 55 / H)], radius=0.03),
                                      scratch.Stroke(0, "sub", [(160 / W, 55 / H), (190 / W, 55 / H)], radius=0.05)],
                         "resta")
        for i in (0, 23):
            self.assertLess((out[i] & self.b[i]).sum() / self.b[i].sum(), 0.05, i)
            self.assertGreater((out[i] & self.a[i]).sum() / self.a[i].sum(), 0.85, i)

    def test_hand_in_front_is_not_glued_to_the_mask(self):
        # el trazo va justo donde luego pasa la mano: no debe irse pegado a ella
        out = self.masks(self.occl, [scratch.Stroke(0, "add", [(150 / W, 90 / H), (170 / W, 90 / H)], radius=0.03)],
                         "mano")
        for i in range(8, 24, 3):
            self.assertLess((out[i] & self.hand[i]).sum() / self.hand[i].sum(), 0.08, i)
            self.assertGreater(self.iou(out[i], self.obj[i]), 0.85, i)


@unittest.skipUnless(scratch.available(), "sin OpenCV")
class ScratchEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name
        cls.video = os.path.join(cls.dir, "obj.mp4")
        cls.truth = moving_object_video(cls.video)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def iou(self, folder, i):
        import cv2
        m = cv2.resize(scratch.mask_at(folder, i), (W, H)) > 127
        t = self.truth[i] > 127
        return (m & t).sum() / max(1, (m | t).sum())

    def test_follows_moving_object_forward(self):
        job = scratch.new_job(self.video)
        job.strokes = [scratch.Stroke(0, "add", [(75 / W, 80 / H), (85 / W, 100 / H)])]
        folder = os.path.join(self.dir, "fw")
        self.assertEqual(scratch.analyze(folder, job, 0, 0, 29, "forward"), 30)
        self.assertGreater(min(self.iou(folder, i) for i in range(30)), 0.85)
        again = scratch.Job.load(folder)                                 # el estado queda guardado
        self.assertEqual(again.done, list(range(30)))
        self.assertEqual(again.strokes[0].kind, "add")

    def test_backward_from_the_middle(self):
        job = scratch.new_job(self.video)
        cx = (80 + 15 * 4) / W
        job.strokes = [scratch.Stroke(15, "add", [(cx, 0.5)])]
        folder = os.path.join(self.dir, "both")
        scratch.analyze(folder, job, 15, 0, 29, "both")
        self.assertEqual(job.done, list(range(30)))
        self.assertGreater(self.iou(folder, 0), 0.8)
        self.assertGreater(self.iou(folder, 29), 0.8)

    def test_both_directions_in_parallel_give_the_same_masks(self):
        """Con dos o más hilos de análisis los dos sentidos van a la vez; el resultado es el mismo que uno tras otro."""
        import numpy as np
        from pyedit import budget
        cx = (80 + 15 * 4) / W
        out = {}
        try:
            for name, ram, cores in (("seguido", 4096, 4), ("paralelo", 16384, 16)):
                budget.reset(budget.classify(ram, cores))
                job = scratch.new_job(self.video)
                job.strokes = [scratch.Stroke(15, "add", [(cx, 0.5)])]
                folder = os.path.join(self.dir, "par_" + name)
                self.assertEqual(scratch.analyze(folder, job, 15, 0, 29, "both"), 31)   # 16 + 16, el 15 en los dos
                self.assertEqual(job.done, list(range(30)))
                out[name] = [scratch.mask_at(folder, i) for i in range(30)]
            for a, b in zip(out["seguido"], out["paralelo"]):
                self.assertTrue(np.array_equal(a, b))
            # cancelar en paralelo detiene los dos sentidos
            job = scratch.new_job(self.video)
            job.strokes = [scratch.Stroke(15, "add", [(cx, 0.5)])]
            n = scratch.analyze(os.path.join(self.dir, "par_cancel"), job, 15, 0, 29, "both",
                                progress=lambda done, total: done < 6)
            self.assertLessEqual(n, 8)
        finally:
            budget.reset()

    def test_needs_an_add_stroke(self):
        job = scratch.new_job(self.video)
        job.strokes = [scratch.Stroke(0, "sub", [(0.1, 0.1)])]
        with self.assertRaises(Exception):
            scratch.analyze(os.path.join(self.dir, "none"), job, 0, 0, 5)

    def test_cancel_keeps_what_is_done(self):
        job = scratch.new_job(self.video)
        job.strokes = [scratch.Stroke(0, "add", [(80 / W, 90 / H)])]
        folder = os.path.join(self.dir, "cancel")
        n = scratch.analyze(folder, job, 0, 0, 29, progress=lambda done, total: done < 5)
        self.assertEqual(n, 5)
        self.assertEqual(scratch.Job.load(folder).done, list(range(5)))


@unittest.skipUnless(scratch.available(), "sin OpenCV")
class ScratchRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name
        cls.red = os.path.join(cls.dir, "red.mp4")
        cls.green = os.path.join(cls.dir, "green.mp4")
        make_color(cls.red, "red")
        make_color(cls.green, "0x00ff00", box=(60, 30, 40, 30))        # verde con un cuadro blanco al centro
        job = scratch.new_job(cls.green)
        job.strokes = [scratch.Stroke(0, "add", [(0.5, 0.5)], radius=0.03)]
        cls.folder = os.path.join(cls.dir, "work")
        scratch.analyze(cls.folder, job, 0, 0, 24, "forward")
        cls.matte, cls.origin = scratch.assemble(cls.folder, job)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def clip(self, path, track=0, **kw):
        base = dict(id=f"c{track}", kind="video", track=track, start=0.0, path=path, src_in=0.0, src_out=1.0, src_len=1.0)
        base.update(kw)
        return TClip(**base)

    def render(self, name, **params):
        p = Project(width=W, height=H)
        p.clips.append(self.clip(self.red, 0, id="bg"))
        p.clips.append(self.clip(self.green, 1, id="fg", src_in=0.2, src_out=1.0))
        eid = p.fx_edit("fg", "add", type="scratching_cat")
        for k, v in dict(matte=self.matte, origin=str(self.origin), feather=0.0, **params).items():
            p.fx_edit("fg", "set", fx_id=eid, key=k, value=v)
        out = os.path.join(self.dir, name + ".mp4")
        render_project(p, out, video_args=FAST_V)
        return rgb_frame(out, 0.3)

    def test_only_the_subject_stays(self):
        f = self.render("keep")
        self.assertGreater(f[H // 2, W // 2].min(), 200)               # el cuadro blanco se queda
        self.assertGreater(f[8, 8][0], 200)                             # el verde de alrededor se fue: rojo de abajo
        self.assertLess(f[8, 8][1], 80)

    def test_invert_removes_the_subject(self):
        f = self.render("inv", invert=True)
        self.assertGreater(f[H // 2, W // 2][0], 200)
        self.assertLess(f[H // 2, W // 2][1], 80)
        self.assertGreater(f[8, 8][1], 200)

    def test_view_matte_is_black_and_white(self):
        f = self.render("view", view="matte")
        self.assertGreater(f[H // 2, W // 2].min(), 200)
        self.assertLess(f[8, 8].max(), 40)

    def test_text_between_the_clip_and_its_copy_goes_behind_the_subject(self):
        # El montaje de siempre: el clip abajo (fondo), un texto en medio y la copia con Scratching Cat arriba.
        p = Project(width=W, height=H)
        p.clips.append(self.clip(self.green, 0, id="bg", src_in=0.2, src_out=1.0))
        p.clips.append(TClip(id="tx", kind="text", track=1, start=0.0, src_out=0.8, text="MMMMMMMM", size=120,
                             color="red", box=True))
        p.clips.append(self.clip(self.green, 2, id="fg", src_in=0.2, src_out=1.0))
        eid = p.fx_edit("fg", "add", type="scratching_cat")
        for k, v in dict(matte=self.matte, origin=str(self.origin), feather=0.0).items():
            p.fx_edit("fg", "set", fx_id=eid, key=k, value=v)
        alone = Project(width=W, height=H)                              # sin la copia, el texto tapa el centro
        alone.clips = [c for c in p.clips if c.id != "fg"]
        out = os.path.join(self.dir, "alone.mp4")
        render_project(alone, out, video_args=FAST_V)
        g = rgb_frame(out, 0.3).astype(int)
        self.assertLess(g[H // 2, W // 2].max(), 200)                   # (letra o caja del texto encima del blanco)
        out = os.path.join(self.dir, "behind.mp4")
        render_project(p, out, video_args=FAST_V)
        f = rgb_frame(out, 0.3).astype(int)
        red = (f[..., 0] > 180) & (f[..., 1] < 90) & (f[..., 2] < 90)
        self.assertGreater(int(red.sum()), 50)                          # el texto se ve sobre el fondo...
        self.assertGreater(f[H // 2, W // 2].min(), 200)                # ...pero el sujeto queda delante

    def test_missing_matte_changes_nothing(self):
        p = Project(width=W, height=H)
        p.clips.append(self.clip(self.green, 0, id="fg"))
        p.fx_edit("fg", "add", type="scratching_cat")
        out = os.path.join(self.dir, "nomatte.mp4")
        render_project(p, out, video_args=FAST_V)
        self.assertGreater(rgb_frame(out)[8, 8][1], 200)


class KeyerRefine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name
        cls.green = os.path.join(cls.dir, "green.mp4")
        make_color(cls.green, "0x00ff00", box=(60, 30, 40, 30))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_keyer_shows_its_matte_and_can_choke(self):
        p = Project(width=W, height=H)
        p.clips.append(TClip(id="fg", kind="video", track=0, start=0.0, path=self.green, src_in=0.0, src_out=1.0,
                             src_len=1.0))
        eid = p.fx_edit("fg", "add", type="chroma_key")
        p.fx_edit("fg", "set", fx_id=eid, key="color", value="#00ff00")
        p.fx_edit("fg", "set", fx_id=eid, key="view", value="matte")
        p.fx_edit("fg", "set", fx_id=eid, key="choke", value=-4)
        out = os.path.join(self.dir, "matte.mp4")
        render_project(p, out, video_args=FAST_V)
        f = rgb_frame(out)
        self.assertGreater(f[H // 2, W // 2].min(), 200)                # el cuadro (no verde) es blanco en la máscara
        self.assertLess(f[8, 8].max(), 40)                              # el verde quitado es negro


if __name__ == "__main__":
    unittest.main()
