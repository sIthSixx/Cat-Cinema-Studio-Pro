"""
pyedit.easycap - EasyCap: animación «pop» de textos y clips (SIN Qt).

El clip entra al 70 %, rebota al 108 % y se asienta al 100 %, con fundido de entrada y, si se quiere, de salida.
Es la misma curva de EasyCap (del mismo autor), ahora nativa:

  * Clips de video e imagen: keyframes de Escala y Opacidad en los Controles del clip (se pueden retocar a mano).
  * Textos y subtítulos: la animación es una propiedad del texto (`clip.anim`) que el render convierte en un tamaño
    de letra y una opacidad que cambian en cada fotograma (FFmpeg drawtext).

Tiempos de la curva (como EasyCap 2.0): rebote en el 60 % de la entrada; fundido de salida en los últimos 0.15 s,
completo 0.04 s antes del final.
"""
from __future__ import annotations

from typing import Optional

from . import motion

DEFAULT_POP = 0.20
POP_MIN, POP_MAX = 0.05, 1.0
START, PEAK = 0.70, 1.08                    # escala al entrar y en el rebote (1.0 = su tamaño)
RISE = 0.6                                  # el rebote llega en el 60 % de la entrada
OUT_FROM, OUT_TO = 0.15, 0.04               # fundido de salida: desde 0.15 s antes del final hasta 0.04 s antes


def _pop_len(pop: float, dur: float) -> float:
    return max(0.0, min(float(pop), dur / 2))


def _p(anim: dict, dur: float) -> float:
    """Duración efectiva de la entrada. Un trozo de un texto partido («offset») conserva la del texto original."""
    if "offset" in anim:
        return max(0.0, float(anim.get("pop", DEFAULT_POP)))
    return _pop_len(anim.get("pop", DEFAULT_POP), dur)


def _off(anim: dict) -> float:
    return max(0.0, float(anim.get("offset", 0.0)))


def split_anim(anim: dict, dur: float, elapsed: float):
    """Al partir un texto animado en `elapsed` (s desde su inicio): la parte izquierda conserva la entrada y pierde
    el fundido de salida; la derecha sigue la animación donde iba (no vuelve a entrar). Devuelve (izq, der)."""
    if not anim or anim.get("type") != "pop":
        return dict(anim or {}), dict(anim or {})
    p = _p(anim, dur)
    left = dict(anim, pop=p, offset=_off(anim), fade_out=False)
    right = dict(anim, pop=p, offset=_off(anim) + max(0.0, elapsed))
    return left, right


def fade_out_fits(pop: float, dur: float) -> bool:
    return dur > _pop_len(pop, dur) * RISE + 0.25


# --------------------------------------------------------------------------
# Clips de video e imagen: keyframes
# --------------------------------------------------------------------------

def animate_clip(clip, pop: float = DEFAULT_POP, fade_out: bool = True) -> bool:
    """Pone los keyframes de escala y opacidad. Reemplaza los que hubiera. False si el clip no se puede animar."""
    if clip.kind not in ("video", "image"):
        return False
    dur = clip.duration
    p = _pop_len(pop, dur)
    if p <= 0:
        return False
    base = motion.base_value(clip, "scale") if not motion.is_animated(clip, "scale") else motion.default_of("scale")
    motion.reset_prop(clip, "scale")
    motion._set_base(clip, "scale", base)
    motion.add_key(clip, "scale", 0.0, base * START, "linear")
    motion.add_key(clip, "scale", p * RISE, base * PEAK, "linear")
    motion.add_key(clip, "scale", p, base, "linear")
    motion.reset_prop(clip, "opacity")
    motion.add_key(clip, "opacity", 0.0, 0.0, "linear")
    motion.add_key(clip, "opacity", p * RISE, 1.0, "linear")
    if fade_out and fade_out_fits(pop, dur):
        motion.add_key(clip, "opacity", dur - OUT_FROM, 1.0, "linear")
        motion.add_key(clip, "opacity", dur - OUT_TO, 0.0, "linear")
    return True


# --------------------------------------------------------------------------
# Textos: expresiones por fotograma para el render
# --------------------------------------------------------------------------

