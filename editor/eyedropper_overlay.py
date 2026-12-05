"""Capa transparente del gotero sobre el monitor de programa (Qt): cursor de cruz, clic = tomar color, Esc/botón derecho = cancelar."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget


class EyedropperOverlay(QWidget):
    picked = Signal(float, float)               # posición en píxeles del monitor
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.hide()

    def start(self, rect) -> None:
        self.setGeometry(rect)
        self.show()
        self.raise_()
        self.setFocus()

    def stop(self) -> None:
        self.hide()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setPen(QColor("#ffd24a"))
        p.drawRect(self.rect().adjusted(1, 1, -2, -2))
        p.setPen(QColor("#ffffff"))
        p.drawText(self.rect().adjusted(10, 8, -10, -8), int(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft),
                   "Gotero: haz clic en el color que quieres quitar  ·  Esc para cancelar")
        p.end()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            pos: QPointF = e.position()
            self.picked.emit(pos.x(), pos.y())
        else:
            self.cancelled.emit()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
        else:
            super().keyPressEvent(e)
