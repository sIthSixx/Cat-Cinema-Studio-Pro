"""
pyedit.catcolor - «Cat Color», el módulo de color propio de Cat Cinema Studio Pro (SIN Qt).

Es un efecto único por clip (`cat_color`) con secciones al estilo de las herramientas de corrección de color de los editores
profesionales, pero hechas con filtros de FFmpeg:

  Básico      temperatura, tinte, exposición, contraste, luces, sombras, blancos, negros, saturación, vibración
  Ruedas      color y luminosidad de sombras, medios y luces
  Curvas      maestra, roja, verde y azul (puntos editables)
  HSL         tono / saturación / luminosidad por cada color (rojo, amarillo, verde, cian, azul, magenta)
  Creativo    desvanecido, enfoque, resplandor, grano
  Viñeta      oscurece (o aclara) los bordes, con centro ajustable
  Looks       ajustes preestablecidos con nombre (se pueden retocar después)
  Mezcla      cuánto del resultado se mezcla con la imagen original

La clave de croma con gotero NO está aquí: es el efecto `chroma_key` (se añade al clip desde el gotero del módulo Color).
"""
from __future__ import annotations

import colorsys
import math
from typing import Any, Dict, List, Tuple

from .effects import Blend, Ctx, EffectDef, Item, Param, _f, balance_curves, curve_str, register

HSL_COLORS = (("red", "Rojos", "r"), ("yellow", "Amarillos", "y"), ("green", "Verdes", "g"),
              ("cyan", "Cianes", "c"), ("blue", "Azules", "b"), ("magenta", "Magentas", "m"))
SECTIONS = ("Básico", "Ruedas", "Curvas", "HSL", "Creativo", "Viñeta", "Mezcla")
IDENTITY_CURVE = [[0.0, 0.0], [1.0, 1.0]]


def _P(key, label, default, lo, hi, step=1.0, kind="float", unit="", group="") -> Param:
    return Param(key, label, default, lo, hi, step, kind, unit, (), group)


def _params() -> Tuple[Param, ...]:
    ps: List[Param] = []
    g = "Básico"
    ps += [_P("temperature", "Temperatura", 0.0, -100, 100, 1, group=g), _P("tint", "Tinte", 0.0, -100, 100, 1, group=g),
           _P("exposure", "Exposición", 0.0, -3, 3, 0.01, unit=" EV", group=g),
           _P("contrast", "Contraste", 0.0, -100, 100, 1, group=g),
           _P("highlights", "Luces", 0.0, -100, 100, 1, group=g), _P("shadows", "Sombras", 0.0, -100, 100, 1, group=g),
           _P("whites", "Blancos", 0.0, -100, 100, 1, group=g), _P("blacks", "Negros", 0.0, -100, 100, 1, group=g),
           _P("saturation", "Saturación", 0.0, -100, 100, 1, group=g), _P("vibrance", "Vibración", 0.0, -100, 100, 1, group=g)]
    g = "Ruedas"
    for key, label in (("shadows", "Sombras"), ("mid", "Medios"), ("high", "Luces")):
        ps.append(Param(f"wheel_{key}", f"Color de {label.lower()}", [0.0, 0.0], 0, 1, 0.01, "wheel", "", (), g))
    for key, label in (("shadows", "Sombras"), ("mid", "Medios"), ("high", "Luces")):
        ps.append(_P(f"lum_{key}", f"Luminosidad de {label.lower()}", 0.0, -100, 100, 1, group=g))
    g = "Curvas"
    for key, label in (("master", "Maestra"), ("r", "Rojo"), ("g", "Verde"), ("b", "Azul")):
        ps.append(Param(f"curve_{key}", f"Curva {label.lower()}", [list(p) for p in IDENTITY_CURVE], 0, 1, 0.01, "curve", "", (), g))
    g = "HSL"
    for key, label, _ in HSL_COLORS:
        ps += [_P(f"hsl_{key}_hue", f"{label} · tono", 0.0, -100, 100, 1, group=g),
               _P(f"hsl_{key}_sat", f"{label} · saturación", 0.0, -100, 100, 1, group=g),
               _P(f"hsl_{key}_lum", f"{label} · luminosidad", 0.0, -100, 100, 1, group=g)]
    g = "Creativo"
    ps += [_P("fade", "Desvanecido", 0.0, 0, 100, 1, group=g), _P("sharpen", "Enfoque", 0.0, 0, 100, 1, group=g),
           _P("glow", "Resplandor", 0.0, 0, 100, 1, group=g), _P("grain", "Grano de película", 0.0, 0, 100, 1, group=g)]
    g = "Viñeta"
    ps += [_P("vig_amount", "Cantidad", 0.0, -100, 100, 1, group=g), _P("vig_x", "Centro X", 0.0, -1, 1, 0.01, group=g),
           _P("vig_y", "Centro Y", 0.0, -1, 1, 0.01, group=g)]
    ps.append(_P("mix", "Mezcla con el original", 100.0, 0, 100, 1, unit=" %", group="Mezcla"))
    return tuple(ps)


