"""Herramienta Texto: se activa (T), se dibuja un recuadro en el monitor de Programa, al soltar el texto ya está en la
línea de tiempo y se escribe ahí mismo. Clic sobre un texto = editarlo. Todo es un solo paso de deshacer."""
import unittest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan este archivo
    raise unittest.SkipTest("PySide6 no está instalado")

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])


class TextTool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.clip = os.path.join(cls.tmp.name, "c.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30",
                        "-t", "6", "-pix_fmt", "yuv420p", cls.clip], check=True)
        from editor.main_window import MainWindow
        cls.w = MainWindow(os.path.join(cls.tmp.name, "data"), None)
        cls.w.resize(1400, 850)
        cls.w.show()
        cls.c = cls.w.controller
        cls.c.insert_media(cls.clip, 0, 0.0)
        app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.c.dirty = False
        cls.w.close()
        cls.tmp.cleanup()

    def setUp(self):
        self.c.set_playhead(1.0)
        self.c.set_tool("text")
        app.processEvents()
        self.tt = self.w.text_tool

    def tearDown(self):
        if self.tt.editing:
            self.tt.finish()
        self.c.set_tool("select")
        for clip in [x for x in self.c.project.clips if x.kind == "text"]:
            self.c.project.clips.remove(clip)
        self.c.notify("project")

    def texts(self):
        return [x for x in self.c.project.clips if x.kind == "text"]

    def mouse(self, kind, pt):
        btn = Qt.MouseButton.LeftButton
        QApplication.sendEvent(self.tt, QMouseEvent(kind, pt, pt, btn, Qt.MouseButton.NoButton
                                                    if kind == QEvent.Type.MouseButtonRelease else btn,
                                                    Qt.KeyboardModifier.NoModifier))

    def drag(self, fa, fb):
        fr = self.w.program.stage.frame_rect()
        a = QPointF(fr.x() + fr.width() * fa[0], fr.y() + fr.height() * fa[1])
        b = QPointF(fr.x() + fr.width() * fb[0], fr.y() + fr.height() * fb[1])
        self.mouse(QEvent.Type.MouseButtonPress, a)
        self.mouse(QEvent.Type.MouseMove, (a + b) / 2)
        self.mouse(QEvent.Type.MouseButtonRelease, b)
        app.processEvents()
        return a, b

    def test_the_text_button_is_a_tool(self):
        self.assertTrue(self.w.tools.btn_text.isCheckable())
        self.assertTrue(self.w.tools.btn_text.isChecked())
        self.assertTrue(self.tt.isVisible())
        self.assertEqual(self.c.timeline_tool, "select")         # en la línea de tiempo selecciona como siempre
        self.assertEqual(self.texts(), [])                       # activarla no crea nada

    def test_drawing_a_box_creates_the_text_and_you_type_in_the_viewer(self):
        undo = len(self.c._undo)
        self.drag((0.1, 0.6), (0.5, 0.8))
        texts = self.texts()
        self.assertEqual(len(texts), 1)                          # al soltar ya está en la línea de tiempo
        t = texts[0]
        self.assertAlmostEqual(t.start, 1.0, places=3)           # en el cabezal
        video = [x for x in self.c.project.clips if x.kind == "video"][0]
        self.assertGreater(t.track, video.track)                 # por encima del video, sin pisarlo
        self.assertIn(video, self.c.project.clips)
        self.assertTrue(self.tt.editor.isVisible())
        QTest.keyClicks(self.tt.editor, "uno dos tres cuatro cinco seis siete ocho nueve diez once doce")
        QTest.keyClick(self.tt.editor, Qt.Key.Key_Escape)
        t = self.texts()[0]
        self.assertIn("\n", t.text)                              # el recuadro de párrafo parte las líneas
        self.assertEqual(t.text.replace("\n", " "), "uno dos tres cuatro cinco seis siete ocho nueve diez once doce")
        self.assertFalse(self.tt.editor.isVisible())
        self.assertEqual(len(self.c._undo), undo + 1)            # crear y escribir: un solo paso
        from editor.text_tool import text_rect
        x, y, _, _ = text_rect(t, self.c.project, 0.0)
        self.assertAlmostEqual(x / self.c.project.width, 0.1, delta=0.01)   # donde empezaste el recuadro
        self.assertAlmostEqual(y / self.c.project.height, 0.6, delta=0.01)
        self.c.undo()
        self.assertEqual(self.texts(), [])

    def test_an_empty_text_is_not_created(self):
        undo = len(self.c._undo)
        self.drag((0.2, 0.2), (0.6, 0.4))
        self.assertEqual(len(self.texts()), 1)
        QTest.keyClick(self.tt.editor, Qt.Key.Key_Escape)
        self.assertEqual(self.texts(), [])
        self.assertEqual(len(self.c._undo), undo)

    def test_clicking_a_text_edits_it(self):
        self.drag((0.1, 0.3), (0.6, 0.45))
        QTest.keyClicks(self.tt.editor, "Hola")
        QTest.keyClick(self.tt.editor, Qt.Key.Key_Escape)
        t = self.texts()[0]
        from editor.text_tool import text_rect
        x, y, w, h = text_rect(t, self.c.project, 0.0)
        pt = self.tt.to_view(x + w / 2, y + h / 2)
        self.assertIs(self.tt.text_at(pt), t)
        self.mouse(QEvent.Type.MouseButtonPress, pt)
        self.mouse(QEvent.Type.MouseButtonRelease, pt)
        self.assertTrue(self.tt.editor.isVisible())
        self.assertEqual(self.tt.editor.toPlainText(), "Hola")
        self.assertEqual(len(self.texts()), 1)                   # editar no crea otro
        QTest.keyClicks(self.tt.editor, " mundo")
        QTest.keyClick(self.tt.editor, Qt.Key.Key_Escape)
        self.assertEqual(self.texts()[0].text, "Hola mundo")
        self.tt.edit(t.id)                                       # vaciarlo deja el texto de antes
        self.tt.editor.clear()
        self.tt.finish()
        self.assertEqual(self.texts()[0].text, "Hola mundo")

    def make_text(self, word="Mover"):
        self.drag((0.1, 0.3), (0.6, 0.45))
        QTest.keyClicks(self.tt.editor, word)
        QTest.keyClick(self.tt.editor, Qt.Key.Key_Escape)
        return self.texts()[0]

    def grab_and_move(self, widget, t, dx_frac, dy_frac):
        from editor.text_tool import text_rect
        x, y, w, h = text_rect(t, self.c.project, 0.0)
        a = self.tt.to_view(x + w / 2, y + h / 2)
        b = self.tt.to_view(x + w / 2 + dx_frac * self.c.project.width, y + h / 2 + dy_frac * self.c.project.height)
        btn = Qt.MouseButton.LeftButton
        for kind, pt in ((QEvent.Type.MouseButtonPress, a), (QEvent.Type.MouseMove, (a + b) / 2),
                         (QEvent.Type.MouseMove, b), (QEvent.Type.MouseButtonRelease, b)):
            QApplication.sendEvent(widget, QMouseEvent(kind, pt, pt, btn, Qt.MouseButton.NoButton
                                                       if kind == QEvent.Type.MouseButtonRelease else btn,
                                                       Qt.KeyboardModifier.NoModifier))
        app.processEvents()
        return x, y

    def test_grabbing_a_text_with_the_selection_tool_moves_it(self):
        from editor.text_tool import text_rect
        t = self.make_text()
        self.c.set_tool("select")
        app.processEvents()
        video = [x for x in self.c.project.clips if x.kind == "video"][0]
        self.c.select([video.id])                                # aunque el video esté seleccionado, el texto va encima
        undo = len(self.c._undo)
        x0, y0 = self.grab_and_move(self.w.program.transform, t, 0.2, 0.25)
        t = self.texts()[0]
        x1, y1, _, _ = text_rect(t, self.c.project, 0.0)
        self.assertAlmostEqual((x1 - x0) / self.c.project.width, 0.2, delta=0.01)
        self.assertAlmostEqual((y1 - y0) / self.c.project.height, 0.25, delta=0.01)
        self.assertEqual(len(self.c._undo), undo + 1)            # todo el arrastre: un paso
        self.assertEqual(self.c.selection, {t.id})
        self.assertIsNotNone(self.tt.selected_box())             # se ve su recuadro
        self.assertEqual(video.src_in, [x for x in self.c.project.clips if x.kind == "video"][0].src_in)
        self.c.undo()
        x2, y2, _, _ = text_rect(self.texts()[0], self.c.project, 0.0)
        self.assertAlmostEqual(x2, x0, places=3)

    def test_while_dragging_the_text_is_drawn_live_and_kept_inside_the_frame(self):
        from PySide6.QtGui import QImage, QPainter
        from editor.text_tool import text_rect
        t = self.make_text("Vivo")
        x, y, w, h = text_rect(t, self.c.project, 0.0)
        a = self.tt.to_view(x + w / 2, y + h / 2)
        self.assertTrue(self.tt.begin_move(a))
        fr = self.w.program.stage.frame_rect()
        self.tt.move_to(QPointF(fr.right() + 400, a.y()))       # mucho más allá del borde derecho
        self.assertEqual(self.texts()[0].text, "")               # el render deja de dibujarlo (sin retraso ni doble)
        img = QImage(self.w.program.transform.size(), QImage.Format.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        self.assertTrue(self.tt.paint_moving(p))                 # lo dibuja la capa, al instante
        p.end()
        outside = [img.pixelColor(xx, yy).alpha() for xx in range(fr.right() + 2, min(img.width(), fr.right() + 300), 3)
                   for yy in range(max(0, int(a.y()) - 20), min(img.height(), int(a.y()) + 20), 3)]
        self.assertFalse(any(outside))                           # nada fuera del cuadro
        self.tt.end_move()
        self.assertEqual(self.texts()[0].text, "Vivo")           # al soltar vuelve a estar en el clip

    def test_dragging_a_text_with_the_text_tool_moves_it_instead_of_drawing(self):
        from editor.text_tool import text_rect
        t = self.make_text()
        x0, y0 = self.grab_and_move(self.tt, t, -0.05, 0.3)
        self.assertEqual(len(self.texts()), 1)                   # no crea otro texto
        self.assertFalse(self.tt.editor.isVisible())             # ni se pone a escribir
        x1, y1, _, _ = text_rect(self.texts()[0], self.c.project, 0.0)
        self.assertAlmostEqual((y1 - y0) / self.c.project.height, 0.3, delta=0.01)

    def test_double_click_with_the_selection_tool_edits_the_text(self):
        self.drag((0.1, 0.3), (0.6, 0.45))
        QTest.keyClicks(self.tt.editor, "Doble")
        QTest.keyClick(self.tt.editor, Qt.Key.Key_Escape)
        self.c.set_tool("select")
        app.processEvents()
        t = self.texts()[0]
        from editor.text_tool import text_rect
        x, y, w, h = text_rect(t, self.c.project, 0.0)
        self.assertTrue(self.w._text_double_click(self.tt.to_view(x + w / 2, y + h / 2)))
        self.assertTrue(self.tt.editor.isVisible())
        self.tt.finish()
        self.assertFalse(self.w._text_double_click(self.tt.to_view(2, 2)))   # fuera del texto: pantalla completa, como siempre


if __name__ == "__main__":
    unittest.main()
