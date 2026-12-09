"""Cat Clipper: la ventana. Elige la grabación de un directo, encuentra los mejores momentos y los edita solo (shorts 9:16
y/o horizontal) o los lleva a la línea de tiempo para retocarlos.

Cómo se usa (de izquierda a derecha):
  1. Qué clips quieres: formato (short, horizontal o los dos), duración de cada clip y cuántos momentos.
  2. Cómo elegirlos: por defecto se mide el audio (gritos, risas, emoción) y el movimiento de la imagen; con Cat AI
     además se escucha lo que se dice en los mejores candidatos (palabras clave, «clipéalo», títulos).
  3. Edición automática: quitar pausas, seguir a las personas en los shorts, subtítulos, calidad y carpeta.
A la derecha, el mapa del directo (la intensidad a lo largo de toda la grabación, con cada momento encontrado
marcado) y una tarjeta por momento con su miniatura, nota y por qué se eligió. Clic en el mapa o en «Ver» = verlo en
el monitor de Origen. Abajo: llevar los marcados a la línea de tiempo o editarlos y exportarlos."""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
from typing import List, Optional, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
                               QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from pyedit import EditorError, clipper

from .theme import current as theme_current

VIDEO_FILTER = "Video (*.mp4 *.mkv *.mov *.flv *.webm *.ts *.m4v *.avi);;Todos los archivos (*)"
FORMATS = (("Short 9:16", ("short",), "Clips verticales para Shorts, Reels y TikTok"),
           ("Horizontal", ("horizontal",), "Clips 16:9 más largos, para YouTube"),
           ("Los dos", ("short", "horizontal"), "Un horizontal por momento y, dentro de él, su short"))
QUALITIES = (("Alta", "high"), ("Normal", "normal"), ("Borrador", "draft"))
THUMB_W, THUMB_H = 128, 72


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("Hint")
    lab.setWordWrap(True)
    return lab


