"""EasyCap y EasyCut: las herramientas Easy del mismo autor, nativas en Cat Cinema.

EasyCap anima los clips seleccionados con un «pop» (entrada con rebote y fundido). EasyCut monta solo: ordena los
clips, quita los silencios y los coloca uno detrás de otro con zoom y disolvencias.
"""
from __future__ import annotations

import os
import threading
from typing import List, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton,
                               QVBoxLayout)

from pyedit import EditorError, easycap, easycut

MUTED = "color: #a8a8b3;"
MEDIA_FILTER = ("Video e imagen (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.mts *.png *.jpg *.jpeg *.bmp *.webp);;"
                "Todos los archivos (*)")


def _intro(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet(MUTED)
    return lab


# --------------------------------------------------------------------------
# EasyCap
# --------------------------------------------------------------------------

class EasyCapDialog(QDialog):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.message: Optional[str] = None
        self.setWindowTitle("EasyCap · animación pop")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.addWidget(_intro("Los clips seleccionados entran pequeños, rebotan y se asientan, con un fundido. "
                             "Sirve para textos, subtítulos, fotos y videos. En video e imagen quedan keyframes "
                             "que puedes retocar en los Controles del clip."))
        form = QFormLayout()
        self.pop = QDoubleSpinBox()
        self.pop.setRange(easycap.POP_MIN, easycap.POP_MAX)
        self.pop.setSingleStep(0.05)
        self.pop.setDecimals(2)
        self.pop.setSuffix(" s")
        self.pop.setValue(easycap.DEFAULT_POP)
        form.addRow("Duración de la entrada:", self.pop)
        self.fade = QCheckBox("Fundido de salida al final de cada clip")
        self.fade.setChecked(True)
        form.addRow("", self.fade)
        lay.addLayout(form)

        n = len(controller.selected_clips())
        self.info = _intro(f"{n} clip(s) seleccionado(s)." if n else
                           "Selecciona en la línea de tiempo los clips o subtítulos que quieras animar.")
        lay.addWidget(self.info)

        box = QDialogButtonBox()
        self.apply_btn = QPushButton("Animar")
        self.apply_btn.setDefault(True)
        self.remove_btn = QPushButton("Quitar animación")
        box.addButton(self.apply_btn, QDialogButtonBox.ButtonRole.AcceptRole)
        box.addButton(self.remove_btn, QDialogButtonBox.ButtonRole.ActionRole)
        box.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole).clicked.connect(self.reject)
        self.apply_btn.clicked.connect(self._apply)
        self.remove_btn.clicked.connect(self._remove)
        for b in (self.apply_btn, self.remove_btn):
            b.setEnabled(bool(n))
        lay.addWidget(box)

    def _apply(self) -> None:
        done, skipped = self.controller.apply_easycap(self.pop.value(), self.fade.isChecked())
        self.message = f"EasyCap animó {done} clip(s)." + (f" {skipped} de audio no se animan." if skipped else "")
        self.accept()

    def _remove(self) -> None:
        n = self.controller.remove_easycap()
        self.message = f"Se quitó la animación de {n} clip(s)." if n else "Esos clips no tenían animación."
        self.accept()


def run_easycap(controller, parent) -> Optional[str]:
    dlg = EasyCapDialog(controller, parent)
    dlg.exec()
    return dlg.message


# --------------------------------------------------------------------------
# EasyCut
# --------------------------------------------------------------------------

ORDERS = (("Por fecha de grabación", "date"), ("Por nombre de archivo", "name"))
ZOOMS = (("Alternado 100 % / 115 %", "alt"), ("Empuje lento 100 % → 110 %", "push"), ("Sin zoom", "none"))
TRANSITIONS = (("Disolvencia corta (0.2 s)", 0.2), ("Disolvencia suave (0.5 s)", 0.5), ("Corte seco", 0.0))


