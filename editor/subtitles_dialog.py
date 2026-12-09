"""Subtítulos automáticos con Cat AI: qué escuchar, en qué idioma y con qué estilo; trabaja en segundo plano."""
from __future__ import annotations

import threading
import time
from typing import List, Optional, Tuple

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QProgressBar,
                               QPushButton, QVBoxLayout)

from pyedit import EditorError, easycap, subtitler, transcribe

EPS = 1e-6
LANGUAGES = (("Detectar solo", "auto"), ("Español", "es"), ("Inglés", "en"), ("Portugués", "pt"),
             ("Francés", "fr"), ("Italiano", "it"), ("Alemán", "de"), ("Japonés", "ja"), ("Coreano", "ko"),
             ("Chino", "zh"), ("Ruso", "ru"), ("Catalán", "ca"))
STYLES = (("Normal · hasta 2 líneas (videos horizontales)", "normal"),
          ("Corto · pocas palabras (shorts y videos verticales)", "corto"))
KINDS = (("Decidir solo", None), ("Voz hablada", False), ("Canción (letra)", True))


def look(style: str, width: int, height: int) -> Tuple[int, str]:
    """Tamaño y posición del texto según el estilo y la resolución de la secuencia. En los cortos van al centro y
    más grandes: abajo los tapa la interfaz de las aplicaciones (descripción, botones)."""
    if style == "corto":
        return max(24, round(80 * min(width, height) / 1080)), "center"
    return max(18, round(44 * min(width, height) / 1080)), "bottom"


def ranges(project, selected) -> List[Tuple[str, Tuple[float, float]]]:
    """Qué se puede escuchar: la secuencia, el tramo entre marcas y lo que ocupan los clips seleccionados."""
    out = []
    if project.duration > EPS:
        out.append(("Toda la secuencia", (0.0, project.duration)))
    a, b = getattr(project, "seq_in", None), getattr(project, "seq_out", None)
    if a is not None and b is not None and b - a > EPS:
        out.append(("Entre las marcas de entrada y salida", (a, b)))
    if selected:
        a = min(c.start for c in selected)
        b = max(c.end for c in selected)
        if b - a > EPS:
            out.append(("Lo que ocupan los clips seleccionados", (a, b)))
    return out


