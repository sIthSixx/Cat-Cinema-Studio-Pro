"""Reorganización visual de la 2.0: herramientas que siempre caben, escala de los medidores alineada, títulos de los
clips de texto, el logo de la barra, la barra del monitor de Programa en panel estrecho y el espacio Vertical."""
import unittest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan este archivo
    raise unittest.SkipTest("PySide6 no está instalado")

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from editor import dock_logic as dl  # noqa: E402
from editor import mixer_logic as ml  # noqa: E402
from editor.controller import Controller  # noqa: E402
from editor.header_bar import LOGO_PX, logo_pixmap  # noqa: E402
from editor.mixer_panel import SCALE_DB, scale_y  # noqa: E402
from editor.monitors import program_compact  # noqa: E402
from editor.timeline_logic import clip_title  # noqa: E402
from editor.tools_panel import TOOLS_MARGIN, ToolsPanel  # noqa: E402

app = QApplication.instance() or QApplication([])


class ToolsAlwaysFit(unittest.TestCase):
    def test_grid_goes_to_two_columns_when_the_strip_is_low(self):
        self.assertEqual(ToolsPanel.grid(13, 56, 520)[0], 1)
        cols, side, gap = ToolsPanel.grid(13, 56, 260)
        self.assertEqual(cols, 2)
        rows = 7
        self.assertLessEqual(2 * TOOLS_MARGIN + rows * side + (rows - 1) * gap, 260)
        self.assertLessEqual(2 * TOOLS_MARGIN + 2 * side + gap, 56)

    def test_buttons_never_overlap_or_leave_the_panel(self):
        panel = ToolsPanel(Controller(), lambda on: None, lambda: None)
        for h in (220, 300, 420, 600):
            panel.resize(56, h)
            panel._place()
            rects = [b.geometry() for b in panel.order]
            for i, r in enumerate(rects):
                self.assertTrue(panel.rect().contains(r), f"alto {h}: botón {i} fuera")
                for other in rects[i + 1:]:
                    self.assertFalse(r.intersects(other), f"alto {h}: botones encimados")

    def test_tool_buttons_keep_working(self):
        c = Controller()
        panel = ToolsPanel(c, lambda on: None, lambda: None)
        panel.btn_razor.click()
        self.assertEqual(c.tool, "razor")


class MeterScale(unittest.TestCase):
    def test_labels_sit_on_the_meter_lines(self):
        h = 300
        ys = [scale_y(db, h) for db in SCALE_DB]
        self.assertEqual(ys, sorted(ys))                                  # 0 dB arriba, −48 abajo
        self.assertAlmostEqual(ys[0], h * (1 - ml.meter_fraction(1.0)))


class ClipTitles(unittest.TestCase):
    def clip(self, **kw):
        base = dict(kind="video", name="", path="", text="")
        base.update(kw)
        return SimpleNamespace(**base)

    def test_text_clip_does_not_repeat_its_content(self):
        self.assertEqual(clip_title(self.clip(kind="text", name="Hola", text="Hola\nmundo")), "Texto")
        self.assertEqual(clip_title(self.clip(kind="text", name="", text="Hola")), "Texto")
        self.assertEqual(clip_title(self.clip(kind="text", name="Título final", text="Hola")), "Título final")

    def test_media_clips_use_their_name_or_file(self):
        self.assertEqual(clip_title(self.clip(path="C:/v/toma.mp4")), "toma.mp4")
        self.assertEqual(clip_title(self.clip(name="Entrevista", path="C:/v/toma.mp4")), "Entrevista")

    def test_audio_of_a_video_is_not_called_mp4(self):
        self.assertEqual(clip_title(self.clip(kind="audio", path="C:/v/toma.MOV")), "toma · Audio")
        self.assertEqual(clip_title(self.clip(kind="audio", name="toma.mp4", path="C:/v/toma.mp4")), "toma · Audio")
        self.assertEqual(clip_title(self.clip(kind="audio", path="C:/m/musica.wav")), "musica.wav")
        self.assertEqual(clip_title(self.clip(kind="audio", name="Voz", path="C:/v/toma.mp4")), "Voz")


class HeaderLogo(unittest.TestCase):
    def test_logo_is_cropped_to_the_cat(self):
        pix = logo_pixmap(LOGO_PX)
        if pix is None:
            self.skipTest("sin assets/logo.png")
        self.assertAlmostEqual(pix.width() / pix.devicePixelRatio(), LOGO_PX, delta=1)


class ProgramBar(unittest.TestCase):
    def test_narrow_panel_hides_in_order(self):
        self.assertEqual(program_compact(900), (False, False, False, False))
        self.assertEqual(program_compact(dl.VERTICAL_PROGRAM_W), (True, True, True, True))
        self.assertEqual(program_compact(550), (True, False, False, False))


class VerticalWorkspace(unittest.TestCase):
    def test_program_is_a_full_height_column_with_the_shorts_tools(self):
        t = dl.workspace("Vertical")
        self.assertFalse(t["v"])                                          # izquierda | derecha
        self.assertEqual(d_panels(t["b"]), ["program"])
        self.assertEqual(t["size"], {"mode": "fixed_b", "v": dl.VERTICAL_PROGRAM_W})
        left = d_panels(t["a"])
        for key in ("props", "cliptools", "color", "text", "timeline", "tools", "meters"):
            self.assertIn(key, left)

    def test_vertical_has_every_editing_tool(self):
        """Editar en vertical es editar: todo lo del inspector y la biblioteca de Edición también está aquí."""
        vertical = set(dl.panels(dl.workspace("Vertical")))
        self.assertLessEqual(set(dl.panels(dl.workspace("Edición"))), vertical)


def d_panels(node):
    return dl.panels(node)


class QtInSpanish(unittest.TestCase):
    """Los textos propios de Qt (botones de los avisos, clic derecho en un campo, cerrar pestaña) también en español."""

    def test_standard_buttons_and_text_menu_are_in_spanish(self):
        from PySide6.QtWidgets import QLineEdit, QMessageBox
        from editor.app import install_qt_spanish
        app = QApplication.instance() or QApplication([])
        tr = install_qt_spanish(app)
        self.assertIsNotNone(tr)
        self.addCleanup(app.removeTranslator, tr)
        box = QMessageBox()
        box.setStandardButtons(QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel)
        self.assertEqual(sorted(b.text() for b in box.buttons()), ["Cancelar", "Guardar"])
        field = QLineEdit()
        menu = field.createStandardContextMenu()
        self.assertTrue(any(a.text().startswith("&Copiar") for a in menu.actions()))


if __name__ == "__main__":
    unittest.main()