class EasyCutDialog(QDialog):
    _progress = Signal(int, int, str)
    _finished = Signal(object)                       # lista de Media o mensaje de error

    def __init__(self, controller, paths: List[str], parent=None):
        super().__init__(parent)
        self.controller = controller
        self.paths = [p for p in paths if p]
        self.items: List[easycut.Media] = []
        self.message: Optional[str] = None
        self._busy = False
        self._cancel = False
        self._build_after = False
        self.setWindowTitle("EasyCut · montaje automático")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.addWidget(_intro("Ordena los clips, quita los silencios y los tiempos muertos y los coloca uno detrás "
                             "de otro al final de la secuencia, con zoom y disolvencias. Todo queda editable y se "
                             "deshace de una vez."))

        row = QHBoxLayout()
        self.files_label = QLabel()
        pick = QPushButton("Elegir archivos…")
        pick.clicked.connect(self._pick)
        row.addWidget(self.files_label, 1)
        row.addWidget(pick)
        lay.addLayout(row)

        form = QFormLayout()
        self.order = QComboBox()
        for label, key in ORDERS:
            self.order.addItem(label, key)
        form.addRow("Orden:", self.order)
        self.silence = QCheckBox("Quitar silencios y tiempos muertos")
        self.silence.setChecked(True)
        form.addRow("", self.silence)
        self.db = QDoubleSpinBox()
        self.db.setRange(-70.0, -10.0)
        self.db.setSingleStep(1.0)
        self.db.setDecimals(0)
        self.db.setSuffix(" dB")
        self.db.setValue(easycut.DEFAULT_DB)
        self.db.setToolTip("Por debajo de este volumen se considera silencio. Más bajo = corta menos.")
        form.addRow("Umbral de silencio:", self.db)
        self.min_sil = QDoubleSpinBox()
        self.min_sil.setRange(0.2, 5.0)
        self.min_sil.setSingleStep(0.1)
        self.min_sil.setDecimals(1)
        self.min_sil.setSuffix(" s")
        self.min_sil.setValue(easycut.DEFAULT_MIN_SILENCE)
        self.min_sil.setToolTip("Solo se quitan los silencios que duran al menos esto.")
        form.addRow("Silencio mínimo:", self.min_sil)
        self.silence.toggled.connect(self.db.setEnabled)
        self.silence.toggled.connect(self.min_sil.setEnabled)
        self.zoom = QComboBox()
        for label, key in ZOOMS:
            self.zoom.addItem(label, key)
        form.addRow("Zoom:", self.zoom)
        self.trans = QComboBox()
        for label, value in TRANSITIONS:
            self.trans.addItem(label, value)
        form.addRow("Transición:", self.trans)
        lay.addLayout(form)

        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setMaximumHeight(150)
        self.report.hide()
        lay.addWidget(self.report)
        self.status = _intro("")
        lay.addWidget(self.status)

        box = QDialogButtonBox()
        self.analyze_btn = QPushButton("Solo analizar")
        self.go = QPushButton("Montar")
        self.go.setDefault(True)
        box.addButton(self.analyze_btn, QDialogButtonBox.ButtonRole.ActionRole)
        box.addButton(self.go, QDialogButtonBox.ButtonRole.AcceptRole)
        box.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole).clicked.connect(self.reject)
        self.analyze_btn.clicked.connect(lambda: self._start(False))
        self.go.clicked.connect(lambda: self._start(True))
        lay.addWidget(box)
        self._progress.connect(self._on_progress)
        self._finished.connect(self._on_finished)
        self._show_files()

    def _controls(self):
        return (self.order, self.silence, self.db, self.min_sil, self.zoom, self.trans, self.analyze_btn, self.go)

    def _show_files(self) -> None:
        n = len(self.paths)
        if n:
            names = ", ".join(os.path.basename(p) for p in self.paths[:3]) + ("…" if n > 3 else "")
            self.files_label.setText(f"{n} archivo(s): {names}")
        else:
            self.files_label.setText("Selecciona clips en el panel Proyecto o elige archivos.")
        self.analyze_btn.setEnabled(bool(n))
        self.go.setEnabled(bool(n))
        self.items = []

    def _pick(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Clips para el montaje", "", MEDIA_FILTER)
        if paths:
            self.paths = paths
            self._show_files()
            self.report.hide()

    def _start(self, build: bool) -> None:
        if self._busy or not self.paths:
            return
        self._busy, self._cancel, self._build_after = True, False, build
        for w in self._controls():
            w.setEnabled(False)
        self.bar.setRange(0, len(self.paths))
        self.bar.setValue(0)
        self.bar.show()
        self.status.setStyleSheet(MUTED)
        paths, order, silence = list(self.paths), self.order.currentData(), self.silence.isChecked()
        db, min_sil = self.db.value(), self.min_sil.value()

        def progress(k: int, total: int, name: str) -> bool:
            self._progress.emit(k, total, name)
            return not self._cancel

        def work() -> None:
            try:
                self._finished.emit(easycut.plan(paths, order, silence, db, min_sil, progress))
            except EditorError as exc:
                self._finished.emit(str(exc))
            except Exception as exc:                      # noqa: BLE001 - que el diálogo no se quede colgado
                self._finished.emit(f"Algo salió mal: {exc}")

        threading.Thread(target=work, daemon=True, name="easycut-analisis").start()

    def _on_progress(self, k: int, total: int, name: str) -> None:
        self.bar.setValue(k)
        self.status.setText(f"Analizando {name}… ({k + 1} de {total})" if name else "Listo.")

    def _on_finished(self, out) -> None:
        self._busy = False
        self.bar.hide()
        for w in self._controls():
            w.setEnabled(True)
        if not self.silence.isChecked():
            self.db.setEnabled(False)
            self.min_sil.setEnabled(False)
        if isinstance(out, str):
            if self._cancel:
                super().reject()
                return
            self.status.setText(out)
            self.status.setStyleSheet("color: #f87171;")
            return
        self.items = out
        if not self._build_after:
            self.report.setPlainText(easycut.summary(out))
            self.report.show()
            self.status.setText("Así quedaría el montaje. Pulsa «Montar» para colocarlo en la secuencia.")
            return
        if not any(m.segments for m in out):
            self.status.setText("No quedó nada que montar: todo era silencio. Prueba con un umbral más bajo.")
            self.status.setStyleSheet("color: #f87171;")
            return
        try:
            ids = self.controller.build_montage(out, self.zoom.currentData(), self.trans.currentData())
        except EditorError as exc:
            self.status.setText(str(exc))
            self.status.setStyleSheet("color: #f87171;")
            return
        kept = sum(m.kept for m in out)
        total = sum(m.duration for m in out)
        self.message = (f"EasyCut montó {len(ids)} trozo(s) de {len(out)} clip(s): {kept:.1f} s de {total:.1f} s "
                        f"(se quitaron {max(0.0, total - kept):.1f} s).")
        self.accept()

    def reject(self) -> None:
        if self._busy:
            self._cancel = True
            self.status.setText("Cancelando…")
            return
        super().reject()


def run_easycut(controller, paths: List[str], parent) -> Optional[str]:
    dlg = EasyCutDialog(controller, paths, parent)
    dlg.exec()
    return dlg.message
