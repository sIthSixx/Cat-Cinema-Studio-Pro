"""
Controles directos sobre el monitor de programa (SIN Qt): la caja del clip con sus asas y el cálculo de los arrastres.

Convenciones (las mismas que el render, ver pyedit/layer.py):
  * La imagen ajustada al encuadre mide (lw, lh) píxeles de secuencia; su centro está sobre la Posición P cuando el anclaje
    está en el centro. Un punto q (relativo al centro de la imagen) termina en  P + R(θ)·S·(q − A).
  * Los valores se guardan como fracción del encuadre (posición, anclaje), % (escala) y grados (rotación).
Asas: mover (dentro de la caja), esquinas (escala), bordes (escala de un solo eje con el candado abierto),
rotar (círculo sobre el borde de arriba) y anclaje (cruz sobre la Posición).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

Point = Tuple[float, float]
ROTATE_OFFSET_PX = 26.0
HANDLE_PX = 7.0
ROTATE_SNAP_DEG = 15.0


@dataclass
class Geometry:
    """Dónde está el encuadre del monitor y qué tamaño tiene la secuencia."""
    fx: float
    fy: float
    fw: float
    fh: float
    W: int
    H: int

    def to_widget(self, x: float, y: float) -> Point:
        return self.fx + x * self.fw / self.W, self.fy + y * self.fh / self.H

    def to_canvas(self, x: float, y: float) -> Point:
        return (x - self.fx) * self.W / max(self.fw, 1e-9), (y - self.fy) * self.H / max(self.fh, 1e-9)


def fit_size(src_w: float, src_h: float, W: int, H: int) -> Tuple[float, float]:
    """Tamaño de la imagen ajustada al encuadre (100 %). Sin datos del medio, ocupa todo el encuadre."""
    if src_w <= 0 or src_h <= 0:
        return float(W), float(H)
    k = min(W / src_w, H / src_h)
    return src_w * k, src_h * k


def _rot(v: Point, theta: float) -> Point:
    c, s = math.cos(theta), math.sin(theta)
    return v[0] * c - v[1] * s, v[0] * s + v[1] * c


def _unrot(v: Point, theta: float) -> Point:
    return _rot(v, -theta)


def _place(tf: Dict[str, float], g: Geometry, q: Point) -> Point:
    """Punto q (relativo al centro de la imagen, en px de secuencia sin escalar) → píxeles del widget."""
    P = (g.W / 2 + tf["pos_x"] * g.W, g.H / 2 + tf["pos_y"] * g.H)
    A = (tf["anchor_x"] * g.W, tf["anchor_y"] * g.H)
    S = (tf["scale_w"] / 100.0, tf["scale"] / 100.0)
    v = ((q[0] - A[0]) * S[0], (q[1] - A[1]) * S[1])
    r = _rot(v, math.radians(tf["rotation"]))
    return g.to_widget(P[0] + r[0], P[1] + r[1])


@dataclass
class PaintParams:
    """Cómo dibujar la imagen con QPainter: translate(tx, ty) · rotate(rot) · scale(sx, sy) · translate(-ax, -ay) · rect."""
    tx: float
    ty: float
    rot: float
    sx: float
    sy: float
    ax: float
    ay: float
    rx: float
    ry: float
    rw: float
    rh: float

    def map_point(self, q: Point) -> Point:
        """Dónde cae el punto q (relativo al centro de la imagen, en píxeles del widget) con estos parámetros."""
        v = ((q[0] - self.ax) * self.sx, (q[1] - self.ay) * self.sy)
        r = _rot(v, math.radians(self.rot))
        return self.tx + r[0], self.ty + r[1]


def paint_params(tf: Dict[str, float], g: Geometry, lw: float, lh: float) -> PaintParams:
    """Parámetros para pintar el fotograma del clip en el monitor con el mismo cálculo que el render y que las asas."""
    k = g.fw / g.W
    tx, ty = g.to_widget(g.W / 2 + tf["pos_x"] * g.W, g.H / 2 + tf["pos_y"] * g.H)
    return PaintParams(tx, ty, tf["rotation"], tf["scale_w"] / 100.0, tf["scale"] / 100.0,
                       tf["anchor_x"] * g.W * k, tf["anchor_y"] * g.H * k,
                       -lw * k / 2, -lh * k / 2, lw * k, lh * k)


@dataclass
class Box:
    corners: List[Point]            # tl, tr, br, bl (widget)
    edges: List[Point]              # arriba, derecha, abajo, izquierda (puntos medios)
    pivot: Point                    # la Posición (donde está el anclaje)
    rotate: Point                   # asa de rotación
    up: Point                       # vector unitario «arriba» de la imagen girada


def layer_box(tf: Dict[str, float], g: Geometry, lw: float, lh: float) -> Box:
    hw, hh = lw / 2, lh / 2
    corners = [_place(tf, g, q) for q in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))]
    edges = [_place(tf, g, q) for q in ((0, -hh), (hw, 0), (0, hh), (-hw, 0))]
    pivot = g.to_widget(g.W / 2 + tf["pos_x"] * g.W, g.H / 2 + tf["pos_y"] * g.H)
    up = _rot((0.0, -1.0), math.radians(tf["rotation"]))
    top = edges[0]
    rotate = (top[0] + up[0] * ROTATE_OFFSET_PX, top[1] + up[1] * ROTATE_OFFSET_PX)
    return Box(corners, edges, pivot, rotate, up)


def _inside(poly: List[Point], p: Point) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > p[1]) != (yj > p[1]) and p[0] < (xj - xi) * (p[1] - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _near(a: Point, b: Point, r: float = HANDLE_PX + 3) -> bool:
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= r


def hit_test(box: Box, p: Point, uniform: bool = True) -> Optional[str]:
    """'rotate' | 'anchor' | 'corner0..3' | 'edge0..3' | 'move' | None."""
    if _near(box.rotate, p):
        return "rotate"
    if _near(box.pivot, p, HANDLE_PX + 5):
        return "anchor"
    for i, c in enumerate(box.corners):
        if _near(c, p):
            return f"corner{i}"
    for i, e in enumerate(box.edges):
        if _near(e, p):
            return f"edge{i}"
    return "move" if _inside(box.corners, p) else None


# --------------------------------------------------------------------------
# Arrastres
# --------------------------------------------------------------------------

@dataclass
class DragState:
    kind: str
    start: Point                    # ratón al empezar (widget)
    tf: Dict[str, float]            # valores al empezar
    g: Geometry
    lw: float
    lh: float
    uniform: bool


def begin_drag(kind: str, start: Point, tf: Dict[str, float], g: Geometry, lw: float, lh: float,
               uniform: bool = True) -> DragState:
    return DragState(kind, start, dict(tf), g, lw, lh, uniform)


def _pivot_canvas(st: DragState) -> Point:
    return (st.g.W / 2 + st.tf["pos_x"] * st.g.W, st.g.H / 2 + st.tf["pos_y"] * st.g.H)


def drag_update(st: DragState, mouse: Point, snap: bool = False) -> Dict[str, float]:
    """Valores nuevos (solo los que cambian) para la posición actual del ratón. `snap` = tecla Mayús."""
    g, tf = st.g, st.tf
    m0, m1 = g.to_canvas(*st.start), g.to_canvas(*mouse)
    dx, dy = m1[0] - m0[0], m1[1] - m0[1]
    theta = math.radians(tf["rotation"])

    if st.kind == "move":
        if snap:
            if abs(dx) >= abs(dy):
                dy = 0.0
            else:
                dx = 0.0
        return {"pos_x": tf["pos_x"] + dx / g.W, "pos_y": tf["pos_y"] + dy / g.H}

    P = _pivot_canvas(st)
    if st.kind == "rotate":
        a0 = math.atan2(m0[1] - P[1], m0[0] - P[0])
        a1 = math.atan2(m1[1] - P[1], m1[0] - P[0])
        delta = math.degrees(a1 - a0)
        delta = (delta + 180.0) % 360.0 - 180.0                       # el camino corto
        rot = tf["rotation"] + delta
        if snap:
            rot = round(rot / ROTATE_SNAP_DEG) * ROTATE_SNAP_DEG
        return {"rotation": rot}

    if st.kind == "anchor":
        # el ancla sigue al ratón y la imagen se queda quieta: la Posición acompaña al ancla
        local = _unrot((dx, dy), theta)
        sx, sy = tf["scale_w"] / 100.0, tf["scale"] / 100.0
        return {"anchor_x": tf["anchor_x"] + local[0] / max(sx, 1e-6) / g.W,
                "anchor_y": tf["anchor_y"] + local[1] / max(sy, 1e-6) / g.H,
                "pos_x": tf["pos_x"] + dx / g.W, "pos_y": tf["pos_y"] + dy / g.H}

    if st.kind.startswith("corner") or st.kind.startswith("edge"):
        v0 = _unrot((m0[0] - P[0], m0[1] - P[1]), theta)
        v1 = _unrot((m1[0] - P[0], m1[1] - P[1]), theta)
        corner = st.kind.startswith("corner")
        edge_i = int(st.kind[-1]) if not corner else -1
        axis_x = corner or edge_i in (1, 3)
        axis_y = corner or edge_i in (0, 2)
        fx = abs(v1[0]) / max(abs(v0[0]), 1e-6) if axis_x else 1.0
        fy = abs(v1[1]) / max(abs(v0[1]), 1e-6) if axis_y else 1.0
        if st.uniform:
            if corner:
                f = math.hypot(*v1) / max(math.hypot(*v0), 1e-6)
            else:
                f = fx if axis_x else fy
            return {"scale": tf["scale"] * f}
        out: Dict[str, float] = {}
        if axis_y:
            out["scale"] = tf["scale"] * fy
        if axis_x:
            out["scale_w"] = tf["scale_w"] * fx
        return out
    return {}


def cursor_for(kind: Optional[str]) -> str:
    """Nombre del cursor para el asa (la interfaz lo traduce a Qt)."""
    return {"rotate": "rotate", "anchor": "cross", "move": "move"}.get(kind or "", "size" if kind else "arrow")