def text_anim(pop: float = DEFAULT_POP, fade_out: bool = True) -> dict:
    return {"type": "pop", "pop": round(max(POP_MIN, min(POP_MAX, float(pop))), 3), "fade_out": bool(fade_out)}


def _num(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") or "0"


def scale_expr(anim: dict, start: float, dur: float) -> Optional[str]:
    """Factor de escala del texto en función de t (tiempo de la secuencia), o None si no hay pop."""
    if not anim or anim.get("type") != "pop":
        return None
    p, off = _p(anim, dur), _off(anim)
    if p <= 0 or off >= p:
        return None
    a = p * RISE
    u = f"(t-{_num(start - off)})"
    return (f"if(lt({u},{_num(a)}),{_num(START)}+{_num(PEAK - START)}*{u}/{_num(a)},"
            f"if(lt({u},{_num(p)}),{_num(PEAK)}-{_num(PEAK - 1)}*({u}-{_num(a)})/{_num(p - a)},1))")


def alpha_expr(anim: dict, start: float, dur: float, fade_in: float = 0.0, fade_out: float = 0.0,
               fade_shift: float = 0.0, fade_span: Optional[float] = None) -> Optional[str]:
    """Opacidad del texto (0..1) en función de t: entrada del pop, fundidos del clip y salida del pop.
    `fade_shift`/`fade_span`: el clip es un trozo de otro que empezó `fade_shift` s antes y duraba `fade_span`."""
    terms = []
    u = f"(t-{_num(start - fade_shift)})"
    end = start + dur
    fade_end = start - fade_shift + (dur if fade_span is None else fade_span)
    pop = anim.get("type") == "pop" if anim else False
    p = _p(anim, dur) if pop else 0.0
    off = _off(anim) if pop else 0.0
    if pop and p > 0 and off < p * RISE:
        terms.append(f"(t-{_num(start - off)})/{_num(p * RISE)}")
    if fade_in > 0:
        terms.append(f"{u}/{_num(fade_in)}")
    if pop and anim.get("fade_out") and fade_out_fits(anim.get("pop", DEFAULT_POP), dur):
        terms.append(f"({_num(end - OUT_TO)}-t)/{_num(OUT_FROM - OUT_TO)}")
    if fade_out > 0:
        terms.append(f"({_num(fade_end)}-t)/{_num(fade_out)}")
    if not terms:
        return None
    expr = terms[0]
    for term in terms[1:]:
        expr = f"min({expr},{term})"
    return f"clip({expr},0,1)"


def alpha_at(anim: dict, t_local: float, dur: float, fade_in: float = 0.0, fade_out: float = 0.0) -> float:
    """Lo mismo que `alpha_expr`, en Python (vista previa y pruebas). t_local = tiempo desde el inicio del clip."""
    vals = []
    pop = bool(anim) and anim.get("type") == "pop"
    p = _p(anim, dur) if pop else 0.0
    off = _off(anim) if pop else 0.0
    if pop and p > 0 and off < p * RISE:
        vals.append((t_local + off) / (p * RISE))
    if fade_in > 0:
        vals.append(t_local / fade_in)
    if pop and anim.get("fade_out") and fade_out_fits(anim.get("pop", DEFAULT_POP), dur):
        vals.append((dur - OUT_TO - t_local) / (OUT_FROM - OUT_TO))
    if fade_out > 0:
        vals.append((dur - t_local) / fade_out)
    return max(0.0, min(1.0, min(vals))) if vals else 1.0


def scale_at(anim: dict, t_local: float, dur: float) -> float:
    """Lo mismo que `scale_expr`, en Python (vista previa y pruebas)."""
    if not anim or anim.get("type") != "pop":
        return 1.0
    p = _p(anim, dur)
    t_local += _off(anim)
    if p <= 0 or t_local >= p:
        return 1.0
    a = p * RISE
    if t_local < a:
        return START + (PEAK - START) * t_local / a
    if t_local < p:
        return PEAK - (PEAK - 1) * (t_local - a) / (p - a)
    return 1.0