def section_of(key: str) -> str:
    for p in PARAMS:
        if p.key == key:
            return p.group
    raise KeyError(key)


def section_params(section: str) -> List[Param]:
    return [p for p in PARAMS if p.group == section]


# --------------------------------------------------------------------------
# Conversiones
# --------------------------------------------------------------------------

def wheel_rgb(wheel: List[float]) -> Tuple[float, float, float]:
    """(tono°, cantidad 0..1) → desplazamientos RGB (−1..1) neutros en luminosidad, listos para `colorbalance`."""
    h, a = wheel
    if a <= 0:
        return 0.0, 0.0, 0.0
    r, g, b = colorsys.hsv_to_rgb((h % 360.0) / 360.0, 1.0, 1.0)
    mean = (r + g + b) / 3.0
    k = 0.6 * a
    return (r - mean) * k * 1.5, (g - mean) * k * 1.5, (b - mean) * k * 1.5


def wheel_from_xy(x: float, y: float) -> List[float]:
    """Punto dentro de la rueda (−1..1, y hacia abajo) → [tono°, cantidad]."""
    a = min(math.hypot(x, y), 1.0)
    h = (math.degrees(math.atan2(-y, x))) % 360.0
    return [h, a]


def wheel_to_xy(wheel: List[float]) -> Tuple[float, float]:
    h, a = wheel
    return a * math.cos(math.radians(h)), -a * math.sin(math.radians(h))


def _is_identity(points: List[List[float]]) -> bool:
    return len(points) == 2 and all(abs(a - b) < 1e-6 for p, q in zip(points, IDENTITY_CURVE) for a, b in zip(p, q))


def tone_points(p: Dict[str, Any]) -> List[List[float]]:
    """Curva de tonos que resume luces, sombras y la luminosidad de las ruedas (cinco puntos, siempre creciente)."""
    ys = {0.25: 0.25 + 0.18 * (p["shadows"] + p["lum_shadows"]) / 100.0,
          0.5: 0.5 + 0.15 * p["lum_mid"] / 100.0,
          0.75: 0.75 + 0.18 * (p["highlights"] + p["lum_high"]) / 100.0}
    pts = [[0.0, 0.0]]
    last = 0.0
    for x in (0.25, 0.5, 0.75):
        y = min(max(ys[x], last + 0.02), 0.98)
        pts.append([x, y])
        last = y
    pts.append([1.0, 1.0])
    return pts


def _tone_is_identity(p) -> bool:
    return all(abs(v) < 1e-6 for v in (p["shadows"], p["highlights"], p["lum_shadows"], p["lum_mid"], p["lum_high"]))


# --------------------------------------------------------------------------
# Construcción de filtros
# --------------------------------------------------------------------------

