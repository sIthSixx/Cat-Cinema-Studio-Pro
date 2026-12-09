"""Lógica sin Qt de los monitores: escribir un tiempo, márgenes seguros, resolución de reproducción y bucle."""
from __future__ import annotations

from typing import List, Optional, Tuple

from pyedit import interchange as ix

RESOLUTIONS: List[Tuple[str, float]] = [("Completa", 1.0), ("1/2", 0.5), ("1/4", 0.25), ("1/8", 0.125)]
SAFE_ACTION = 0.9          # margen seguro de acción
SAFE_TITLE = 0.8           # margen seguro de títulos


def parse_typed_time(text: str, fps: float, current_frames: int = 0, drop: Optional[bool] = None) -> int:
    """Interpreta lo que se escribe en el campo de tiempo y devuelve el fotograma de destino.

    «1000» = 00:00:10:00 (los dígitos se alinean por la derecha de dos en dos), «1.00» = 1 s 0 fotogramas
    (los separadores : ; . , dividen los campos desde la derecha), «+15» / «-15» = 15 fotogramas desde el actual y
    «+1.00» / «-1.00» = desde el actual con segundos. Los campos pueden desbordar (90 fotogramas = 3 s a 30 fps).
    Lanza ValueError con un texto legible si no es un tiempo."""
    s = (text or "").strip()
    if not s:
        raise ValueError("Escribe un tiempo.")
    rel = 0
    if s[0] in "+-":
        rel = 1 if s[0] == "+" else -1
        s = s[1:]
    seps = ":;.,"
    parts = [p for p in _split(s, seps)]
    if len(parts) == 1:
        digits = parts[0]
        if not digits.isdigit():
            raise ValueError(f"«{text}» no es un tiempo.")
        if rel:
            nums = [int(digits)]
        else:
            nums, end = [], len(digits)
            while end > 0:
                start = max(0, end - 2)
                nums.append(int(digits[start:end] or 0))
                end = start
            nums.reverse()
    else:
        nums = []
        for p in parts:
            if p == "":
                nums.append(0)
            elif p.isdigit():
                nums.append(int(p))
            else:
                raise ValueError(f"Campo no válido: «{p}».")
    if len(nums) > 4:
        raise ValueError("Demasiados campos: usa horas:minutos:segundos:fotogramas.")
    base = ix.nominal_fps(fps)
    if len(nums) == 1 and rel:
        frames = nums[0]
    else:
        h, m, sec, fr = ([0] * (4 - len(nums))) + nums
        use_drop = ix.is_drop(fps) if drop is None else drop
        if use_drop and m < 60 and sec < 60 and fr < base:
            frames = ix.parse_timecode(f"{h:02d}:{m:02d}:{sec:02d};{fr:02d}", fps, True)
        else:
            frames = ((h * 3600 + m * 60 + sec) * base) + fr
    return current_frames + rel * frames if rel else frames


def _split(text: str, seps: str) -> List[str]:
    out, cur = [], ""
    for ch in text:
        if ch in seps:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def safe_rects(x: float, y: float, w: float, h: float) -> List[Tuple[float, float, float, float]]:
    """Rectángulos (x, y, ancho, alto) de los márgenes seguros de acción (90 %) y títulos (80 %) dentro de la imagen."""
    out = []
    for f in (SAFE_ACTION, SAFE_TITLE):
        rw, rh = w * f, h * f
        out.append((x + (w - rw) / 2, y + (h - rh) / 2, rw, rh))
    return out


# Zonas que tapa la interfaz de las aplicaciones de videos cortos verticales (fracciones de la imagen): barra de
# arriba, botones de la derecha y descripción/navegación de abajo. Son orientativas y comunes a todas: lo importante
# (caras, textos) debe quedar fuera de ellas.
APP_ZONES = ((0.0, 0.0, 1.0, 0.07),            # arriba
             (0.86, 0.42, 0.14, 0.36),         # botones a la derecha
             (0.0, 0.78, 1.0, 0.22))           # descripción, música y navegación abajo


def app_zones(x: float, y: float, w: float, h: float) -> List[Tuple[float, float, float, float]]:
    """Rectángulos de APP_ZONES dentro de la imagen; vacío si la imagen no es vertical."""
    if w <= 0 or h <= w * 1.2:
        return []
    return [(x + fx * w, y + fy * h, fw * w, fh * h) for fx, fy, fw, fh in APP_ZONES]


def loop_range(duration: float, seq_in: Optional[float], seq_out: Optional[float]) -> Tuple[float, float]:
    """Tramo que se repite en bucle: lo marcado con I/O, o toda la secuencia."""
    a = 0.0 if seq_in is None else max(0.0, seq_in)
    b = duration if seq_out is None else min(duration, seq_out)
    if b - a <= 1e-6:
        return 0.0, duration
    return a, b


def still_width(stage_width: int, factor: float, cap: int = 1280) -> int:
    """Ancho (px) del fotograma exacto según la resolución de reproducción elegida; `cap` depende del equipo."""
    return max(160, int(max(320, min(cap, stage_width)) * factor))


class FrameCache:
    """Fotogramas exactos ya renderizados (PNG), por número de fotograma y ancho. LRU pequeño, sin Qt.

    Servidor de fotogramas: lo que ya se calculó no se vuelve a calcular, y mientras llega el
    fotograma exacto se puede enseñar el más cercano ya calculado en vez de un salto a negro."""

    def __init__(self, capacity: int = 48):
        self.capacity = max(1, capacity)
        self._data: "dict[Tuple[int, int], bytes]" = {}
        self._order: List[Tuple[int, int]] = []

    def clear(self) -> None:
        self._data.clear()
        self._order.clear()

    def __len__(self) -> int:
        return len(self._data)

    def put(self, frame: int, width: int, png: bytes) -> None:
        key = (int(frame), int(width))
        if key in self._data:
            self._order.remove(key)
        self._data[key] = png
        self._order.append(key)
        while len(self._order) > self.capacity:
            self._data.pop(self._order.pop(0), None)

    def get(self, frame: int, width: int) -> Optional[bytes]:
        key = (int(frame), int(width))
        png = self._data.get(key)
        if png is not None:
            self._order.remove(key)
            self._order.append(key)
        return png

    def nearest(self, frame: int, width: int, max_distance: int) -> Optional[bytes]:
        """El fotograma ya calculado más cercano (mismo ancho) a `max_distance` fotogramas o menos."""
        best, best_d = None, max_distance + 1
        for (f, w), png in self._data.items():
            d = abs(f - int(frame))
            if w == int(width) and d < best_d:
                best, best_d = png, d
        return best
