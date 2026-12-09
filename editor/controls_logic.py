"""
Lógica de «Controles del clip» (SIN Qt): qué filas se muestran según el tipo de medio, cómo se leen y escriben
los valores, navegación entre keyframes y la mini línea de tiempo de keyframes de cada fila.

La interfaz (effect_controls.py) solo dibuja lo que calcula este módulo.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from pyedit import motion
from pyedit.project import Project, TClip

KEY_HIT_PX = 6


@dataclass(frozen=True)
class RowDef:
    key: str
    label: str
    props: Tuple[str, ...]          # propiedades que mueve la fila (posición = X e Y juntas)
    group: str
    labels: Tuple[str, ...] = ()    # etiqueta corta de cada campo cuando la fila tiene varios


ROW_DEFS: Dict[str, RowDef] = {r.key: r for r in (
    RowDef("pos", "Posición", ("pos_x", "pos_y"), "Movimiento", ("X", "Y")),
    RowDef("scale", "Escala", ("scale",), "Movimiento"),
    RowDef("scale_w", "Escala ancho", ("scale_w",), "Movimiento"),
    RowDef("rotation", "Rotación", ("rotation",), "Movimiento"),
    RowDef("anchor", "Punto de anclaje", ("anchor_x", "anchor_y"), "Movimiento", ("X", "Y")),
    RowDef("opacity", "Opacidad", ("opacity",), "Opacidad"),
    RowDef("volume", "Volumen", ("volume",), "Volumen"),
)}


def rows_for(clip: TClip, linked_audio: Optional[TClip] = None) -> List[Tuple[RowDef, TClip]]:
    """Filas visibles para el clip y el clip al que pertenece cada una (el volumen de un video vive en su audio)."""
    out: List[Tuple[RowDef, TClip]] = []
    if clip.kind in ("video", "image", "nest", "adjust"):
        for key in ("pos", "scale"):
            out.append((ROW_DEFS[key], clip))
        if not motion.effective_uniform(clip):
            out.append((ROW_DEFS["scale_w"], clip))
        for key in ("rotation", "anchor", "opacity"):
            out.append((ROW_DEFS[key], clip))
        if clip.kind in ("video", "nest") and linked_audio is not None:
            out.append((ROW_DEFS["volume"], linked_audio))
    elif clip.kind == "text":                      # posición, escala y opacidad: animarlo o pegarlo a un seguimiento
        for key in ("pos", "scale", "opacity"):
            out.append((ROW_DEFS[key], clip))
    elif clip.kind in ("audio", "nest_audio"):
        out.append((ROW_DEFS["volume"], clip))
    return out


def linked_audio_of(project: Project, clip: TClip) -> Optional[TClip]:
    if clip.kind not in ("video", "nest") or not clip.link:
        return None
    want = "nest_audio" if clip.kind == "nest" else "audio"
    return next((c for c in project.clips if c.link == clip.link and c.kind == want), None)


def local_time(clip: TClip, playhead: float) -> float:
    """Instante local del clip bajo el cabezal (acotado al clip)."""
    return min(max(playhead - clip.start, 0.0), max(clip.duration, 0.0))


# --------------------------------------------------------------------------
# Valores como se muestran (píxeles, %, grados) y como se guardan
# --------------------------------------------------------------------------

def to_display(prop: str, value: float, w: int, h: int) -> float:
    if prop in ("pos_x", "anchor_x"):
        return w / 2.0 + value * w
    if prop in ("pos_y", "anchor_y"):
        return h / 2.0 + value * h
    if prop == "volume":
        return gain_to_db(value)
    if prop == "opacity":
        return value * 100.0
    return value


DB_FLOOR = -60.0           # por debajo, silencio


def gain_to_db(gain: float) -> float:
    """Ganancia (1 = sin cambio) a decibelios; el silencio se muestra como el suelo de −60 dB."""
    return DB_FLOOR if gain <= 0.001 else max(DB_FLOOR, 20.0 * math.log10(gain))


def db_to_gain(db: float) -> float:
    return 0.0 if db <= DB_FLOOR + 1e-6 else 10.0 ** (db / 20.0)


def from_display(prop: str, shown: float, w: int, h: int) -> float:
    if prop in ("pos_x", "anchor_x"):
        return (shown - w / 2.0) / max(w, 1)
    if prop in ("pos_y", "anchor_y"):
        return (shown - h / 2.0) / max(h, 1)
    if prop == "volume":
        return db_to_gain(shown)
    if prop == "opacity":
        return shown / 100.0
    return shown


def display_range(prop: str, w: int, h: int) -> Tuple[float, float]:
    spec = motion.PROPS[prop]
    return to_display(prop, spec.lo, w, h), to_display(prop, spec.hi, w, h)


def soft_range(prop: str, w: int, h: int) -> Tuple[float, float]:
    """Rango cómodo del deslizador (el campo numérico admite más) (límites suaves)."""
    if prop in ("pos_x", "anchor_x"):
        return -w * 0.5, w * 1.5
    if prop in ("pos_y", "anchor_y"):
        return -h * 0.5, h * 1.5
    return {"scale": (0.0, 400.0), "scale_w": (0.0, 400.0), "rotation": (-360.0, 360.0),
            "opacity": (0.0, 100.0), "volume": (DB_FLOOR, 12.0)}.get(prop, display_range(prop, w, h))


SLIDER_STEPS = 10          # el deslizador trabaja en décimas


def slider_from_value(prop: str, shown: float, w: int, h: int) -> int:
    lo, hi = soft_range(prop, w, h)
    return int(round(min(max(shown, lo), hi) * SLIDER_STEPS))


def value_from_slider(pos: int) -> float:
    return pos / SLIDER_STEPS


def display_step(prop: str) -> float:
    return {"rotation": 1.0, "scale": 1.0, "scale_w": 1.0, "opacity": 1.0, "volume": 0.5}.get(prop, 1.0)


def display_suffix(prop: str) -> str:
    return {"scale": " %", "scale_w": " %", "rotation": " °", "opacity": " %", "volume": " dB",
            "pos_x": " px", "pos_y": " px", "anchor_x": " px", "anchor_y": " px"}.get(prop, "")


# --------------------------------------------------------------------------
# Estado de una fila en el instante actual
# --------------------------------------------------------------------------

@dataclass
class RowState:
    row: RowDef
    clip_id: str
    values: Dict[str, float]            # valor guardado de cada propiedad en el instante t
    animated: bool                      # cronómetro encendido
    key_here: bool                      # hay keyframe exactamente en t (en todas las propiedades de la fila)
    prev_t: Optional[float]
    next_t: Optional[float]
    keys: List[float]                   # tiempos de los keyframes de la fila (unión de sus propiedades)
    interps: Dict[float, str]           # interpolación del keyframe de cada tiempo (la de la primera propiedad)
    default: bool                       # todos los valores en su valor por defecto y sin animación


def row_state(row: RowDef, clip: TClip, t: float) -> RowState:
    values = {p: motion.value_at(clip, p, t) for p in row.props}
    animated = any(motion.is_animated(clip, p) for p in row.props)
    times = sorted({round(k[0], 4) for p in row.props for k in motion.keys(clip, p)})
    here = animated and all(motion.key_at(clip, p, t) is not None for p in row.props if motion.is_animated(clip, p))
    interps = {}
    for tt in times:
        for p in row.props:
            k = motion.key_at(clip, p, tt)
            if k:
                interps[tt] = k[2]
                break
    prev_t = max((x for x in times if x < t - motion.KEY_EPS), default=None)
    next_t = min((x for x in times if x > t + motion.KEY_EPS), default=None)
    default = (not animated) and all(abs(values[p] - motion.default_of(p)) < 1e-9 for p in row.props)
    return RowState(row, clip.id, values, animated, here, prev_t, next_t, times, interps, default)


# --------------------------------------------------------------------------
# Operaciones (cada una se aplica dentro de UNA transacción de deshacer del controlador)
# --------------------------------------------------------------------------

Op = Callable[[Project], None]


def op_set_values(clip_id: str, row: RowDef, new_values: Dict[str, float], t: float) -> Op:
    """Escribe los valores de la fila. Si está animada crea keyframes en t en TODAS las propiedades de la fila."""
    def run(p: Project) -> None:
        c = p.clip(clip_id)
        if c is None:
            return
        animated = any(motion.is_animated(c, q) for q in row.props)
        for q in row.props:
            val = new_values.get(q, motion.value_at(c, q, t))
            if animated:
                p.motion_edit(clip_id, "add", q, t, val)
            else:
                p.motion_edit(clip_id, "set", q, t, val)
    return run


def op_stopwatch(clip_id: str, row: RowDef, on: bool, t: float) -> Op:
    def run(p: Project) -> None:
        for q in row.props:
            p.motion_edit(clip_id, "animate", q, t, on)
    return run


def op_toggle_key(clip_id: str, row: RowDef, t: float) -> Op:
    """Botón ◆: agrega un keyframe en t, o lo quita si ya hay uno. Sin animación previa, la enciende."""
    def run(p: Project) -> None:
        c = p.clip(clip_id)
        if c is None:
            return
        animated = any(motion.is_animated(c, q) for q in row.props)
        if not animated:
            for q in row.props:
                p.motion_edit(clip_id, "animate", q, t, True)
            return
        here = all(motion.key_at(c, q, t) is not None for q in row.props if motion.is_animated(c, q))
        for q in row.props:
            p.motion_edit(clip_id, "remove" if here else "add", q, t)
    return run


def op_set_interp(clip_id: str, row: RowDef, t: float, interp: str) -> Op:
    def run(p: Project) -> None:
        for q in row.props:
            p.motion_edit(clip_id, "interp", q, t, interp=interp)
    return run


def op_remove_key(clip_id: str, row: RowDef, t: float) -> Op:
    def run(p: Project) -> None:
        for q in row.props:
            p.motion_edit(clip_id, "remove", q, t)
    return run


def op_move_key(clip_id: str, row: RowDef, old_t: float, new_t: float) -> Op:
    def run(p: Project) -> None:
        for q in row.props:
            p.motion_edit(clip_id, "move", q, old_t, new_t=new_t)
    return run


def op_reset(clip_id: str, row: RowDef) -> Op:
    def run(p: Project) -> None:
        for q in row.props:
            p.motion_edit(clip_id, "reset", q)
    return run


def op_uniform(clip_id: str, on: bool) -> Op:
    def run(p: Project) -> None:
        c = p.clip(clip_id)
        if c is None:
            return
        if on and not motion.effective_uniform(c):
            motion.reset_prop(c, "scale_w")                     # al volver a uniforme el ancho sigue a la escala
        elif not on and motion.effective_uniform(c):
            # al abrir el candado el ancho parte igual que la escala actual (con sus keyframes)
            c_scale = c.motion.get("scale")
            c.motion["scale_w"] = {"v": motion.base_value(c, "scale"),
                                   "k": [list(k) for k in (c_scale["k"] if c_scale else [])]}
        p.motion_edit(clip_id, "uniform", value=on)
    return run


# --------------------------------------------------------------------------
# Mini línea de tiempo de keyframes (el carril de cada fila)
# --------------------------------------------------------------------------

class KeyLane:
    """Carril de una fila: tiempo local [0, duración] ↔ píxeles, diamantes arrastrables y cabezal."""

    def __init__(self, width: float = 160.0, duration: float = 1.0, margin: float = 6.0):
        self.width = width
        self.duration = max(duration, 0.001)
        self.margin = margin
        self.times: List[float] = []
        self.playhead = 0.0
        self.drag_index: Optional[int] = None
        self.drag_time: float = 0.0

    def configure(self, width: float, duration: float, times: List[float], playhead: float) -> None:
        self.width, self.duration = width, max(duration, 0.001)
        self.times, self.playhead = list(times), playhead

    def x_of(self, t: float) -> float:
        span = max(self.width - 2 * self.margin, 1.0)
        return self.margin + (t / self.duration) * span

    def t_of(self, x: float) -> float:
        span = max(self.width - 2 * self.margin, 1.0)
        return min(max((x - self.margin) / span * self.duration, 0.0), self.duration)

    def hit(self, x: float) -> Optional[int]:
        best, best_d = None, KEY_HIT_PX + 0.001
        for i, t in enumerate(self.times):
            d = abs(self.x_of(t) - x)
            if d <= best_d:
                best, best_d = i, d
        return best

    # arrastre de un diamante
    def press(self, x: float) -> Optional[float]:
        i = self.hit(x)
        self.drag_index = i
        if i is None:
            return None
        self.drag_time = self.times[i]
        return self.times[i]

    def move(self, x: float, fps: float = 0.0) -> Optional[float]:
        if self.drag_index is None:
            return None
        t = self.t_of(x)
        if fps > 0:
            t = round(t * fps) / fps
        self.drag_time = t
        return t

    def release(self) -> Optional[Tuple[float, float]]:
        """(tiempo original, tiempo nuevo) si hubo movimiento, y termina el arrastre."""
        i, self.drag_index = self.drag_index, None
        if i is None:
            return None
        old, new = self.times[i], self.drag_time
        return (old, new) if abs(old - new) > motion.KEY_EPS else None
