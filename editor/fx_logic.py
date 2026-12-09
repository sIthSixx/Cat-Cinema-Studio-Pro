"""
Lógica (SIN Qt) de los paneles de efectos y de Cat Color: deslizadores, curvas editables, edición de efectos por clip
con deshacer y el gotero de clave de croma.
"""
from __future__ import annotations

import colorsys
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from pyedit import catcolor, effects
from pyedit.effects import Param
from pyedit.project import Project, TClip

from .controller import Controller

SLIDER_STEPS = 1000


# --------------------------------------------------------------------------
# Parámetros ↔ deslizadores
# --------------------------------------------------------------------------

def decimals(p: Param) -> int:
    if p.kind == "int":
        return 0
    s = f"{p.step:.6f}".rstrip("0")
    return max(0, len(s.split(".")[1])) if "." in s else 0


def slider_max(p: Param) -> int:
    return int(round(p.hi - p.lo)) if p.kind == "int" else SLIDER_STEPS


def to_slider(p: Param, value: float) -> int:
    span = (p.hi - p.lo) or 1.0
    return int(round((min(max(float(value), p.lo), p.hi) - p.lo) / span * slider_max(p)))


def from_slider(p: Param, pos: int) -> float:
    v = p.lo + (pos / slider_max(p)) * (p.hi - p.lo)
    if p.kind == "int":
        return float(int(round(v)))
    return round(round(v / p.step) * p.step, decimals(p) + 2)


# --------------------------------------------------------------------------
# Curvas (puntos 0..1) — edición con el ratón
# --------------------------------------------------------------------------

MIN_GAP = 0.01
MAX_POINTS = 12


def curve_hit(points: List[List[float]], x: float, y: float, tol: float = 0.04) -> Optional[int]:
    best, best_d = None, tol
    for i, (px, py) in enumerate(points):
        d = math.hypot(px - x, py - y)
        if d <= best_d:
            best, best_d = i, d
    return best


def curve_add(points: List[List[float]], x: float, y: float) -> Tuple[List[List[float]], Optional[int]]:
    """Añade un punto (si hay sitio) y devuelve (curva nueva, índice del punto añadido o None)."""
    x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
    if len(points) >= MAX_POINTS or any(abs(px - x) < MIN_GAP for px, _ in points):
        return [list(p) for p in points], None
    pts = sorted([list(p) for p in points] + [[x, y]])
    return pts, next(i for i, p in enumerate(pts) if p[0] == x and p[1] == y)


def curve_move(points: List[List[float]], i: int, x: float, y: float) -> List[List[float]]:
    """Mueve el punto i sin saltarse a sus vecinos; los extremos solo suben o bajan (su x queda en 0 y en 1)."""
    pts = [list(p) for p in points]
    if not 0 <= i < len(pts):
        return pts
    y = min(max(y, 0.0), 1.0)
    if i == 0 or i == len(pts) - 1:
        pts[i][1] = y
        return pts
    lo, hi = pts[i - 1][0] + MIN_GAP, pts[i + 1][0] - MIN_GAP
    pts[i] = [min(max(x, lo), hi), y]
    return pts


def curve_remove(points: List[List[float]], i: int) -> List[List[float]]:
    if i <= 0 or i >= len(points) - 1:
        return [list(p) for p in points]
    return [list(p) for k, p in enumerate(points) if k != i]


def curve_value(points: List[List[float]], x: float) -> float:
    """Valor aproximado de la curva (interpolación lineal; solo para dibujar la vista previa)."""
    x = min(max(x, 0.0), 1.0)
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


# --------------------------------------------------------------------------
# Gotero (clave de croma)
# --------------------------------------------------------------------------

def sample_color(rgb_rows: Sequence[Sequence[Sequence[int]]], x: float, y: float, radius: int = 2) -> Optional[str]:
    """Color medio (#rrggbb) de un pequeño bloque de píxeles alrededor de (x, y). None si cae fuera de la imagen."""
    h = len(rgb_rows)
    w = len(rgb_rows[0]) if h else 0
    if not (0 <= x < w and 0 <= y < h):
        return None
    cx, cy = int(x), int(y)
    r = g = b = n = 0
    for yy in range(max(cy - radius, 0), min(cy + radius + 1, h)):
        for xx in range(max(cx - radius, 0), min(cx + radius + 1, w)):
            px = rgb_rows[yy][xx]
            r, g, b, n = r + px[0], g + px[1], b + px[2], n + 1
    return "#{:02x}{:02x}{:02x}".format(int(r / n), int(g / n), int(b / n))


