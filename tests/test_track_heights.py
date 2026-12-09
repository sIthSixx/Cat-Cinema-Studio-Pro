"""Alto propio de cada pista: se arrastra el borde de abajo de su cabecera (con Mayús, todas las de su tipo) y el doble
clic en la cabecera la alterna entre alta y normal. Es vista, no edición: no entra en deshacer, no avisa como cambio de
la secuencia (el visor no recompone nada) y no invalida la vista previa renderizada. Los controles de siempre (botón
«Pistas», más altas / más bajas, Alt + rueda) mueven el estándar y las pistas con alto propio lo siguen."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from editor import preview_logic  # noqa: E402
from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import (GROUP_GAP, HEADER_W, MIN_TRACK_H, ONE_TRACK_MAX_H, RULER_H,  # noqa: E402
                                   TRACK_EXPANDED, TRACK_H, TimelineView)
from pyedit import Project  # noqa: E402
from pyedit.project import TClip  # noqa: E402

V1, V2, V3, A1, A2, A3 = 0, 1, 2, 3, 4, 5


try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan lo que usa Qt
    HAVE_QT = False


def make(height=700):
    c = Controller(Project(width=640, height=360, fps=30))
    c.project.clips = [TClip("v1", "video", V1, 0.0, "x.mp4", 0.0, 5.0, 10.0),
                       TClip("a1", "audio", A1, 0.0, "x.wav", 0.0, 5.0, 10.0)]
    v = TimelineView(c)
    v.pps = 60.0
    v.set_viewport(1000, height)
    return c, v


def bottom(v, track):
    return v.row_top(track) + v.row_h(track)


class Layout(unittest.TestCase):
    def test_standard_layout_is_the_same_as_before(self):
        _, v = make()
        for r, tr in enumerate(v.display_order()):                      # V3 V2 V1 | A1 A2 A3
            self.assertAlmostEqual(v.row_top(tr), RULER_H + r * TRACK_H + (GROUP_GAP if r >= 3 else 0))
            self.assertAlmostEqual(v.row_h(tr), TRACK_H)
        self.assertEqual(v.content_height(), int(RULER_H + 6 * TRACK_H + GROUP_GAP))

    def test_one_tall_track_pushes_only_what_is_below(self):
        c, v = make()
        tops = {tr: v.row_top(tr) for tr in range(6)}
        c.project.tracks[V2].height_scale = 2.0
        self.assertAlmostEqual(v.row_h(V2), 2 * TRACK_H)
        self.assertAlmostEqual(v.row_top(V3), tops[V3])                  # arriba: igual
        self.assertAlmostEqual(v.row_top(V2), tops[V2])
        for tr in (V1, A1, A2, A3):                                       # abajo: se corre lo que creció
            self.assertAlmostEqual(v.row_top(tr), tops[tr] + TRACK_H)
        y = v.row_top(V2) + 1.5 * TRACK_H                                 # la mitad de abajo de V2 sigue siendo V2
        self.assertEqual(v.track_at_y(y), V2)
        x, cy, w, h = v.clip_rect(c.project.clips[0])
        self.assertAlmostEqual(h, v.row_h(V1) - 4)


class Grab(unittest.TestCase):
    def test_edge_only_in_the_header_column(self):
        _, v = make()
        y = bottom(v, V2)
        hit = v.hit(HEADER_W / 2, y)
        self.assertEqual((hit.kind, hit.track), ("track_height", V2))
        self.assertEqual(v.cursor_for(HEADER_W / 2, y + 3), "row_resize")
        self.assertNotEqual(v.hit(HEADER_W + 40, y).kind, "track_height")    # sobre los clips no: ahí se edita
        self.assertNotEqual(v.hit(HEADER_W / 2, y - 12).kind, "track_height")

    def test_drag_changes_only_that_track_and_the_edge_follows_the_mouse(self):
        c, v = make()
        top = v.row_top(V2)
        y0 = bottom(v, V2) + 2                                           # agarrado un poco por debajo de la línea
        v.press(HEADER_W / 2, y0)
        v.drag(HEADER_W / 2, y0 + 40)
        self.assertAlmostEqual(v.row_h(V2), TRACK_H + 40, places=0)
        self.assertAlmostEqual(v.row_top(V2), top)                         # lo de arriba no se mueve
        self.assertAlmostEqual(bottom(v, V2), y0 - 2 + 40, places=0)        # sin salto: el desfase del clic se respeta
        for tr in (V1, V3, A1, A2, A3):
            self.assertAlmostEqual(v.row_h(tr), TRACK_H)
        v.release(HEADER_W / 2, y0 + 40)
        self.assertIsNone(v.mode)

    def test_limits(self):
        _, v = make()
        y0 = bottom(v, A1)
        v.press(HEADER_W / 2, y0)
        v.drag(HEADER_W / 2, y0 - 500)
        self.assertAlmostEqual(v.row_h(A1), MIN_TRACK_H)
        v.drag(HEADER_W / 2, y0 + 900)
        self.assertAlmostEqual(v.row_h(A1), ONE_TRACK_MAX_H)
        v.release(HEADER_W / 2, y0 + 900)

    def test_shift_drag_makes_all_of_its_kind_equal(self):
        _, v = make()
        top_a1 = v.row_top(A1)
        y0 = bottom(v, A2)
        v.press(HEADER_W / 2, y0, shift=True)
        v.drag(HEADER_W / 2, y0 + 30)
        for tr in (A1, A2, A3):
            self.assertAlmostEqual(v.row_h(tr), TRACK_H + 15, places=0)      # dos pistas hasta el borde: 30 / 2
        self.assertAlmostEqual(v.row_top(A1), top_a1)
        self.assertAlmostEqual(bottom(v, A2), y0 + 30, places=0)
        for tr in (V1, V2, V3):
            self.assertAlmostEqual(v.row_h(tr), TRACK_H)
        v.release(HEADER_W / 2, y0 + 30)

    def test_escape_puts_everything_back(self):
        c, v = make()
        y0 = bottom(v, V1)
        v.press(HEADER_W / 2, y0)
        v.drag(HEADER_W / 2, y0 + 60)
        v.cancel()
        self.assertEqual([t.height_scale for t in c.project.tracks], [1.0] * 6)
        self.assertFalse(c.dirty)

    def test_no_feedback_when_scrolled_to_the_bottom(self):
        """Con la vista desplazada hasta abajo, achicar una pista no se «come» sola: sigue al ratón y nada más."""
        _, v = make(height=220)
        v.scroll_y_to(10_000)
        y0 = bottom(v, A2)
        v.press(HEADER_W / 2, y0)
        for k in range(1, 6):
            v.drag(HEADER_W / 2, y0 - 2 * k)
        self.assertAlmostEqual(v.row_h(A2), TRACK_H - 10, places=0)
        v.release(HEADER_W / 2, y0 - 10)
        self.assertLessEqual(v.scroll_y, v.max_scroll_y())               # al soltar, el desplazamiento se ajusta


class OnlyView(unittest.TestCase):
    """No toca la optimización: sin deshacer, sin «cambió la secuencia», sin perder la vista previa renderizada."""

    def drag_v1(self, c, v, dy=50):
        y0 = bottom(v, V1)
        v.press(HEADER_W / 2, y0)
        v.drag(HEADER_W / 2, y0 + dy)
        v.release(HEADER_W / 2, y0 + dy)

    def test_no_undo_and_no_project_events(self):
        c, v = make()
        events = []
        c.subscribe(events.append)
        self.drag_v1(c, v)
        self.assertEqual(events, ["title"])                              # solo la marca de «sin guardar», una vez
        self.assertFalse(c.can_undo)
        self.assertTrue(c.dirty)

    def test_undo_of_an_edit_keeps_the_heights(self):
        c, v = make()
        with c.transaction("Mover"):
            c.project.clips[0].start = 2.0
        self.drag_v1(c, v)
        scale = c.project.tracks[V1].height_scale
        self.assertNotEqual(scale, 1.0)
        c.undo()
        self.assertAlmostEqual(c.project.clips[0].start, 0.0)
        self.assertEqual(c.project.tracks[V1].height_scale, scale)
        c.redo()
        self.assertAlmostEqual(c.project.clips[0].start, 2.0)
        self.assertEqual(c.project.tracks[V1].height_scale, scale)

    def test_rendered_preview_still_valid(self):
        c, v = make()
        sig = preview_logic.signature(c.project)
        self.drag_v1(c, v)
        self.assertEqual(preview_logic.signature(c.project), sig)

    def test_projects_without_own_heights_are_saved_exactly_as_before(self):
        c, _ = make()
        self.assertTrue(all("height_scale" not in t for t in c.project.to_dict()["tracks"]))
        c.project.tracks[A1].height_scale = 2.0
        data = c.project.to_dict()["tracks"]
        self.assertEqual(data[A1]["height_scale"], 2.0)
        self.assertTrue(all("height_scale" not in t for i, t in enumerate(data) if i != A1))


class Saved(unittest.TestCase):
    def test_round_trip_and_old_projects(self):
        c, _ = make()
        c.project.tracks[A1].height_scale = 2.5
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.ccsp")
            c.project.save(path)
            back = Project.load(path)
        self.assertEqual([t.height_scale for t in back.tracks], [1.0, 1.0, 1.0, 2.5, 1.0, 1.0])
        old = Project.from_dict({"tracks": [{"name": "V1", "kind": "video"}, {"name": "A1", "kind": "audio"}]})
        self.assertEqual([t.height_scale for t in old.tracks], [1.0, 1.0])


class StandardControls(unittest.TestCase):
    def test_taller_shorter_and_fit_keep_the_proportion(self):
        c, v = make()
        c.project.tracks[V1].height_scale = 2.0
        v.zoom_tracks(1.25)
        self.assertAlmostEqual(v.row_h(V1), 2 * v.row_h(V2))
        v.fit_tracks()
        self.assertLessEqual(v.content_height(), v.height)
        self.assertAlmostEqual(v.row_h(V1), 2 * v.row_h(V2))

    def test_double_click_toggles_tall_and_standard(self):
        c, v = make()
        v.toggle_track_height(V2)
        self.assertEqual(c.project.tracks[V2].height_scale, TRACK_EXPANDED)
        v.toggle_track_height(V2)
        self.assertEqual(c.project.tracks[V2].height_scale, 1.0)
        v.toggle_track_height(A3, all_kind=True)
        self.assertEqual([t.height_scale for t in c.project.tracks], [1.0, 1.0, 1.0] + [TRACK_EXPANDED] * 3)
        self.assertFalse(c.can_undo)


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class Widget(unittest.TestCase):
    """La ventana de verdad: el botón «Pistas» devuelve todo al estándar; el doble clic en la cabecera alterna."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from editor.theme import THEMES
        from editor.timeline_widget import TimelinePanel
        from pyedit.media import MediaCache
        self.tmp = tempfile.TemporaryDirectory()
        self.c, _ = make()
        self.panel = TimelinePanel(self.c, MediaCache(self.tmp.name), THEMES[0])
        self.panel.resize(1100, 420)
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_fit_button_goes_back_to_the_standard(self):
        canvas = self.panel.canvas
        self.c.project.tracks[A1].height_scale = 3.0
        canvas.fit_tracks()
        self.assertEqual([t.height_scale for t in self.c.project.tracks], [1.0] * 6)
        self.assertLessEqual(canvas.view.content_height(), canvas.view.height)
        self.assertTrue(canvas.auto_fit_tracks)

    def test_cursor_on_the_header_edge(self):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        canvas = self.panel.canvas
        pos = QPointF(HEADER_W / 2, bottom(canvas.view, V2))
        self.app.sendEvent(canvas, QMouseEvent(QEvent.Type.MouseMove, pos, canvas.mapToGlobal(pos), Qt.MouseButton.NoButton,
                                               Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(canvas.cursor().shape(), Qt.CursorShape.SplitVCursor)

    def test_mouse_drag_on_the_header_edge(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        canvas = self.panel.canvas
        v = canvas.view
        x, y = int(HEADER_W / 2), int(bottom(v, V2))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
        QTest.mouseMove(canvas, QPoint(x, y + 30))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y + 30))
        self.assertGreater(self.c.project.tracks[V2].height_scale, 1.0)
        self.assertFalse(canvas.auto_fit_tracks)                          # el ajuste automático ya no lo deshace
        self.assertFalse(self.c.can_undo)
        y_mid = int(v.row_top(A2) + v.row_h(A2) / 2)
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(12, y_mid))
        self.assertEqual(self.c.project.tracks[A2].height_scale, TRACK_EXPANDED)


if __name__ == "__main__":
    unittest.main()
