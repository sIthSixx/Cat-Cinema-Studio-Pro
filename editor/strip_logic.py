"""Lógica (SIN Qt) de la línea de tiempo reutilizable: tira de miniaturas + onda + rango Entrada/Salida + cabezal.

Es el estilo de la línea de tiempo del rescalador, pensado para usarse en varios sitios:
  * monitor de origen (un archivo),
  * selector del rango de exportación (la secuencia),
  * y, a nivel de dibujo (`detail_level`, `tile_plan`), también en la línea de tiempo principal.

`StripView` guarda el zoom/desplazamiento y traduce el ratón en acciones; el widget solo dibuja y reenvía eventos.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from pyedit.media import strip_index

# ---- nivel de detalle (zoom adaptativo): al alejarse mucho los clips pasan a bloques de color sólido -----------
SOLID_MIN_CLIP_PX = 36          # un clip más angosto que esto no puede mostrar miniaturas legibles
SOLID_MIN_BODY_PX = 14          # pistas muy bajas: color sólido
SOLID_MIN_PPS = 4.0             # menos de 4 px por segundo = vista muy alejada
TILE_ASPECT = 16 / 9


def detail_level(pps: float, clip_px: float, body_h: float) -> str:
    """«solid» (bloque de color) o «full» (miniaturas + onda)."""
    if body_h < SOLID_MIN_BODY_PX or clip_px < SOLID_MIN_CLIP_PX or pps < SOLID_MIN_PPS:
        return "solid"
    return "full"


def tile_width(body_h: float) -> float:
    return max(8.0, body_h * TILE_ASPECT)


def tile_plan(clip_x: float, clip_w: float, vis_x0: float, vis_x1: float, tile_w: float, src_in: float,
              speed: float, pps: float, layout: Dict[str, float]) -> List[Tuple[float, float, int]]:
    """Casillas visibles de la tira de un clip: [(x, ancho, número de fotograma de la hoja)].

    Las casillas se anclan al inicio del clip (no a la pantalla), así no «bailan» al desplazar la vista, y solo se
    generan las que caen dentro de [vis_x0, vis_x1]."""
    if tile_w <= 0 or clip_w <= 0 or pps <= 0:
        return []
    first = max(0, int((max(vis_x0, clip_x) - clip_x) // tile_w))
    end = min(vis_x1, clip_x + clip_w)
    out: List[Tuple[float, float, int]] = []
    n = first
    while True:
        x = clip_x + n * tile_w
        if x >= end:
            break
        centre = min(x + tile_w / 2, clip_x + clip_w)           # el instante del centro de la casilla
        t = src_in + (centre - clip_x) / pps * speed
        out.append((x, min(tile_w, clip_x + clip_w - x), strip_index(layout, t)))
        n += 1
    return out


def tile_source_rect(layout: Dict[str, float], index: int) -> Tuple[int, int, int, int]:
    """Rectángulo (x, y, ancho, alto) del fotograma `index` dentro de la hoja de miniaturas."""
    cols = int(layout["cols"])
    r, c = divmod(int(index), cols)
    tw, th = int(layout["tw"]), int(layout["th"])
    return c * tw, r * th, tw, th


# ---- vista de una tira (un solo medio o la secuencia) -------------------------------------------------------------

_STEPS: List[Tuple[float, int]] = [
    (0.04, 2), (0.1, 2), (0.2, 4), (0.5, 5), (1, 5), (2, 4), (5, 5), (10, 5), (15, 3),
    (30, 3), (60, 6), (120, 4), (300, 5), (600, 5), (1800, 6), (3600, 6),
]


def fmt_ruler(t: float) -> str:
    t = max(0.0, t)
    s = int(round(t))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


class StripView:
    """Zoom, desplazamiento, rango I/O y cabezal de una tira. El tiempo está en segundos; la x, en píxeles del widget."""

    HANDLE_PX = 7.0               # tolerancia para «agarrar» una bandera de entrada/salida
    EDGE_PX = 24.0                # al arrastrar cerca del borde, la vista se desplaza sola
    MAX_PPS = 2000.0
    MIN_RANGE = 0.04              # el rango no puede ser más corto (≈ 1 fotograma)

    def __init__(self, duration: float = 0.0, width: int = 600):
        self.duration = max(0.0, float(duration))
        self.width = max(50, int(width))
        self.view_start = 0.0
        self.view_len = max(self.duration, 1.0)
        self.playhead = 0.0
        self.mark_in: Optional[float] = None
        self.mark_out: Optional[float] = None
        self._drag: Optional[str] = None
        self._drag_off = 0.0
        self._pan_origin: Optional[Tuple[float, float]] = None

    # ---- geometría ----------------------------------------------------------------------------------------------

    @property
    def pps(self) -> float:
        return self.width / max(1e-9, self.view_len)

    def x_of(self, t: float) -> float:
        return (t - self.view_start) * self.pps

    def t_of(self, x: float) -> float:
        return self.view_start + x / self.pps

    def set_duration(self, duration: float) -> None:
        self.duration = max(0.0, float(duration))
        self.fit()
        self.playhead = min(self.playhead, self.duration)
        self.mark_in = None if self.mark_in is None else min(self.mark_in, self.duration)
        self.mark_out = None if self.mark_out is None else min(self.mark_out, self.duration)

    def set_width(self, width: int) -> None:
        keep_pps = self.pps
        self.width = max(50, int(width))
        self.view_len = self.width / max(1e-9, keep_pps)
        self._clamp()

    def fit(self) -> None:
        self.view_start = 0.0
        self.view_len = max(self.duration, 0.1)

    def _clamp(self) -> None:
        max_len = max(self.duration, 0.1)
        min_len = self.width / self.MAX_PPS
        self.view_len = max(min_len, min(self.view_len, max_len))
        self.view_start = max(0.0, min(self.view_start, max(0.0, self.duration - self.view_len)))

    def zoom_at(self, x: float, factor: float) -> None:
        """Acerca (factor > 1) o aleja (< 1) manteniendo fijo el instante bajo el cursor."""
        t = self.t_of(x)
        self.view_len = self.view_len / max(1e-6, factor)
        self._clamp()
        self.view_start = t - x / self.pps
        self._clamp()

    def pan_px(self, dx: float) -> None:
        self.view_start += dx / self.pps
        self._clamp()

    def ensure_visible(self, t: float, margin: float = 0.1) -> bool:
        """Desplaza la vista para que `t` quede dentro (lo usa el cabezal al reproducir). True si se movió."""
        lo, hi = self.view_start, self.view_start + self.view_len
        pad = self.view_len * margin
        before = self.view_start
        if t < lo + pad * 0.2:
            self.view_start = t - pad
        elif t > hi - pad:
            self.view_start = t - self.view_len + pad
        self._clamp()
        return abs(self.view_start - before) > 1e-9

    def is_zoomed(self) -> bool:
        return self.view_len < self.duration - 1e-6

    # ---- rango ----------------------------------------------------------------------------------------------------

    def set_marks(self, a: Optional[float], b: Optional[float]) -> None:
        self.mark_in = None if a is None else max(0.0, min(float(a), self.duration))
        self.mark_out = None if b is None else max(0.0, min(float(b), self.duration))

    def marks(self) -> Optional[Tuple[float, float]]:
        """(entrada, salida) efectivas; con una sola marca, la otra es el extremo del medio."""
        if self.mark_in is None and self.mark_out is None:
            return None
        a = self.mark_in if self.mark_in is not None else 0.0
        b = self.mark_out if self.mark_out is not None else self.duration
        return (a, b) if b > a else (b, a)

    # ---- ruler ------------------------------------------------------------------------------------------------------

    def ticks(self) -> List[Tuple[float, bool, str]]:
        """[(tiempo, es_marca_mayor, etiqueta)] visibles. Mayores cada ≥ 90 px; menores subdividen."""
        pps = self.pps
        major, div = next(((s, d) for s, d in _STEPS if s * pps >= 90), _STEPS[-1])
        minor = major / div
        out: List[Tuple[float, bool, str]] = []
        t0, t1 = self.view_start, self.view_start + self.view_len
        n = int(t0 // minor)
        while n * minor <= t1 + minor:
            t = n * minor
            if 0 <= t <= self.duration + 1e-9:
                is_major = abs((t / major) - round(t / major)) < 1e-6
                out.append((t, is_major, fmt_ruler(t) if is_major else ""))
            n += 1
        return out

    # ---- interacción ---------------------------------------------------------------------------------------------------

    def hit(self, x: float) -> str:
        """Qué hay bajo x: «in», «out», «range» (dentro del rango marcado) o «time»."""
        m = self.marks()
        if m is not None:
            xa, xb = self.x_of(m[0]), self.x_of(m[1])
            near_a = abs(x - xa) <= self.HANDLE_PX and self.mark_in is not None
            near_b = abs(x - xb) <= self.HANDLE_PX and self.mark_out is not None
            if near_a and near_b:                                  # banderas casi juntas: gana la más cercana
                return "in" if (abs(x - xa) < abs(x - xb) or (abs(x - xa) == abs(x - xb) and x < xa)) else "out"
            if near_a:
                return "in"
            if near_b:
                return "out"
            if xa < x < xb and self.mark_in is not None and self.mark_out is not None:
                return "range"
        return "time"

    def press(self, x: float, button: str = "left", on_range_bar: bool = False) -> Optional[Tuple]:
        """Botón pulsado. Devuelve un evento: ("seek", t) | ("marks", a, b) | None."""
        if button == "right" or button == "middle":
            self._drag, self._pan_origin = "pan", (x, self.view_start)
            return None
        what = self.hit(x) if on_range_bar or True else "time"
        if what == "in" or what == "out":
            self._drag = what
            return None
        if what == "range" and on_range_bar:
            self._drag, self._drag_off = "range", self.t_of(x) - (self.mark_in or 0.0)
            return None
        self._drag = "scrub"
        t = max(0.0, min(self.duration, self.t_of(x)))
        self.playhead = t
        return ("seek", t)

    def move(self, x: float) -> Optional[Tuple]:
        if self._drag is None:
            return None
        if self._drag == "pan" and self._pan_origin is not None:
            self.view_start = self._pan_origin[1] - (x - self._pan_origin[0]) / self.pps
            self._clamp()
            return ("pan",)
        if x < self.EDGE_PX:
            self.pan_px(-(self.EDGE_PX - x) * 0.6)
        elif x > self.width - self.EDGE_PX:
            self.pan_px((x - (self.width - self.EDGE_PX)) * 0.6)
        t = max(0.0, min(self.duration, self.t_of(x)))
        if self._drag == "scrub":
            self.playhead = t
            return ("seek", t)
        if self._drag == "in":
            limit = (self.mark_out if self.mark_out is not None else self.duration) - self.MIN_RANGE
            self.mark_in = max(0.0, min(t, limit))
            return ("marks", self.mark_in, self.mark_out)
        if self._drag == "out":
            limit = (self.mark_in if self.mark_in is not None else 0.0) + self.MIN_RANGE
            self.mark_out = min(self.duration, max(t, limit))
            return ("marks", self.mark_in, self.mark_out)
        if self._drag == "range" and self.mark_in is not None and self.mark_out is not None:
            length = self.mark_out - self.mark_in
            start = max(0.0, min(self.duration - length, t - self._drag_off))
            self.mark_in, self.mark_out = start, start + length
            return ("marks", self.mark_in, self.mark_out)
        return None

    def release(self) -> Optional[str]:
        what, self._drag, self._pan_origin = self._drag, None, None
        return what

    def wheel(self, x: float, delta: float, shift: bool = False, ctrl: bool = False) -> None:
        """Rueda: zoom alrededor del cursor; con Mayús (o si no hay zoom que hacer) desplaza."""
        if shift:
            self.pan_px(-delta * 0.5)
        else:
            self.zoom_at(x, 1.25 if delta > 0 else 0.8)