def _seg(text: str, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("SegButton")
    b.setCheckable(True)
    b.setToolTip(tip)
    return b


def _card(title: str) -> tuple:
    card = QFrame()
    card.setObjectName("FxGroup")
    box = QVBoxLayout(card)
    box.setContentsMargins(12, 10, 12, 12)
    box.setSpacing(8)
    head = QLabel(title)
    head.setObjectName("CardHead")
    box.addWidget(head)
    return card, box


class StreamMap(QWidget):
    """La intensidad de todo el directo (audio + movimiento) con los momentos encontrados como bandas numeradas."""
    picked = Signal(int)                     # índice del momento
    seek = Signal(float)                     # segundo del directo (clic fuera de un momento)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(112)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.duration = 0.0
        self.curve: List[float] = []
        self.moments: List[clipper.Highlight] = []
        self.checked: List[bool] = []
        self.current = -1

    def set_data(self, duration: float, curve: Sequence[float], moments: List[clipper.Highlight]) -> None:
        self.duration, self.moments = duration, moments
        top = max(curve) if len(curve) else 0.0
        self.curve = [float(v) / top for v in curve] if top > 0 else [0.0 for _ in curve]
        self.checked = [True] * len(moments)
        self.current = -1
        self.update()

    def _plot(self) -> QRectF:
        return QRectF(8, 8, self.width() - 16, self.height() - 30)

    def _x(self, t: float) -> float:
        r = self._plot()
        return r.left() + r.width() * (t / self.duration if self.duration > 0 else 0.0)

    def paintEvent(self, event) -> None:
        th = theme_current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._plot()
        p.setPen(QPen(QColor(th["border"]), 1))
        p.setBrush(QColor(th["field"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        accent = QColor(th["accent"])
        for k, h in enumerate(self.moments):              # bandas de los momentos
            x0, x1 = self._x(h.start), max(self._x(h.end), self._x(h.start) + 3)
            band = QColor(accent)
            band.setAlpha(110 if k == self.current else (60 if self.checked[k] else 22))
            p.fillRect(QRectF(x0, r.top(), x1 - x0, r.height()), band)
        if self.curve:                                    # curva de intensidad
            n = len(self.curve)
            path = QPainterPath(QPointF(r.left(), r.bottom()))
            for i, v in enumerate(self.curve):
                path.lineTo(r.left() + r.width() * i / max(1, n - 1), r.bottom() - v * r.height() * 0.92)
            path.lineTo(r.right(), r.bottom())
            path.closeSubpath()
            grad = QLinearGradient(0, r.top(), 0, r.bottom())
            hi, lo = QColor(accent), QColor(accent)
            hi.setAlpha(200)
            lo.setAlpha(40)
            grad.setColorAt(0, hi)
            grad.setColorAt(1, lo)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawPath(path)
        f = p.font()
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1))
        f.setBold(True)
        p.setFont(f)
        for k, h in enumerate(self.moments):              # números de los momentos
            cx = (self._x(h.start) + self._x(h.end)) / 2
            badge = QRectF(cx - 9, r.top() + 2, 18, 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent if (self.checked[k] or k == self.current) else QColor(th["btn"]))
            p.drawRoundedRect(badge, 8, 8)
            p.setPen(QColor("#ffffff"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(k + 1))
        f.setBold(False)
        p.setFont(f)
        p.setPen(QColor(th["muted"]))
        if self.duration > 0:                             # eje de tiempo
            for i in range(5):
                t = self.duration * i / 4
                x = self._x(t)
                align = (Qt.AlignmentFlag.AlignLeft if i == 0 else Qt.AlignmentFlag.AlignRight if i == 4
                         else Qt.AlignmentFlag.AlignHCenter)
                box = QRectF(x - 40 if 0 < i < 4 else (x if i == 0 else x - 80), r.bottom() + 3, 80, 16)
                p.drawText(box, align | Qt.AlignmentFlag.AlignVCenter, clipper.fmt_time(t))
        else:
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "El mapa del directo aparece al buscar los momentos")
        p.end()

    def mousePressEvent(self, event) -> None:
        if self.duration <= 0:
            return
        x = event.position().x()
        for k, h in enumerate(self.moments):
            if self._x(h.start) - 4 <= x <= max(self._x(h.end), self._x(h.start) + 3) + 4:
                self.picked.emit(k)
                return
        r = self._plot()
        self.seek.emit(max(0.0, min(1.0, (x - r.left()) / max(1.0, r.width()))) * self.duration)


class MomentRow(QFrame):
    """Una tarjeta por momento: marcar, miniatura, título, tramo, nota y por qué se eligió."""
    toggled = Signal(int, bool)
    view = Signal(int)

    def __init__(self, k: int, h: clipper.Highlight, best: float):
        super().__init__()
        self.k = k
        self.setObjectName("MomentRow")
        self.setProperty("current", "false")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 10, 8)
        lay.setSpacing(10)
        self.check = QCheckBox()
        self.check.setChecked(True)
        self.check.setToolTip("Incluir este momento")
        self.check.toggled.connect(lambda on: self.toggled.emit(self.k, on))
        lay.addWidget(self.check)
        self.thumb = QLabel(str(k + 1))
        self.thumb.setObjectName("MomentThumb")
        self.thumb.setFixedSize(THUMB_W, THUMB_H)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.thumb)
        mid = QVBoxLayout()
        mid.setSpacing(3)
        title = QLabel(f"{k + 1}. {h.title}" if h.title else f"Momento {k + 1}")
        title.setObjectName("MomentTitle")
        title.setWordWrap(True)
        mid.addWidget(title)
        when = _hint(f"{clipper.fmt_time(h.start)} – {clipper.fmt_time(h.end)} · {h.duration:.0f} s")
        mid.addWidget(when)
        chips = QHBoxLayout()
        chips.setSpacing(4)
        for reason in h.reasons[:3]:
            c = QLabel(reason)
            c.setObjectName("Chip")
            chips.addWidget(c)
        chips.addStretch(1)
        mid.addLayout(chips)
        if h.text:
            quote = _hint(f"«{h.text[:110]}{'…' if len(h.text) > 110 else ''}»")
            mid.addWidget(quote)
        lay.addLayout(mid, 1)
        right = QVBoxLayout()
        right.setSpacing(6)
        score = QProgressBar()
        score.setObjectName("ScoreBar")
        score.setRange(0, 100)
        score.setValue(int(round(100 * h.score / best)) if best > 0 else 0)
        score.setTextVisible(False)
        score.setFixedSize(72, 6)
        score.setToolTip(f"Nota {h.score:.1f}")
        note = _hint(f"Nota {h.score:.1f}")
        note.setAlignment(Qt.AlignmentFlag.AlignRight)
        see = QPushButton("Ver")
        see.setObjectName("PanelAction")
        see.setToolTip("Verlo en el monitor de Origen")
        see.clicked.connect(lambda checked=False: self.view.emit(self.k))
        right.addWidget(note)
        right.addWidget(score, 0, Qt.AlignmentFlag.AlignRight)
        right.addStretch(1)
        right.addWidget(see)
        lay.addLayout(right)

    def set_thumb(self, png: str) -> None:
        pix = QPixmap(png)
        if not pix.isNull():
            self.thumb.setPixmap(pix.scaled(THUMB_W, THUMB_H, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                            Qt.TransformationMode.SmoothTransformation))

    def set_current(self, on: bool) -> None:
        self.setProperty("current", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        self.view.emit(self.k)
        super().mousePressEvent(event)


class ClipperDialog(QDialog):
    _progress = Signal(float, str)
    _finished = Signal(str, object)                  # (qué terminó, resultado o mensaje de error)

    def __init__(self, window, path: str = "", parent=None):
        super().__init__(parent or (window if isinstance(window, QWidget) else None))
        self.window = window
        self.controller = window.controller if window is not None else None
        self.path = path
        self.found: List[clipper.Highlight] = []
        self.signals: Optional[clipper.Signals] = None
        self.rows: List[MomentRow] = []
        self.message: Optional[str] = None
        self._busy = False
        self._cancel = False
        self._tmp = tempfile.mkdtemp(prefix="catclipper-")
        self.setObjectName("ClipperWindow")
        self.setWindowTitle("Cat Clipper")
        self.setMinimumSize(900, 600)
        self.resize(1080, 700)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(12)

        # ---- cabecera: nombre, qué hace y la grabación ------------------------------------------
        head = QHBoxLayout()
        names = QVBoxLayout()
        names.setSpacing(2)
        title = QLabel("Cat Clipper")
        title.setObjectName("ClipperTitle")
        names.addWidget(title)
        names.addWidget(_hint("Los mejores momentos de un directo, convertidos en clips listos para subir."))
        head.addLayout(names, 1)
        self.file_label = QLabel()
        self.file_label.setObjectName("FileChip")
        self.file_label.setMaximumWidth(420)
        pick = QPushButton("Elegir grabación…")
        pick.setObjectName("PanelAction")
        pick.clicked.connect(self._pick)
        head.addWidget(self.file_label)
        head.addWidget(pick)
        root.addLayout(head)

        # ---- cuerpo: pasos a la izquierda, resultados a la derecha --------------------------------
        body = QHBoxLayout()
        body.setSpacing(12)
        side = QWidget()
        steps = QVBoxLayout(side)
        steps.setContentsMargins(0, 0, 6, 0)
        steps.setSpacing(10)

        card, box = _card("1 · Qué clips quieres")
        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(4)
        self.fmt_buttons: List[QPushButton] = []
        grp = QButtonGroup(self)
        for label, value, tip in FORMATS:
            b = _seg(label, tip)
            b.setProperty("formats", value)
            grp.addButton(b)
            fmt_row.addWidget(b)
            self.fmt_buttons.append(b)
            b.toggled.connect(lambda on: on and self._format_changed())
        fmt_row.addStretch(1)
        box.addLayout(fmt_row)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self.length = QDoubleSpinBox()
        self.length.setDecimals(0)
        self.length.setSuffix(" s")
        self.count = QSpinBox()
        self.count.setRange(1, 30)
        self.count.setValue(8)
        grid.addWidget(QLabel("Duración de cada clip"), 0, 0)
        grid.addWidget(self.length, 0, 1)
        grid.addWidget(QLabel("Cuántos momentos"), 1, 0)
        grid.addWidget(self.count, 1, 1)
        box.addLayout(grid)
        steps.addWidget(card)

        card, box = _card("2 · Cómo elegirlos")
        box.addWidget(_hint("Se mide el audio (gritos, risas, emoción) y el movimiento de la imagen, comparando cada "
                            "instante con lo normal en ese tramo del directo."))
        self.speech = QCheckBox("Escuchar lo que se dice con Cat AI")
        self.speech.setToolTip("Solo en los mejores candidatos: risas, exclamaciones, «clipéalo» y tus palabras "
                               "clave suben la nota, y cada clip recibe un título. Más lento.")
        box.addWidget(self.speech)
        self.keywords = QLineEdit()
        self.keywords.setPlaceholderText("Palabras clave, separadas por comas (opcional)")
        self.keywords.setEnabled(False)
        self.speech.toggled.connect(self.keywords.setEnabled)
        box.addWidget(self.keywords)
        self.find_btn = QPushButton("Buscar los mejores momentos")
        self.find_btn.setObjectName("PanelPrimary")
        self.find_btn.clicked.connect(self._find)
        box.addWidget(self.find_btn)
        steps.addWidget(card)

        card, box = _card("3 · Edición automática")
        self.jumpcuts = QCheckBox("Quitar las pausas (jump cuts con zoom alternado)")
        self.jumpcuts.setChecked(True)
        box.addWidget(self.jumpcuts)
        from pyedit import reframe
        self.follow = QCheckBox("Shorts: seguir a las personas (reencuadre)")
        self.follow.setChecked(reframe.available())
        self.follow.setEnabled(reframe.available())
        if not reframe.available():
            self.follow.setToolTip("Falta el detector de caras de Cat AI (carpeta catai/face)")
        box.addWidget(self.follow)
        self.subs = QCheckBox("Subtítulos con Cat AI")
        self.subs.setChecked(True)
        box.addWidget(self.subs)
        q_row = QHBoxLayout()
        q_row.setSpacing(4)
        q_row.addWidget(QLabel("Calidad"))
        self.quality_buttons: List[QPushButton] = []
        qgrp = QButtonGroup(self)
        for label, value in QUALITIES:
            b = _seg(label, "Borrador: rápido, para revisar" if value == "draft" else "")
            b.setProperty("quality", value)
            qgrp.addButton(b)
            q_row.addWidget(b)
            self.quality_buttons.append(b)
        self.quality_buttons[0].setChecked(True)
        q_row.addStretch(1)
        box.addLayout(q_row)
        f_row = QHBoxLayout()
        f_row.setSpacing(4)
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("Carpeta de salida")
        browse = QPushButton("…")
        browse.setObjectName("PanelAction")
        browse.setFixedWidth(36)
        browse.setToolTip("Elegir la carpeta donde se guardan los clips")
        browse.clicked.connect(self._pick_folder)
        f_row.addWidget(self.folder, 1)
        f_row.addWidget(browse)
        box.addLayout(f_row)
        steps.addWidget(card)
        steps.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(side)
        scroll.setFixedWidth(330)
        body.addWidget(scroll)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._empty_page())
        self.pages.addWidget(self._results_page())
        body.addWidget(self.pages, 1)
        root.addLayout(body, 1)

        # ---- pie: progreso, estado y acciones -----------------------------------------------------
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.hide()
        root.addWidget(self.bar)
        foot = QHBoxLayout()
        self.status = _hint("")
        foot.addWidget(self.status, 1)
        self.close_btn = QPushButton("Cerrar")
        self.close_btn.setObjectName("PanelAction")
        self.place_btn = QPushButton("Llevar a la línea de tiempo")
        self.place_btn.setObjectName("PanelAction")
        self.place_btn.setToolTip("Pone los momentos marcados al final de la secuencia, con un marcador cada uno, "
                                  "para editarlos a mano")
        self.export_btn = QPushButton("Editar y exportar")
        self.export_btn.setObjectName("PanelPrimary")
        self.export_btn.setDefault(True)
        self.export_btn.setToolTip("Cat Clipper edita cada momento (formato, pausas, subtítulos) y lo exporta")
        for b in (self.close_btn, self.place_btn, self.export_btn):
            foot.addWidget(b)
        root.addLayout(foot)
        self.close_btn.clicked.connect(self.reject)
        self.place_btn.clicked.connect(self._place)
        self.export_btn.clicked.connect(self._export)
        self._progress.connect(self._on_progress)
        self._finished.connect(self._on_finished)
        self.fmt_buttons[0].setChecked(True)
        self._show_file()

    # ---- páginas ----

    def _empty_page(self) -> QWidget:
        page = QFrame()
        page.setObjectName("FxGroup")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(36, 30, 36, 30)
        lay.setSpacing(14)
        lay.addStretch(1)
        big = QLabel("Encuentra los mejores momentos de tu directo")
        big.setObjectName("ClipperTitle")
        big.setWordWrap(True)
        lay.addWidget(big)
        for n, (head, text) in enumerate((
                ("Elige la grabación", "Arriba a la derecha, o selecciónala antes en el panel Proyecto."),
                ("Busca", "Cat Clipper escucha y mira la grabación entera y propone los momentos más fuertes."),
                ("Revisa y exporta", "Desmarca los que no quieras, míralos en el monitor de Origen y expórtalos ya "
                                     "editados, o llévalos a la línea de tiempo para retocarlos."))):
            row = QHBoxLayout()
            row.setSpacing(12)
            badge = QLabel(str(n + 1))
            badge.setObjectName("StepBadge")
            badge.setFixedSize(28, 28)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col = QVBoxLayout()
            col.setSpacing(2)
            h = QLabel(head)
            h.setObjectName("CardHead")
            col.addWidget(h)
            col.addWidget(_hint(text))
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            row.addLayout(col, 1)
            lay.addLayout(row)
        lay.addSpacing(6)
        lay.addWidget(_hint("Ligero: analiza el audio y solo los fotogramas clave en miniatura, así que un directo de "
                            "varias horas no exprime el equipo."))
        lay.addStretch(2)
        return page

    def _results_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.map = StreamMap()
        self.map.picked.connect(self._view)
        self.map.seek.connect(lambda t: self._preview_at(t))
        lay.addWidget(self.map)
        row = QHBoxLayout()
        self.summary = QLabel("")
        self.summary.setObjectName("CardHead")
        row.addWidget(self.summary, 1)
        for text, on in (("Marcar todos", True), ("Ninguno", False)):
            b = QPushButton(text)
            b.setObjectName("SegButton")
            b.clicked.connect(lambda checked=False, v=on: self._check_all(v))
            row.addWidget(b)
        lay.addLayout(row)
        self.list_host = QWidget()
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 0, 4, 0)
        self.list_lay.setSpacing(6)
        self.list_lay.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(self.list_host)
        lay.addWidget(area, 1)
        lay.addWidget(_hint("Clic en un momento (o en el mapa) para verlo en el monitor de Origen."))
        return page

    # ---- estado ----

    def _controls(self):
        return (self.length, self.count, self.speech, self.keywords, self.find_btn, self.jumpcuts, self.subs,
                self.follow, self.folder, self.place_btn, self.export_btn, self.pages,
                *self.fmt_buttons, *self.quality_buttons)

    def _formats(self):
        for b in self.fmt_buttons:
            if b.isChecked():
                return tuple(b.property("formats"))
        return ("short",)

    def _quality(self) -> str:
        return next((b.property("quality") for b in self.quality_buttons if b.isChecked()), "high")

    def _format_changed(self) -> None:
        formats = self._formats()
        default, lo, hi = clipper.FORMATS["horizontal" if len(formats) > 1 else formats[0]]
        self.length.setRange(lo, hi)                      # «los dos»: la duración del horizontal; el short va dentro
        self.length.setValue(default)
        self.follow.setText("Shorts: seguir a las personas (reencuadre)")
        self.follow.setVisible("short" in formats)
        self.subs.setText("Subtítulos con Cat AI" + (" (animación pop en los shorts)" if "short" in formats else ""))

    def _show_file(self) -> None:
        if self.path:
            name = os.path.basename(self.path)
            self.file_label.setText(name)
            self.file_label.setToolTip(self.path)
            if not self.folder.text():
                self.folder.setText(os.path.splitext(self.path)[0] + " - Cat Clipper")
        else:
            self.file_label.setText("Sin grabación")
            self.file_label.setToolTip("Elige la grabación del directo (o selecciónala en el panel Proyecto)")
        self.found, self.signals = [], None
        self._fill([], [], {})
        self.pages.setCurrentIndex(0)
        self._update_buttons()

    def _update_buttons(self) -> None:
        idle = not self._busy
        self.find_btn.setEnabled(idle and bool(self.path))
        n = len(self._checked())
        self.place_btn.setEnabled(idle and n > 0)
        self.export_btn.setEnabled(idle and n > 0)
        self.export_btn.setText(f"Editar y exportar {n} clip(s)" if n else "Editar y exportar")
        if self.found:
            self.summary.setText(f"{len(self.found)} momentos · {n} marcados")
            self.map.checked = [r.check.isChecked() for r in self.rows]
            self.map.update()

    def _checked(self) -> List[clipper.Highlight]:
        return [self.found[r.k] for r in self.rows if r.check.isChecked()]

    def _check_all(self, on: bool) -> None:
        for r in self.rows:
            r.check.setChecked(on)

    def _pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Grabación del directo", "", VIDEO_FILTER)
        if path:
            self.path = path
            self.folder.clear()
            self._show_file()

    def _pick_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Carpeta para los clips", self.folder.text())
        if folder:
            self.folder.setText(folder)

    # ---- trabajo en segundo plano ----

    def _run(self, kind: str, job) -> None:
        self._busy, self._cancel = True, False
        for w in self._controls():
            w.setEnabled(False)
        self.close_btn.setText("Cancelar")
        self.bar.setValue(0)
        self.bar.show()
        self.status.setProperty("error", "false")
        self._repolish(self.status)

        def progress(f: float, text: str) -> bool:
            self._progress.emit(f, text)
            return not self._cancel

        def work() -> None:
            try:
                self._finished.emit(kind, job(progress))
            except EditorError as exc:
                self._finished.emit(kind, str(exc))
            except Exception as exc:                          # noqa: BLE001 - que la ventana no se quede colgada
                self._finished.emit(kind, f"Algo salió mal: {exc}")

        threading.Thread(target=work, daemon=True, name=f"clipper-{kind}").start()

    @staticmethod
    def _repolish(w: QWidget) -> None:
        w.style().unpolish(w)
        w.style().polish(w)

    def _say(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        self.status.setProperty("error", "true" if error else "false")
        self._repolish(self.status)

    def reject(self) -> None:
        if self._busy:
            self._cancel = True
            self._say("Cancelando…")
            return
        super().reject()

    def done(self, result: int) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)
        super().done(result)

    def _on_progress(self, f: float, text: str) -> None:
        self.bar.setValue(int(f * 1000))
        self.status.setText(text)

    def _on_finished(self, kind: str, out) -> None:
        self._busy = False
        self.bar.hide()
        self.close_btn.setText("Cerrar")
        for w in self._controls():
            w.setEnabled(True)
        self.keywords.setEnabled(self.speech.isChecked())
        from pyedit import reframe
        self.follow.setEnabled(reframe.available())
        if isinstance(out, str):
            self._say("Cancelado." if self._cancel else out, error=not self._cancel)
            self._update_buttons()
            return
        if kind == "find":
            found, signals, curve, thumbs = out
            self.found, self.signals = found, signals
            self._fill(found, curve, thumbs)
            n = len(found)
            self.pages.setCurrentIndex(1 if n else 0)
            self._say(f"{n} momento(s) en {clipper.fmt_time(signals.duration)} de directo. Desmarca los que no "
                      "quieras." if n else "No encontré momentos que destaquen.")
        else:
            self.message = f"Cat Clipper exportó {len(out)} clip(s) en {self.folder.text()}"
            self._say(self.message + ".")
            if self.window is not None:
                self.window._say(self.message)
        self._update_buttons()

    # ---- acciones ----

    def _find(self) -> None:
        if not self.path or self._busy:
            return
        formats = self._formats()
        primary = "short" if formats == ("short",) else "horizontal"
        path, count, length = self.path, self.count.value(), self.length.value()
        speech = self.speech.isChecked()
        keywords = [k.strip() for k in self.keywords.text().split(",") if k.strip()]
        signals, tmp = self.signals, self._tmp

        def job(progress):
            found, sig = clipper.find(path, primary, count, length, speech, keywords, progress=progress,
                                      signals=signals)
            curve = list(clipper.score(sig)) if sig is not None and sig.n else []
            thumbs = {}
            from pyedit.preview import extract_frame
            for k, h in enumerate(found):                 # una miniatura por momento, en su pico
                if not progress(0.98, f"Preparando las miniaturas… {k + 1}/{len(found)}"):
                    break
                png = os.path.join(tmp, f"m{k}_{int(h.peak * 10)}.jpg")
                if extract_frame(path, h.peak, png, THUMB_W * 2):
                    thumbs[k] = png
            return found, sig, curve, thumbs

        self._run("find", job)

    def _fill(self, found: List[clipper.Highlight], curve, thumbs: dict) -> None:
        for r in self.rows:
            self.list_lay.removeWidget(r)
            r.setParent(None)
            r.deleteLater()
        self.rows = []
        best = max((h.score for h in found), default=0.0)
        for k, h in enumerate(found):
            row = MomentRow(k, h, best)
            if k in thumbs:
                row.set_thumb(thumbs[k])
            row.toggled.connect(lambda *_: self._update_buttons())
            row.view.connect(self._view)
            self.list_lay.insertWidget(self.list_lay.count() - 1, row)
            self.rows.append(row)
        self.map.set_data(self.signals.duration if self.signals is not None else 0.0, _downsample(curve, 600), found)

    def _view(self, k: int) -> None:
        if not (0 <= k < len(self.found)):
            return
        for r in self.rows:
            r.set_current(r.k == k)
        self.map.current = k
        self.map.update()
        self._preview_at(self.found[k].start)

    def _preview_at(self, t: float) -> None:
        opener = getattr(self.window, "_open_in_source", None)
        if opener is not None and self.path:
            opener(self.path, int(t * 1000), show=True)

    def _short_windows(self, chosen: List[clipper.Highlight]) -> List[clipper.Highlight]:
        """Con «los dos», el short es un tramo más corto dentro de cada momento, con el pico hacia el 60 %."""
        if self.signals is None:
            return chosen
        default, _, _ = clipper.FORMATS["short"]
        out = []
        for h in chosen:
            a, b = clipper.place(self.signals, h.peak, min(default, h.duration))
            a, b = max(a, h.start), min(b, h.end)
            out.append(clipper.Highlight(a, b, h.peak, h.score, list(h.reasons), h.title, h.text))
        return out

    def _export(self) -> None:
        chosen = self._checked()
        folder = self.folder.text().strip()
        if not chosen or not folder or self._busy:
            if not folder:
                self._say("Elige la carpeta de salida.", error=True)
            return
        from .clipper_export import export
        formats, path = self._formats(), self.path
        jump, subs, quality = self.jumpcuts.isChecked(), self.subs.isChecked(), self._quality()
        follow = self.follow.isChecked()
        shorts = self._short_windows(chosen) if len(formats) > 1 else chosen

        def job(progress):
            done = []
            for k, fmt in enumerate(formats):
                part = (lambda f, t, k=k: progress((k + f) / len(formats), t))
                done += export(path, shorts if fmt == "short" else chosen, folder, (fmt,), jump, subs,
                               quality=quality, progress=part, follow=follow)
            return done

        self._run("export", job)

    def _place(self) -> None:
        chosen = self._checked()
        if not chosen:
            return
        try:
            self.controller.place_highlights(self.path, [(h.start, h.end, h.title) for h in chosen])
        except EditorError as exc:
            self._say(str(exc), error=True)
            return
        self.message = f"Cat Clipper puso {len(chosen)} momento(s) al final de la secuencia, con un marcador cada uno."
        self.accept()


def _downsample(curve, n: int) -> List[float]:
    """Como mucho n puntos para dibujar el mapa; se queda con el máximo de cada tramo (los picos no se pierden)."""
    m = len(curve)
    if m <= n:
        return [float(v) for v in curve]
    return [float(max(curve[i * m // n:max(i * m // n + 1, (i + 1) * m // n)])) for i in range(n)]


def run_clipper(window, path: str = "") -> Optional[str]:
    dlg = ClipperDialog(window, path)
    dlg.exec()
    return dlg.message
