"""Piezas de los monitores: campo de tiempo (escribir o arrastrar) y márgenes seguros."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtCore import QRect
from typing import Optional

from PySide6.QtGui import QColor, QImage, QPainter, QPen, QTransform
from PySide6.QtWidgets import QLineEdit, QWidget

from . import monitor_logic as ml


class TimecodeField(QLineEdit):
    """Tiempo del monitor. Clic = escribir un tiempo (Intro confirma, Esc cancela, perder el foco confirma);
    arrastrar a los lados = mover el cabezal un fotograma por píxel (Mayús ×10)."""

    scrubbed = Signal(int)            # fotogramas a moverse desde donde se pulsó
    typed = Signal(str)               # texto escrito y confirmado
    scrub_started = Signal()

    DRAG_THRESHOLD_PX = 4

    def __init__(self, text: str = "00:00:00:00", parent=None):
        super().__init__(text, parent)
        self.setObjectName("Timecode")
        self.setReadOnly(True)
        self.setFrame(False)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setToolTip("Clic para escribir un tiempo (1000 = 00:00:10:00, +15 = 15 fotogramas más). "
                        "Arrastra para mover el cabezal (Mayús ×10).")
        self._press_x = 0
        self._dragging = False
        self._editing = False

    def set_time_text(self, text: str) -> None:
        """Actualiza lo mostrado, salvo mientras se está escribiendo."""
        if not self._editing:
            self.setText(text)

    # ---- ratón ----------------------------------------------------------------------------

    def mousePressEvent(self, e) -> None:
        if self._editing:
            super().mousePressEvent(e)
            return
        self._press_x = int(e.position().x())
        self._dragging = False
        e.accept()

    def mouseMoveEvent(self, e) -> None:
        if self._editing or not (e.buttons() & Qt.MouseButton.LeftButton):
            super().mouseMoveEvent(e)
            return
        dx = int(e.position().x()) - self._press_x
        if not self._dragging and abs(dx) >= self.DRAG_THRESHOLD_PX:
            self._dragging = True
            self.scrub_started.emit()
        if self._dragging:
            mult = 10 if (e.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 1
            self.scrubbed.emit(dx * mult)
        e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if self._editing:
            super().mouseReleaseEvent(e)
            return
        if not self._dragging:
            self.begin_edit()
        self._dragging = False
        e.accept()

    # ---- escribir -------------------------------------------------------------------------

    def begin_edit(self) -> None:
        self._editing = True
        self._before = self.text()
        self.setReadOnly(False)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.setFocus()
        self.selectAll()

    def _end_edit(self) -> None:
        self._editing = False
        self.setReadOnly(True)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.deselect()

    def keyPressEvent(self, e) -> None:
        if self._editing and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            text = self.text()
            self._end_edit()
            self.clearFocus()
            self.typed.emit(text)
            return
        if self._editing and e.key() == Qt.Key.Key_Escape:
            self._end_edit()
            self.setText(self._before)
            self.clearFocus()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e) -> None:
        if self._editing:
            text = self.text()
            self._end_edit()
            self.typed.emit(text)
        super().focusOutEvent(e)


class SafeMarginsOverlay(QWidget):
    """Líneas de los márgenes seguros (acción 90 %, títulos 80 %) y cruz central sobre la imagen; y, en videos
    verticales, las zonas que tapa la interfaz de las aplicaciones de videos cortos. No recibe el ratón."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._rect = (0.0, 0.0, 0.0, 0.0)
        self.margins = False
        self.apps = False
        self.hide()

    def set_modes(self, margins: bool, apps: bool) -> None:
        self.margins, self.apps = bool(margins), bool(apps)
        self.setVisible(self.margins or self.apps)
        self.update()

    def set_frame_rect(self, x: float, y: float, w: float, h: float) -> None:
        self._rect = (x, y, w, h)
        self.update()

    def paintEvent(self, event) -> None:
        x, y, w, h = self._rect
        if w <= 0 or h <= 0:
            return
        p = QPainter(self)
        if self.apps:
            p.setPen(QPen(QColor(248, 113, 113, 170), 1, Qt.PenStyle.DashLine))
            for rx, ry, rw, rh in ml.app_zones(x, y, w, h):
                p.fillRect(QRect(int(rx), int(ry), int(rw), int(rh)), QColor(220, 38, 38, 55))
                p.drawRect(int(rx), int(ry), int(rw), int(rh))
        if not self.margins:
            p.end()
            return
        for (rx, ry, rw, rh), alpha in zip(ml.safe_rects(x, y, w, h), (130, 95)):
            p.setPen(QPen(QColor(255, 255, 255, alpha), 1))
            p.drawRect(int(rx), int(ry), int(rw), int(rh))
        cx, cy = x + w / 2, y + h / 2
        p.setPen(QPen(QColor(255, 255, 255, 130), 1))
        p.drawLine(int(cx - 8), int(cy), int(cx + 8), int(cy))
        p.drawLine(int(cx), int(cy - 8), int(cx), int(cy + 8))
        p.end()


class FramePane(QWidget):
    """Superficie única donde se pinta el fotograma ya compuesto (lo que entrega el servidor de fotogramas).
    No recibe el ratón: lo de encima (controles directos, gotero) y la pantalla lo siguen recibiendo."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._img: QImage = QImage()
        self._live: Optional[QTransform] = None     # al arrastrar escala/posición: el fotograma movido en vivo
        self._live_opacity = 1.0
        self.hide()

    def set_frame(self, data: bytes, w: int, h: int) -> None:
        img = QImage(data, w, h, 3 * w, QImage.Format.Format_RGB888)
        self._img = img.copy()                       # copia: los bytes de la caché pueden soltarse
        self.update()

    def set_image(self, img: QImage) -> None:
        self._img = img
        self.update()

    def image(self) -> QImage:
        return self._img

    def set_live(self, transform: Optional[QTransform], opacity: float = 1.0) -> None:
        """Pinta el fotograma con una transformación extra (sin esperar a FFmpeg); None = tal cual."""
        self._live, self._live_opacity = transform, max(0.0, min(1.0, opacity))
        self.update()

    def live_on(self) -> bool:
        return self._live is not None

    def has_image(self) -> bool:
        return not self._img.isNull()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        if not self._img.isNull():
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            if self._live is not None:
                p.setClipRect(self.rect())
                p.setTransform(self._live)
                p.setOpacity(self._live_opacity)
            p.drawImage(QRect(0, 0, self.width(), self.height()), self._img)
        p.end()
