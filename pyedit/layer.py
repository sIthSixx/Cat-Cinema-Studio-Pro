"""
pyedit.layer - cómo se dibuja un clip con movimiento (posición, escala, rotación, anclaje, opacidad animada) en FFmpeg.

Qt-free. Devuelve trozos del filter_complex que `build_render_command` inserta.

Modelo geométrico (igual que Premiere, con estas convenciones):
  * El clip se ajusta al encuadre de la secuencia (como siempre) y esa imagen ajustada es el 100 %.
  * Posición y punto de anclaje se guardan como fracción del ancho/alto de la secuencia (0 = centro).
  * Un punto q de la imagen termina en:  P + R(θ)·S·(q − A),  con P la posición, A el anclaje, S la escala
    (ancho y alto por separado si el candado está abierto) y θ la rotación en sentido horario.

Cadena (cada paso solo si hace falta):
  escala (scale, eval=frame si está animada)
  → lienzo transparente cuadrado (cuando hay rotación u opacidad animada: el tamaño debe ser fijo)
  → rotación (rotate)
  → opacidad animada (máscara pequeña × alfa del clip)
  → overlay con x/y como expresión del tiempo.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from . import motion

MAX_CANVAS = 8192


class _E:
    """Expresión de FFmpeg con su valor si es constante (para simplificar lo que no se anima)."""
    __slots__ = ("s", "c")

    def __init__(self, s: str, c: Optional[float] = None):
        self.s, self.c = s, c


def _lit(v: float) -> _E:
    return _E(motion._num(v), float(v))


def _mul(a: _E, b: _E) -> _E:
    if a.c is not None and b.c is not None:
        return _lit(a.c * b.c)
    if a.c == 0 or b.c == 0:
        return _lit(0)
    if a.c == 1:
        return b
    if b.c == 1:
        return a
    return _E(f"({a.s}*{b.s})")


def _add(a: _E, b: _E) -> _E:
    if a.c is not None and b.c is not None:
        return _lit(a.c + b.c)
    if a.c == 0:
        return b
    if b.c == 0:
        return a
    return _E(f"({a.s}+{b.s})")


def _neg(a: _E) -> _E:
    return _lit(-a.c) if a.c is not None else _E(f"(-{a.s})")


def _fn(name: str, a: _E, py) -> _E:
    return _lit(py(a.c)) if a.c is not None else _E(f"{name}({a.s})")


def _prop(clip, prop: str, var: str, dur: float, k: float = 1.0) -> _E:
    expr = motion.to_expr(clip, prop, var, dur, k)
    if motion.keys(clip, prop) and len(motion.keys(clip, prop)) > 1:
        return _E(expr)
    return _lit(motion.value_at(clip, prop, 0.0) * k)


def _max_abs(clip, prop: str) -> float:
    vals = [abs(motion.base_value(clip, prop))] + [abs(k[1]) for k in motion.keys(clip, prop)]
    return max(vals)


def needs_motion(clip) -> bool:
    return clip.kind in ("video", "image") and not motion.is_default_motion(clip)


def opacity_parts(label_in: str, label_out: str, tag: str, clip, w: int, h: int, fps: str, dur: float) -> List[str]:
    """Multiplica el alfa del clip por una opacidad animada. La máscara es chica y se estira al tamaño del clip."""
    op = motion.to_expr(clip, "opacity", "T", dur)
    return [
        f"color=c=white:s=16x16:r={fps}:d={dur:.3f},format=gray,"
        f"geq=lum='255*min(1,max(0,{op}))',scale={w}:{h}:flags=bilinear[mk{tag}]",
        f"{label_in}split[sa{tag}][sb{tag}]",
        f"[sa{tag}]alphaextract[ax{tag}]",
        f"[ax{tag}][mk{tag}]blend=all_mode=multiply:shortest=1[am{tag}]",
        f"[sb{tag}][am{tag}]alphamerge{label_out}",
    ]


def transformed_layer(clip, label_in: str, tag: str, W: int, H: int, fps: str, dur: float,
                      start: float) -> Tuple[List[str], str, str, str]:
    """
    label_in: capa ya ajustada al encuadre, en yuva420p, con tiempo local (0 = inicio del clip).
    Devuelve (partes del grafo, etiqueta de salida, x del overlay, y del overlay).
    Las expresiones de x e y usan el tiempo de la secuencia (t - start).
    """
    uniform = motion.effective_uniform(clip)
    sh = _prop(clip, "scale", "t", dur, 0.01)
    sw = sh if uniform else _prop(clip, "scale_w", "t", dur, 0.01)
    scale_animated = motion.is_animated(clip, "scale") or (not uniform and motion.is_animated(clip, "scale_w"))
    rot_animated = motion.is_animated(clip, "rotation")
    rot_static = 0.0 if rot_animated else motion.base_value(clip, "rotation")
    opacity_animated = motion.is_animated(clip, "opacity")
    canvas = rot_animated or abs(rot_static) > 1e-9 or opacity_animated

    parts: List[str] = []
    cur = label_in
    # 1) escala sobre la imagen ajustada
    sc = (f"{cur}scale=w='max(2,trunc(iw*{sw.s}/2)*2)':h='max(2,trunc(ih*{sh.s}/2)*2)'"
          f":eval={'frame' if scale_animated else 'init'}:flags=bicubic[sc{tag}]")
    parts.append(sc)
    cur = f"[sc{tag}]"

    # 2) lienzo fijo + rotación
    D = 0
    if canvas:
        kw_max = max(_max_abs(clip, "scale" if uniform else "scale_w"), 1.0) / 100.0
        kh_max = max(_max_abs(clip, "scale"), 1.0) / 100.0
        D = int(math.ceil(math.hypot(W * kw_max, H * kh_max) / 2.0) * 2)
        D = max(2, min(D, MAX_CANVAS))
        parts.append(f"color=c=black@0:s={D}x{D}:r={fps}:d={dur:.3f},format=yuva420p[cn{tag}]")
        parts.append(f"[cn{tag}]{cur}overlay=x='(main_w-overlay_w)/2':y='(main_h-overlay_h)/2':"
                     f"eval=frame:format=auto[ov{tag}]")
        rot = _prop(clip, "rotation", "t", dur, math.pi / 180.0)
        parts.append(f"[ov{tag}]rotate=a='{rot.s}':ow={D}:oh={D}:c=none[rt{tag}]")
        cur = f"[rt{tag}]"
    if opacity_animated:
        parts += opacity_parts(cur, f"[op{tag}]", tag, clip, D, D, fps, dur)
        cur = f"[op{tag}]"

    # 3) posición final del overlay (centro de la capa = P + R·S·(c − A))
    tv = f"(t-{start:.3f})"
    px, py = _prop(clip, "pos_x", tv, dur), _prop(clip, "pos_y", tv, dur)
    ax, ay = _prop(clip, "anchor_x", tv, dur), _prop(clip, "anchor_y", tv, dur)
    kw = _prop(clip, "scale" if uniform else "scale_w", tv, dur, 0.01)
    kh = _prop(clip, "scale", tv, dur, 0.01)
    vx, vy = _mul(_neg(ax), _lit(W)), _mul(_neg(ay), _lit(H))          # c − A, en píxeles de la imagen sin escalar
    sx, sy = _mul(kw, vx), _mul(kh, vy)
    if rot_animated:
        th = _prop(clip, "rotation", tv, dur, math.pi / 180.0)
    else:
        th = _lit(rot_static * math.pi / 180.0)
    cs, sn = _fn("cos", th, math.cos), _fn("sin", th, math.sin)
    dx = _add(_mul(cs, sx), _neg(_mul(sn, sy)))
    dy = _add(_mul(sn, sx), _mul(cs, sy))
    cx = _add(_lit(W / 2.0), _mul(px, _lit(W)))
    cy = _add(_lit(H / 2.0), _mul(py, _lit(H)))
    x = f"{_add(cx, dx).s}-overlay_w/2"
    y = f"{_add(cy, dy).s}-overlay_h/2"
    return parts, cur, x, y