class AutoSubtitlesDialog(QDialog):
    _progress = Signal(float, str)
    _finished = Signal(object)                        # lista de subtítulos o mensaje de error

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("Subtítulos automáticos · Cat AI")
        self.setMinimumWidth(520)
        self.cues: List[Tuple[float, float, str]] = []
        self.style_key = "normal"
        self._cancel = False
        self._busy = False
        project = controller.project

        lay = QVBoxLayout(self)
        intro = QLabel("Cat AI escucha el audio y escribe lo que se dice, con sus tiempos. Todo ocurre en tu equipo, "
                       "sin conexión. Los subtítulos quedan como textos en la pista V3, listos para corregir.")
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #a8a8b3;")
        lay.addWidget(intro)

        form = QFormLayout()
        self.what = QComboBox()
        for label, span in ranges(project, controller.selected_clips()):
            self.what.addItem(label, span)
        if len(controller.selected_clips()) and self.what.count() > 1:
            self.what.setCurrentIndex(self.what.count() - 1)
        form.addRow("Qué escuchar:", self.what)

        self.lang = QComboBox()
        for label, code in LANGUAGES:
            self.lang.addItem(label, code)
        form.addRow("Idioma:", self.lang)

        self.task = QComboBox()
        self.task.addItem("Escribir en el idioma que se habla", "transcribe")
        self.task.addItem("Traducir al inglés", "translate")
        form.addRow("Texto:", self.task)

        self.style = QComboBox()
        for label, key in STYLES:
            self.style.addItem(label, key)
        if project.height > project.width:
            self.style.setCurrentIndex(1)                 # secuencia vertical: estilo corto
        form.addRow("Estilo:", self.style)

        self.kind = QComboBox()
        for label, value in KINDS:
            self.kind.addItem(label, value)
        form.addRow("Audio:", self.kind)

        self.pop = QCheckBox("Animar con EasyCap: cada subtítulo entra con un pequeño rebote")
        self.pop.setChecked(project.height > project.width)
        form.addRow("", self.pop)
        lay.addLayout(form)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.hide()
        self.status = QLabel("")
        self.status.setStyleSheet("color: #a8a8b3;")
        self.status.setWordWrap(True)
        lay.addWidget(self.bar)
        lay.addWidget(self.status)

        self.buttons = QDialogButtonBox()
        self.go = QPushButton("Crear subtítulos")
        self.go.setDefault(True)
        self.buttons.addButton(self.go, QDialogButtonBox.ButtonRole.AcceptRole)
        self.close_btn = self.buttons.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
        self.go.clicked.connect(self.start)
        self.close_btn.clicked.connect(self.reject)
        lay.addWidget(self.buttons)

        self._progress.connect(self._on_progress)
        self._finished.connect(self._on_finished)
        if not transcribe.available():
            self.go.setEnabled(False)
            self.status.setText("Faltan los modelos de voz de Cat AI (carpeta catai/voice).")
        elif not self.what.count():
            self.go.setEnabled(False)
            self.status.setText("La secuencia está vacía: pon primero un clip con audio.")

    # ---- trabajo ----

    def start(self) -> None:
        if self._busy:
            return
        span = self.what.currentData()
        if not span:
            return
        self._busy, self._cancel = True, False
        self.style_key = self.style.currentData()
        lang, task, lyrics = self.lang.currentData(), self.task.currentData(), self.kind.currentData()
        for w in (self.what, self.lang, self.task, self.style, self.kind, self.pop, self.go):
            w.setEnabled(False)
        self.bar.show()
        self.bar.setValue(0)
        project = self.controller.project
        a, b = span
        whole = a <= EPS and b >= project.duration - EPS
        t0 = time.time()

        def progress(frac: float, text: str) -> bool:
            self._progress.emit(frac, text)
            return not self._cancel

        def work() -> None:
            try:
                progress(0.0, "Mezclando el audio…")
                audio = transcribe.project_audio(project, None if whole else (a, b))
                if self._cancel:
                    raise EditorError("Cancelado.")
                result = transcribe.transcribe_audio(audio, lang, task, progress, lyrics=lyrics)
                cues = subtitler.build(result.segments, result.speech, self.style_key, offset=a)
                self._finished.emit((cues, result, time.time() - t0))
            except EditorError as exc:
                self._finished.emit(str(exc))
            except Exception as exc:                          # noqa: BLE001 - que el diálogo no se quede colgado
                self._finished.emit(f"Algo salió mal: {exc}")
            finally:
                transcribe.release()                          # la red de voz ocupa memoria: se suelta al terminar

        threading.Thread(target=work, daemon=True, name="cat-ai-subtitulos").start()

    def _on_progress(self, frac: float, text: str) -> None:
        self.bar.setValue(int(frac * 1000))
        self.status.setText(text)

    def _on_finished(self, out) -> None:
        self._busy = False
        if isinstance(out, str):
            if self._cancel:
                super().reject()
                return
            self.status.setText(out)
            self.status.setStyleSheet("color: #f87171;")
            for w in (self.what, self.lang, self.task, self.style, self.kind, self.pop, self.go):
                w.setEnabled(True)
            self.bar.hide()
            return
        self.cues, result, seconds = out
        self.language = result.language
        self.seconds = seconds
        self.accept()

    def reject(self) -> None:
        if self._busy:                                       # cancelar: se cierra en cuanto el trabajo se detiene
            self._cancel = True
            self.status.setText("Cancelando…")
            return
        super().reject()


def run(controller, parent) -> Optional[str]:
    """Abre el diálogo y, si sale bien, pone los subtítulos. Devuelve el mensaje para la barra de estado."""
    dlg = AutoSubtitlesDialog(controller, parent)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    if not dlg.cues:
        return "Cat AI no oyó voz en ese tramo: no se crearon subtítulos."
    p = controller.project
    size, position = look(dlg.style_key, p.width, p.height)
    anim = easycap.text_anim() if dlg.pop.isChecked() else None
    n = controller.add_subtitles(dlg.cues, size, position, anim)
    return f"Cat AI creó {n} subtítulos en la pista V3 ({dlg.seconds:.0f} s). Revísalos en el panel Texto."
