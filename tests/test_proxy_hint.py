"""Al importar un video pesado para el equipo (según su presupuesto), se ofrecen proxies una vez, sin bloquear."""
import unittest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan este archivo
    raise unittest.SkipTest("PySide6 no está instalado")

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from pyedit import budget  # noqa: E402
from pyedit.core import _bin  # noqa: E402

app = QApplication.instance() or QApplication([])


def pump(seconds: float, until=None) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if until is not None and until():
            return
        time.sleep(0.01)


class ProxyHint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)   # Origen puede tener abierto un video
        cls.uhd = os.path.join(cls.tmp.name, "toma_4k.mp4")
        cls.hd = os.path.join(cls.tmp.name, "toma_720.mp4")
        for path, size in ((cls.uhd, "3840x2160"), (cls.hd, "1280x720")):
            subprocess.run([_bin("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", f"color=gray:s={size}:d=0.2:r=30",
                            "-c:v", "libx264", "-preset", "ultrafast", path], check=True)

    @classmethod
    def tearDownClass(cls):
        budget.reset()
        cls.tmp.cleanup()

    def window(self):
        from editor.main_window import MainWindow
        w = MainWindow(os.path.join(self.tmp.name, f"datos{time.time_ns()}"), None)
        w.set_use_proxies(False)
        return w

    def boxes(self, w):
        return [b for b in w.findChildren(QMessageBox) if b.isVisible()]

    def test_light_machine_is_offered_proxies_for_4k_once(self):
        budget.reset(budget.classify(4096, 4))
        w = self.window()
        try:
            w.import_paths([self.hd])
            pump(1.5)
            self.assertEqual(self.boxes(w), [])                         # 720p: no hace falta
            w.import_paths([self.uhd])
            pump(8.0, until=lambda: bool(self.boxes(w)))
            [box] = self.boxes(w)
            self.assertIn("toma_4k.mp4", box.text())
            self.assertIn("3840×2160", box.text())
            yes = next(b for b in box.buttons() if b.text() == "Crear proxies")
            yes.click()
            pump(0.5)
            self.assertTrue(w.use_proxies)
            w.set_use_proxies(False)
            w.controller.project.media.remove(os.path.abspath(self.uhd))
            w.import_paths([self.uhd])
            pump(1.5)
            self.assertEqual(self.boxes(w), [])                         # una vez por sesión
        finally:
            w.set_use_proxies(False)
            w.controller.dirty = False
            w.close()

    def test_medium_machine_is_not_asked_for_1080p(self):
        budget.reset(budget.classify(16384, 16))
        w = self.window()
        try:
            w.import_paths([self.hd])
            pump(1.5)
            self.assertEqual(self.boxes(w), [])
        finally:
            w.controller.dirty = False
            w.close()


if __name__ == "__main__":
    unittest.main()
