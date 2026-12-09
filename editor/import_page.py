"""Página «Importar» (Qt): tarjetas grandes para traer medios y la lista de proyectos recientes.

Es una página completa, no un panel con pestañas; cada tarjeta hace una sola cosa y, al terminar, te lleva a la página de Edición.
Los colores salen del tema (theme.py: #ImportCard, #RecentRow), no de la paleta de Qt."""
from __future__ import annotations

import datetime as _dt
import os
from typing import List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

CARDS = (
    ("browse", "import", "Examinar archivos…", "Videos, audio e imágenes de tu equipo"),
    ("bars", "scopes", "Barras y tono", "Barras SMPTE HD con tono de 1 kHz para calibrar"),
    ("new", "plus", "Proyecto nuevo", "Empezar desde cero con la resolución que elijas"),
    ("open", "folder", "Abrir proyecto…", "Seguir con un proyecto guardado (.ccsp)"),
)
RECENT_MAX = 6


def _icon_label(name: str, size: int) -> QLabel:
    lbl = QLabel()
    lbl.setFixedSize(size, size)
    try:
        from .icons import HOVER, pixmap
        lbl.setPixmap(pixmap(name, HOVER, size))
    except Exception:                                    # noqa: BLE001 - sin SVG: la tarjeta queda sin ícono
        pass
    return lbl


def _passive(*widgets: QWidget) -> None:
    """Las etiquetas dentro de un botón no se quedan el clic (ni el hover)."""
    for w in widgets:
        w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def when(path: str) -> str:
    """Fecha corta de la última modificación del proyecto («hoy 14:05», «12 mar 2026»)."""
    try:
        t = _dt.datetime.fromtimestamp(os.path.getmtime(path))
    except OSError:
        return ""
    now = _dt.datetime.now()
    if t.date() == now.date():
        return f"hoy {t:%H:%M}"
    if (now.date() - t.date()).days == 1:
        return f"ayer {t:%H:%M}"
    months = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
    return f"{t.day} {months[t.month - 1]} {t.year}"


class ImportCard(QPushButton):
    def __init__(self, icon: str, title: str, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("ImportCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(240, 96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(text)
        ic = _icon_label(icon, 28)
        t = QLabel(title)
        t.setObjectName("CardTitle")
        d = QLabel(text)
        d.setObjectName("Hint")
        d.setWordWrap(True)
        _passive(ic, t, d)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(t)
        texts.addWidget(d)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(14)
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(texts, 1)


class RecentRow(QPushButton):
    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.setObjectName("RecentRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(path)
        self.setFixedHeight(40)
        ic = _icon_label("film", 18)
        name = QLabel(os.path.splitext(os.path.basename(path))[0])
        name.setObjectName("CardTitle")
        folder = QLabel(os.path.basename(os.path.dirname(path)) or os.path.dirname(path))
        folder.setObjectName("Hint")
        date = QLabel(when(path))
        date.setObjectName("Hint")
        _passive(ic, name, folder, date)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 14, 0)
        lay.setSpacing(10)
        lay.addWidget(ic)
        lay.addWidget(name)
        lay.addWidget(folder, 1)
        lay.addWidget(date)


class ImportPage(QWidget):
    card_clicked = Signal(str)            # «browse» | «bars» | «new» | «open»
    recent_clicked = Signal(str)          # ruta de un proyecto reciente

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ImportPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        page = QHBoxLayout(body)                          # columna centrada de ancho cómodo, como una página de inicio
        page.setContentsMargins(28, 28, 28, 28)
        col_host = QWidget()
        col_host.setMaximumWidth(920)
        page.addStretch(1)
        page.addWidget(col_host, 8)
        page.addStretch(1)
        lay = QVBoxLayout(col_host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        title = QLabel("Importar")
        title.setStyleSheet("font-size: 24px; font-weight: 600;")
        sub = QLabel("Trae medios a tu proyecto. También puedes soltar archivos en cualquier parte de la ventana.")
        sub.setObjectName("Hint")
        sub.setWordWrap(True)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addSpacing(12)

        grid = QGridLayout()
        grid.setSpacing(14)
        self.cards = {}
        for i, (key, icon, head, text) in enumerate(CARDS):
            btn = ImportCard(icon, head, text)
            btn.clicked.connect(lambda checked=False, k=key: self.card_clicked.emit(k))
            self.cards[key] = btn
            grid.addWidget(btn, i // 2, i % 2)
        lay.addLayout(grid)
        lay.addSpacing(22)

        self.recent_title = QLabel("Proyectos recientes")
        self.recent_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        lay.addWidget(self.recent_title)
        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(4)
        lay.addLayout(self.recent_box)
        self.recent_empty = QLabel("Aún no hay proyectos recientes: los que guardes o abras aparecerán aquí.")
        self.recent_empty.setObjectName("Hint")
        lay.addWidget(self.recent_empty)
        lay.addStretch(1)
        self._recent_buttons: List[QPushButton] = []
        self.set_recent([])

    def set_recent(self, paths: List[str]) -> None:
        for b in self._recent_buttons:
            b.setParent(None)
            b.deleteLater()
        self._recent_buttons = []
        paths = [p for p in paths if p][:RECENT_MAX]
        self.recent_empty.setVisible(not paths)
        for path in paths:
            b = RecentRow(path)
            b.clicked.connect(lambda checked=False, p=path: self.recent_clicked.emit(p))
            self.recent_box.addWidget(b)
            self._recent_buttons.append(b)
