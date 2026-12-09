"""
pyedit.motion - propiedades animables de un clip (Controles del clip) y sus keyframes. SIN Qt.

Cada propiedad vive en `clip.motion[propiedad] = {"v": valor_base, "k": [[t, valor, interpolación], ...]}`.

* `t` es tiempo LOCAL del clip en segundos de la línea de tiempo (0 = primer fotograma del clip, ya con la
  velocidad aplicada). Los keyframes quedan ligados al medio, no a la secuencia: al recortar el borde izquierdo
  se desplazan, al mover el clip no cambian, y al cortar con la cuchilla cada parte conserva la misma curva.
* Con keyframes la propiedad está «animada» (el cronómetro encendido) y `v` ya no se usa.
* La interpolación de un keyframe describe el tramo que sigue a ese keyframe:
    linear       recta
    hold         mantiene el valor hasta el siguiente keyframe
    bezier       entrada y salida suaves (S)
    auto_bezier  curva suave que pasa por todos los keyframes, sin pasarse de los valores (spline monótona)
    ease_in      frena al llegar al siguiente keyframe
    ease_out     arranca despacio
* `opacity` y `volume` leen su valor base de `clip.opacity` / `clip.volume` (así lo ya guardado sigue funcionando).

Las mismas curvas existen como código Python (`value_at`, para la vista previa y la interfaz) y como expresión de
FFmpeg (`to_expr`, para el render); las pruebas comprueban que dan lo mismo.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

__all__ = [
    "PROPS", "INTERPS", "INTERP_NAMES", "GROUPS", "PropSpec", "props_for", "default_of", "base_value", "keys",
    "is_animated", "value_at", "set_value", "toggle_animation", "add_key", "remove_key", "set_interp",
    "move_key", "neighbor_key", "key_at", "shift_keys", "scale_key_times", "is_default_motion", "transform_at",
    "reset_prop", "to_expr", "effective_uniform",
]

KEY_EPS = 1e-4                      # dos keyframes más cerca que esto son el mismo
INTERPS = ("linear", "bezier", "auto_bezier", "ease_in", "ease_out", "hold")
INTERP_NAMES = {"linear": "Lineal", "bezier": "Bézier", "auto_bezier": "Bézier automático",
                "ease_in": "Entrada suave (Ease In)", "ease_out": "Salida suave (Ease Out)", "hold": "Mantener (Hold)"}
DEFAULT_INTERP = "linear"


@dataclass(frozen=True)
class PropSpec:
    name: str
    label: str
    default: float
    lo: float
    hi: float
    unit: str = ""
    kinds: Tuple[str, ...] = ("video", "image")


PROPS: Dict[str, PropSpec] = {p.name: p for p in (
    # los textos también se mueven y escalan (p. ej. pegados a un seguimiento): desplazamiento desde su posición
    PropSpec("pos_x", "Posición X", 0.0, -4.0, 4.0, "", ("video", "image", "text")),
    PropSpec("pos_y", "Posición Y", 0.0, -4.0, 4.0, "", ("video", "image", "text")),
    PropSpec("scale", "Escala", 100.0, 1.0, 1000.0, "%", ("video", "image", "text")),
    PropSpec("scale_w", "Escala ancho", 100.0, 1.0, 1000.0, "%", ("video", "image")),
    PropSpec("rotation", "Rotación", 0.0, -36000.0, 36000.0, "°", ("video", "image")),
    PropSpec("anchor_x", "Punto de anclaje X", 0.0, -4.0, 4.0, "", ("video", "image")),
    PropSpec("anchor_y", "Punto de anclaje Y", 0.0, -4.0, 4.0, "", ("video", "image")),
    PropSpec("opacity", "Opacidad", 1.0, 0.0, 1.0, "", ("video", "image", "text")),
    PropSpec("volume", "Volumen", 1.0, 0.0, 4.0, "", ("audio",)),
)}

# Cómo se agrupan en el panel («Movimiento», «Opacidad» y «Volumen»).
GROUPS = (
    ("Movimiento", ("pos", "scale", "scale_w", "rotation", "anchor")),
    ("Opacidad", ("opacity",)),
    ("Volumen", ("volume",)),
)
TRANSFORM_PROPS = ("pos_x", "pos_y", "scale", "scale_w", "rotation", "anchor_x", "anchor_y")


def props_for(kind: str) -> List[str]:
    """Propiedades que tiene un clip de ese tipo (controles según el tipo de medio)."""
    return [p.name for p in PROPS.values() if kind in p.kinds]


def default_of(prop: str) -> float:
    return PROPS[prop].default


def _clamp_prop(prop: str, value: float) -> float:
    spec = PROPS[prop]
    return max(spec.lo, min(spec.hi, float(value)))


# --------------------------------------------------------------------------
# Lectura
# --------------------------------------------------------------------------

def _entry(clip, prop: str, create: bool = False) -> Optional[dict]:
    if prop not in PROPS:
        raise KeyError(f"Propiedad desconocida: {prop}")
    m = clip.motion
    if prop not in m and create:
        m[prop] = {"v": PROPS[prop].default, "k": []}
    return m.get(prop)


def base_value(clip, prop: str) -> float:
    if prop == "opacity":
        return float(clip.opacity)
    if prop == "volume":
        return float(clip.volume)
    e = _entry(clip, prop)
    return float(e["v"]) if e else PROPS[prop].default


def keys(clip, prop: str) -> List[Tuple[float, float, str]]:
    """Keyframes ordenados por tiempo: lista de (t, valor, interpolación)."""
    e = _entry(clip, prop)
    if not e:
        return []
    return [(float(t), float(v), str(i)) for t, v, i in sorted(e["k"], key=lambda k: k[0])]


def is_animated(clip, prop: str) -> bool:
    e = _entry(clip, prop)
    return bool(e and e["k"])


def _tangents(ks: List[Tuple[float, float, str]]) -> List[float]:
    """Pendientes (valor/segundo) de la spline monótona (Fritsch-Carlson) para «auto_bezier»; extremos planos."""
    n = len(ks)
    if n < 2:
        return [0.0] * n
    d = [(ks[i + 1][1] - ks[i][1]) / max(ks[i + 1][0] - ks[i][0], KEY_EPS) for i in range(n - 1)]
    m = [0.0] * n
    for i in range(1, n - 1):
        if d[i - 1] * d[i] > 0:
            h0, h1 = ks[i][0] - ks[i - 1][0], ks[i + 1][0] - ks[i][0]
            w1, w2 = 2 * h1 + h0, h1 + 2 * h0
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    return m


def _shape(interp: str, u: float) -> float:
    if interp == "hold":
        return 0.0
    if interp == "bezier":
        return u * u * (3 - 2 * u)
    if interp == "ease_in":
        return 1 - (1 - u) * (1 - u)
    if interp == "ease_out":
        return u * u
    return u


def _segment_value(ks, tans, i: int, t: float) -> float:
    ta, va, ia = ks[i]
    tb, vb, _ = ks[i + 1]
    dt = max(tb - ta, KEY_EPS)
    u = (t - ta) / dt
    if ia == "auto_bezier":
        u2, u3 = u * u, u * u * u
        return ((2 * u3 - 3 * u2 + 1) * va + (u3 - 2 * u2 + u) * dt * tans[i]
                + (-2 * u3 + 3 * u2) * vb + (u3 - u2) * dt * tans[i + 1])
    return va + (vb - va) * _shape(ia, u)


def value_at(clip, prop: str, t: float) -> float:
    """Valor de la propiedad en el instante local `t` (mismas curvas que el render)."""
    ks = keys(clip, prop)
    if not ks:
        return base_value(clip, prop)
    if t <= ks[0][0]:
        return ks[0][1]
    if t >= ks[-1][0]:
        return ks[-1][1]
    tans = _tangents(ks) if any(k[2] == "auto_bezier" for k in ks) else None
    for i in range(len(ks) - 1):
        if t < ks[i + 1][0]:
            return _segment_value(ks, tans, i, t)
    return ks[-1][1]


def transform_at(clip, t: float) -> Dict[str, float]:
    """Todas las propiedades de movimiento en el instante local t (con la escala ya resuelta)."""
    out = {p: value_at(clip, p, t) for p in TRANSFORM_PROPS}
    if effective_uniform(clip):
        out["scale_w"] = out["scale"]
    return out


def effective_uniform(clip) -> bool:
    return bool(getattr(clip, "uniform", True))


def is_default_motion(clip) -> bool:
    """True si el clip no tiene ningún movimiento (posición, escala, rotación, anclaje): se dibuja como siempre."""
    for p in TRANSFORM_PROPS:
        if p == "scale_w" and effective_uniform(clip):
            continue
        if is_animated(clip, p) or abs(base_value(clip, p) - PROPS[p].default) > 1e-9:
            return False
    return True


# --------------------------------------------------------------------------
# Edición
# --------------------------------------------------------------------------

def _find(e: dict, t: float) -> int:
    for i, k in enumerate(e["k"]):
        if abs(k[0] - t) < KEY_EPS:
            return i
    return -1


def key_at(clip, prop: str, t: float) -> Optional[Tuple[float, float, str]]:
    e = _entry(clip, prop)
    if not e:
        return None
    i = _find(e, t)
    return (float(e["k"][i][0]), float(e["k"][i][1]), str(e["k"][i][2])) if i >= 0 else None


def add_key(clip, prop: str, t: float, value: Optional[float] = None, interp: Optional[str] = None) -> float:
    """Crea (o reemplaza) un keyframe en t. Sin `value` usa el valor actual de la curva. Devuelve el valor guardado."""
    if interp is not None and interp not in INTERPS:
        raise ValueError(f"Interpolación desconocida: {interp}")
    val = value_at(clip, prop, t) if value is None else float(value)
    val = _clamp_prop(prop, val)
    e = _entry(clip, prop, create=True)
    i = _find(e, t)
    if i >= 0:
        keep = interp or e["k"][i][2]
        e["k"][i] = [e["k"][i][0], val, keep]
    else:
        # un keyframe nuevo hereda la interpolación del anterior o la lineal
        prev = [k for k in e["k"] if k[0] < t]
        inherit = max(prev, key=lambda k: k[0])[2] if prev else DEFAULT_INTERP
        e["k"].append([round(float(t), 4), val, interp or inherit])
        e["k"].sort(key=lambda k: k[0])
    return val


def remove_key(clip, prop: str, t: float) -> bool:
    """Quita el keyframe de t. Si era el último, la propiedad deja de estar animada y conserva ese valor."""
    e = _entry(clip, prop)
    if not e:
        return False
    i = _find(e, t)
    if i < 0:
        return False
    last = e["k"].pop(i)
    if not e["k"]:
        _set_base(clip, prop, last[1])
    return True


def _set_base(clip, prop: str, value: float) -> None:
    value = _clamp_prop(prop, value)
    if prop == "opacity":
        clip.opacity = value
    elif prop == "volume":
        clip.volume = value
    else:
        _entry(clip, prop, create=True)["v"] = value


def toggle_animation(clip, prop: str, on: bool, t: float) -> None:
    """El cronómetro: encender crea un keyframe con el valor actual; apagar borra TODOS los keyframes
    de la propiedad y deja el valor que tenía en t."""
    if on:
        if not is_animated(clip, prop):
            add_key(clip, prop, t, base_value(clip, prop))
        return
    if is_animated(clip, prop):
        current = value_at(clip, prop, t)
        _entry(clip, prop)["k"] = []
        _set_base(clip, prop, current)


def set_value(clip, prop: str, value: float, t: float) -> bool:
    """Cambia el valor de una propiedad. Si está animada crea/actualiza un keyframe en t (devuelve True)."""
    if is_animated(clip, prop):
        add_key(clip, prop, t, value)
        return True
    _set_base(clip, prop, value)
    return False


def set_interp(clip, prop: str, t: float, interp: str) -> bool:
    if interp not in INTERPS:
        raise ValueError(f"Interpolación desconocida: {interp}")
    e = _entry(clip, prop)
    if not e:
        return False
    i = _find(e, t)
    if i < 0:
        return False
    e["k"][i][2] = interp
    return True


def move_key(clip, prop: str, old_t: float, new_t: float, value: Optional[float] = None) -> bool:
    """Mueve un keyframe en el tiempo (y opcionalmente en valor). Si cae sobre otro, lo reemplaza."""
    e = _entry(clip, prop)
    if not e:
        return False
    i = _find(e, old_t)
    if i < 0:
        return False
    _, v, interp = e["k"].pop(i)
    j = _find(e, new_t)
    if j >= 0:
        e["k"].pop(j)
    e["k"].append([round(float(new_t), 4), _clamp_prop(prop, v if value is None else value), interp])
    e["k"].sort(key=lambda k: k[0])
    return True


def neighbor_key(clip, prop: str, t: float, direction: int) -> Optional[float]:
    """Tiempo del keyframe anterior (-1) o siguiente (+1) a t; None si no hay."""
    ts = [k[0] for k in keys(clip, prop)]
    if direction < 0:
        before = [x for x in ts if x < t - KEY_EPS]
        return max(before) if before else None
    after = [x for x in ts if x > t + KEY_EPS]
    return min(after) if after else None


def reset_prop(clip, prop: str) -> None:
    """Vuelve la propiedad a su valor por defecto y quita sus keyframes."""
    e = _entry(clip, prop)
    if e:
        e["k"] = []
    _set_base(clip, prop, PROPS[prop].default)


def shift_keys(clip, dt: float) -> None:
    """Desplaza todos los keyframes (el borde izquierdo se recortó: el medio queda donde estaba)."""
    for e in clip.motion.values():
        for k in e["k"]:
            k[0] = round(k[0] + dt, 4)


def scale_key_times(clip, factor: float) -> None:
    """Cambio de velocidad: el mismo punto del medio ocurre en otro instante de la línea de tiempo."""
    for e in clip.motion.values():
        for k in e["k"]:
            k[0] = round(k[0] * factor, 4)


# --------------------------------------------------------------------------
# Expresiones de FFmpeg (el mismo cálculo que value_at)
# --------------------------------------------------------------------------

def _num(x: float) -> str:
    s = f"{x:.6g}"
    return f"({s})" if s.startswith("-") else s


def to_expr(clip, prop: str, var: str, dur: float, scale: float = 1.0) -> str:
    """Expresión de FFmpeg para el valor de `prop` (multiplicado por `scale`) en función de `var` (tiempo local en s).
    Sin keyframes devuelve un número. Solo emite los tramos que tocan [0, dur]."""
    ks = keys(clip, prop)
    if not ks:
        return _num(base_value(clip, prop) * scale)
    if len(ks) == 1:
        return _num(ks[0][1] * scale)
    tans = _tangents(ks) if any(k[2] == "auto_bezier" for k in ks) else None
    segs = [i for i in range(len(ks) - 1) if ks[i + 1][0] >= -KEY_EPS and ks[i][0] <= dur + KEY_EPS]
    if not segs:
        # toda la curva queda antes o después del clip: valor constante del extremo correspondiente
        return _num((ks[0][1] if ks[0][0] > dur else ks[-1][1]) * scale)
    first, last = segs[0], segs[-1]
    out = _num(ks[last + 1][1] * scale)                 # después del último tramo
    for i in reversed(segs):
        ta, va, ia = ks[i]
        tb, vb, _ = ks[i + 1]
        dt = max(tb - ta, KEY_EPS)
        u = f"(({var}-{_num(ta)})/{_num(dt)})"
        if ia == "hold":
            seg = _num(va * scale)
        elif ia == "auto_bezier":
            u2, u3 = f"({u}*{u})", f"({u}*{u}*{u})"
            seg = (f"{_num(va * scale)}*(2*{u3}-3*{u2}+1)+{_num(dt * tans[i] * scale)}*({u3}-2*{u2}+{u})"
                   f"+{_num(vb * scale)}*(-2*{u3}+3*{u2})+{_num(dt * tans[i + 1] * scale)}*({u3}-{u2})")
        else:
            if ia == "bezier":
                shape = f"({u}*{u}*(3-2*{u}))"
            elif ia == "ease_in":
                shape = f"(1-(1-{u})*(1-{u}))"
            elif ia == "ease_out":
                shape = f"({u}*{u})"
            else:
                shape = u
            seg = f"{_num(va * scale)}+{_num((vb - va) * scale)}*{shape}"
        out = f"if(lt({var},{_num(tb)}),{seg},{out})"
    return f"if(lt({var},{_num(ks[first][0])}),{_num(ks[first][1] * scale)},{out})"
