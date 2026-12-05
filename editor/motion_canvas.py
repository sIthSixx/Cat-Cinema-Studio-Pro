"""
Lienzo del monitor de programa para clips con movimiento (Qt).

QVideoWidget solo puede moverse y cambiar de tamaño como un rectángulo y se sale del encuadre (tapaba la línea de tiempo).
Aquí el fotograma se pinta con QPainter, RECORTADO al encuadre y con la misma transformación que el render
(posición, escala, rotación, anclaje y opacidad), así que lo que se sale del encuadre simplemente no se ve.
Los fotogramas llegan del `videoSink()` del QVideoWidget (el reproductor sigue mandándole el video como siempre).
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QWidget

from . import transform_handles as th


class MotionCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._frame = None                     # último QVideoFrame (barato de guardar; se convierte al pintar)
        self._img: Optional[QImage] = None
        self._static: Optional[QImage] = None  # imagen fija (clips de imagen)
        self._params: Optional[th.PaintParams] = None
        self._clip: QRect = QRect()
        self._opacity = 1.0
        self.hide()

    # ---- datos ----------------------------------------------------------------------------------

    def on_frame(self, frame) -> None:
        self._frame = frame
        self._img = None
        if self.isVisible():
            self.update()

    def set_static_image(self, img: Optional[QImage]) -> None:
        self._static = img
        self.update()

    def set_params(self, params: Optional[th.PaintParams], frame_rect: QRect, opacity: float) -> None:
        self._params, self._clip, self._opacity = params, frame_rect, max(0.0, min(1.0, opacity))
        self.update()

    def _image(self) -> Optional[QImage]:
        if self._static is not None:
            return self._static
        if self._img is None and self._frame is not None:
            try:
                img = self._frame.toImage()
            except Exception:                                   # noqa: BLE001 - un fotograma ilegible no debe romper la pantalla
                img = None
            self._img = img if img is not None and not img.isNull() else None
        return self._img

    # ---- dibujo -----------------------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        pr = self._params
        img = self._image()
        if pr is None or img is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setClipRect(self._clip)                              # lo que se sale del encuadre no se dibuja
        p.setOpacity(self._opacity)
        p.translate(pr.tx, pr.ty)
        p.rotate(pr.rot)
        p.scale(pr.sx, pr.sy)
        p.translate(-pr.ax, -pr.ay)
        p.drawImage(QRectF(pr.rx, pr.ry, pr.rw, pr.rh), img)
        p.end()
