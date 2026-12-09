"""Dibujo (Qt) compartido por las líneas de tiempo con miniaturas: hoja de fotogramas y onda de audio.

Lo usan la línea de tiempo principal y la tira reutilizable (monitor de origen / rango de exportación), de modo que
las dos se ven igual y el código no se duplica. La lógica de qué casillas dibujar vive en strip_logic (sin Qt)."""
from __future__ import annotations

from typing import Callable, Dict, Optional, Set, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

from pyedit.media import PEAKS_PER_SECOND, MediaCache

from .strip_logic import tile_plan, tile_source_rect, tile_width


class SheetStore:
    """Hojas de miniaturas (una imagen por archivo) cargadas bajo demanda. Pide la generación si aún no existe."""

    def __init__(self, cache: MediaCache):
        self.cache = cache
        self._sheets: Dict[str, Tuple[QPixmap, Dict[str, float]]] = {}
        self._missing: Set[str] = set()

    def invalidate(self, path: str) -> None:
        self._sheets.pop(path, None)
        self._missing.discard(path)

    def get(self, path: str) -> Optional[Tuple[QPixmap, Dict[str, float]]]:
        hit = self._sheets.get(path)
        if hit is not None:
            return hit
        if path in self._missing:
            return None
        layout = self.cache.strip_layout(path)
        sheet = self.cache.strip_path(path)
        if layout is None or sheet is None:
            self._missing.add(path)                     # se vuelve a mirar cuando la caché avisa que terminó
            self.cache.request(path)
            return None
        pix = QPixmap(sheet)
        if pix.isNull():
            self._missing.add(path)
            return None
        self._sheets[path] = (pix, layout)
        if len(self._sheets) > 48:                      # tope de memoria: se descarta la más antigua
            self._sheets.pop(next(iter(self._sheets)))
        return pix, layout


def paint_filmstrip(p: QPainter, store: SheetStore, path: str, x: float, y: float, w: float, h: float,
                    vis_x0: float, vis_x1: float, src_in: float, speed: float, pps: float,
                    opacity: float = 0.82) -> bool:
    """Dibuja la tira de fotogramas de un clip dentro de (x, y, w, h). False si la hoja aún no está lista."""
    got = store.get(path)
    if got is None or h < 4:
        return False
    pix, layout = got
    tw = tile_width(h)
    old = p.opacity()
    p.setOpacity(opacity)
    for tx, tile_w, idx in tile_plan(x, w, vis_x0, vis_x1, tw, src_in, speed, pps, layout):
        sx, sy, sw, sh = tile_source_rect(layout, idx)
        frac = tile_w / tw                                 # la última casilla puede quedar recortada
        p.drawPixmap(QRectF(tx, y, tile_w, h), pix, QRectF(sx, sy, sw * frac, sh))
    p.setOpacity(old)
    return True


def paint_wave(p: QPainter, peaks, color: QColor, x: float, top: float, w: float, h: float,
               vis_x0: float, vis_x1: float, src_in: float, speed: float, pps: float, volume: float = 1.0,
               gain_at: Optional[Callable[[float], float]] = None) -> None:
    """Onda de audio (una barra por columna de píxeles) con los picos de la caché, recortada a lo visible.
    `gain_at(t)`: ganancia en t segundos desde el inicio del clip (keyframes de volumen y fundidos); si se da, sustituye
    a `volume` y la onda crece o se encoge siguiendo la curva."""
    if not peaks or h < 4:
        return
    mid = top + h / 2
    amp = h / 2 - 1
    p.setPen(QPen(color))
    col = int(max(x, vis_x0))
    last = int(min(x + w, vis_x1))
    while col < last:
        s0 = src_in + (col - x) / pps * speed
        s1 = src_in + (col + 1 - x) / pps * speed
        i0 = int(s0 * PEAKS_PER_SECOND)
        if i0 >= len(peaks):
            break
        i1 = max(i0 + 1, int(s1 * PEAKS_PER_SECOND))
        g = gain_at((col + 0.5 - x) / pps) if gain_at is not None else volume
        val = min(1.0, max(peaks[i0:i1] or [0.0]) * max(g, 0.0))        # la onda refleja el volumen del clip
        half = max(0.6, val * amp)
        p.drawLine(QPointF(col + 0.5, mid - half), QPointF(col + 0.5, mid + half))
        col += 1