def grade_items(p: Dict[str, Any], ctx: Ctx) -> List[Item]:
    out: List[Item] = []
    # 1) balance de blancos
    if abs(p["temperature"]) > 1e-6:
        out.append(f"colortemperature=temperature={_f(6500 - p['temperature'] * 35.0, 0)}")
    if abs(p["tint"]) > 1e-6:
        out.append(f"colorchannelmixer=gg={_f(1 - 0.35 * p['tint'] / 100.0)}")
    # 2) exposición y contraste
    if abs(p["exposure"]) > 1e-6:
        out.append(f"exposure=exposure={_f(p['exposure'])}")
    if abs(p["contrast"]) > 1e-6:
        out.append(f"eq=contrast={_f(1 + p['contrast'] / 100.0 * 0.8)}")
    # 3) tonos (luces, sombras y luminosidad de las ruedas)
    if not _tone_is_identity(p):
        out.append(f"curves=master='{curve_str(tone_points(p))}'")
    # 4) puntos blanco y negro (+ desvanecido = negros levantados)
    blacks, whites = p["blacks"] / 100.0, p["whites"] / 100.0
    lift = p["fade"] / 100.0 * 0.25
    lv: List[str] = []
    if blacks > 0:
        lv += [f"{c}imin={_f(blacks * 0.15)}" for c in "rgb"]
    omin = max(-blacks * 0.15, 0.0) + lift
    if omin > 0:
        lv += [f"{c}omin={_f(omin)}" for c in "rgb"]
    if whites > 0:
        lv += [f"{c}imax={_f(1 - whites * 0.2)}" for c in "rgb"]
    elif whites < 0:
        lv += [f"{c}omax={_f(1 + whites * 0.2)}" for c in "rgb"]
    if lv:
        out.append("colorlevels=" + ":".join(lv))
    # 5) saturación y vibración (ANTES de las ruedas: un «sepia» es quitar color y luego teñir)
    if abs(p["saturation"]) > 1e-6:
        out.append(f"eq=saturation={_f(max(0.0, 1 + p['saturation'] / 100.0))}")
    if abs(p["vibrance"]) > 1e-6:
        out.append(f"vibrance=intensity={_f(p['vibrance'] / 100.0 * 2.0)}")
    # 5b) ruedas de color
    out += balance_curves(wheel_rgb(p["wheel_shadows"]), wheel_rgb(p["wheel_mid"]), wheel_rgb(p["wheel_high"]))
    # 6) HSL
    for key, _label, code in HSL_COLORS:
        h, s, l = p[f"hsl_{key}_hue"], p[f"hsl_{key}_sat"], p[f"hsl_{key}_lum"]
        if abs(h) + abs(s) + abs(l) > 1e-6:
            out.append(f"huesaturation=hue={_f(h * 1.8)}:saturation={_f(s / 100.0)}:intensity={_f(l / 100.0)}"
                       f":colors={code}:strength=5")
    # 7) curvas del usuario
    curves = []
    for key, name in (("master", "master"), ("r", "red"), ("g", "green"), ("b", "blue")):
        pts = p[f"curve_{key}"]
        if not _is_identity(pts):
            curves.append(f"{name}='{curve_str(pts)}'")
    if curves:
        out.append("curves=" + ":".join(curves))
    # 8) creativo
    if p["sharpen"] > 0:
        out.append(f"unsharp=lx=5:ly=5:la={_f(p['sharpen'] / 100.0 * 2.5)}:cx=5:cy=5:ca=0")
    if p["glow"] > 0:
        out.append(Blend("screen", p["glow"] / 100.0 * 0.8,
                         ["curves=all='0/0 0.55/0 1/1'", f"gblur=sigma={_f(14 * ctx.scale)}:steps=2"]))
    if p["grain"] > 0:
        out.append(f"noise=alls={_f(p['grain'] / 100.0 * 40.0)}:allf=t+u")
    # 9) viñeta
    if abs(p["vig_amount"]) > 1e-6:
        amt = abs(p["vig_amount"]) / 100.0
        angle = math.pi / 2 - amt * (math.pi / 2 - math.pi / 6)
        mode = "forward" if p["vig_amount"] > 0 else "backward"
        out.append(f"vignette=angle={_f(angle)}:mode={mode}:x0=w/2*(1+{_f(p['vig_x'])}):y0=h/2*(1+{_f(p['vig_y'])}):eval=init")
    return out


def build(p: Dict[str, Any], ctx: Ctx) -> List[Item]:
    items = grade_items(p, ctx)
    if not items:
        return []
    mix = p["mix"] / 100.0
    if mix >= 0.999:
        return items
    if mix <= 0:
        return []
    return [Blend("normal", mix, items)]


PARAMS = _params()

register(EffectDef("cat_color", "Cat Color", "Cat Color", "video", PARAMS, build, unique=True,
                   alpha_safe=False,
                   needs=("eq", "curves", "colorlevels", "colortemperature", "colorchannelmixer", "exposure",
                          "vibrance", "huesaturation", "vignette", "unsharp", "noise", "gblur", "blend"),
                   description="Módulo de color propio: básico, ruedas, curvas, HSL, creativo, viñeta y looks."))


# --------------------------------------------------------------------------
# Looks (ajustes preestablecidos, estilo filtros creativos)
# --------------------------------------------------------------------------