def hue_name(color: str) -> str:
    """Nombre aproximado del color para la lista de claves («Verde», «Azul»…)."""
    c = color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if v < 0.15:
        return "Negro"
    if s < 0.15:
        return "Blanco" if v > 0.85 else "Gris"
    deg = h * 360
    for limit, name in ((15, "Rojo"), (45, "Naranja"), (70, "Amarillo"), (160, "Verde"), (200, "Cian"),
                        (260, "Azul"), (300, "Violeta"), (340, "Magenta"), (361, "Rojo")):
        if deg < limit:
            return name
    return "Color"


def key_chroma_distance(color: str) -> float:
    """Lo lejos que está un color del gris en el plano U/V, en la misma escala que usa la clave de croma (0 = gris).
    Es lo que de verdad separa el fondo del sujeto: cuanto más cerca del gris, más ajustada debe ser la similitud."""
    c = color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    du = -0.168736 * r - 0.331264 * g + 0.5 * b
    dv = 0.5 * r - 0.418688 * g - 0.081312 * b
    return math.sqrt((du * du + dv * dv) / (255.0 * 255.0 * 2.0))


def suggest_key(color: str) -> Dict[str, Any]:
    """Valores iniciales para una clave nueva según el color tomado con el gotero. Vale para CUALQUIER color:
    * con color de verdad (verde, azul, rojo, amarillo, magenta…) se quita por tono (croma) y la similitud se mide
      contra lo lejos que está ese color del gris, así nunca se come los grises, negros ni la piel del sujeto;
    * casi sin color (blanco, gris, negro) se quita por color exacto (RGB), que también mira el brillo."""
    c = color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    d = key_chroma_distance(color)
    if d >= 0.06:
        screen = s > 0.45 and v > 0.25 and (0.2 < h < 0.47 or 0.5 < h < 0.72)      # verde o azul: quitar derrame
        return {"color": color, "mode": "chroma", "similarity": round(min(0.2, max(0.03, 0.42 * d)), 3),
                "blend": round(min(0.1, max(0.02, 0.22 * d)), 3), "despill": 0.4 if screen else 0.0}
    return {"color": color, "mode": "color", "similarity": 0.12, "blend": 0.06, "despill": 0.0}


# --------------------------------------------------------------------------
# Edición de efectos de un clip (con deshacer)
# --------------------------------------------------------------------------

def effect_signature(clip: Optional[TClip]) -> tuple:
    """Cambia cuando hay que reconstruir el panel (otro clip, otro efecto, otro orden); no con los valores."""
    if clip is None:
        return ()
    return (clip.id, clip.kind, tuple((e["id"], e["type"], bool(e.get("on", True))) for e in clip.effects))


def find_entry(clip: TClip, fx_id: str = "", type_: str = "") -> Optional[dict]:
    for e in clip.effects:
        if (fx_id and e["id"] == fx_id) or (not fx_id and type_ and e["type"] == type_):
            return e
    return None


