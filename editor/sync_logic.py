"""
Lógica de sincronización y de superposiciones del monitor (SIN Qt).

El tiempo de la secuencia lo manda un reloj propio (`PlayClock`) y los reproductores de
Qt solo se ajustan a él. Así el cabezal avanza parejo aunque un video tarde en cargar.
"""
from __future__ import annotations

import time
from typing import Callable, Optional, Tuple

from pyedit.project import EPS

SEEK_TOLERANCE_MS = 250      # al reproducir, solo se corrige si el reproductor se desvía más que esto
SCRUB_TOLERANCE_MS = 20      # al arrastrar el cabezal sí se busca el fotograma exacto


class PlayClock:
    """Reloj de reproducción: tiempo de la secuencia = t0 + lo transcurrido * velocidad."""

    def __init__(self, monotonic: Callable[[], float] = time.monotonic):
        self._mono = monotonic
        self.running = False
        self.held = False
        self.rate = 1.0
        self._t0 = 0.0
        self._m0 = 0.0

    def start(self, t: float) -> None:
        self._t0 = max(0.0, t)
        self._m0 = self._mono()
        self.running = True
        self.held = False

    def hold(self) -> None:
        """Congela el reloj en su instante actual sin pararlo (precarga: se espera a que haya fotogramas listos)."""
        if self.running and not self.held:
            self._t0 = self.now()
            self.held = True

    def release(self) -> None:
        """Vuelve a dejar correr el reloj desde donde se congeló."""
        if self.held:
            self.held = False
            self._m0 = self._mono()

    def now(self) -> float:
        if not self.running or self.held:
            return self._t0
        return self._t0 + (self._mono() - self._m0) * self.rate

    def stop(self) -> float:
        t = self.now()
        self.running = False
        self.held = False
        self._t0 = t
        return t

    def seek(self, t: float) -> None:
        """Mueve el reloj sin cambiar si está corriendo o no."""
        self._t0 = max(0.0, t)
        self._m0 = self._mono()


def playback_window(duration: float, playhead: float) -> Optional[Tuple[float, float]]:
    """(inicio, fin) al pulsar reproducir. Si el cabezal está al final, arranca desde 0.
    None si la secuencia está vacía."""
    if duration <= EPS:
        return None
    start = playhead if playhead < duration - 0.05 else 0.0
    return max(0.0, start), duration


def needs_seek(current_ms: int, target_ms: int, playing: bool) -> bool:
    tol = SEEK_TOLERANCE_MS if playing else SCRUB_TOLERANCE_MS
    return abs(int(current_ms) - int(target_ms)) > tol


def to_ms(seconds: float) -> int:
    return max(0, int(round(seconds * 1000)))


# --------------------------------------------------------------------------
# Superposición de textos sobre el monitor
# --------------------------------------------------------------------------

_MARGIN_X = 0.05
_MARGIN_Y = 0.08


def overlay_origin(position: str, stage_w: float, stage_h: float,
                   w: float, h: float) -> Tuple[float, float]:
    """Esquina superior izquierda de un texto de tamaño (w, h). Igual que el render (core._POS)."""
    left, right = stage_w * _MARGIN_X, stage_w - w - stage_w * _MARGIN_X
    top, bottom = stage_h * _MARGIN_Y, stage_h - h - stage_h * _MARGIN_Y
    cx, cy = (stage_w - w) / 2, (stage_h - h) / 2
    table = {
        "center": (cx, cy),
        "top": (cx, top),
        "bottom": (cx, bottom),
        "top-left": (left, top),
        "top-right": (right, top),
        "bottom-left": (left, bottom),
        "bottom-right": (right, bottom),
    }
    return table.get(position, (cx, cy))


def scaled_font_px(size: int, project_h: float, stage_h: float) -> int:
    """El tamaño del texto se define sobre la altura del proyecto; en el monitor se reduce igual."""
    if project_h <= 0:
        return max(6, int(size))
    return max(6, int(round(size * stage_h / project_h)))


def qt_color_name(color: str) -> str:
    """Convierte un color de FFmpeg ('0xRRGGBB', 'white@0.5', '#RRGGBBAA') a algo que entiende QColor."""
    c = (color or "white").strip().split("@", 1)[0]
    if c.lower().startswith("0x"):
        c = "#" + c[2:]
    if c.startswith("#") and len(c) == 9:          # RRGGBBAA -> AARRGGBB
        c = "#" + c[7:9] + c[1:7]
    return c or "white"


def fit_rect(src_w: float, src_h: float, box_w: float, box_h: float) -> Tuple[float, float, float, float]:
    """(x, y, w, h) del rectángulo de `src` ajustado dentro de `box` conservando la proporción."""
    if src_w <= 0 or src_h <= 0 or box_w <= 0 or box_h <= 0:
        return 0.0, 0.0, max(0.0, box_w), max(0.0, box_h)
    k = min(box_w / src_w, box_h / src_h)
    w, h = src_w * k, src_h * k
    return (box_w - w) / 2, (box_h - h) / 2, w, h


# --------------------------------------------------------------------------
# Inspector
# --------------------------------------------------------------------------

_FIELDS = {
    "video": ["name", "speed", "opacity", "fade_in", "fade_out"],
    "image": ["name", "duration", "opacity", "fade_in", "fade_out"],
    "audio": ["name", "speed", "volume", "fade_in", "fade_out"],
    "text": ["name", "text", "size", "color", "position", "box", "duration"],
}


def inspector_fields(kind: str):
    """Propiedades que el Inspector muestra para cada tipo de clip (solo las que el render aplica)."""
    return list(_FIELDS.get(kind, ["name"]))
