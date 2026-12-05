"""Ámbitos de video (forma de onda, parada RGB/YUV, histograma y vectorscopios YUV/HLS) — lógica sin Qt.

Entrada: un fotograma rgb24 (el del monitor de Programa) diezmado a como mucho MAX_W × MAX_H muestras, tomando la muestra más cercana
(sin promediar, para que los colores planos y las barras caigan en celdas exactas). Cada ámbito es una **rejilla de conteos**
(«cuántas muestras caen en esta celda»); el panel las pinta con una intensidad logarítmica, como un fósforo.

Rejillas: forma de onda y parada = ancho de la señal × `rows` niveles (con 256 filas sobre [0,1], el valor de 8 bits c cae en la fila c);
vectorscopio = `vector_size`² con Cb a la derecha y Cr hacia arriba, ±VECTOR_EXTENT."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

MAX_W, MAX_H = 240, 135                      # señal diezmada (el cálculo es Python puro: se mantiene pequeña)
VECTOR_EXTENT = 0.6                          # semiancho del plano del vectorscopio en unidades Cb/Cr
BINS = 256
SKIN_TONE_DEG = 123.0                        # línea del tono de piel: 123° desde +Cb

KINDS = ("waveform", "parade", "histogram", "vectorscope_yuv", "vectorscope_hls")
KIND_LABELS = {"waveform": "Forma de onda", "parade": "Parada", "histogram": "Histograma",
               "vectorscope_yuv": "Vectorscopio YUV", "vectorscope_hls": "Vectorscopio HLS"}
WAVEFORM_TYPES = {"rgb": "RGB", "luma": "Luma", "yc": "YC", "yc_no_chroma": "YC sin croma"}
PARADE_TYPES = {"rgb": "RGB", "yuv": "YUV", "rgb_white": "RGB-blanco"}
COLOR_SPACES = {"rec601": "Rec. 601", "rec709": "Rec. 709", "rec2020": "Rec. 2020"}
BRIGHTNESS = {"dim": ("Tenue", 0.55), "normal": ("Normal", 1.0), "bright": ("Brillante", 1.6)}
TARGETS = {"75": ("75 %", 0.75), "100": ("100 %", 1.0)}
KR_KB = {"rec601": (0.299, 0.114), "rec709": (0.2126, 0.0722), "rec2020": (0.2627, 0.0593)}


def rgb_to_ycbcr(r: float, g: float, b: float, space: str = "rec709") -> Tuple[float, float, float]:
    """R'G'B' (0..1) → Y' (0..1), Cb y Cr (−0.5..0.5)."""
    kr, kb = KR_KB.get(space, KR_KB["rec709"])
    y = kr * r + (1.0 - kr - kb) * g + kb * b
    return y, (b - y) / (2.0 * (1.0 - kb)), (r - y) / (2.0 * (1.0 - kr))


def rgb_to_hsl(r: float, g: float, b: float) -> Tuple[float, float, float]:
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2.0
    d = mx - mn
    if d <= 1e-9:
        return 0.0, 0.0, l
    s = d / (1.0 - abs(2.0 * l - 1.0)) if abs(2.0 * l - 1.0) < 1.0 else 0.0
    if mx == r:
        h = ((g - b) / d) % 6.0
    elif mx == g:
        h = (b - r) / d + 2.0
    else:
        h = (r - g) / d + 4.0
    return h / 6.0, s, l


@dataclass
class Params:
    space: str = "rec709"
    clamp: bool = True                        # «Limitar señal»: se recorta a 0..1 antes de dibujar
    rows: int = 256
    vector_size: int = 255                    # impar: el centro es una celda

    def range(self) -> Tuple[float, float]:
        return (0.0, 1.0) if self.clamp else (-0.1, 1.1)


@dataclass
class Signal:
    w: int = 0
    h: int = 0
    rgb: List[Tuple[float, float, float]] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.rgb)

    @staticmethod
    def from_rgb24(w: int, h: int, data: bytes, max_w: int = MAX_W, max_h: int = MAX_H) -> "Signal":
        if w <= 0 or h <= 0 or len(data) < w * h * 3:
            return Signal()
        sx, sy = max(1, -(-w // max_w)), max(1, -(-h // max_h))
        lut = [i / 255.0 for i in range(256)]
        out: List[Tuple[float, float, float]] = []
        for y in range(0, h, sy):
            base = y * w * 3
            for x in range(0, w, sx):
                i = base + x * 3
                out.append((lut[data[i]], lut[data[i + 1]], lut[data[i + 2]]))
        return Signal(-(-w // sx), -(-h // sy), out)


@dataclass
class Grid:
    name: str
    cols: int
    rows: int
    data: List[int] = field(default_factory=list)      # data[fila * cols + col]; la fila 0 es el nivel más bajo

    def __post_init__(self):
        if not self.data:
            self.data = [0] * (self.cols * self.rows)

    def at(self, col: int, row: int) -> int:
        return self.data[row * self.cols + col]

    def total(self) -> int:
        return sum(self.data)

    def max(self) -> int:
        return max(self.data) if self.data else 0

    def rows_in(self, col: int) -> List[int]:
        return [r for r in range(self.rows) if self.at(col, r) > 0]


@dataclass
class Waveform:
    lo: float
    hi: float
    per_column: int
    traces: List[Grid]

    def trace(self, name: str) -> Optional[Grid]:
        return next((t for t in self.traces if t.name == name), None)


def row_of(v: float, lo: float, hi: float, rows: int) -> Optional[int]:
    t = (v - lo) / (hi - lo)
    if not (0.0 <= t <= 1.0):
        return None
    return min(rows - 1, int(round(t * (rows - 1))))


def _build(sig: Signal, p: Params, names: Sequence[str], sample) -> Waveform:
    lo, hi = p.range()
    rows = max(2, p.rows)
    traces = [Grid(n, sig.w, rows) for n in names]
    clamp = p.clamp
    w = sig.w
    for i, (r, g, b) in enumerate(sig.rgb):
        if clamp:
            r = 0.0 if r < 0.0 else 1.0 if r > 1.0 else r
            g = 0.0 if g < 0.0 else 1.0 if g > 1.0 else g
            b = 0.0 if b < 0.0 else 1.0 if b > 1.0 else b
        x = i % w
        for t, v in sample(r, g, b):
            if clamp:
                v = 0.0 if v < 0.0 else 1.0 if v > 1.0 else v
            row = row_of(v, lo, hi, rows)
            if row is not None:
                traces[t].data[row * w + x] += 1
    return Waveform(lo, hi, sig.h, traces)


def waveform(sig: Signal, kind: str, p: Params) -> Waveform:
    sp = p.space
    if kind == "luma" or kind == "yc_no_chroma":
        return _build(sig, p, ["Y"], lambda r, g, b: [(0, rgb_to_ycbcr(r, g, b, sp)[0])])
    if kind == "yc":
        def yc(r, g, b):
            y, cb, cr = rgb_to_ycbcr(r, g, b, sp)
            c = math.hypot(cb, cr)
            return [(0, y), (1, y + c), (1, y - c)] if c > 1e-6 else [(0, y), (1, y)]
        return _build(sig, p, ["Y", "C"], yc)
    return _build(sig, p, ["R", "G", "B"], lambda r, g, b: [(0, r), (1, g), (2, b)])


def parade(sig: Signal, kind: str, p: Params) -> Waveform:
    sp = p.space
    if kind == "yuv":
        def yuv(r, g, b):
            y, cb, cr = rgb_to_ycbcr(r, g, b, sp)
            return [(0, y), (1, cb + 0.5), (2, cr + 0.5)]
        return _build(sig, p, ["Y", "Cb", "Cr"], yuv)
    if kind == "rgb_white":
        return _build(sig, p, ["R", "G", "B", "Y"],
                      lambda r, g, b: [(0, r), (1, g), (2, b), (3, rgb_to_ycbcr(r, g, b, sp)[0])])
    return _build(sig, p, ["R", "G", "B"], lambda r, g, b: [(0, r), (1, g), (2, b)])


@dataclass
class Histogram:
    r: List[int]
    g: List[int]
    b: List[int]
    y: List[int]
    samples: int
    below: List[int]
    above: List[int]


def bin_of(v: float) -> Optional[int]:
    if 0.0 <= v <= 1.0 + 1e-6:
        return min(BINS - 1, int(round(v * 255.0)))
    return None


def histogram(sig: Signal, p: Params) -> Histogram:
    h = Histogram([0] * BINS, [0] * BINS, [0] * BINS, [0] * BINS, len(sig), [0] * 4, [0] * 4)
    chans = (h.r, h.g, h.b, h.y)
    for r, g, b in sig.rgb:
        y = rgb_to_ycbcr(r, g, b, p.space)[0]
        for i, v in enumerate((r, g, b, y)):
            k = bin_of(v)
            if k is not None:
                chans[i][k] += 1
            elif v == v:                                   # no NaN
                low = v < 0.0
                (h.below if low else h.above)[i] += 1
                if p.clamp:
                    chans[i][0 if low else BINS - 1] += 1
    return h


@dataclass
class Vectorscope:
    size: int
    extent: float = VECTOR_EXTENT
    data: List[int] = field(default_factory=list)
    samples: int = 0
    mean: Tuple[float, float] = (0.0, 0.0)

    def __post_init__(self):
        if not self.data:
            self.data = [0] * (self.size * self.size)

    def at(self, x: int, y: int) -> int:
        return self.data[y * self.size + x]

    def cell(self, cb: float, cr: float) -> Optional[Tuple[int, int]]:
        return cell_of(cb, cr, self.size, self.extent)

    def point(self, x: int, y: int) -> Tuple[float, float]:
        n = self.size - 1
        return (x / n - 0.5) * 2.0 * self.extent, (0.5 - y / n) * 2.0 * self.extent


def cell_of(cb: float, cr: float, size: int, extent: float) -> Optional[Tuple[int, int]]:
    n = size - 1
    fx = (cb / extent * 0.5 + 0.5) * n
    fy = (0.5 - cr / extent * 0.5) * n
    if not (0.0 <= fx <= n) or not (0.0 <= fy <= n):
        return None
    return int(round(fx)), int(round(fy))


def _plot(v: Vectorscope, points) -> Vectorscope:
    sx = sy = 0.0
    for cb, cr in points:
        c = v.cell(cb, cr)
        if c is not None:
            v.data[c[1] * v.size + c[0]] += 1
            v.samples += 1
            sx += cb
            sy += cr
    if v.samples:
        v.mean = (sx / v.samples, sy / v.samples)
    return v


def _clamped(sig: Signal, p: Params):
    for r, g, b in sig.rgb:
        if p.clamp:
            r = 0.0 if r < 0.0 else 1.0 if r > 1.0 else r
            g = 0.0 if g < 0.0 else 1.0 if g > 1.0 else g
            b = 0.0 if b < 0.0 else 1.0 if b > 1.0 else b
        yield r, g, b


def vectorscope_yuv(sig: Signal, p: Params) -> Vectorscope:
    def pts():
        for r, g, b in _clamped(sig, p):
            _, cb, cr = rgb_to_ycbcr(r, g, b, p.space)
            yield cb, cr
    return _plot(Vectorscope(max(2, p.vector_size)), pts())


def angle_deg(cb: float, cr: float) -> float:
    return math.degrees(math.atan2(cr, cb)) % 360.0


def red_angle(space: str) -> float:
    _, cb, cr = rgb_to_ycbcr(1.0, 0.0, 0.0, space)
    return angle_deg(cb, cr)


def hls_point(rgb: Tuple[float, float, float], space: str) -> Tuple[float, float]:
    """Punto de una muestra en el vectorscopio HLS: el tono es el ángulo desde el rojo, la saturación HLS el radio (1 = 0,5)."""
    h, s, _ = rgb_to_hsl(*rgb)
    a = math.radians(red_angle(space) + h * 360.0)
    rad = min(1.0, max(0.0, s)) * 0.5
    return rad * math.cos(a), rad * math.sin(a)


def vectorscope_hls(sig: Signal, p: Params) -> Vectorscope:
    red = red_angle(p.space)
    dirs = [(math.cos(math.radians(red + i / 10.0)), math.sin(math.radians(red + i / 10.0))) for i in range(3601)]

    def pts():
        for r, g, b in sig.rgb:
            r, g, b = (0.0 if x < 0.0 else 1.0 if x > 1.0 else x for x in (r, g, b))
            h, s, _ = rgb_to_hsl(r, g, b)
            dx, dy = dirs[min(3600, int(round(h * 3600.0)))]
            rad = min(1.0, max(0.0, s)) * 0.5
            yield rad * dx, rad * dy
    return _plot(Vectorscope(max(2, p.vector_size)), pts())


def targets(space: str, amplitude: float) -> List[Dict]:
    """Las seis marcas de las barras de color (R, Mg, B, Cy, G, Yl) a 75 % o 100 %."""
    a = amplitude
    out = []
    for name, rgb in (("R", (a, 0, 0)), ("Mg", (a, 0, a)), ("B", (0, 0, a)), ("Cy", (0, a, a)), ("G", (0, a, 0)), ("Yl", (a, a, 0))):
        _, cb, cr = rgb_to_ycbcr(*rgb, space)
        out.append({"name": name, "rgb": rgb, "cb": cb, "cr": cr})
    return out


def hls_targets(space: str) -> List[Tuple[str, float, float]]:
    """Etiquetas de tono del vectorscopio HLS a radio 0,5: (nombre, Cb, Cr)."""
    red = red_angle(space)
    out = []
    for name, deg in (("R", 0), ("Yl", 60), ("G", 120), ("Cy", 180), ("B", 240), ("Mg", 300)):
        a = math.radians(red + deg)
        out.append((name, 0.5 * math.cos(a), 0.5 * math.sin(a)))
    return out


# ---- de rejillas a píxeles -----------------------------------------------------------------------------------------

def intensity(count: int, reference: float, gain: float) -> float:
    """Intensidad 0..1 de una celda con `count` muestras (logarítmica respecto a una celda «llena»)."""
    if count <= 0:
        return 0.0
    r = math.log(1.0 + max(1.0, reference))
    return max(0.0, min(1.0, gain * (0.12 + 0.88 * math.log(1.0 + count) / r)))


def waveform_reference(per_column: int) -> float:
    return max(1.0, per_column / 2.0)


def paint_grids(layers: Sequence[Tuple[Grid, Tuple[float, float, float]]], reference: float, gain: float) -> Tuple[int, int, bytes]:
    """Suma aditivamente rejillas del mismo tamaño con sus colores y devuelve RGBA8 con alfa propio (fila más alta arriba)."""
    if not layers:
        return 0, 0, b""
    w, h = layers[0][0].cols, layers[0][0].rows
    acc = [[0.0, 0.0, 0.0] for _ in range(w * h)]
    for g, col in layers:
        if g.cols != w or g.rows != h:
            continue
        for row in range(h):
            dst = (h - 1 - row) * w
            src = row * w
            for x in range(w):
                c = g.data[src + x]
                if c > 0:
                    i = intensity(c, reference, gain)
                    a = acc[dst + x]
                    a[0] += col[0] * i
                    a[1] += col[1] * i
                    a[2] += col[2] * i
    out = bytearray(w * h * 4)
    for k, a in enumerate(acc):
        m = max(a)
        if m <= 0.0:
            continue
        o = k * 4
        out[o] = int(round(min(a[0], 1.0) * 255))
        out[o + 1] = int(round(min(a[1], 1.0) * 255))
        out[o + 2] = int(round(min(a[2], 1.0) * 255))
        out[o + 3] = int(round(min(m, 1.0) * 255))
    return w, h, bytes(out)


def paint_vectorscope(v: Vectorscope, color: Tuple[float, float, float], gain: float, colorize: bool, space: str = "rec709") -> Tuple[int, int, bytes]:
    """Cada punto toma el color de su posición (tono = ángulo) si `colorize`, y se reparte sobre sus 3×3 vecinos para que los puntos aislados se vean."""
    n = v.size
    reference = max(1.0, v.samples / 64.0)
    level = [0.0] * (n * n)
    tint = [color] * (n * n)
    kr, kb = KR_KB.get(space, KR_KB["rec709"])
    neighbours = [(0, 0, 1.0), (-1, 0, 0.6), (1, 0, 0.6), (0, -1, 0.6), (0, 1, 0.6),
                  (-1, -1, 0.35), (-1, 1, 0.35), (1, -1, 0.35), (1, 1, 0.35)]
    for y in range(n):
        for x in range(n):
            c = v.data[y * n + x]
            if c == 0:
                continue
            i = intensity(c, reference, gain)
            t = color
            if colorize:
                cb, cr = v.point(x, y)
                cb, cr = cb * 0.8, cr * 0.8
                yy = 0.6
                r = yy + 2.0 * (1.0 - kr) * cr
                b = yy + 2.0 * (1.0 - kb) * cb
                g = (yy - kr * r - kb * b) / (1.0 - kr - kb)
                t = tuple(0.55 + 0.45 * max(0.0, min(1.0, q)) for q in (r, g, b))
            for dy, dx, wgt in neighbours:
                yy2, xx2 = y + dy, x + dx
                if 0 <= yy2 < n and 0 <= xx2 < n:
                    k = yy2 * n + xx2
                    if i * wgt > level[k]:
                        level[k] = i * wgt
                        tint[k] = t
    out = bytearray(n * n * 4)
    for k, lv in enumerate(level):
        if lv > 0.0:
            t = tint[k]
            o = k * 4
            out[o] = int(round(t[0] * lv * 255))
            out[o + 1] = int(round(t[1] * lv * 255))
            out[o + 2] = int(round(t[2] * lv * 255))
            out[o + 3] = int(round(lv * 255))
    return n, n, bytes(out)


# ---- ajustes del panel ----------------------------------------------------------------------------------------------

@dataclass
class ScopesState:
    shown: List[str] = field(default_factory=lambda: ["waveform"])
    waveform_type: str = "rgb"
    parade_type: str = "rgb"
    space: str = "rec709"
    brightness: str = "normal"
    clamp: bool = True
    targets: str = "75"

    def params(self) -> Params:
        return Params(space=self.space, clamp=self.clamp)

    def gain(self) -> float:
        return BRIGHTNESS[self.brightness][1]

    def toggle(self, kind: str, on: bool) -> bool:
        """Muestra u oculta un ámbito (siempre queda al menos uno). True si cambió."""
        if kind not in KINDS:
            return False
        if on and kind not in self.shown:
            self.shown = [k for k in KINDS if k in self.shown or k == kind]
            return True
        if not on and kind in self.shown and len(self.shown) > 1:
            self.shown = [k for k in self.shown if k != kind]
            return True
        return False

    def to_dict(self) -> dict:
        return {"shown": list(self.shown), "waveform_type": self.waveform_type, "parade_type": self.parade_type, "space": self.space,
                "brightness": self.brightness, "clamp": self.clamp, "targets": self.targets}

    @staticmethod
    def from_dict(d) -> "ScopesState":
        s = ScopesState()
        if not isinstance(d, dict):
            return s
        shown = [k for k in KINDS if k in (d.get("shown") or [])]
        s.shown = shown or s.shown
        if d.get("waveform_type") in WAVEFORM_TYPES:
            s.waveform_type = d["waveform_type"]
        if d.get("parade_type") in PARADE_TYPES:
            s.parade_type = d["parade_type"]
        if d.get("space") in COLOR_SPACES:
            s.space = d["space"]
        if d.get("brightness") in BRIGHTNESS:
            s.brightness = d["brightness"]
        if d.get("targets") in TARGETS:
            s.targets = d["targets"]
        s.clamp = bool(d.get("clamp", True))
        return s


# ---- eje de niveles ----------------------------------------------------------------------------------------------------

def level_ticks(clamp: bool) -> List[Tuple[float, str]]:
    """(valor 0..1, etiqueta) de las líneas guía de la forma de onda, en porcentaje."""
    return [(v / 100.0, f"{v}") for v in (0, 25, 50, 75, 100)]


def trace_colors(names: Sequence[str]) -> List[Tuple[float, float, float]]:
    palette = {"R": (1.0, 0.25, 0.25), "G": (0.25, 1.0, 0.25), "B": (0.3, 0.45, 1.0), "Y": (1.0, 1.0, 1.0),
               "C": (0.4, 0.9, 0.9), "Cb": (0.3, 0.45, 1.0), "Cr": (1.0, 0.25, 0.25)}
    return [palette.get(n, (1.0, 1.0, 1.0)) for n in names]