class FxEditor:
    """Todas las ediciones de efectos de la interfaz pasan por aquí: un paso de deshacer por ajuste."""

    def __init__(self, controller: Controller):
        self.c = controller

    # ---- una sola operación ----------------------------------------------------

    def add(self, clip_id: str, type_: str, params: Optional[Dict[str, Any]] = None) -> str:
        def run(p: Project) -> str:
            fx_id = p.fx_edit(clip_id, "add", type=type_)
            for k, v in (params or {}).items():
                p.fx_edit(clip_id, "set", fx_id=fx_id, key=k, value=v)
            return fx_id
        with self.c.transaction("Añadir efecto"):
            return run(self.c.project)

    def remove(self, clip_id: str, fx_id: str) -> None:
        with self.c.transaction("Quitar efecto"):
            self.c.project.fx_edit(clip_id, "remove", fx_id=fx_id)

    def move(self, clip_id: str, fx_id: str, index: int) -> None:
        with self.c.transaction("Reordenar efectos"):
            self.c.project.fx_edit(clip_id, "move", fx_id=fx_id, index=index)

    def toggle(self, clip_id: str, fx_id: str, on: bool) -> None:
        with self.c.transaction("Activar / desactivar efecto"):
            self.c.project.fx_edit(clip_id, "toggle", fx_id=fx_id, value=on)

    def reset(self, clip_id: str, fx_id: str, key: str = "") -> None:
        with self.c.transaction("Restablecer efecto"):
            self.c.project.fx_edit(clip_id, "reset", fx_id=fx_id, key=key)

    def set(self, clip_id: str, fx_id: str, key: str, value: Any, type_: str = "") -> None:
        with self.c.transaction("Ajustar efecto"):
            self._set(self.c.project, clip_id, fx_id, key, value, type_)

    def look(self, clip_id: str, name: str) -> None:
        with self.c.transaction("Aplicar look"):
            self.c.project.fx_edit(clip_id, "look", value=name)

    def apply_preset(self, clip_id: str, entries: List[dict], replace: bool = False) -> None:
        with self.c.transaction("Aplicar ajuste preestablecido"):
            clip = self.c.project.clip(clip_id)
            if clip is None:
                return
            if replace:
                self.c.project.fx_edit(clip_id, "replace", value=entries)
            else:
                media = effects.media_of_clip(clip.kind)
                for e in effects.clone_entries(entries):
                    d = effects.get(e["type"])
                    if d is not None and d.media == media and not (d.unique and find_entry(clip, type_=e["type"])):
                        clip.effects.append(e)

    # ---- arrastre de deslizadores (en vivo, un solo paso al soltar) ---------------

    def begin(self) -> str:
        return self.c.begin_drag()

    def live(self, token: str, clip_id: str, fx_id: str, key: str, value: Any, type_: str = "") -> None:
        self.c.apply_drag(token, lambda p: self._set(p, clip_id, fx_id, key, value, type_))

    def end(self, token: str, label: str = "Ajustar efecto") -> bool:
        return self.c.end_drag(token, label)

    @staticmethod
    def _set(p: Project, clip_id: str, fx_id: str, key: str, value: Any, type_: str = "") -> None:
        clip = p.clip(clip_id)
        if clip is None:
            return
        entry = find_entry(clip, fx_id) or (find_entry(clip, type_=type_) if type_ else None)
        if entry is None:
            if not type_:
                return
            fx_id = p.fx_edit(clip_id, "add", type=type_)
        else:
            fx_id = entry["id"]
        p.fx_edit(clip_id, "set", fx_id=fx_id, key=key, value=value)

    # ---- chroma key con gotero -----------------------------------------------------

    def add_chroma_key(self, clip_id: str, color: str) -> str:
        """Añade UNA clave de croma al clip (y solo a ese clip/fragmento) con el color tomado con el gotero.
        Si ya había una clave de ese mismo color la actualiza en lugar de duplicarla."""
        params = suggest_key(color)
        with self.c.transaction("Clave de croma"):
            clip = self.c.project.clip(clip_id)
            if clip is None or clip.kind not in ("video", "image", "nest"):
                raise ValueError("La clave de croma solo se aplica a videos, imágenes y secuencias anidadas.")
            for e in clip.effects:
                if e["type"] == "chroma_key" and effects.resolved(e)["color"] == color.lower():
                    return e["id"]
            return self._add(self.c.project, clip_id, "chroma_key", params)

    @staticmethod
    def _add(p: Project, clip_id: str, type_: str, params: Dict[str, Any]) -> str:
        fx_id = p.fx_edit(clip_id, "add", type=type_)
        for k, v in params.items():
            p.fx_edit(clip_id, "set", fx_id=fx_id, key=k, value=v)
        return fx_id


def chroma_keys(clip: Optional[TClip]) -> List[dict]:
    return [] if clip is None else [e for e in clip.effects if e["type"] == "chroma_key"]


def cat_color_entry(clip: Optional[TClip]) -> Optional[dict]:
    return None if clip is None else find_entry(clip, type_="cat_color")


def section_is_default(entry: Optional[dict], section: str) -> bool:
    if entry is None:
        return True
    values = effects.resolved(entry)
    return all(values[p.key] == p.default for p in catcolor.section_params(section))


