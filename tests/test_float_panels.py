"""Paneles desacoplados en su propia ventana (p. ej. el Programa en una segunda pantalla) y paneles que nunca se
aplastan unos sobre otros."""
import unittest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan este archivo
    raise unittest.SkipTest("PySide6 no está instalado")

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

from editor import dock_logic as dl  # noqa: E402
from editor.dock_host import DockHost  # noqa: E402

app = QApplication.instance() or QApplication([])


def _panels():
    out = {}
    for key in dl.PANEL_KEYS:
        w = QWidget()
        QVBoxLayout(w).addWidget(QLabel(key))
        out[key] = w
    return out


class FloatTest(unittest.TestCase):
    def setUp(self):
        self.host = DockHost(_panels())
        self.host.resize(1200, 700)
        self.host.set_tree(dl.workspace("Edición"))
        self.host.show()
        app.processEvents()

    def tearDown(self):
        self.host.dock_all()
        self.host.close()

    def test_float_and_dock_back_to_the_same_place(self):
        before = self.host.tree()
        self.host.float_panel("program")
        self.assertTrue(self.host.is_floating("program"))
        self.assertFalse(dl.contains(self.host.tree(), "program"))
        self.assertTrue(self.host.is_open("program"))
        win = self.host._floating["program"]
        self.assertTrue(win.isVisible())
        self.assertIs(self.host.panel_widget("program").window(), win)
        win.close()
        app.processEvents()
        self.assertFalse(self.host.is_floating("program"))
        self.assertEqual(self.host.tree(), before)

    def test_floating_panel_survives_a_workspace_change(self):
        self.host.float_panel("program")
        self.host.set_tree(dl.workspace("Recorte"))
        self.assertFalse(dl.contains(self.host.tree(), "program"))    # sigue en su ventana
        self.assertTrue(self.host.is_floating("program"))
        self.host.dock("program")
        self.assertTrue(dl.contains(self.host.tree(), "program"))

    def test_close_panel_on_a_floating_one_docks_it(self):
        self.host.float_panel("props")
        self.host.close_panel("props")
        self.assertFalse(self.host.is_floating("props"))
        self.assertTrue(dl.contains(self.host.tree(), "props"))

    def test_open_panel_raises_its_window(self):
        self.host.float_panel("program")
        self.host.open_panel("program")
        self.assertTrue(self.host.is_floating("program"))


class NoOverlapTest(unittest.TestCase):
    def test_group_never_shrinks_below_what_its_panel_needs(self):
        panels = _panels()
        big = QWidget()
        big.setMinimumSize(300, 200)
        panels["essential"] = big
        host = DockHost(panels)
        host.set_tree(dl.workspace("Audio"))
        host.resize(1000, 600)
        host.show()
        app.processEvents()
        group = next(g for g in host._groups if "essential" in g.keys)
        self.assertGreaterEqual(group.minimumSizeHint().width(), 300)
        tools = next(g for g in host._groups if g.keys == ["tools"])
        self.assertLessEqual(tools.minimumSizeHint().height(), 40)        # columnas finas: nunca empujan
        host.close()


if __name__ == "__main__":
    unittest.main()
