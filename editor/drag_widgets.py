"""Piezas (Qt) del arrastre desde el monitor de origen: botón de arrastre y la imagen que acompaña al cursor.

La carga útil y los modos están en drag_logic (sin Qt)."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QByteArray, QMimeData, QPoint, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDrag, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from .drag_logic import DRAG_MIME, DragPayload


def drag_pixmap(text: str, fill: str, text_color: str) -> QPixmap:
    """Etiqueta redondeada que viaja con el cursor («Solo video», «Solo audio», «Video + audio»)."""
    pix = QPixmap(150, 30)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    bg = QColor(fill)
    bg.setAlpha(225)
    p.setBrush(bg)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(0, 0, 150, 30), 6, 6)
    font = QFont(p.font())
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor(text_color))
    p.drawText(QRectF(0, 0, 150, 30), Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    return pix


def start_drag(source: QWidget, payload: DragPayload, fill: str = "#f5c400", text_color: str = "#0b0b0c") -> None:
    """Empieza un arrastre del medio (con su modo y rango). También lleva la URL del archivo por si se suelta fuera."""
    mime = QMimeData()
    mime.setData(DRAG_MIME, QByteArray(payload.to_bytes()))
    mime.setUrls([QUrl.fromLocalFile(payload.path)])
    drag = QDrag(source)
    drag.setMimeData(mime)
    pix = drag_pixmap(payload.label, fill, text_color)
    drag.setPixmap(pix)
    drag.setHotSpot(QPoint(pix.width() // 2, pix.height() // 2))
    drag.exec(Qt.DropAction.CopyAction)


class DragHandle(QToolButton):
    """Botón que, al arrastrarlo (no al pulsarlo), lleva el video, el audio o ambos a la línea de tiempo."""

    def __init__(self, mode: str, provider: Callable[[str], Optional[DragPayload]], colors: Callable[[], tuple],
                 parent=None):
        super().__init__(parent)
        self.mode = mode
        self._provider = provider
        self._colors = colors
        self._press: Optional[QPoint] = None
        self.setObjectName("Transport")

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position().toPoint()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._press is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            if (e.position().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance():
                self._press = None
                payload = self._provider(self.mode)
                if payload is not None:
                    fill, text = self._colors()
                    start_drag(self, payload, fill, text)
                return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._press = None
        super().mouseReleaseEvent(e)
