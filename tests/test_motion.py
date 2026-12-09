"""Controles del clip (pyedit.motion + pyedit.layer): keyframes, curvas, edición y render real con FFmpeg."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from pyedit import Project, motion, probe, render_project  # noqa: E402
from pyedit.project import TClip, build_render_command  # noqa: E402

FAST_V = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p"]


def clip(**kw) -> TClip:
    base = dict(id="a", kind="video", track=0, start=0.0, path="x.mp4", src_in=0.0, src_out=10.0, src_len=10.0)
    base.update(kw)
    return TClip(**base)


def ff_eval(expr: str, var: str, t: float) -> float:
    """Evalúa una expresión de FFmpeg (el subconjunto que generamos) en Python."""
    py = expr.replace("if(", "_if(").replace("lt(", "_lt(").replace("min(", "min(").replace("max(", "max(")
    return float(eval(py, {"_if": lambda c, a, b: a if c else b, "_lt": lambda a, b: 1 if a < b else 0,
                           "min": min, "max": max, var: t}))


class Curves(unittest.TestCase):
    def test_defaults_and_static(self):
        c = clip()
        self.assertTrue(motion.is_default_motion(c))
        self.assertEqual(motion.value_at(c, "scale", 3.0), 100.0)
        motion.set_value(c, "scale", 150, 0)
        self.assertEqual(motion.value_at(c, "scale", 3.0), 150.0)
        self.assertFalse(motion.is_default_motion(c))
        motion.reset_prop(c, "scale")
        self.assertTrue(motion.is_default_motion(c))

    def test_opacity_and_volume_use_clip_fields(self):
        c = clip(opacity=0.4)
        self.assertEqual(motion.value_at(c, "opacity", 1), 0.4)
        motion.toggle_animation(c, "opacity", True, 0.0)
        motion.set_value(c, "opacity", 1.0, 2.0)
        self.assertAlmostEqual(motion.value_at(c, "opacity", 1.0), 0.7)
        motion.toggle_animation(c, "opacity", False, 1.0)         # apagar deja el valor actual y borra keyframes
        self.assertFalse(motion.is_animated(c, "opacity"))
        self.assertAlmostEqual(c.opacity, 0.7)

    def test_stopwatch_semantics(self):
        c = clip()
        motion.set_value(c, "rotation", 30, 0)
        motion.toggle_animation(c, "rotation", True, 1.0)
        self.assertEqual(motion.keys(c, "rotation"), [(1.0, 30.0, "linear")])
        self.assertTrue(motion.set_value(c, "rotation", 90, 3.0))   # animada: crea keyframe
        self.assertEqual(len(motion.keys(c, "rotation")), 2)
        self.assertAlmostEqual(motion.value_at(c, "rotation", 2.0), 60.0)
        motion.toggle_animation(c, "rotation", False, 2.0)
        self.assertEqual(motion.keys(c, "rotation"), [])
        self.assertEqual(motion.value_at(c, "rotation", 9), 60.0)

    def test_interpolations(self):
        for interp, mid in (("linear", 0.5), ("bezier", 0.5), ("auto_bezier", 0.5), ("hold", 0.0)):
            c = clip()
            motion.add_key(c, "pos_x", 0.0, 0.0, interp)
            motion.add_key(c, "pos_x", 2.0, 1.0, interp)
            self.assertAlmostEqual(_v(c, 1.0), mid, places=3, msg=interp)
        c = clip()
        motion.add_key(c, "pos_x", 0.0, 0.0, "ease_in")
        motion.add_key(c, "pos_x", 2.0, 1.0, "ease_in")
        self.assertGreater(_v(c, 1.0), 0.5)                          # frena al llegar: ya va más de la mitad
        c = clip()
        motion.add_key(c, "pos_x", 0.0, 0.0, "ease_out")
        motion.add_key(c, "pos_x", 2.0, 1.0, "ease_out")
        self.assertLess(_v(c, 1.0), 0.5)

    def test_values_clamped_and_outside_range(self):
        c = clip()
        motion.add_key(c, "scale", 0, 50)
        motion.add_key(c, "scale", 1, 5000)
        self.assertEqual(motion.keys(c, "scale")[1][1], 1000.0)
        self.assertEqual(motion.value_at(c, "scale", -5), 50.0)
        self.assertEqual(motion.value_at(c, "scale", 99), 1000.0)
        with self.assertRaises(ValueError):
            motion.add_key(c, "scale", 2, 10, "magia")

    def test_auto_bezier_monotone_no_overshoot(self):
        c = clip()
        for t, v in ((0, 0), (1, 10), (2, 10.5), (3, 30)):
            motion.add_key(c, "pos_x", t, v, "auto_bezier")
        vals = [_v(c, i / 20) for i in range(61)]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(vals, vals[1:])))        # monótona
        self.assertTrue(min(vals) >= 0 and max(vals) <= 30 + 1e-9)

    def test_replace_move_remove_navigate(self):
        c = clip()
        motion.add_key(c, "pos_x", 1.0, 0.1)
        motion.add_key(c, "pos_x", 3.0, 0.3)
        motion.add_key(c, "pos_x", 1.00001, 0.5)                     # misma posición: reemplaza
        self.assertEqual(len(motion.keys(c, "pos_x")), 2)
        self.assertAlmostEqual(motion.keys(c, "pos_x")[0][1], 0.5)
        self.assertEqual(motion.neighbor_key(c, "pos_x", 2.0, -1), 1.0)
        self.assertEqual(motion.neighbor_key(c, "pos_x", 2.0, +1), 3.0)
        self.assertIsNone(motion.neighbor_key(c, "pos_x", 3.0, +1))
        motion.move_key(c, "pos_x", 1.0, 3.0, 0.9)                   # soltar sobre otro lo reemplaza
        self.assertEqual(motion.keys(c, "pos_x"), [(3.0, 0.9, "linear")])
        motion.remove_key(c, "pos_x", 3.0)                           # el último: queda estático con ese valor
        self.assertFalse(motion.is_animated(c, "pos_x"))
        self.assertAlmostEqual(motion.value_at(c, "pos_x", 5), 0.9)

    def test_new_key_inherits_interpolation(self):
        c = clip()
        motion.add_key(c, "scale", 0, 100, "bezier")
        motion.add_key(c, "scale", 1, 200)
        self.assertEqual(motion.keys(c, "scale")[1][2], "bezier")

    def test_expression_matches_python(self):
        rng = np.random.default_rng(3)
        for interp in motion.INTERPS:
            c = clip()
            for t in (0.0, 0.7, 1.3, 2.9, 4.0):
                motion.add_key(c, "pos_x", t, float(rng.uniform(-1, 1)), interp)
            expr = motion.to_expr(c, "pos_x", "t", 4.0)
            for t in np.linspace(-0.5, 4.5, 41):
                self.assertAlmostEqual(ff_eval(expr, "t", float(t)), motion.value_at(c, "pos_x", float(t)), places=4,
                                       msg=f"{interp} t={t}")
        c = clip()
        motion.add_key(c, "scale", 0, 50)
        motion.add_key(c, "scale", 2, 150)
        expr = motion.to_expr(c, "scale", "t", 2.0, 0.01)
        self.assertAlmostEqual(ff_eval(expr, "t", 1.0), 1.0)

    def test_expression_prunes_unreachable_segments(self):
        c = clip()
        for t in range(0, 20):
            motion.add_key(c, "pos_x", float(t), t / 20)
        short = motion.to_expr(c, "pos_x", "t", 2.0)
        full = motion.to_expr(c, "pos_x", "t", 20.0)
        self.assertLess(len(short), len(full) / 3)
        for t in (0.0, 1.0, 1.9):
            self.assertAlmostEqual(ff_eval(short, "t", t), motion.value_at(c, "pos_x", t), places=5)


def _v(c, t):
    return motion.value_at(c, "pos_x", t)


class EditingKeepsCurves(unittest.TestCase):
    def project(self):
        p = Project()
        c = clip()
        p.clips.append(c)
        p.motion_edit("a", "animate", "scale", 0, True)
        p.motion_edit("a", "set", "scale", 4, 300)
        return p, c

    def test_split_keeps_same_curve_in_both_fragments(self):
        p, left = self.project()
        before = [motion.value_at(left, "scale", t) for t in (0.5, 1.5, 3.0)]
        rights = p.split(2.0)
        right = p.clip(rights[0])
        self.assertIsNot(right.motion, left.motion)                    # copias independientes
        self.assertAlmostEqual(motion.value_at(left, "scale", 0.5), before[0])
        self.assertAlmostEqual(motion.value_at(left, "scale", 1.5), before[1])
        self.assertAlmostEqual(motion.value_at(right, "scale", 3.0 - 2.0), before[2])    # t local desplazado
        p.motion_edit(right.id, "set", "scale", 0.5, 123)               # editar una parte no toca la otra
        self.assertAlmostEqual(motion.value_at(left, "scale", 1.5), before[1])

    def test_trim_left_edge_keeps_keyframes_on_the_media(self):
        p, c = self.project()
        at = motion.value_at(c, "scale", 3.0)
        p.trim("a", "start", 1.0)                                       # el clip ahora empieza 1 s más tarde
        self.assertAlmostEqual(motion.value_at(c, "scale", 3.0 - 1.0), at)
        p.trim("a", "start", -1.0)                                      # volver a extender restaura la animación
        self.assertAlmostEqual(motion.value_at(c, "scale", 3.0), at)

    def test_move_does_not_change_curve(self):
        p, c = self.project()
        p.move(["a"], 5.0)
        self.assertEqual(motion.keys(c, "scale")[0][0], 0.0)

    def test_speed_change_rescales_key_times(self):
        p, c = self.project()
        at = motion.value_at(c, "scale", 2.0)
        p.set_props("a", speed=2.0)                                     # el medio pasa el doble de rápido
        self.assertAlmostEqual(motion.value_at(c, "scale", 1.0), at)

    def test_cropped_and_clone_keep_motion(self):
        p, c = self.project()
        q = p.cropped(1.0, 3.0)
        part = q.clips[0]
        self.assertAlmostEqual(motion.value_at(part, "scale", 0.0), motion.value_at(c, "scale", 1.0))
        self.assertEqual(p.clone().clips[0].motion, c.motion)

    def test_motion_edit_validation(self):
        p, c = self.project()
        a = TClip(id="au", kind="audio", track=3, start=0, path="a.wav", src_out=2, src_len=2)
        p.clips.append(a)
        with self.assertRaises(ValueError):
            p.motion_edit("au", "set", "scale", 0, 120)                 # el audio no tiene escala
        p.motion_edit("au", "animate", "volume", 0, True)
        p.motion_edit("au", "set", "volume", 1, 0.0)
        self.assertAlmostEqual(motion.value_at(a, "volume", 0.5), 0.5)
        with self.assertRaises(KeyError):
            p.motion_edit("a", "set", "inventada", 0, 1)
        with self.assertRaises(KeyError):
            p.motion_edit("zz", "set", "scale", 0, 1)
        p.motion_edit("a", "uniform", value=False)
        self.assertFalse(c.uniform)
        p.motion_edit("a", "reset", "scale")
        self.assertFalse(motion.is_animated(c, "scale"))

    def test_json_round_trip(self):
        p, c = self.project()
        c.uniform = False
        q = Project.from_dict(p.to_dict())
        self.assertEqual(q.clips[0].motion, c.motion)
        self.assertFalse(q.clips[0].uniform)
        old = p.to_dict()                                               # proyectos anteriores no traen estos campos
        for cl in old["clips"]:
            cl.pop("motion"), cl.pop("uniform")
        self.assertTrue(motion.is_default_motion(Project.from_dict(old).clips[0]))


class GraphShape(unittest.TestCase):
    def build(self, c):
        p = Project(width=320, height=180)
        c.path = __file__
        p.clips.append(c)
        with tempfile.TemporaryDirectory() as d:
            cmd, _ = build_render_command(p, os.path.join(d, "o.mp4"), d)
        return " ".join(cmd)

    def test_default_clip_uses_legacy_graph(self):
        g = self.build(clip())
        self.assertIn("pad=320:180", g)
        for word in ("rotate=", "eval=frame", "alphamerge", "perspective"):
            self.assertNotIn(word, g)

    def test_moving_clip_has_transform_chain(self):
        c = clip()
        motion.set_value(c, "scale", 50, 0)
        g = self.build(c)
        self.assertIn("scale=w='max(2", g)
        self.assertNotIn("rotate=", g)                                  # sin rotación no hace falta lienzo
        c2 = clip()
        motion.set_value(c2, "rotation", 20, 0)
        self.assertIn("rotate=a=", self.build(c2))


# ---------------------------------------------------------------------------------------------------
# Render real
# ---------------------------------------------------------------------------------------------------

W, H = 320, 180


def make_source(path, color="white", w=160, h=90, seconds=2):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s={w}x{h}:r=25",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", str(seconds), *FAST_V, "-c:a", "aac", path],
                   check=True)


def frame_at(video, t):
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(probe(video).height, probe(video).width)


def bbox(img, thr=128):
    ys, xs = np.where(img > thr)
    if len(xs) == 0:
        return None
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


class RenderedMotion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name
        cls.src = os.path.join(cls.dir, "white.mp4")
        make_source(cls.src, "white", 160, 90, 2)          # 16:9, igual que el proyecto → ocupa todo el encuadre

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def render(self, setup, name="o.mp4"):
        p = Project(width=W, height=H)
        c = TClip(id="a", kind="video", track=0, start=0.0, path=self.src, src_in=0.0, src_out=2.0, src_len=2.0)
        p.clips.append(c)
        setup(p, c)
        out = os.path.join(self.dir, name)
        render_project(p, out, video_args=FAST_V)
        return out

    def test_default_fills_frame(self):
        v = self.render(lambda p, c: None, "d.mp4")
        self.assertEqual(bbox(frame_at(v, 0.5)), (0, 0, W, H))

    def test_static_scale_is_centered(self):
        v = self.render(lambda p, c: motion.set_value(c, "scale", 50, 0), "s50.mp4")
        x0, y0, x1, y1 = bbox(frame_at(v, 0.5))
        self.assertAlmostEqual((x1 - x0), W / 2, delta=3)
        self.assertAlmostEqual((y1 - y0), H / 2, delta=3)
        self.assertAlmostEqual((x0 + x1) / 2, W / 2, delta=2)
        self.assertAlmostEqual((y0 + y1) / 2, H / 2, delta=2)

    def test_position_offset(self):
        def setup(p, c):
            motion.set_value(c, "scale", 50, 0)
            motion.set_value(c, "pos_x", 0.25, 0)
            motion.set_value(c, "pos_y", -0.2, 0)
        v = self.render(setup, "pos.mp4")
        x0, y0, x1, y1 = bbox(frame_at(v, 0.5))
        self.assertAlmostEqual((x0 + x1) / 2, W / 2 + 0.25 * W, delta=2)
        self.assertAlmostEqual((y0 + y1) / 2, H / 2 - 0.2 * H, delta=2)

    def test_animated_scale_follows_keyframes(self):
        def setup(p, c):
            motion.toggle_animation(c, "scale", True, 0.0)
            motion.set_value(c, "scale", 25, 0.0)
            motion.set_value(c, "scale", 75, 1.0)
        v = self.render(setup, "anim.mp4")
        for t in (0.04, 0.5, 0.96):
            x0, _, x1, _ = bbox(frame_at(v, t))
            expect = W * motion.value_at(self.last_clip(setup), "scale", t) / 100
            self.assertAlmostEqual(x1 - x0, expect, delta=5, msg=f"t={t}")

    @staticmethod
    def last_clip(setup):
        c = clip()
        setup(None, c)
        return c

    def test_hold_does_not_move_until_next_keyframe(self):
        def setup(p, c):
            motion.add_key(c, "pos_x", 0.0, -0.25, "hold")
            motion.add_key(c, "pos_x", 1.0, 0.25, "hold")
            motion.set_value(c, "scale", 40, 0)
        v = self.render(setup, "hold.mp4")
        a = bbox(frame_at(v, 0.4))
        b = bbox(frame_at(v, 1.4))
        self.assertAlmostEqual((a[0] + a[2]) / 2, W / 2 - 0.25 * W, delta=2)
        self.assertAlmostEqual((b[0] + b[2]) / 2, W / 2 + 0.25 * W, delta=2)

    def test_rotation_90_swaps_dimensions(self):
        def setup(p, c):
            motion.set_value(c, "scale", 50, 0)
            motion.set_value(c, "rotation", 90, 0)
        v = self.render(setup, "rot.mp4")
        x0, y0, x1, y1 = bbox(frame_at(v, 0.5))
        self.assertAlmostEqual(x1 - x0, H / 2, delta=4)          # 160x90 girado: 90 de ancho y 160 de alto
        self.assertAlmostEqual(y1 - y0, W / 2, delta=4)
        self.assertAlmostEqual((x0 + x1) / 2, W / 2, delta=2)
        self.assertAlmostEqual((y0 + y1) / 2, H / 2, delta=2)

    def test_animated_rotation(self):
        def setup(p, c):
            motion.set_value(c, "scale", 50, 0)
            motion.add_key(c, "rotation", 0.0, 0.0)
            motion.add_key(c, "rotation", 1.0, 90.0)
        v = self.render(setup, "rota.mp4")
        a = bbox(frame_at(v, 0.0))
        b = bbox(frame_at(v, 1.2))
        self.assertGreater(a[2] - a[0], b[2] - b[0] + 30)         # horizontal al inicio, vertical al final

    def test_rotation_around_anchor_moves_layer(self):
        def setup(p, c):
            motion.set_value(c, "scale", 50, 0)
            motion.set_value(c, "anchor_x", 0.25, 0)             # el anclaje a la derecha del centro
            motion.set_value(c, "rotation", 180, 0)
        v = self.render(setup, "anc.mp4")
        x0, y0, x1, y1 = bbox(frame_at(v, 0.5))
        # El punto de anclaje queda clavado en la Posición (centro del encuadre, 160 px): la capa
        # sin girar quedaría con su centro a 40 px a la izquierda (anclaje 80 px a la derecha × escala 0,5);
        # girada 180° alrededor de ese punto, queda 40 px a la derecha.
        self.assertAlmostEqual((x0 + x1) / 2, W / 2 + 0.25 * W * 0.5, delta=3)
        self.assertAlmostEqual((y0 + y1) / 2, H / 2, delta=3)

    def test_anchor_without_rotation_shifts_layer_left(self):
        def setup(p, c):
            motion.set_value(c, "scale", 50, 0)
            motion.set_value(c, "anchor_x", 0.25, 0)
        v = self.render(setup, "anc0.mp4")
        x0, _, x1, _ = bbox(frame_at(v, 0.5))
        self.assertAlmostEqual((x0 + x1) / 2, W / 2 - 0.25 * W * 0.5, delta=3)

    def test_non_uniform_scale(self):
        def setup(p, c):
            p.motion_edit("a", "uniform", value=False)
            motion.set_value(c, "scale", 50, 0)                  # alto 50 %
            motion.set_value(c, "scale_w", 100, 0)               # ancho 100 %
        v = self.render(setup, "nu.mp4")
        x0, y0, x1, y1 = bbox(frame_at(v, 0.5))
        self.assertAlmostEqual(x1 - x0, W, delta=2)
        self.assertAlmostEqual(y1 - y0, H / 2, delta=3)

    def test_animated_opacity(self):
        def setup(p, c):
            motion.add_key(c, "opacity", 0.0, 0.0)
            motion.add_key(c, "opacity", 1.0, 1.0)
        v = self.render(setup, "op.mp4")
        m0 = frame_at(v, 0.04).mean()
        m5 = frame_at(v, 0.5).mean()
        m9 = frame_at(v, 1.5).mean()
        self.assertLess(m0, 25)
        self.assertAlmostEqual(m5 / 255.0, 0.5, delta=0.08)
        self.assertGreater(m9, 235)

    def test_animated_opacity_with_motion_and_fade(self):
        def setup(p, c):
            motion.set_value(c, "scale", 50, 0)
            motion.add_key(c, "opacity", 0.0, 1.0)
            motion.add_key(c, "opacity", 2.0, 0.0)
            c.fade_in = 0.4
        v = self.render(setup, "opm.mp4")
        x0, _, x1, _ = bbox(frame_at(v, 0.8), thr=60)
        self.assertAlmostEqual(x1 - x0, W / 2, delta=4)

    def test_static_opacity_still_works(self):
        v = self.render(lambda p, c: setattr(c, "opacity", 0.5), "so.mp4")
        self.assertAlmostEqual(frame_at(v, 0.5).mean() / 255.0, 0.5, delta=0.06)

    def test_motion_survives_split_in_render(self):
        def setup(p, c):
            motion.set_value(c, "scale", 50, 0)
            motion.add_key(c, "pos_x", 0.0, -0.25)
            motion.add_key(c, "pos_x", 2.0, 0.25)
            p.split(1.0)
        v = self.render(setup, "split.mp4")
        for t in (0.9, 1.1):                                    # el movimiento continúa sin salto en el corte
            x0, _, x1, _ = bbox(frame_at(v, t))
            exp = W / 2 + W * (-0.25 + 0.5 * t / 2)
            self.assertAlmostEqual((x0 + x1) / 2, exp, delta=3, msg=f"t={t}")

    def test_image_clip_motion(self):
        img = os.path.join(self.dir, "w.png")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=white:s=160x90", "-frames:v",
                        "1", img], check=True)
        p = Project(width=W, height=H)
        c = TClip(id="i", kind="image", track=0, start=0.0, path=img, src_in=0.0, src_out=2.0)
        p.clips.append(c)
        motion.set_value(c, "scale", 50, 0)
        out = os.path.join(self.dir, "img.mp4")
        render_project(p, out, video_args=FAST_V)
        x0, _, x1, _ = bbox(frame_at(out, 0.5))
        self.assertAlmostEqual(x1 - x0, W / 2, delta=3)

    def test_volume_keyframes(self):
        p = Project(width=W, height=H)
        a = TClip(id="au", kind="audio", track=3, start=0.0, path=self.src, src_in=0.0, src_out=2.0, src_len=2.0)
        p.clips.append(a)
        motion.add_key(a, "volume", 0.0, 1.0)
        motion.add_key(a, "volume", 2.0, 0.0)
        out = os.path.join(self.dir, "vol.mp4")
        render_project(p, out, video_args=FAST_V)
        r = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", out, "-vn", "-f", "f32le", "-ac", "1", "-ar",
                            "8000", "-"], capture_output=True, check=True)
        s = np.abs(np.frombuffer(r.stdout, np.float32))
        n = len(s) // 4
        self.assertGreater(s[:n].mean(), s[-n:].mean() * 3)       # fundido de volumen hacia el silencio


if __name__ == "__main__":
    unittest.main()


class Preview(unittest.TestCase):
    def test_live_rect_and_exact_rules(self):
        from editor import motion_preview as mp
        c = clip()
        self.assertIsNone(mp.live_rect(c, 0))
        self.assertFalse(mp.clip_has_motion(c, 0))
        motion.set_value(c, "scale", 50, 0)
        motion.set_value(c, "pos_x", 0.25, 0)
        x, y, w, h = mp.live_rect(c, 0)
        self.assertEqual((round(x, 3), round(y, 3), w, h), (0.5, 0.25, 0.5, 0.5))
        self.assertFalse(mp.needs_exact(c, 0))
        motion.set_value(c, "rotation", 10, 0)
        self.assertTrue(mp.needs_exact(c, 0))
        c2 = clip(opacity=0.5)
        self.assertTrue(mp.needs_exact(c2, 0))
        self.assertTrue(mp.clip_has_motion(c2, 0))
        self.assertFalse(mp.needs_exact(clip(kind="audio"), 0))

    def test_live_rect_matches_render_for_scale_and_anchor(self):
        from editor import motion_preview as mp
        c = clip()
        motion.set_value(c, "scale", 50, 0)
        motion.set_value(c, "anchor_x", 0.25, 0)
        x, y, w, h = mp.live_rect(c, 0)
        self.assertAlmostEqual(x + w / 2, 0.5 - 0.25 * 0.5)         # mismo resultado que test_anchor_without_rotation

    def test_exact_still_is_the_exported_frame(self):
        from editor import motion_preview as mp
        d = tempfile.mkdtemp()
        src = os.path.join(d, "w.mp4")
        make_source(src, "white", 160, 90, 2)
        p = Project(width=320, height=180)
        c = TClip(id="a", kind="video", track=0, start=0.0, path=src, src_in=0.0, src_out=2.0, src_len=2.0)
        p.clips.append(c)
        motion.set_value(c, "scale", 50, 0)
        motion.set_value(c, "rotation", 90, 0)
        png = mp.render_still(p, 0.5, width=320)
        self.assertTrue(png and png.startswith(b"\x89PNG"))
        import cv2
        img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
        self.assertEqual(img.shape, (180, 320))
        x0, y0, x1, y1 = bbox(img)
        self.assertAlmostEqual(x1 - x0, 90, delta=4)                 # 160x90 al 50 % y girado 90°
        self.assertAlmostEqual(y1 - y0, 160, delta=4)
        small = mp.render_still(p, 0.5, width=160)                    # el tamaño de la vista previa es configurable
        img2 = cv2.imdecode(np.frombuffer(small, np.uint8), cv2.IMREAD_GRAYSCALE)
        self.assertEqual(img2.shape, (90, 160))
        self.assertIsNone(mp.render_still(Project(), 0.0))            # secuencia vacía

    def test_exact_still_draws_a_text_on_screen(self):
        from editor import motion_preview as mp
        p = Project(width=320, height=180)
        p.add_text(0.0, 2.0, text="Hola")
        png = mp.render_still(p, 0.5, width=320)
        self.assertTrue(png and png.startswith(b"\x89PNG"))   # el texto va en un archivo con ruta relativa
        import cv2
        img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
        self.assertGreater(int(img.max()), 200)                        # letras blancas sobre negro


class PreviewAudio(unittest.TestCase):
    def test_audio_cue_follows_volume_keyframes(self):
        from editor.playback_logic import frame_at
        p = Project()
        a = TClip(id="au", kind="audio", track=3, start=1.0, path="a.wav", src_out=4, src_len=4)
        p.clips.append(a)
        motion.add_key(a, "volume", 0.0, 1.0)
        motion.add_key(a, "volume", 2.0, 0.0)
        self.assertAlmostEqual(frame_at(p, 2.0).audio[0].gain, 0.5)
        self.assertEqual(frame_at(p, 3.5).audio, [])                  # volumen 0: sin señal


