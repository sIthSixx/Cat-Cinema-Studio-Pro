"""Fuentes de letra de los textos: lista del equipo, archivo por estilo, render y Propiedades."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402

from pyedit import fonts  # noqa: E402
from pyedit.project import Project, TClip, render_project  # noqa: E402
from test_effects import FAST_V, make_color, rgb_frame  # noqa: E402


try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan lo que usa Qt
    HAVE_QT = False


class Parsing(unittest.TestCase):
    def test_registry_names(self):
        self.assertEqual(fonts.parse_entry("Arial (TrueType)"), [("Arial", "regular")])
        self.assertEqual(fonts.parse_entry("Segoe UI Bold Italic (TrueType)"), [("Segoe UI", "bold_italic")])
        self.assertEqual(fonts.parse_entry("Georgia Italic (TrueType)"), [("Georgia", "italic")])
        self.assertEqual(fonts.parse_entry("Cambria & Cambria Math (TrueType)"),
                         [("Cambria", "regular"), ("Cambria Math", "regular")])
        self.assertEqual(fonts.style_of(True, True), "bold_italic")

    def test_closest_style_and_missing_family(self):
        saved = fonts._cache
        try:
            fonts._cache = {"Solo": {"regular": "solo.ttf"}, "Arial": {"bold": "arialbd.ttf", "regular": "arial.ttf"}}
            self.assertEqual(fonts.font_file("Solo", bold=True), "solo.ttf")      # sin negrita: la que haya
            self.assertEqual(fonts.font_file("", bold=True), "arialbd.ttf")       # "" = la de siempre
            self.assertEqual(fonts.font_file("Arial", bold=False, italic=True), "arial.ttf")
            self.assertIsNone(fonts.font_file("No Existe"))                       # proyecto de otro equipo
        finally:
            fonts._cache = saved


@unittest.skipUnless(len(fonts.families()) >= 2, "este equipo no tiene fuentes instaladas que listar")
class RenderWithFonts(unittest.TestCase):
    def _red_pixels(self, **text_props):
        with tempfile.TemporaryDirectory() as d:
            bg = os.path.join(d, "negro.mp4")
            make_color(bg, "black", w=320, h=180, seconds=1.0)
            p = Project(width=320, height=180)
            p.clips.append(TClip(id="bg", kind="video", track=0, start=0.0, path=bg, src_out=1.0, src_len=1.0))
            t = TClip(id="t", kind="text", track=1, start=0.0, src_out=1.0, text="Wg", size=90, color="red", box=False)
            for k, v in text_props.items():
                setattr(t, k, v)
            p.clips.append(t)
            out = os.path.join(d, "out.mp4")
            render_project(p, out, video_args=FAST_V)
            f = rgb_frame(out, 0.5)
            return (f[..., 0] > 150) & (f[..., 1] < 90)

    def test_another_font_draws_different_letters(self):
        names = fonts.family_names()
        other = next((n for n in ("Times New Roman", "Georgia", "Courier New", "DejaVu Serif") if n in names),
                     next(n for n in names if n != fonts.DEFAULT_FAMILY))
        base = self._red_pixels()
        changed = self._red_pixels(font=other, bold=False)
        self.assertTrue(base.any() and changed.any())
        self.assertGreater(int((base ^ changed).sum()), 300)                     # otras letras, otros píxeles

    def test_text_opacity_dims_the_text(self):
        full = self._red_pixels()
        faint = self._red_pixels(opacity=0.3)                                    # la opacidad base del texto
        self.assertGreater(int(full.sum()), 100)
        self.assertLess(int(faint.sum()), int(full.sum()) // 4)                  # rojo al 30 %: ya no pasa el umbral


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class InspectorOrder(unittest.TestCase):
    def test_transform_on_top_and_font_fields(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        from editor.controller import Controller
        from editor.inspector import InspectorPanel
        c = Controller(Project(width=640, height=360))
        c.project.clips.append(TClip(id="t", kind="text", track=1, start=0.0, src_out=2.0, text="Hola"))
        panel = InspectorPanel(c)
        panel.resize(420, 900)
        panel.show()
        c.select(["t"])
        self.assertEqual(panel.section_order(), ["transform", "text", "clip"])
        names = fonts.family_names()
        if names:
            combo = panel._widgets["font"]
            pick = names[0] if names[0] != fonts.DEFAULT_FAMILY else names[-1]
            combo.setCurrentIndex(combo.findText(pick))
            combo.activated.emit(combo.currentIndex())
            self.assertEqual(c.project.clip("t").font, pick)
        panel.chk_italic.setChecked(True)
        self.assertTrue(c.project.clip("t").italic)
        c.undo()
        self.assertFalse(c.project.clip("t").italic)


if __name__ == "__main__":
    unittest.main()
