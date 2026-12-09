"""Capa transparente del gotero sobre el monitor de programa (Qt): cursor de gotero, clic = tomar color, Esc/botón derecho = cancelar."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

TIP = (3, 28)                                   # punta del gotero en la rejilla de 32 px: ahí se toma el color


def dropper_pixmap(size: int = 32, ratio: float = 2.0) -> QPixmap:
    """Gotero blanco con borde oscuro (se ve sobre cualquier fondo), en diagonal con la punta abajo a la izquierda."""
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 32.0, size / 32.0)
    tube = QPainterPath()
    tube.moveTo(*TIP)
    tube.lineTo(18.5, 13.5)
    bulb = QPainterPath()
    bulb.addEllipse(QPointF(24.0, 8.0), 5.2, 5.2)
    collar = QPainterPath()
    collar.moveTo(14.5, 10.5)
    collar.lineTo(21.5, 17.5)
    dark, light = QColor(20, 20, 24), QColor(255, 255, 255)
    for pen_w, color in ((6.0, dark), (3.0, light)):              # contorno oscuro y relleno claro
        p.setPen(QPen(color, pen_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(tube)
    for pen_w, color in ((5.5, dark), (2.6, light)):
        p.setPen(QPen(color, pen_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(collar)
    p.setPen(QPen(dark, 1.6))
    p.setBrush(light)
    p.drawPath(bulb)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#a884ff"))                                  # gota en la punta
    p.drawEllipse(QPointF(TIP[0] + 1.6, TIP[1] - 1.6), 1.3, 1.3)
    p.end()
    return pm


def dropper_cursor(size: int = 32) -> QCursor:
    return QCursor(dropper_pixmap(size), int(TIP[0] * size / 32), int(TIP[1] * size / 32))


class EyedropperOverlay(QWidget):
    picked = Signal(float, float)               # posición en píxeles del monitor
    cancelled = Signal()
    keep_on_top = True                          # el monitor lo deja encima de los fotogramas que pinta

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(dropper_cursor())          # el ratón se vuelve un gotero; la punta toma el color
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
        p.setPen(QColor("#a884ff"))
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
