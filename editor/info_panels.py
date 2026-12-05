"""Paneles Código de tiempo, Metadatos, Notas del proyecto, Eventos y Progreso (Qt, finos: la lógica está en inspector_logic)."""
from __future__ import annotations

import os
import time
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMenu, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from pyedit import EditorError

from . import inspector_logic as il
from .controller import Controller
from .timeline_logic import fmt_clock


class TimecodePanel(QWidget):
    """El tiempo del monitor activo en letra grande y, si quieres, más filas (duración, restante…). Clic derecho = cambiar la fila."""

    def __init__(self, controller: Controller, get_source_info=None, source_active=None, parent=None):
        super().__init__(parent)
        self.c = controller
        self.source_active = source_active              # () -> True si el foco está en el monitor de Origen
        self.get_source_info = get_source_info          # () -> (ruta, posición s, duración s, entrada, salida) del monitor de Origen o None
        self.rows: List[il.TimecodeRow] = [il.TimecodeRow()]
        self.focus_source = False                       # «Monitor activo»: True si el foco está en Origen
        self._labels: List[QLabel] = []
        self._captions: List[QLabel] = []
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(8, 8, 8, 8)
        self.root.setSpacing(4)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(6)
        self.root.addLayout(self.rows_box)
        self.root.addStretch(1)
        add = QPushButton("+ Añadir fila")
        add.setToolTip("Añade una fila de tiempo (duración por defecto)")
        add.clicked.connect(self.add_row)
        self.root.addWidget(add, 0, Qt.AlignmentFlag.AlignRight)
        self._rebuild()
        controller.subscribe(self._on_event)
        self._timer = QTimer(self)                      # la posición de Origen no pasa por el controlador: se consulta
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        if self.isVisible() and any(r.source != "program" for r in self.rows):
            self.refresh()

    def _on_event(self, event: str) -> None:
        if event in ("playhead", "project", "selection"):
            self.refresh()

    def add_row(self) -> None:
        last = self.rows[-1]
        self.rows.append(il.TimecodeRow(last.source, "duration", last.display))
        self._rebuild()

    def _rebuild(self) -> None:
        for w in self._labels + self._captions:
            w.setParent(None)
            w.deleteLater()
        self._labels, self._captions = [], []
        for i, row in enumerate(self.rows):
            big = i == 0
            lab = QLabel("--:--:--:--")
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setObjectName("Timecode")
            lab.setStyleSheet(f"font-size: {44 if big else 20}px; font-family: monospace;")
            lab.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            lab.customContextMenuRequested.connect(lambda pos, n=i, w=lab: self._menu(n, w.mapToGlobal(pos)))
            cap = QLabel("")
            cap.setObjectName("Hint")
            cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.rows_box.addWidget(lab)
            self.rows_box.addWidget(cap)
            self._labels.append(lab)
            self._captions.append(cap)
        self.refresh()

    def _menu(self, i: int, pos) -> None:
        row = self.rows[i]
        menu = QMenu(self)
        groups = ((il.MODES, "mode"), (il.SOURCES, "source"), (il.DISPLAYS, "display"))
        actions = {}
        for n, (table, attr) in enumerate(groups):
            if n:
                menu.addSeparator()
            for key, label in table:
                act = menu.addAction(label)
                act.setCheckable(True)
                act.setChecked(getattr(row, attr) == key)
                actions[act] = (attr, key)
        remove = None
        if len(self.rows) > 1:
            menu.addSeparator()
            remove = menu.addAction("Quitar la fila")
        chosen = menu.exec(pos)
        if chosen is None:
            return
        if chosen is remove:
            del self.rows[i]
            self._rebuild()
        elif chosen in actions:
            setattr(row, *actions[chosen])
            self.refresh()

    def values(self) -> List[tuple]:
        """[(valor, descripción)] por fila, para pintar y para probar."""
        out = []
        for row in self.rows:
            out.append(self._row_text(row))
        return out

    def _row_text(self, row: il.TimecodeRow) -> tuple:
        p = self.c.project
        src = row.source
        if src == "active":
            on_source = bool(self.source_active and self.source_active())
            src = "source" if on_source and self.get_source_info and self.get_source_info() else "program"
        if src == "source":
            info = self.get_source_info() if self.get_source_info else None
            if not info:
                return "--:--:--:--", "Origen · sin clip"
            path, pos, dur, a, b = info
            value = il.row_value(row, fps=p.fps, playhead=pos, duration=dur, mark_in=a, mark_out=b, media_time=pos)
            return value, f"Origen · {dict(il.MODES)[row.mode]} · {os.path.basename(path)}"
        t = self.c.playhead
        clip = next((c for c in sorted(p.clips, key=lambda c: -c.track)
                     if c.kind == "video" and c.enabled and c.start <= t < c.end), None)
        media = None
        if clip is not None:
            media = clip.src_in + (t - clip.start) * clip.speed
        value = il.row_value(row, fps=p.fps, playhead=t, duration=p.duration, mark_in=p.seq_in, mark_out=p.seq_out,
                             media_time=media)
        return value, f"Programa · {dict(il.MODES)[row.mode]} · {p.name}"

    def refresh(self) -> None:
        for lab, cap, (value, text) in zip(self._labels, self._captions, self.values()):
            lab.setText(value)
            cap.setText(text)