LOOKS: Dict[str, Dict[str, Any]] = {
    "Cálido atardecer": {"temperature": 45, "tint": 6, "contrast": 12, "saturation": 12, "vibrance": 20,
                         "wheel_shadows": [230.0, 0.15], "wheel_high": [38.0, 0.30], "vig_amount": 25},
    "Frío ártico": {"temperature": -50, "tint": -4, "contrast": 10, "saturation": -10, "wheel_shadows": [215.0, 0.25],
                    "wheel_high": [195.0, 0.18], "vig_amount": 15},
    "Cine naranja y verde azulado": {"contrast": 18, "saturation": 8, "wheel_shadows": [190.0, 0.38],
                                     "wheel_mid": [30.0, 0.12], "wheel_high": [32.0, 0.38], "vig_amount": 20},
    "Neón cyber": {"contrast": 28, "saturation": 30, "vibrance": 30, "wheel_shadows": [275.0, 0.45],
                   "wheel_high": [185.0, 0.30], "glow": 35, "vig_amount": 30},
    "Película desvanecida": {"fade": 55, "contrast": -12, "saturation": -18, "wheel_shadows": [200.0, 0.14],
                             "wheel_high": [48.0, 0.14], "grain": 25},
    "Blanco y negro clásico": {"saturation": -100, "contrast": 20, "curve_master": [[0, 0], [0.25, 0.2], [0.75, 0.82], [1, 1]],
                               "grain": 20, "vig_amount": 20},
    "Noir de alto contraste": {"saturation": -100, "contrast": 55, "blacks": 25, "whites": 10, "vig_amount": 45, "grain": 30},
    "Sepia": {"saturation": -100, "wheel_shadows": [30.0, 0.30], "wheel_mid": [35.0, 0.42], "wheel_high": [45.0, 0.30],
              "contrast": 8, "vig_amount": 25},
    "Vintage 70": {"temperature": 22, "fade": 30, "contrast": -6, "saturation": -12, "wheel_shadows": [160.0, 0.18],
                   "wheel_high": [42.0, 0.28], "grain": 38, "vig_amount": 35},
    "Bleach bypass": {"saturation": -45, "contrast": 45, "blacks": 12, "sharpen": 25, "grain": 12},
    "Oro suave": {"temperature": 30, "exposure": 0.15, "highlights": -15, "wheel_high": [46.0, 0.35], "glow": 28,
                  "saturation": 8},
    "Sueño brillante": {"exposure": 0.2, "contrast": -10, "glow": 75, "saturation": 6, "highlights": -10},
    "Verde bosque": {"tint": -10, "wheel_shadows": [140.0, 0.28], "wheel_mid": [110.0, 0.15], "hsl_green_sat": 25,
                     "contrast": 12, "vig_amount": 20},
    "Rosa pastel": {"exposure": 0.2, "fade": 22, "saturation": -8, "wheel_mid": [335.0, 0.20], "wheel_high": [20.0, 0.20],
                    "contrast": -14},
    "Dramático": {"contrast": 40, "shadows": -30, "highlights": 15, "blacks": 15, "saturation": 10, "sharpen": 30,
                  "vig_amount": 40},
    "Mate": {"fade": 35, "contrast": -8, "saturation": -6, "blacks": -10},
    "Verano vívido": {"temperature": 20, "saturation": 22, "vibrance": 40, "contrast": 14, "exposure": 0.1},
    "Luna azul": {"exposure": -0.6, "temperature": -60, "contrast": 18, "wheel_shadows": [235.0, 0.45],
                  "wheel_mid": [215.0, 0.25], "vig_amount": 35},
}
LOOK_NAMES = list(LOOKS)


def look_params(name: str) -> Dict[str, Any]:
    """Valores de un look sobre los valores por defecto (los parámetros que no menciona vuelven a su valor neutro)."""
    if name not in LOOKS:
        raise KeyError(f"Look desconocido: {name}")
    from .effects import clamp_value
    base = {p.key: p.default for p in PARAMS}
    out: Dict[str, Any] = {}
    for p in PARAMS:
        if p.key in LOOKS[name]:
            out[p.key] = clamp_value(p, LOOKS[name][p.key])
        elif p.key != "mix":
            out[p.key] = clamp_value(p, base[p.key])
    return out


def apply_look(entry: dict, name: str, mix: float = 100.0) -> None:
    """Escribe el look dentro de la entrada `cat_color` del clip (reemplaza los ajustes anteriores; la mezcla se conserva)."""
    from .effects import clamp_value
    entry["p"] = look_params(name)
    entry["p"]["mix"] = clamp_value(next(p for p in PARAMS if p.key == "mix"), mix)
    entry["look"] = name