def reset_section(clip_id: str, section: str) -> Callable[[Project], None]:
    keys = [p.key for p in catcolor.section_params(section)]

    def run(p: Project) -> None:
        clip = p.clip(clip_id)
        entry = cat_color_entry(clip)
        if entry is None:
            return
        for k in keys:
            effects.reset_param(entry, k)
        entry.pop("look", None)
    return run


def frame_fraction(px: float, py: float, rect: Tuple[float, float, float, float]) -> Optional[Tuple[float, float]]:
    """Posición del ratón (px, py) dentro del encuadre `rect` = (x, y, ancho, alto) como fracciones 0..1.
    None si el clic cae en las bandas negras fuera del encuadre."""
    x, y, w, h = rect
    if w <= 0 or h <= 0 or not (x <= px < x + w and y <= py < y + h):
        return None
    return (px - x) / w, (py - y) / h


# --------------------------------------------------------------------------
# Aplicar desde el panel Efectos (doble clic / arrastrar sobre un clip)
# --------------------------------------------------------------------------

def effect_targets(project: Project, clip_ids: Sequence[str], media: str) -> List[TClip]:
    """Clips que recibirán un efecto de ese medio. Un efecto de audio sobre un video va a su audio enlazado."""
    from .controls_logic import linked_audio_of
    out: List[TClip] = []
    for cid in clip_ids:
        clip = project.clip(cid)
        if clip is None:
            continue
        if effects.supports(clip.kind) and effects.media_of_clip(clip.kind) == media:
            target = clip
        elif media == "audio":
            target = linked_audio_of(project, clip)
        else:
            target = None
        if target is not None and all(target.id != o.id for o in out):
            out.append(target)
    return out


def apply_from_panel(controller: Controller, presets, kind: str, key: str, clip_ids: Sequence[str], side: str = "in") -> str:
    """Aplica un efecto, un look de Cat Color o un ajuste guardado a esos clips. Devuelve el mensaje para la barra de estado."""
    if not clip_ids:
        return "Selecciona un clip primero (o arrastra el efecto sobre uno)."
    editor = FxEditor(controller)
    project = controller.project
    if kind == "effect":
        defn = effects.get(key)
        if defn is None:
            return "Ese efecto no existe."
        targets = effect_targets(project, clip_ids, defn.media)
        if not targets:
            return ("Ese efecto es de audio: selecciona un clip con audio." if defn.media == "audio"
                    else "Ese efecto es de video: selecciona un clip de video o imagen.")
        added = 0
        with controller.transaction("Aplicar efecto"):
            for clip in targets:
                if defn.unique and find_entry(clip, type_=key):
                    continue
                project.fx_edit(clip.id, "add", type=key)
                added += 1
        return f"«{defn.label}» aplicado a {added} clip(s)." if added else f"«{defn.label}» ya estaba en el clip."
    if kind == "look":
        targets = effect_targets(project, clip_ids, "video")
        if not targets:
            return "Los looks se aplican a clips de video o imagen."
        with controller.transaction("Aplicar look"):
            for clip in targets:
                project.fx_edit(clip.id, "look", value=key)
        return f"Look «{key}» aplicado a {len(targets)} clip(s). Retócalo en el módulo Color."
    if kind == "preset":
        item = presets.get(key)
        if item is None:
            return "Ese ajuste ya no existe."
        targets = effect_targets(project, clip_ids, item.get("media", "video"))
        if not targets:
            return "Ese ajuste no encaja con los clips elegidos."
        with controller.transaction("Aplicar ajuste preestablecido"):
            for clip in targets:
                media = effects.media_of_clip(clip.kind)
                for e in effects.clone_entries(item["effects"]):
                    d = effects.get(e["type"])
                    if d is not None and d.media == media and not (d.unique and find_entry(clip, type_=e["type"])):
                        clip.effects.append(e)
        return f"Ajuste «{key}» aplicado a {len(targets)} clip(s)."
    if kind == "transition":
        from pyedit import transitions
        vids = [i for i in clip_ids if (c := project.clip(i)) is not None and c.kind in ("video", "image", "nest")]
        if not vids:
            return "Las transiciones se aplican a clips de video, imagen o secuencias anidadas."
        done = controller.set_transition(vids, side, key)
        where = "al inicio" if side == "in" else "al final"
        return f"«{transitions.label(key)}» puesta {where} de {done} clip(s)."
    return "Eso no se puede aplicar."
