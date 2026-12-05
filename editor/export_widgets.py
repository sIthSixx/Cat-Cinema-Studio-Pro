"""Piezas de la pestaña Exportar: secciones plegables (como las de Premiere / FilmCraft)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QToolButton, QVBoxLayout, QWidget


class CollapsibleSection(QFrame):
    """Título con flecha ▸/▾ que muestra u oculta su contenido."""

    toggled = Signal(bool)

    def __init__(self, title: str, content: QWidget, open_: bool = True, parent=None):
        super().__init__(parent)
        self.setObjectName("ExportSection")
        self._title = title
        self.content = content
        self.head = QToolButton()
        self.head.setObjectName("SectionHead")
        self.head.setCheckable(True)
        self.head.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.head.setSizePolicy(self.head.sizePolicy().horizontalPolicy(), self.head.sizePolicy().verticalPolicy())
        self.head.setStyleSheet("QToolButton#SectionHead { text-align: left; font-weight: 600; border: none; padding: 6px 4px; }")
        self.head.clicked.connect(lambda checked: self.set_open(bool(checked)))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(0)
        lay.addWidget(self.head)
        lay.addWidget(content)
        self.set_open(open_)

    def is_open(self) -> bool:
        return self.head.isChecked()

    def set_open(self, on: bool) -> None:
        changed = on != self.head.isChecked()
        self.head.setChecked(on)
        self.head.setText(("▾ " if on else "▸ ") + self._title)
        self.content.setVisible(on)
        if changed:
            self.toggled.emit(on)