class NotesPanel(QWidget):
    """Texto libre que se guarda con el proyecto. Cada vez que sales del cuadro, queda un solo paso de deshacer."""

    status = Signal(str)

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText("Notas de este proyecto: pendientes, instrucciones, números de fotograma… Se guardan con el proyecto.")
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.addWidget(self.edit)
        self._loading = False
        self.edit.installEventFilter(self)
        controller.subscribe(self._on_event)
        self.load()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if obj is self.edit and event.type() == QEvent.Type.FocusOut:
            self.commit()
        return super().eventFilter(obj, event)

    def load(self) -> None:
        text = self.c.project.notes
        if self.edit.toPlainText() != text:
            self._loading = True
            self.edit.setPlainText(text)
            self._loading = False

    def commit(self) -> bool:
        return self.c.set_notes(self.edit.toPlainText())

    def _on_event(self, event: str) -> None:
        if event == "project" and not self.edit.hasFocus():
            self.load()


class MetadataPanel(QWidget):
    """Campos de registro del medio (clip seleccionado o medio del Proyecto). Se confirman al salir del campo."""

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.media_path: Optional[str] = None
        self.header = QLabel("Selecciona un clip para ver sus metadatos.")
        self.header.setStyleSheet("font-weight: 600;")
        self.header.setWordWrap(True)
        self.fields = {}
        form = QFormLayout()
        for key, label in il.LOG_FIELDS:
            edit = QLineEdit()
            edit.editingFinished.connect(self._commit)
            self.fields[key] = edit
            form.addRow(label + ":", edit)
        self.file_view = QLabel("")
        self.file_view.setObjectName("Hint")
        self.file_view.setWordWrap(True)
        self.file_view.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.addWidget(self.header)
        lay.addLayout(form)
        lay.addWidget(QLabel("Archivo"))
        lay.addWidget(self.file_view)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self.refresh)
        controller.subscribe(self._on_event)
        self.refresh()

    def _on_event(self, event: str) -> None:
        if event in ("selection", "project", "media"):
            self._timer.start()

    def show_media(self, path: Optional[str]) -> None:
        self.media_path = path
        self._timer.start()

    def target(self) -> Optional[str]:
        clip = self.c.inspected_clip()
        if clip is not None and clip.path:
            return clip.path
        return self.media_path

    def refresh(self) -> None:
        path = self.target()
        for edit in self.fields.values():
            edit.setEnabled(bool(path))
        if not path:
            self.header.setText("Selecciona un clip para ver sus metadatos.")
            self.file_view.setText("")
            for edit in self.fields.values():
                edit.setText("")
            return
        self.header.setText(f"Clip: {os.path.basename(path)}")
        meta = self.c.project.media_meta.get(path, {})
        for key, edit in self.fields.items():
            if not edit.hasFocus():
                edit.setText(meta.get(key, ""))
        lines = [f"Ruta: {path}"]
        try:
            if os.path.exists(path):
                lines.append(f"Tamaño: {os.path.getsize(path) / (1024 * 1024):.2f} MB")
                info = self.c.info(path)
                lines.append(f"Duración: {fmt_clock(info.duration)}")
                if info.has_video:
                    lines.append(f"Video: {info.width}×{info.height} · {info.fps:.2f} fps")
                lines.append("Audio: " + ("sí" if info.has_audio else "no"))
            else:
                lines.append("El archivo no está en su lugar.")
        except (EditorError, OSError):
            pass
        self.file_view.setText("\n".join(lines))

    def _commit(self) -> None:
        path = self.target()
        if path:
            self.c.set_media_meta(path, {k: e.text() for k, e in self.fields.items()})


