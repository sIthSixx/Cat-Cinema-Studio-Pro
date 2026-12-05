"""Página «Importar» (Qt): tarjetas grandes para traer medios y la lista de proyectos recientes.

Reglas tomadas de la página Importar de FilmCraft (escritas a nuestra manera): es una página completa, no un
panel con pestañas; cada tarjeta hace una sola cosa y, al terminar, te lleva a la página de Edición."""
from __future__ import annotations

import os
from typing import List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

CARDS = (
    ("browse", "Examinar archivos…", "Videos, audio e imágenes de tu equipo"),
    ("bars", "Barras y tono", "Barras SMPTE HD con tono de 1 kHz para calibrar"),
    ("new", "Proyecto nuevo", "Empezar desde cero con la resolución que elijas"),
    ("open", "Abrir proyecto…", "Seguir con un proyecto guardado (.ccsp)"),
)
RECENT_MAX = 6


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
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(10)

        title = QLabel("Importar")
        title.setStyleSheet("font-size: 22px; font-weight: 600;")
        sub = QLabel("Trae medios a tu proyecto. También puedes soltar archivos en cualquier parte de la ventana.")
        sub.setObjectName("Hint")
        sub.setWordWrap(True)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addSpacing(10)

        grid = QGridLayout()
        grid.setSpacing(16)
        self.cards = {}
        for i, (key, head, text) in enumerate(CARDS):
            btn = QPushButton(f"{head}\n{text}")
            btn.setObjectName("ImportCard")
            btn.setMinimumSize(250, 120)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet("QPushButton#ImportCard { text-align: left; padding: 16px; border-radius: 8px; "
                              "border: 1px solid palette(mid); background: palette(alternate-base); }"
                              "QPushButton#ImportCard:hover { border-color: palette(highlight); }")
            btn.clicked.connect(lambda checked=False, k=key: self.card_clicked.emit(k))
            self.cards[key] = btn
            grid.addWidget(btn, i // 2, i % 2)
        grid.setColumnStretch(2, 1)
        lay.addLayout(grid)
        lay.addSpacing(18)

        self.recent_title = QLabel("Recientes")
        self.recent_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        lay.addWidget(self.recent_title)
        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(2)
        lay.addLayout(self.recent_box)
        lay.addStretch(1)
        self._recent_buttons: List[QPushButton] = []
        self.set_recent([])

    def set_recent(self, paths: List[str]) -> None:
        for b in self._recent_buttons:
            b.setParent(None)
            b.deleteLater()
        self._recent_buttons = []
        paths = [p for p in paths if p][:RECENT_MAX]
        self.recent_title.setVisible(bool(paths))
        for path in paths:
            b = QPushButton(f"{os.path.basename(path)}    —    {os.path.dirname(path)}")
            b.setFlat(True)
            b.setStyleSheet("text-align: left; padding: 6px 8px;")
            b.setToolTip(path)
            b.clicked.connect(lambda checked=False, p=path: self.recent_clicked.emit(p))
            self.recent_box.addWidget(b)
            self._recent_buttons.append(b)
