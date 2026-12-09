"""La ventana de Cat Clipper: mapa del directo, tarjetas de momentos, marcar/desmarcar y ver en Origen."""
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

from editor.clipper_dialog import ClipperDialog, _downsample  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import clipper  # noqa: E402

try:
    import numpy as np
except Exception:                                      # noqa: BLE001
    np = None

app = QApplication.instance() or QApplication([])


@unittest.skipIf(np is None, "sin numpy")
class ClipperWindowTest(unittest.TestCase):
    def setUp(self):
        self.opened = []
        self.window = SimpleNamespace(controller=Controller(), _say=lambda text: None,
                                      _open_in_source=lambda path, ms, show=False: self.opened.append((path, ms)))
        self.d = ClipperDialog(self.window, "directo.mp4")
        n = int(600 / clipper.STEP)
        self.sig = clipper.Signals(600.0, np.full(n, -30.0, np.float32), np.zeros(n, np.float32))
        self.found = [clipper.Highlight(100, 130, 118, 9.0, ["Gritos"], "Uno"),
                      clipper.Highlight(400, 430, 418, 6.0, ["Risas"])]

    def tearDown(self):
        self.d.done(0)

    def test_starts_on_the_guide_and_only_search_is_possible(self):
        self.assertEqual(self.d.pages.currentIndex(), 0)
        self.assertTrue(self.d.find_btn.isEnabled())
        self.assertFalse(self.d.export_btn.isEnabled())
        self.assertTrue(self.d.folder.text().endswith("directo - Cat Clipper"))

    def test_results_fill_map_and_cards(self):
        self.d._on_finished("find", (self.found, self.sig, [0.0] * 1200, {}))
        self.assertEqual(self.d.pages.currentIndex(), 1)
        self.assertEqual(len(self.d.rows), 2)
        self.assertEqual(self.d.export_btn.text(), "Editar y exportar 2 clip(s)")
        self.d.rows[0].check.setChecked(False)
        self.assertEqual(self.d._checked(), [self.found[1]])
        self.assertEqual(self.d.map.checked, [False, True])
        self.d._check_all(False)
        self.assertFalse(self.d.export_btn.isEnabled())
        self.d.map.picked.emit(1)                                   # clic en el mapa = verlo en Origen
        self.assertEqual(self.opened[-1], ("directo.mp4", 400000))
        self.assertEqual(self.d.map.current, 1)

    def test_format_sets_the_duration_range(self):
        self.d.fmt_buttons[1].click()
        self.assertEqual(self.d.length.value(), clipper.FORMATS["horizontal"][0])
        self.assertTrue(self.d.follow.isHidden())                   # seguir personas es solo para shorts
        self.d.fmt_buttons[0].click()
        self.assertEqual(self.d.length.value(), clipper.FORMATS["short"][0])
        self.assertEqual(self.d._formats(), ("short",))

    def test_downsample_keeps_the_peaks(self):
        curve = [0.0] * 10000
        curve[4321] = 5.0
        small = _downsample(curve, 100)
        self.assertEqual(len(small), 100)
        self.assertEqual(max(small), 5.0)


if __name__ == "__main__":
    unittest.main()
