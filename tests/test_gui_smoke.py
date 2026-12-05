"""
Prueba de humo con Qt REAL (sin pantalla: QT_QPA_PLATFORM=offscreen). Se omite si PySide6 no está instalado.
Ejecútala en tu PC:  python -m unittest tests.test_gui_smoke -v
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except Exception:                                              # noqa: BLE001 - sin PySide6 o sin librerías del sistema
    HAVE_QT = False

SKIP_ACTIONS = ("Salir", "Nuevo", "Abrir", "Guardar", "Importar", "Exportar medios", "Preferencias", "Acerca",
                "Atajos", "Información", "Editar espacios", "Personalizar", "Maximizar")


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class GuiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.clip = str(d / "clip.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", cls.clip], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def window(self):
        from editor.main_window import MainWindow
        w = MainWindow(os.path.join(self.tmp.name, "data"), None)
        self.addCleanup(w.close)
        w.show()
        self.app.processEvents()
        return w

    def test_builds_and_has_the_premiere_layout(self):
        w = self.window()
        from editor import dock_logic as dl
        for key in ("source", "program", "project", "timeline", "tools", "meters", "props", "controls"):
            self.assertTrue(w.host.is_open(key), key)
        self.assertEqual(list(w.header.buttons), list(dl.PAGES))
        self.assertTrue(w.header.btn_export.isVisible())
        # el botón Exportar está a la derecha y las páginas centradas
        self.assertGreater(w.header.right.geometry().left(), w.header.center.geometry().right())
        centre = w.header.center.geometry().center().x()
        self.assertLess(abs(centre - w.header.width() / 2), 3)

    def test_import_edit_and_every_menu_action(self):
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        w._add_to_end(self.clip)
        self.assertGreater(len(w.controller.project.clips), 0)
        w.controller.set_playhead(1.0)
        w.controller.select([w.controller.project.clips[0].id])
        for act in w.findChildren(QAction):
            if not act.text() or any(act.text().startswith(x) for x in SKIP_ACTIONS) or not act.isEnabled():
                continue
            if act.menu() is not None:
                continue
            act.trigger()
            self.app.processEvents()
        from editor import dock_logic as dl
        for name in dl.WORKSPACES:
            w.set_workspace(name)
            self.app.processEvents()

    def test_paint_everything_to_an_image(self):
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        w.controller.add_marker("m")
        self.app.processEvents()
        img = w.grab().toImage()
        self.assertGreater(img.width(), 400)
        tl = w.timeline.canvas.grab().toImage()
        self.assertFalse(tl.isNull())

    def test_shuttle_and_playback_state(self):
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        w.engine.shuttle(1)
        w.engine.shuttle(1)
        self.assertEqual(w.engine.rate, 2.0)
        w.engine.pause()
        self.assertEqual(w.engine.rate, 1.0)
        w.controller.set_playhead(1.0)
        w.engine.shuttle(-1)
        self.assertTrue(w.engine.playing)
        w.engine.pause()

    def test_settings_and_export_dialogs_open(self):
        from editor.dialogs import ExportDialog, SequenceDialog, SettingsDialog
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        for dlg in (SettingsDialog(w.settings, w), SequenceDialog(w, 1920, 1080, 30.0),
                    ExportDialog(w.controller, w.settings, w)):
            self.assertTrue(dlg.windowTitle())
            dlg.deleteLater()

    def test_export_dialog_enhance_tab_presets_and_range(self):
        """Pestaña «Mejora de video»: activar, preset de fábrica, edición manual, rango personalizado, preset propio."""
        from editor import enhance_logic as el
        from editor.dialogs import ExportDialog, SettingsDialog
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        dlg = ExportDialog(w.controller, w.settings, w)
        self.addCleanup(dlg.deleteLater)
        self.assertFalse(dlg.enh_on.isChecked())                         # la mejora es opcional: arranca apagada
        self.assertFalse(dlg.enh_body.isEnabled())
        dlg.enh_on.setChecked(True)
        self.assertTrue(dlg.enh_body.isEnabled())
        dlg.e_engine.setCurrentIndex(dlg.e_engine.findData("classic"))
        dlg.e_target.setCurrentText("1080p")
        dlg.e_preset.setCurrentText("Detalle")
        dlg._enhance_preset_chosen()
        es = dlg._gather_enhance()
        self.assertEqual((es.sharp, es.grain), (30, 8))
        dlg.e_sharp.setValue(10)
        self.assertEqual(dlg.e_preset.currentText(), "Manual")
        dlg.range.setCurrentIndex(dlg.range.findData(el.RANGE_CUSTOM))
        dlg.r_start.setText("0:00:00.5")
        dlg.r_end.setText("0:00:01.5")
        self.assertEqual(dlg._selected_range(), (0.5, 1.5))
        dlg.r_end.setText("0:00:00.1")
        with self.assertRaises(ValueError):
            dlg._selected_range()
        saved = dlg.store.save("Prueba GUI", dlg.preset.currentText(), dlg._gather_enhance())
        dlg._fill_presets(saved)
        dlg.e_sharp.setValue(0)
        dlg._preset_chosen()
        self.assertEqual(dlg.e_sharp.value(), 10)
        self.assertTrue(dlg.store.delete("Prueba GUI"))
        sd = SettingsDialog(w.settings, w)
        self.addCleanup(sd.deleteLater)
        sd.enh_power.setCurrentText("Eco")
        sd._save()
        self.assertEqual(el.global_prefs(w.settings).power, "Eco")

    def test_media_strip_source_monitor_and_drag_payload(self):
        """Línea de tiempo reutilizable (monitor de origen) y carga útil de arrastre; se dibuja sin errores."""
        from editor import drag_logic as dl
        from editor.strip_widget import MediaStrip
        w = self.window()
        w.import_paths([self.clip])
        self.assertIsNotNone(w.source.strip)
        strip = MediaStrip(w.cache, "Negro Cyber")
        strip.resize(600, 100)
        strip.set_media(self.clip, 3.0, True, True)
        strip.set_marks(0.5, 2.0)
        strip.set_position(1.0)
        self.assertFalse(strip.grab().isNull())
        strip.view.zoom_at(300, 8.0)
        self.assertFalse(strip.grab().isNull())
        w.source.load(self.clip)
        self.app.processEvents()
        w.source.marks.in_ms, w.source.marks.out_ms = 500, 1500
        payload = w.source.drag_payload("audio")
        self.assertEqual((payload.mode, payload.src_in, payload.src_out), ("audio", 0.5, 1.5))
        self.assertEqual(dl.DragPayload.from_bytes(payload.to_bytes()), payload)
        w.timeline.canvas.view.drop_payload(self.clip, 200, 80, "video", 0.5, 1.5)
        self.assertEqual([c.kind for c in w.controller.project.clips], ["video"])

    def test_effect_controls_panel_and_overlay(self):
        """Controles del clip: panel con keyframes y controles directos del monitor (Qt real)."""
        from pyedit import motion
        w = self.window()
        w.import_paths([self.clip])
        w.controller.insert_media(self.clip, 0, 0.0)
        vid = next(c for c in w.controller.project.clips if c.kind == "video")
        w.controller.select([vid.id])
        w.controller.set_playhead(0.5)
        self.app.processEvents()
        rows = {r.row.key: r for r in w.effects._rows}
        self.assertIn("scale", rows)
        w.effects.on_stopwatch(rows["scale"], True)
        self.assertTrue(motion.is_animated(w.controller.project.clip(vid.id), "scale"))
        rows["scale"].spins["scale"].setValue(150.0)
        w.effects.flush()
        self.assertEqual(len(motion.keys(w.controller.project.clip(vid.id), "scale")), 1)
        self.assertFalse(w.program.transform.grab().isNull())
        w.controller.undo()
        w.controller.undo()


if __name__ == "__main__":
    unittest.main()
