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
from unittest import mock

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


def no_modal_dialogs():
    """Parchea los diálogos modales de Qt para que respondan «Cancelar» al momento."""
    from contextlib import ExitStack
    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMenu, QMessageBox
    stack = ExitStack()
    cancel = QMessageBox.StandardButton.Cancel
    for name in ("question", "warning", "information", "critical"):
        stack.enter_context(mock.patch.object(QMessageBox, name, return_value=cancel))
    stack.enter_context(mock.patch.object(QMessageBox, "exec", return_value=int(cancel.value)))
    for name in ("getOpenFileName", "getOpenFileNames", "getSaveFileName"):
        stack.enter_context(mock.patch.object(QFileDialog, name, return_value=("", "")))
    stack.enter_context(mock.patch.object(QFileDialog, "getExistingDirectory", return_value=""))
    for name in ("getText", "getItem", "getInt", "getDouble", "getMultiLineText"):
        stack.enter_context(mock.patch.object(QInputDialog, name, return_value=("", False)))
    stack.enter_context(mock.patch.object(QDialog, "exec", return_value=0))
    stack.enter_context(mock.patch.object(QMenu, "exec", return_value=None))
    return stack


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class GuiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)   # Windows: un proxy a medio escribir sigue abierto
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
        w.settings.set("capture_folder", os.path.join(self.tmp.name, "capturas"))   # nunca en Imágenes del usuario
        def close():
            w.controller.dirty = False          # sin el aviso «¿Guardar cambios?» (es modal y colgaría la prueba)
            w.close()
        self.addCleanup(close)
        w.resize(1600, 900)                     # tamaño de escritorio: con la ventana mínima las páginas no caben centradas
        w.show()
        self.app.processEvents()
        return w

    def test_builds_and_has_the_editing_layout(self):
        w = self.window()
        from editor import dock_logic as dl
        for key in ("program", "project", "timeline", "tools", "meters", "props", "controls", "cliptools"):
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
        errors = []                              # un error dentro de una acción de Qt solo se imprime: aquí cuenta
        old_hook = sys.excepthook
        sys.excepthook = lambda *exc: errors.append(exc)
        self.addCleanup(setattr, sys, "excepthook", old_hook)
        with no_modal_dialogs():                 # cada diálogo contesta «Cancelar» solo: si no, esperaría a alguien
            for act in w.findChildren(QAction):
                if not act.text() or any(act.text().startswith(x) for x in SKIP_ACTIONS) or not act.isEnabled():
                    continue
                if act.menu() is not None:
                    continue
                before = len(errors)
                act.trigger()
                self.app.processEvents()
                errors[before:] = [(act.text(),) + tuple(e) for e in errors[before:]]   # qué acción falló
        self.assertEqual([(e[0], repr(e[2])) for e in errors], [])
        shots = os.listdir(os.path.join(self.tmp.name, "capturas"))            # «Fotograma actual como imagen»
        self.assertTrue(shots and all(s.startswith("catcinema_fotograma_") for s in shots), shots)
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

    def test_clip_right_click_actions_fit_the_clip(self):
        """Clic derecho sobre un clip: solo lo que se le puede hacer, y la información es la de ese clip (no la del
        medio abierto en el Origen)."""
        from editor import main_window as mw
        from editor.timeline_logic import clip_action_applies
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        acts = {a.text(): a for a in w.timeline.canvas.clip_actions if a is not None}
        shown = lambda kind: [t for t, a in acts.items() if clip_action_applies(a.property("clip_kinds"), {kind})]
        self.assertIn("Estabilizar este clip…", shown("video"))
        for kind in ("audio", "text"):
            self.assertNotIn("Estabilizar este clip…", shown(kind))
            self.assertNotIn("Añadir fotograma congelado en el cabezal", shown(kind))
        self.assertNotIn("Información del medio…", shown("text"))         # un texto no tiene archivo
        clip = w.controller.project.clips[0]
        w.controller.select([clip.id])
        w.source.path = os.path.join(self.tmp.name, "otro.mp4")          # hay otro medio abierto en el Origen
        seen = []
        with mock.patch.object(mw, "show_media_info", lambda parent, c, path: seen.append(path)):
            acts["Información del medio…"].trigger()
        self.assertEqual(seen, [clip.path])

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

    def test_export_dialog_audio_only(self):
        from editor.dialogs import ExportDialog
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        dlg = ExportDialog(w.controller, w.settings, w)
        self.addCleanup(dlg.deleteLater)
        dlg.path_edit.setText(os.path.join(self.tmp.name, "salida", "mezcla.mp4"))
        dlg.enh_on.setChecked(True)                                       # aunque la mejora estuviera encendida
        dlg.container.setCurrentText("WAV (.wav) — solo audio, sin pérdida")
        self.assertTrue(dlg.path_edit.text().endswith("mezcla.wav"))
        self.assertFalse(dlg.preset.isEnabled())
        self.assertFalse(dlg.sec_enh.isEnabled())
        self.assertTrue(dlg.summary.text().startswith("Solo audio"))
        self.assertEqual(dlg.summary_rows["Tamaño"].text(), "Solo audio")
        out, _rng, _es, options = dlg._collect()
        self.assertTrue(out.endswith(".wav"))
        self.assertNotIn("enhance", options)
        dlg._set_busy(True)
        dlg._set_busy(False)
        self.assertFalse(dlg.preset.isEnabled())                          # sigue sin calidad de video
        dlg.container.setCurrentText("MP4 (.mp4) — el más compatible")
        self.assertTrue(dlg.preset.isEnabled() and dlg.sec_enh.isEnabled())
        self.assertTrue(dlg.path_edit.text().endswith("mezcla.mp4"))

    def test_export_dialog_formats_and_bitrate(self):
        from editor.dialogs import ExportDialog
        from editor.export_logic import preset_codec
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        dlg = ExportDialog(w.controller, w.settings, w)
        self.addCleanup(dlg.deleteLater)
        dlg.path_edit.setText(os.path.join(self.tmp.name, "salida", "peli.mp4"))

        def items():
            return [dlg.preset.itemText(i) for i in range(dlg.preset.count())]

        # MOV: aparece ProRes; con ProRes no hay tasa a elegir, el sonido es PCM y la mejora no aplica
        dlg.container.setCurrentText("MOV (.mov) — QuickTime; también ProRes para seguir editando")
        self.assertTrue(dlg.path_edit.text().endswith("peli.mov"))
        self.assertIn("ProRes 422 HQ (para seguir editando)", items())
        dlg.preset.setCurrentText("ProRes 422 HQ (para seguir editando)")
        self.assertTrue(dlg.rate_mode.isHidden() and dlg.audio_kbps.isHidden())
        self.assertIn("PCM", dlg.summary_rows["Códec"].text())
        self.assertFalse(dlg.sec_enh.isEnabled())
        self.assertFalse(dlg.audio_bits.isHidden())                       # PCM: la profundidad sí se elige
        dlg.audio_bits.setCurrentIndex(dlg.audio_bits.findData(24))
        self.assertIn("PCM 24 bits", dlg.summary_rows["Audio"].text())
        dlg.audio_bits.setCurrentIndex(dlg.audio_bits.findData(16))

        # GIF: solo calidades GIF, sin sonido ni tasa
        dlg.container.setCurrentText("GIF animado (.gif) — sin sonido")
        self.assertTrue(items() and all(preset_codec(n) == "gif" for n in items()))
        self.assertTrue(dlg.rate_mode.isHidden() and dlg.audio_kbps.isHidden())
        self.assertIn("GIF", dlg.summary_rows["Códec"].text())
        self.assertFalse(dlg.sec_audio.isEnabled())
        self.assertEqual(dlg.summary_rows["Audio"].text(), "Sin sonido")

        # WebM: VP9 / AV1, o el aviso si este equipo no tiene ese codificador
        dlg.container.setCurrentText("WebM (.webm) — para la web (VP9 o AV1, sonido Opus)")
        if items():
            self.assertTrue(all(preset_codec(n) in ("vp9", "av1") for n in items()))
        else:
            self.assertIn("codificador", dlg.summary_warn.text())
        self.assertTrue(dlg.sec_audio.isEnabled() and not dlg.audio_rate.isEnabled())   # Opus: siempre 48 kHz
        self.assertIn("Opus", dlg.summary_rows["Audio"].text())

        # MP4: la lista de siempre; VBR con tasa sugerida y máximo, y el sonido a elegir
        dlg.container.setCurrentText("MP4 (.mp4) — el más compatible")
        self.assertTrue(all(preset_codec(n) in ("h264", "hevc", "av1") for n in items()))
        dlg.preset.setCurrentText("Estándar (H.264)")
        self.assertFalse(dlg.rate_mode.isHidden())
        self.assertEqual([dlg.rate_mode.itemData(i) for i in range(dlg.rate_mode.count())], ["quality", "vbr", "cbr"])
        self.assertTrue(dlg.rate_row.isHidden())                         # calidad constante: sin cifras
        dlg.rate_mode.setCurrentIndex(dlg.rate_mode.findData("vbr"))
        self.assertFalse(dlg.rate_row.isHidden() or dlg.rate_max.isHidden())
        self.assertGreaterEqual(dlg.rate_kbps.value(), 1.0)
        self.assertGreater(dlg.rate_max.value(), dlg.rate_kbps.value())
        self.assertIn("MB", dlg.summary_rows["Peso aprox."].text())
        self.assertFalse(dlg.audio_kbps.isHidden())
        self.assertTrue(dlg.audio_rate.isEnabled() and dlg.audio_bits.isHidden())
        dlg.audio_kbps.setCurrentIndex(dlg.audio_kbps.findData(256))
        dlg._audio_chosen()
        dlg.audio_rate.setCurrentIndex(dlg.audio_rate.findData(44100))
        dlg.audio_channels.setCurrentIndex(dlg.audio_channels.findData(1))
        self.assertEqual(dlg.summary_rows["Audio"].text(), "AAC 256 kbps · 44,1 kHz mono")
        _out, _rng, _es, options = dlg._collect()
        self.assertTrue(_out.endswith("peli.mp4"))
        self.assertEqual(options["audio_bitrate"], "256k")
        self.assertEqual((options["audio_rate"], options["audio_channels"]), (44100, 1))
        self.assertIn("-b:v", options["video_args"])
        dlg.rate_mode.setCurrentIndex(dlg.rate_mode.findData("cbr"))
        self.assertTrue(dlg.rate_max.isHidden())
        # de vuelta a lo de siempre (las demás pruebas usan los ajustes guardados)
        dlg.rate_mode.setCurrentIndex(dlg.rate_mode.findData("quality"))
        dlg.audio_kbps.setCurrentIndex(dlg.audio_kbps.findData(192))
        dlg._audio_choice = 0
        dlg.audio_rate.setCurrentIndex(dlg.audio_rate.findData(48000))
        dlg.audio_channels.setCurrentIndex(dlg.audio_channels.findData(2))
        _out, _rng, _es, options = dlg._collect()
        for key in ("audio_rate", "audio_channels", "audio_bits"):
            self.assertNotIn(key, options)
        from editor.export_logic import render_options
        self.assertEqual(options["video_args"], render_options("Estándar (H.264)", dlg.hw_profile, dlg.hw_mode)["video_args"])
        self.assertNotIn("audio_bitrate", options)
        self.assertEqual(w.settings.get("export_rate_mode"), "quality")

    def test_clip_right_click_offers_the_clip_actions(self):
        from PySide6.QtCore import QPointF, QTimer
        from PySide6.QtWidgets import QApplication, QMenu
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        canvas = w.timeline.canvas
        clip = next(c for c in w.controller.project.clips if c.kind == "video")
        w.controller.select([clip.id])
        seen = []

        def capture():                             # con el menú ya abierto: se leen sus acciones y se cierra
            menu = QApplication.activePopupWidget()
            if not isinstance(menu, QMenu):
                QTimer.singleShot(50, capture)
                return
            seen.extend(a.text() for a in menu.actions() if not a.isSeparator())
            menu.close()
        event = mock.Mock()
        event.position.return_value = QPointF(0, 0)
        event.globalPosition.return_value = QPointF(0, 0)
        with mock.patch.object(canvas.view, "hit", return_value=mock.Mock(kind="clip", clip_id=clip.id, track=0)), \
                mock.patch.object(canvas.view, "marker_at", return_value=None):
            QTimer.singleShot(100, capture)
            canvas._context_menu(event)
        for text in ("Dividir en el cabezal", "Renombrar el clip…", "Velocidad / duración…",
                     "Añadir fotograma congelado en el cabezal", "Cat Color: corregir el color del clip…",
                     "Scratching Cat: recortar un sujeto con seguimiento", "Estabilizar este clip…",
                     "Información del medio…", "Añadir marcador aquí"):
            self.assertIn(text, seen)

    def test_export_dialog_enhance_tab_presets_and_range(self):
        """Pestaña «Mejora de video»: activar, preset de fábrica, edición manual, rango personalizado, preset propio."""
        from editor import enhance_logic as el
        from editor.dialogs import ExportDialog, SettingsDialog
        w = self.window()
        w.import_paths([self.clip])
        w._add_to_end(self.clip)
        dlg = ExportDialog(w.controller, w.settings, w)
        self.addCleanup(dlg.deleteLater)
        dlg.container.setCurrentText("MP4 (.mp4) — el más compatible")   # recuerda el último formato (otra prueba usó WAV)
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
        self.assertEqual(dlg.e_denoise.currentText(), "No")              # se ve en español…
        self.assertEqual(es.denoise, "Off")                              # …y se guarda el valor de siempre
        shown = [dlg.e_engine.itemText(i) for i in range(dlg.e_engine.count())] + \
                [dlg.e_profile.itemText(i) for i in range(dlg.e_profile.count())]
        self.assertFalse([t for t in shown if "ESRGAN" in t or "Graphics" in t])   # sin nombres de terceros ni inglés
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
        strip = MediaStrip(w.cache, "Black Cat Cinema")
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


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class ImportPageTests(unittest.TestCase):
    def test_cards_and_recent_rows_emit(self):
        QApplication.instance() or QApplication([])
        from editor.import_page import ImportPage
        page = ImportPage()
        got = []
        page.card_clicked.connect(lambda k: got.append(("card", k)))
        page.recent_clicked.connect(lambda p: got.append(("recent", p)))
        with tempfile.TemporaryDirectory() as d:
            paths = [os.path.join(d, f"p{i}.ccsp") for i in range(9)]
            for p in paths:
                Path(p).write_text("{}", encoding="utf-8")
            page.set_recent(paths)
            self.assertEqual(len(page._recent_buttons), 6)                  # como mucho RECENT_MAX
            self.assertFalse(page.recent_empty.isVisibleTo(page))
            page._recent_buttons[1].click()
            page.cards["open"].click()
            self.assertEqual(got, [("recent", paths[1]), ("card", "open")])
            page.set_recent([])
            self.assertTrue(page.recent_empty.isVisibleTo(page))
