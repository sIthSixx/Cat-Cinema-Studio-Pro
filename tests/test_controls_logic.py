"""Controles del clip sin Qt: filas por tipo de medio, operaciones, carril de keyframes y controles directos del monitor."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import controls_logic as cl  # noqa: E402
from editor import transform_handles as th  # noqa: E402
from pyedit import Project, motion  # noqa: E402
from pyedit.project import TClip  # noqa: E402


def make():
    p = Project(width=1920, height=1080)
    v = TClip(id="v", kind="video", track=0, start=2.0, path="v.mp4", src_out=10, src_len=10, link="L")
    a = TClip(id="a", kind="audio", track=3, start=2.0, path="v.mp4", src_out=10, src_len=10, link="L")
    p.clips += [v, a]
    return p, v, a


class Rows(unittest.TestCase):
    def test_rows_by_media_type(self):
        p, v, a = make()
        names = lambda rows: [r.key for r, _ in rows]  # noqa: E731
        self.assertEqual(names(cl.rows_for(v, a)), ["pos", "scale", "rotation", "anchor", "opacity", "volume"])
        self.assertEqual(cl.rows_for(v, a)[-1][1].id, "a")                 # el volumen es del audio enlazado
        self.assertEqual(names(cl.rows_for(v, None)), ["pos", "scale", "rotation", "anchor", "opacity"])
        self.assertEqual(names(cl.rows_for(a)), ["volume"])
        img = TClip(id="i", kind="image", track=0, start=0, path="i.png", src_out=5)
        self.assertEqual(names(cl.rows_for(img)), ["pos", "scale", "rotation", "anchor", "opacity"])
        txt = TClip(id="t", kind="text", track=1, start=0, src_out=3)
        self.assertEqual([r.key for r, _c in cl.rows_for(txt)], ["pos", "scale", "opacity"])   # mover, escalar, opacidad
        v.uniform = False
        self.assertIn("scale_w", names(cl.rows_for(v, a)))

    def test_linked_audio_and_local_time(self):
        p, v, a = make()
        self.assertIs(cl.linked_audio_of(p, v), a)
        self.assertIsNone(cl.linked_audio_of(p, a))
        self.assertEqual(cl.local_time(v, 1.0), 0.0)
        self.assertEqual(cl.local_time(v, 5.0), 3.0)
        self.assertEqual(cl.local_time(v, 99.0), v.duration)

    def test_display_conversions_round_trip(self):
        for prop, v in (("pos_x", 0.25), ("pos_y", -0.1), ("anchor_x", 0.5), ("opacity", 0.4), ("volume", 1.5),
                        ("scale", 120.0), ("rotation", 45.0)):
            self.assertAlmostEqual(cl.from_display(prop, cl.to_display(prop, v, 1920, 1080), 1920, 1080), v)
        self.assertEqual(cl.to_display("pos_x", 0, 1920, 1080), 960)          # centro del encuadre
        self.assertEqual(cl.to_display("pos_y", 0, 1920, 1080), 540)
        lo, hi = cl.display_range("opacity", 1920, 1080)
        self.assertEqual((lo, hi), (0.0, 100.0))
        # el volumen se muestra en dB, como en una mesa de mezcla: 100 % = 0 dB, el doble = +6 dB, silencio = suelo
        self.assertAlmostEqual(cl.to_display("volume", 1.0, 0, 0), 0.0)
        self.assertAlmostEqual(cl.to_display("volume", 2.0, 0, 0), 6.02, places=2)
        self.assertEqual(cl.to_display("volume", 0.0, 0, 0), cl.DB_FLOOR)
        self.assertEqual(cl.from_display("volume", cl.DB_FLOOR, 0, 0), 0.0)
        self.assertEqual(cl.display_suffix("volume"), " dB")


class Operations(unittest.TestCase):
    def test_row_state(self):
        p, v, a = make()
        row = cl.ROW_DEFS["pos"]
        st = cl.row_state(row, v, 1.0)
        self.assertTrue(st.default)
        self.assertFalse(st.animated)
        cl.op_stopwatch("v", row, True, 1.0)(p)
        cl.op_set_values("v", row, {"pos_x": 0.2}, 3.0)(p)
        st = cl.row_state(row, v, 3.0)
        self.assertTrue(st.animated and st.key_here)
        self.assertEqual(st.keys, [1.0, 3.0])
        self.assertEqual((st.prev_t, st.next_t), (1.0, None))
        st = cl.row_state(row, v, 2.0)
        self.assertFalse(st.key_here)
        self.assertEqual((st.prev_t, st.next_t), (1.0, 3.0))
        self.assertAlmostEqual(st.values["pos_x"], 0.1)

    def test_pair_rows_key_both_properties(self):
        p, v, a = make()
        row = cl.ROW_DEFS["pos"]
        cl.op_stopwatch("v", row, True, 0.0)(p)
        cl.op_set_values("v", row, {"pos_x": 0.3}, 2.0)(p)               # solo X cambió: Y también queda con keyframe
        self.assertEqual(len(motion.keys(v, "pos_x")), 2)
        self.assertEqual(len(motion.keys(v, "pos_y")), 2)

    def test_toggle_key_button(self):
        p, v, a = make()
        row = cl.ROW_DEFS["rotation"]
        cl.op_toggle_key("v", row, 1.0)(p)                                 # sin animación: la enciende
        self.assertTrue(motion.is_animated(v, "rotation"))
        cl.op_toggle_key("v", row, 2.0)(p)                                 # agrega
        self.assertEqual(len(motion.keys(v, "rotation")), 2)
        cl.op_toggle_key("v", row, 2.0)(p)                                 # quita
        self.assertEqual(len(motion.keys(v, "rotation")), 1)

    def test_interp_move_remove_reset(self):
        p, v, a = make()
        row = cl.ROW_DEFS["scale"]
        cl.op_stopwatch("v", row, True, 0.0)(p)
        cl.op_set_values("v", row, {"scale": 200}, 2.0)(p)
        cl.op_set_interp("v", row, 0.0, "hold")(p)
        self.assertEqual(cl.row_state(row, v, 0.0).interps[0.0], "hold")
        cl.op_move_key("v", row, 2.0, 4.0)(p)
        self.assertEqual(cl.row_state(row, v, 0.0).keys, [0.0, 4.0])
        cl.op_remove_key("v", row, 4.0)(p)
        cl.op_reset("v", row)(p)
        self.assertTrue(cl.row_state(row, v, 0.0).default)

    def test_uniform_lock_keeps_look(self):
        p, v, a = make()
        cl.op_set_values("v", cl.ROW_DEFS["scale"], {"scale": 150}, 0.0)(p)
        cl.op_uniform("v", False)(p)
        self.assertFalse(v.uniform)
        self.assertEqual(motion.base_value(v, "scale_w"), 150.0)           # el ancho parte igual que la escala
        cl.op_set_values("v", cl.ROW_DEFS["scale_w"], {"scale_w": 80}, 0.0)(p)
        self.assertEqual(motion.transform_at(v, 0)["scale_w"], 80.0)
        cl.op_uniform("v", True)(p)
        self.assertEqual(motion.transform_at(v, 0)["scale_w"], 150.0)

    def test_controller_style_single_undo_step(self):
        # varias operaciones juntas = una transacción: se prueba con el controlador real
        from editor.controller import Controller
        c = Controller()
        c.project.clips += [TClip(id="v", kind="video", track=0, start=0, path="v.mp4", src_out=5, src_len=5)]
        c.edit_motion(cl.op_stopwatch("v", cl.ROW_DEFS["scale"], True, 0.0),
                      cl.op_set_values("v", cl.ROW_DEFS["scale"], {"scale": 180}, 1.0))
        self.assertEqual(len(motion.keys(c.project.clip("v"), "scale")), 2)
        c.undo()
        self.assertFalse(motion.is_animated(c.project.clip("v"), "scale"))


class Lane(unittest.TestCase):
    def test_mapping_and_hit(self):
        lane = cl.KeyLane(width=206, duration=10.0, margin=6)
        lane.configure(206, 10.0, [0.0, 5.0, 10.0], 0.0)
        self.assertEqual(lane.x_of(0), 6)
        self.assertEqual(lane.x_of(10), 200)
        self.assertAlmostEqual(lane.t_of(103), 5.0)
        self.assertEqual(lane.hit(103), 1)
        self.assertIsNone(lane.hit(60))
        self.assertEqual(lane.t_of(-50), 0.0)
        self.assertEqual(lane.t_of(999), 10.0)

    def test_drag_diamond(self):
        lane = cl.KeyLane(width=206, duration=10.0, margin=6)
        lane.configure(206, 10.0, [2.0, 5.0], 0.0)
        self.assertEqual(lane.press(lane.x_of(5.0)), 5.0)
        self.assertAlmostEqual(lane.move(lane.x_of(7.0), fps=25), 7.0)
        old, new = lane.release()
        self.assertEqual(old, 5.0)
        self.assertAlmostEqual(new, 7.0)
        self.assertIsNone(lane.release())
        lane.press(lane.x_of(2.0))
        lane.move(lane.x_of(2.0))
        self.assertIsNone(lane.release())                                  # sin movimiento no cuenta
        self.assertIsNone(lane.press(lane.x_of(3.5)))                      # clic en vacío: nada que arrastrar


G = th.Geometry(fx=100, fy=50, fw=960, fh=540, W=1920, H=1080)             # monitor a mitad de tamaño
DEF = {"pos_x": 0.0, "pos_y": 0.0, "scale": 100.0, "scale_w": 100.0, "rotation": 0.0, "anchor_x": 0.0, "anchor_y": 0.0}


def tf(**kw):
    d = dict(DEF)
    d.update(kw)
    return d


def centroid(pts):
    return sum(p[0] for p in pts) / 4, sum(p[1] for p in pts) / 4


class Handles(unittest.TestCase):
    def test_default_box_is_the_frame(self):
        b = th.layer_box(tf(), G, 1920, 1080)
        self.assertEqual(b.corners[0], (100, 50))
        self.assertEqual(b.corners[2], (1060, 590))
        self.assertEqual(b.pivot, (580, 320))
        self.assertAlmostEqual(b.rotate[1], 50 - th.ROTATE_OFFSET_PX)

    def test_fit_size(self):
        self.assertEqual(th.fit_size(1000, 1000, 1920, 1080), (1080, 1080))
        self.assertEqual(th.fit_size(0, 0, 1920, 1080), (1920, 1080))

    def test_box_follows_scale_position_rotation(self):
        b = th.layer_box(tf(scale=50, scale_w=50, pos_x=0.25), G, 1920, 1080)
        cx, cy = centroid(b.corners)
        self.assertAlmostEqual(cx, 580 + 0.25 * 960)
        self.assertAlmostEqual(b.corners[1][0] - b.corners[0][0], 480)
        b = th.layer_box(tf(rotation=90), G, 1920, 1080)
        self.assertAlmostEqual(b.up[0], 1.0)                              # arriba de la imagen mira a la derecha

    def test_hit_priorities(self):
        b = th.layer_box(tf(scale=50, scale_w=50), G, 1920, 1080)
        self.assertEqual(th.hit_test(b, b.rotate), "rotate")
        self.assertEqual(th.hit_test(b, b.pivot), "anchor")
        self.assertEqual(th.hit_test(b, b.corners[2]), "corner2")
        self.assertEqual(th.hit_test(b, b.edges[1]), "edge1")
        self.assertEqual(th.hit_test(b, (b.pivot[0] + 40, b.pivot[1] + 30)), "move")
        self.assertIsNone(th.hit_test(b, (5, 5)))

    def drag(self, kind, t, to, snap=False, uniform=True):
        box = th.layer_box(t, G, 1920, 1080)
        start = {"move": box.pivot, "rotate": box.rotate, "anchor": box.pivot,
                 "corner2": box.corners[2], "edge1": box.edges[1]}[kind]
        st = th.begin_drag(kind, start, t, G, 1920, 1080, uniform)
        return th.drag_update(st, (start[0] + to[0], start[1] + to[1]), snap), t

    def test_move_drag(self):
        out, _ = self.drag("move", tf(), (96, -54))
        self.assertAlmostEqual(out["pos_x"], 0.1)
        self.assertAlmostEqual(out["pos_y"], -0.1)
        out, _ = self.drag("move", tf(), (96, 20), snap=True)               # Mayús: bloquea el eje menor
        self.assertEqual(out["pos_y"], 0.0)

    def test_uniform_scale_drag_from_corner(self):
        t = tf(scale=50, scale_w=50)
        box = th.layer_box(t, G, 1920, 1080)
        start = box.corners[2]
        far = (start[0] + (start[0] - box.pivot[0]), start[1] + (start[1] - box.pivot[1]))     # al doble de distancia
        st = th.begin_drag("corner2", start, t, G, 1920, 1080, True)
        out = th.drag_update(st, far)
        self.assertAlmostEqual(out["scale"], 100.0, places=4)

    def test_non_uniform_edge_drag(self):
        t = tf(scale=50, scale_w=50)
        box = th.layer_box(t, G, 1920, 1080)
        start = box.edges[1]
        far = (start[0] + (start[0] - box.pivot[0]), start[1])
        st = th.begin_drag("edge1", start, t, G, 1920, 1080, False)
        out = th.drag_update(st, far)
        self.assertEqual(set(out), {"scale_w"})
        self.assertAlmostEqual(out["scale_w"], 100.0, places=4)

    def test_rotate_drag_and_snap(self):
        t = tf()
        box = th.layer_box(t, G, 1920, 1080)
        # girar el asa 90° en sentido horario alrededor de la posición
        r = (box.rotate[0] - box.pivot[0], box.rotate[1] - box.pivot[1])
        end = (box.pivot[0] - r[1], box.pivot[1] + r[0])
        st = th.begin_drag("rotate", box.rotate, t, G, 1920, 1080)
        self.assertAlmostEqual(th.drag_update(st, end)["rotation"], 90.0, places=3)
        a = math.radians(20)
        end = (box.pivot[0] + r[0] * math.cos(a) - r[1] * math.sin(a), box.pivot[1] + r[0] * math.sin(a) + r[1] * math.cos(a))
        self.assertEqual(th.drag_update(st, end, snap=True)["rotation"], 15.0)

    def test_anchor_drag_keeps_the_image_in_place(self):
        for t in (tf(), tf(scale=60, scale_w=60, rotation=30, pos_x=0.1, pos_y=-0.05),
                  tf(scale=80, scale_w=120, rotation=-70)):
            before = th.layer_box(t, G, 1920, 1080)
            st = th.begin_drag("anchor", before.pivot, t, G, 1920, 1080)
            new = th.drag_update(st, (before.pivot[0] + 55, before.pivot[1] - 23))
            after = th.layer_box({**t, **new}, G, 1920, 1080)
            for p, q in zip(before.corners, after.corners):
                self.assertAlmostEqual(p[0], q[0], places=3)
                self.assertAlmostEqual(p[1], q[1], places=3)
            self.assertAlmostEqual(after.pivot[0], before.pivot[0] + 55, places=3)   # el ancla sigue al ratón

    def test_canvas_paint_params_match_the_box(self):
        """El lienzo pinta con los mismos números que dibujan las asas (y que usa el render)."""
        for t in (tf(), tf(scale=60, scale_w=60, rotation=30, pos_x=0.1, pos_y=-0.05, anchor_x=0.1),
                  tf(scale=80, scale_w=120, rotation=-70, anchor_y=-0.2)):
            box = th.layer_box(t, G, 1600, 900)
            pp = th.paint_params(t, G, 1600, 900)
            k = G.fw / G.W
            hw, hh = 1600 * k / 2, 900 * k / 2
            for corner, q in zip(box.corners, ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))):
                x, y = pp.map_point(q)
                self.assertAlmostEqual(x, corner[0], places=3)
                self.assertAlmostEqual(y, corner[1], places=3)
            self.assertAlmostEqual(pp.rx, -hw)
            self.assertAlmostEqual(pp.rh, 2 * hh)


if __name__ == "__main__":
    unittest.main()