class EventsPanel(QWidget):
    """Avisos y errores del programa (y los mensajes de la barra de estado), con filtro y «Borrar todo»."""

    def __init__(self, log: il.EventLog, parent=None):
        super().__init__(parent)
        self.log = log
        self.filter = QComboBox()
        for key, label in (("info", "Todos los eventos"), ("warning", "Avisos y errores"), ("error", "Solo errores")):
            self.filter.addItem(label, key)
        self.filter.currentIndexChanged.connect(self.refresh)
        self.counts = QLabel("")
        self.counts.setObjectName("Hint")
        clear = QPushButton("Borrar todo")
        clear.clicked.connect(self._clear)
        top = QHBoxLayout()
        top.addWidget(self.filter)
        top.addWidget(self.counts, 1)
        top.addWidget(clear)
        self.list = QListWidget()
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.addLayout(top)
        root.addWidget(self.list, 1)
        self._seen = -1
        self._timer = QTimer(self)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        self.refresh()

    def _poll(self) -> None:
        if self.log.version != self._seen and self.isVisible():
            self.refresh()

    def _clear(self) -> None:
        self.log.clear()
        self.refresh()

    def refresh(self, *_args) -> None:
        self._seen = self.log.version
        glyph = {"info": "ℹ", "warning": "⚠", "error": "✖"}
        self.list.clear()
        now = time.time()
        for e in self.log.shown(self.filter.currentData() or "info"):
            text = e.message + (f"  (×{e.count})" if e.count > 1 else "")
            self.list.addItem(f"{glyph[e.level]}  {text}    —  {il.ago(now - e.time)}")
        self.counts.setText(f"✖ {self.log.count('error')}   ⚠ {self.log.count('warning')}   ℹ {self.log.count('info')}")


class ProgressPanel(QWidget):
    """Trabajos en segundo plano con su avance y un botón para cancelarlos (exportaciones, proxies…)."""

    def __init__(self, board: il.JobBoard, parent=None):
        super().__init__(parent)
        self.board = board
        self.box = QVBoxLayout()
        self.box.setSpacing(6)
        clear = QPushButton("Quitar los terminados")
        clear.clicked.connect(self._clear)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.addLayout(self.box)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        self.empty = QLabel("No hay trabajos en segundo plano.")
        self.empty.setObjectName("Hint")
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.addWidget(self.empty)
        root.addWidget(scroll, 1)
        root.addWidget(clear, 0, Qt.AlignmentFlag.AlignRight)
        self._rows: List[QWidget] = []
        self._seen = -1
        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        self.refresh()

    def _poll(self) -> None:
        if self.board.version != self._seen and self.isVisible():
            self.refresh()

    def _clear(self) -> None:
        self.board.clear_finished()
        self.refresh()

    def refresh(self) -> None:
        self._seen = self.board.version
        for w in self._rows:
            w.setParent(None)
            w.deleteLater()
        self._rows = []
        self.empty.setVisible(not self.board.jobs)
        label = {"running": "", "done": "Terminado", "failed": "Falló", "cancelled": "Cancelado"}
        for job in self.board.jobs:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            name = QLabel(job.name + (f" — {label[job.status]}" if label[job.status] else ""))
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(job.progress)
            h.addWidget(name, 1)
            h.addWidget(bar, 1)
            if job.status == "running" and job.cancel is not None:
                btn = QPushButton("Cancelar")
                btn.clicked.connect(lambda checked=False, j=job.id: (self.board.cancel(j), self.refresh()))
                h.addWidget(btn)
            self.box.addWidget(row)
            self._rows.append(row)
