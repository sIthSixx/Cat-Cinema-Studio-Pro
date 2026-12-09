"""Línea de tiempo: tiradores de fundido en las esquinas de arriba de cada clip y línea de opacidad / volumen con
Ctrl + clic para poner y quitar keyframes (lógica sin Qt)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import CLIP_HEAD_H, HEADER_W, TimelineView, band_prop  # noqa: E402
from pyedit.project import fade_window  # noqa: E402
from pyedit import Project, motion  # noqa: E402
from pyedit.project import TClip  # noqa: E402


try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan lo que usa Qt
    HAVE_QT = False


class FadeHandles(unittest.TestCase):
    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        self.c.project.clips = [
            TClip("v", "video", 0, 0.0, "x.mp4", 0.0, 10.0, 20.0),
            TClip("a", "audio", 3, 0.0, "x.wav", 0.0, 10.0, 20.0),
        ]
        self.v = TimelineView(self.c)
        self.v.pps = 60.0
        self.v.set_viewport(1200, 400)

    def clip(self, cid="v"):
        return self.c.project.clip(cid)

    def drag_handle(self, cid, side, dx):
        hs = self.v.fade_handles(self.clip(cid))
        x, y = hs[0] if side == "in" else hs[1]
        h = self.v.hit(x, y)
        self.assertEqual(h.kind, "fade_" + side)
        self.v.press(x, y)
        self.v.drag(x + dx / 2, y)
        self.v.drag(x + dx, y)
        readout = self.v.fade_readout
        self.v.release(x + dx, y)
        return readout

    def test_dragging_the_left_handle_inward_sets_the_fade_in(self):
        undo = len(self.c._undo)
        readout = self.drag_handle("v", "in", 75)                 # 75 px a 60 px/s ≈ 1,25 s
        self.assertEqual(readout[0], "in")
        self.assertAlmostEqual(readout[1], self.clip().fade_in)
        fi = self.clip().fade_in
        self.assertAlmostEqual(fi, round(fi * 30) / 30, places=4)   # a fotogramas enteros
        self.assertAlmostEqual(fi, 1.3, delta=0.08)
        self.assertEqual(len(self.c._undo), undo + 1)             # todo el arrastre: un paso
        self.assertIsNone(self.v.fade_readout)
        self.c.undo()
        self.assertEqual(self.clip().fade_in, 0.0)

    def test_the_right_handle_sets_the_fade_out_on_audio_too(self):
        self.drag_handle("a", "out", -120)
        self.assertAlmostEqual(self.clip("a").fade_out, 2.0, delta=0.08)
        self.assertEqual(self.clip("a").fade_in, 0.0)

    def test_a_fade_never_overlaps_the_other_and_back_to_the_edge_removes_it(self):
        self.clip().fade_out = 4.0
        self.drag_handle("v", "in", 2000)
        self.assertAlmostEqual(self.clip().fade_in, 6.0, places=3)  # 10 s - 4 s de salida
        self.drag_handle("v", "in", -2000)
        self.assertEqual(self.clip().fade_in, 0.0)

    def test_the_handle_lives_in_the_name_strip_and_trims_still_work_below(self):
        (xi, yi), _ = self.v.fade_handles(self.clip())
        _, cy, _, ch = self.v.clip_rect(self.clip())
        self.assertLess(yi, cy + CLIP_HEAD_H)
        self.assertEqual(self.v.cursor_for(xi, yi), "fade")
        self.assertEqual(self.v.hit(HEADER_W + 1, cy + ch - 4).kind, "edge_l")   # más abajo, el borde recorta
        self.c.set_tool("razor")
        self.assertNotIn(self.v.hit(xi, yi).kind, ("fade_in", "fade_out"))
        self.c.set_tool("select")
        self.c.project.tracks[0].locked = True
        self.assertNotIn(self.v.hit(xi, yi).kind, ("fade_in", "fade_out"))

    def test_the_very_edge_still_trims_even_in_the_name_strip(self):
        x, cy, w, _ = self.v.clip_rect(self.clip())
        self.assertEqual(self.v.hit(x + 2, cy + 5).kind, "edge_l")
        self.assertEqual(self.v.hit(x + w - 2, cy + 5).kind, "edge_r")

    def test_handles_follow_the_fade(self):
        self.clip().fade_in = 2.0
        (xi, _), _ = self.v.fade_handles(self.clip())
        self.assertAlmostEqual(xi, self.v.x_of(2.0), places=3)


class OpacityBand(unittest.TestCase):
    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        self.c.project.clips = [TClip("v", "video", 0, 0.0, "x.mp4", 0.0, 10.0, 20.0)]
        self.v = TimelineView(self.c)
        self.v.pps = 60.0
        self.v.set_viewport(1200, 400)

    def clip(self):
        return self.c.project.clip("v")

    def test_band_property_by_kind(self):
        self.assertEqual(band_prop(self.clip()), "opacity")
        self.assertEqual(band_prop(TClip("a", "audio", 3, 0.0, "x.wav", 0.0, 1.0, 1.0)), "volume")

    def test_opacity_line_is_at_the_top_at_full_opacity(self):
        _, cy, _, _ = self.v.clip_rect(self.clip())
        self.assertAlmostEqual(self.v.volume_line_y(self.clip()), cy + CLIP_HEAD_H)
        self.clip().opacity = 0.0
        _, _, _, ch = self.v.clip_rect(self.clip())
        self.assertAlmostEqual(self.v.volume_line_y(self.clip()), cy + ch)

    def test_ctrl_click_near_the_line_adds_an_opacity_key_and_ctrl_click_removes_it(self):
        self.clip().opacity = 0.5
        x = self.v.x_of(3.0)
        y = self.v.volume_line_y(self.clip(), x) + 11                 # no justo encima: con Ctrl se atina igual
        self.assertEqual(self.v.hit(x, y).kind, "clip")
        self.v.ctrl_held = True
        self.assertEqual(self.v.cursor_for(x, y), "key_add")
        undo = len(self.c._undo)
        self.v.press(x, y, ctrl=True)
        self.v.release(x, y)
        keys = motion.keys(self.clip(), "opacity")
        self.assertEqual([round(k[0], 2) for k in keys], [3.0])
        self.assertAlmostEqual(keys[0][1], 0.5, places=3)             # el keyframe no cambia cómo se ve
        self.assertEqual(len(self.c._undo), undo + 1)
        ky = self.v.volume_y_of(self.clip(), keys[0][1])
        self.assertEqual(self.v.cursor_for(x, ky), "key_remove")
        self.v.press(x, ky, ctrl=True)
        self.v.release(x, ky)
        self.assertFalse(motion.is_animated(self.clip(), "opacity"))

    def test_dragging_a_key_down_lowers_the_opacity(self):
        motion.add_key(self.clip(), "opacity", 2.0, 1.0)
        motion.add_key(self.clip(), "opacity", 6.0, 1.0)
        x, y = self.v.x_of(6.0), self.v.volume_y_of(self.clip(), 1.0)
        self.v.press(x, y)
        self.v.drag(x, y + 1000)
        self.v.release(x, y + 1000)
        self.assertEqual([k[1] for k in motion.keys(self.clip(), "opacity")], [1.0, 0.0])

    def test_without_ctrl_the_line_keeps_its_normal_reach(self):
        x = self.v.x_of(3.0)
        y = self.v.volume_line_y(self.clip(), x) + 11
        self.v.ctrl_held = False
        self.assertEqual(self.v.cursor_for(x, y), "move")


class FadesInsideARange(unittest.TestCase):
    """La vista previa dibuja desde el cabezal y exportar entrada/salida corta la secuencia: un clip partido así debe
    seguir en su punto del fundido (antes el trozo perdía el fundido y el visor no lo enseñaba)."""

    def test_a_cropped_piece_keeps_its_place_in_the_fade(self):
        p = Project(width=640, height=360, fps=30)
        p.clips = [TClip("v", "video", 0, 0.0, "x.mp4", 0.0, 10.0, 20.0)]
        p.clips[0].fade_in, p.clips[0].fade_out = 2.0, 3.0
        piece = p.cropped(0.5, 8.0).clips[0]
        self.assertEqual((piece.fade_in, piece.fade_out), (2.0, 3.0))
        self.assertEqual(fade_window(piece, piece.duration), (0.5, 10.0))
        self.assertEqual(p.clips[0].fade_in, 2.0)                    # el original no cambia
        whole = p.cropped(0.0, 10.0).clips[0]
        self.assertEqual(fade_window(whole, whole.duration), (0.0, 10.0))

    def test_rendering_from_the_middle_of_a_fade_shows_the_right_brightness(self):
        import os
        import subprocess
        import tempfile
        from pyedit import render_project
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            src = os.path.join(tmp, "w.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=white:s=160x90:r=30",
                            "-t", "6", "-pix_fmt", "yuv420p", src], check=True)
            p = Project(width=160, height=90, fps=30)
            p.clips = [TClip("v", "video", 0, 0.0, src, 0.0, 6.0, 6.0)]
            p.clips[0].fade_in, p.clips[0].fade_out = 2.0, 2.0

            def luma(a):
                out = os.path.join(tmp, f"r{a}.mp4")
                render_project(p, out, in_out=(a, a + 0.2), preset="ultrafast", crf=18)
                raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", out, "-frames:v", "1", "-f", "rawvideo",
                                      "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
                return sum(raw) / len(raw)

            full = luma(3.0)
            self.assertAlmostEqual(luma(1.0), 0.5 * full, delta=20)     # a mitad del fundido de entrada
            self.assertAlmostEqual(luma(5.5), 0.25 * full, delta=20)    # a 0,5 s del final (fundido de 2 s)


class SmoothKeyframes(unittest.TestCase):
    """Keyframes de opacidad / volumen en la línea de tiempo: arrastre limpio, a fotogramas y forma de la curva."""

    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        self.c.project.clips = [TClip("v", "video", 0, 0.0, "x.mp4", 0.0, 10.0, 20.0),
                                TClip("a", "audio", 3, 0.0, "x.wav", 0.0, 10.0, 20.0)]
        self.v = TimelineView(self.c)
        self.v.pps = 60.0
        self.v.set_viewport(1200, 400)
        for t, val in ((2.0, 1.0), (5.0, 0.4), (8.0, 1.0)):
            motion.add_key(self.c.project.clip("v"), "opacity", t, val)

    def clip(self, cid="v"):
        return self.c.project.clip(cid)

    def key_xy(self, t, cid="v"):
        val = next(k[1] for k in motion.keys(self.clip(cid), band_prop(self.clip(cid))) if abs(k[0] - t) < 1e-6)
        return self.v.x_of(t), self.v.volume_y_of(self.clip(cid), val)

    def test_moving_a_key_up_and_down_does_not_slide_it_in_time(self):
        x, y = self.key_xy(5.0)
        self.v.press(x, y)
        self.v.drag(x + 3, y - 5)                                    # el pulso tiembla un poco a los lados
        self.v.drag(x - 2, y - 10)
        self.v.release(x - 2, y - 10)
        ks = motion.keys(self.clip(), "opacity")
        self.assertEqual(ks[1][0], 5.0)
        self.assertGreater(ks[1][1], 0.4)

    def test_sliding_a_key_lands_on_whole_frames(self):
        x, y = self.key_xy(5.0)
        self.v.press(x, y)
        self.v.drag(x + 37, y)
        self.v.release(x + 37, y)
        t = motion.keys(self.clip(), "opacity")[1][0]
        self.assertNotEqual(t, 5.0)
        self.assertAlmostEqual(t * 30, round(t * 30), places=2)       # en un fotograma (con 0,1 ms de redondeo)

    def test_right_click_target_and_curve_shapes(self):
        x, y = self.key_xy(5.0)
        self.assertEqual(self.v.band_target(x, y), ("v", "opacity", 5.0))
        lx = self.v.x_of(3.5)
        self.assertEqual(self.v.band_target(lx, self.v.volume_line_y(self.clip(), lx)), ("v", "opacity", None))
        self.assertIsNone(self.v.band_target(lx, self.v.volume_line_y(self.clip(), lx) + 25))
        undo = len(self.c._undo)
        self.v.set_band_interp("v", "opacity", "hold", 5.0)            # solo ese keyframe
        self.assertEqual([k[2] for k in motion.keys(self.clip(), "opacity")], ["linear", "hold", "linear"])
        self.v.set_band_interp("v", "opacity", "auto_bezier")          # suavizar toda la curva
        self.assertEqual({k[2] for k in motion.keys(self.clip(), "opacity")}, {"auto_bezier"})
        self.assertEqual(len(self.c._undo), undo + 2)                  # un paso cada uno
        q = motion.value_at(self.clip(), "opacity", 2.75)               # a un cuarto del tramo
        self.assertGreater(q, 0.85 + 0.03)                              # recta: 0,85; curva suave: sale plana
        self.c.undo()
        self.assertEqual(motion.keys(self.clip(), "opacity")[1][2], "hold")

    def test_add_and_clear_from_the_menu_keep_the_look(self):
        x = self.v.x_of(4.0)
        before = motion.value_at(self.clip(), "opacity", 2.0)
        t = self.v.add_band_key("v", "opacity", x)
        self.assertAlmostEqual(t, 4.0, places=3)
        self.assertEqual(len(motion.keys(self.clip(), "opacity")), 4)
        self.c.set_playhead(2.0)
        self.v.clear_band_keys("v", "opacity")
        self.assertFalse(motion.is_animated(self.clip(), "opacity"))
        self.assertAlmostEqual(self.clip().opacity, before, places=3)  # se queda el valor del cabezal

    @unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
    def test_the_waveform_follows_the_volume_curve(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
        from editor.strip_paint import paint_wave
        _app = QGuiApplication.instance() or QGuiApplication([])
        peaks = [0.8] * 2000

        def ink(gain_at):
            img = QImage(400, 60, QImage.Format.Format_ARGB32)
            img.fill(0)
            p = QPainter(img)
            paint_wave(p, peaks, QColor("#ffffff"), 0, 0, 400, 60, 0, 400, 0.0, 1.0, 40.0, 1.0, gain_at=gain_at)
            p.end()
            left = sum(1 for xx in range(0, 200, 2) for yy in range(60) if img.pixelColor(xx, yy).alpha())
            right = sum(1 for xx in range(200, 400, 2) for yy in range(60) if img.pixelColor(xx, yy).alpha())
            return left, right

        flat = ink(None)
        self.assertAlmostEqual(flat[0], flat[1], delta=3)
        down = ink(lambda t: 1.0 if t < 5.0 else 0.25)                 # a partir de 5 s baja el volumen
        self.assertLess(down[1], down[0] * 0.5)


if __name__ == "__main__":
    unittest.main()
