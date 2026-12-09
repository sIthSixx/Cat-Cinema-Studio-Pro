"""
pyedit.effects - motor de efectos de video y de audio (SIN Qt).

Cada clip lleva una lista ordenada `clip.effects`; cada entrada es  {"id", "type", "on", "p": {parámetro: valor}}.
Un efecto es un registro (EffectDef) con sus parámetros y una función que devuelve los filtros de FFmpeg equivalentes,
así lo que se ve en el panel «Controles de efectos» es exactamente lo que se renderiza al exportar.

Reglas:
  * Los efectos pertenecen al clip (o al fragmento): al cortar, cada parte conserva los suyos y luego son independientes.
  * Los de video se aplican sobre la imagen ya ajustada al encuadre y ANTES del movimiento (posición, escala, rotación).
  * Los de audio se aplican después del volumen y antes de los fundidos.
  * Un efecto de clave (croma, luma) deja el clip con transparencia, así que se ve lo que hay en las pistas de abajo.
"""
from __future__ import annotations

import colorsys
import logging
import subprocess
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .core import NO_WINDOW, _bin, _fpath
from .kinds import PICTURE, SOUND

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Definiciones
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Param:
    key: str
    label: str
    default: Any
    lo: float = 0.0
    hi: float = 1.0
    step: float = 0.01
    kind: str = "float"            # float | int | bool | color | choice | curve | wheel | text (interno, sin control)
    unit: str = ""
    choices: Tuple[Tuple[str, str], ...] = ()      # (valor, etiqueta) para kind == "choice"
    group: str = ""                # subtítulo dentro del efecto (secciones de Cat Color)


@dataclass
class Ctx:
    """Datos del render que algunos efectos necesitan (radios en píxeles del proyecto → píxeles reales)."""
    W: int = 1920
    H: int = 1080
    fps: str = "30"
    dur: float = 1.0
    scale: float = 1.0
    src_in: float = 0.0             # segundo del archivo donde empieza el clip (máscaras ligadas al archivo)
    speed: float = 1.0


@dataclass
class Blend:
    """Procesa una copia de la imagen con `items` y la mezcla sobre la original (modo y opacidad de FFmpeg `blend`)."""
    mode: str
    opacity: float
    items: list


@dataclass
class AlphaOp:
    """Filtros que se aplican SOLO al canal alfa (en gris): ampliar/contraer y suavizar el borde de una clave.
    show=True deja ver ese alfa como imagen en blanco y negro (para revisar la máscara)."""
    items: list
    show: bool = False


@dataclass
class AlphaMul:
    """Multiplica el alfa por una máscara en gris que genera `source` (una cadena de filtros sin entrada, p. ej.
    `movie=…`). La máscara se estira al tamaño de la imagen y luego pasa por `post` (ampliar, suavizar, invertir)."""
    source: str
    post: list
    show: bool = False


Item = Union[str, Blend, AlphaOp, AlphaMul]


@dataclass(frozen=True)
class EffectDef:
    type: str
    label: str
    category: str
    media: str                                  # "video" | "audio"
    params: Tuple[Param, ...]
    build: Callable[[Dict[str, Any], Ctx], List[Item]]
    alpha: bool = False                         # el efecto deja transparencia (claves)
    alpha_safe: bool = True                     # False: sus filtros pierden el canal alfa y hay que protegerlo
    unique: bool = False                        # solo uno por clip
    needs: Tuple[str, ...] = ()                 # filtros de FFmpeg imprescindibles
    description: str = ""

    def param(self, key: str) -> Param:
        for p in self.params:
            if p.key == key:
                return p
        raise KeyError(key)


REGISTRY: Dict[str, EffectDef] = {}
CATEGORY_ORDER = {"video": ["Corrección de color", "Cat Color", "Claves", "Desenfoque y nitidez", "Estilizar", "Transformar",
                            "Distorsión"],
                  "audio": ["Ecualización", "Dinámica", "Reducción de ruido", "Espacial", "Modulación", "Tono y canales"]}


def register(defn: EffectDef) -> EffectDef:
    REGISTRY[defn.type] = defn
    return defn


def get(type_: str) -> Optional[EffectDef]:
    return REGISTRY.get(type_)


def defs_for(media: str) -> List[EffectDef]:
    return [d for d in REGISTRY.values() if d.media == media]


def categories(media: str) -> List[Tuple[str, List[EffectDef]]]:
    order = CATEGORY_ORDER.get(media, [])
    cats: Dict[str, List[EffectDef]] = {}
    for d in defs_for(media):
        cats.setdefault(d.category, []).append(d)
    names = sorted(cats, key=lambda n: (order.index(n) if n in order else len(order), n))
    return [(n, sorted(cats[n], key=lambda d: d.label)) for n in names]


def media_of_clip(kind: str) -> str:
    return "audio" if kind in SOUND else "video"


def supports(kind: str) -> bool:
    """¿El clip admite efectos? (los textos no)."""
    return kind in PICTURE or kind in SOUND


# --------------------------------------------------------------------------
# Entradas de efecto dentro del clip
# --------------------------------------------------------------------------

def _clean_default(v: Any) -> Any:
    return [list(x) if isinstance(x, (list, tuple)) else x for x in v] if isinstance(v, (list, tuple)) else v


def defaults(defn: EffectDef) -> Dict[str, Any]:
    return {p.key: _clean_default(p.default) for p in defn.params}


def new_entry(type_: str, params: Optional[Dict[str, Any]] = None) -> dict:
    defn = REGISTRY.get(type_)
    if defn is None:
        raise KeyError(f"Efecto desconocido: {type_}")
    entry = {"id": uuid.uuid4().hex[:8], "type": type_, "on": True, "p": {}}
    for k, v in (params or {}).items():
        set_param(entry, k, v)
    return entry


def clone_entries(entries) -> list:
    """Copia profunda de la lista de efectos de un clip (cada entrada con id nuevo)."""
    import copy
    out = copy.deepcopy(list(entries or []))
    for e in out:
        e["id"] = uuid.uuid4().hex[:8]
    return out


def clamp_value(p: Param, value: Any) -> Any:
    if p.kind == "bool":
        return bool(value)
    if p.kind == "int":
        return int(round(min(max(float(value), p.lo), p.hi)))
    if p.kind == "float":
        return min(max(float(value), p.lo), p.hi)
    if p.kind == "color":
        s = str(value).strip()
        if not s.startswith("#"):
            s = "#" + s
        if len(s) != 7 or any(ch not in "0123456789abcdefABCDEF" for ch in s[1:]):
            raise ValueError(f"Color inválido: {value}")
        return s.lower()
    if p.kind == "choice":
        valid = {c[0] for c in p.choices}
        if value not in valid:
            raise ValueError(f"Valor inválido «{value}» para {p.label}")
        return value
    if p.kind == "curve":
        pts = sorted(([min(max(float(x), 0.0), 1.0), min(max(float(y), 0.0), 1.0)] for x, y in value))
        out: List[List[float]] = []
        for x, y in pts:
            if out and abs(out[-1][0] - x) < 1e-3:
                out[-1][1] = y
            else:
                out.append([x, y])
        if len(out) < 2:
            raise ValueError("Una curva necesita al menos dos puntos.")
        return out
    if p.kind == "wheel":
        h, a = value
        return [float(h) % 360.0, min(max(float(a), 0.0), 1.0)]
    if p.kind == "text":
        return str(value)
    raise ValueError(f"Tipo de parámetro desconocido: {p.kind}")


def set_param(entry: dict, key: str, value: Any) -> Any:
    defn = REGISTRY[entry["type"]]
    p = defn.param(key)
    entry.setdefault("p", {})[key] = clamp_value(p, value)
    return entry["p"][key]


def reset_param(entry: dict, key: str) -> None:
    entry.setdefault("p", {}).pop(key, None)


def resolved(entry: dict) -> Dict[str, Any]:
    """Todos los parámetros con sus valores por defecto donde falte alguno."""
    defn = REGISTRY[entry["type"]]
    out = defaults(defn)
    for p in defn.params:
        if p.key in entry.get("p", {}):
            try:
                out[p.key] = clamp_value(p, entry["p"][p.key])
            except (ValueError, TypeError):
                pass
    return out


def is_default(entry: dict) -> bool:
    defn = REGISTRY[entry["type"]]
    base = defaults(defn)
    return all(resolved(entry)[k] == base[k] for k in base)


# --------------------------------------------------------------------------
# Filtros disponibles en el FFmpeg instalado
# --------------------------------------------------------------------------

_FILTERS: Optional[set] = None


def parse_filters(text: str) -> set:
    """Nombres de filtros de la salida de `ffmpeg -filters`.

    Cada filtro es «banderas nombre entradas->salidas descripción». Las banderas eran 3 letras («TSC») hasta
    FFmpeg 8 y son 2 («TS») desde FFmpeg 9, así que no se miran: basta con que la tercera columna tenga «->».
    La leyenda («T.. = Timeline support») no la tiene y queda fuera."""
    names = set()
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and "->" in parts[2]:
            names.add(parts[1])
    return names


def available_filters() -> Optional[set]:
    """Nombres de filtros del FFmpeg instalado (None si no se pudo consultar: entonces se asume que están todos)."""
    global _FILTERS
    if _FILTERS is None:
        try:
            out = subprocess.run([_bin("ffmpeg"), "-hide_banner", "-filters"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=20, **NO_WINDOW).stdout
            _FILTERS = parse_filters(out)
        except Exception:                                   # noqa: BLE001 - sin ffmpeg no hay nada que comprobar
            _FILTERS = set()
    return _FILTERS or None


def missing_filters(defn: EffectDef) -> List[str]:
    have = available_filters()
    if have is None:
        return []
    return [f for f in defn.needs if f not in have]


def usable(defn: EffectDef) -> bool:
    return not missing_filters(defn)


# --------------------------------------------------------------------------
# Construcción del grafo
# --------------------------------------------------------------------------

def _f(v: float, nd: int = 4) -> str:
    s = f"{float(v):.{nd}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def curve_str(points) -> str:
    return " ".join(f"{_f(x, 4)}/{_f(y, 4)}" for x, y in points)


def balance_curves(shadows, mids, highs, gain: float = 0.4) -> List[Item]:
    """Ajuste de color por rangos (sombras / medios / luces) con una curva por canal: levanta, gamma y ganancia."""
    chans = []
    for i, name in enumerate(("red", "green", "blue")):
        pts = []
        for x in (0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0):
            y = x + gain * (shadows[i] * (1 - x) ** 2 + mids[i] * 4 * x * (1 - x) + highs[i] * x * x)
            pts.append([x, min(max(y, 0.0), 1.0)])
        if any(abs(p[1] - p[0]) > 1e-4 for p in pts):
            chans.append(f"{name}='{curve_str(pts)}'")
    return ["curves=" + ":".join(chans)] if chans else []


def _hex(color: str) -> str:
    return "0x" + color.lstrip("#").upper()


def _rgb(color: str) -> Tuple[float, float, float]:
    c = color.lstrip("#")
    return int(c[0:2], 16) / 255.0, int(c[2:4], 16) / 255.0, int(c[4:6], 16) / 255.0


class _Namer:
    def __init__(self, prefix: str):
        self.prefix, self.n = prefix, 0

    def __call__(self, hint: str = "") -> str:
        self.n += 1
        return f"{self.prefix}{hint}{self.n}"


def _chain(items: List[Item], cur: str, namer: _Namer, parts: List[str]) -> str:
    """Añade a `parts` el grafo de `items` partiendo de la etiqueta `cur` y devuelve la etiqueta final."""
    seg: List[str] = []

    def flush() -> None:
        nonlocal cur, seg
        if seg:
            out = f"[{namer('s')}]"
            parts.append(f"{cur}{','.join(seg)}{out}")
            cur, seg = out, []

    for it in items:
        if isinstance(it, str):
            seg.append(it)
            continue
        flush()
        if isinstance(it, AlphaOp):
            out = f"[{namer('q')}]"
            body = ",".join(["alphaextract", *it.items])
            if it.show:
                parts.append(f"{cur}format=yuva420p,{body},format=yuva420p{out}")
            else:
                a, m = f"[{namer('a')}]", f"[{namer('k')}]"
                b = f"[{namer('b')}]"
                parts.append(f"{cur}format=yuva420p,split{a}{b}")
                parts.append(f"{a}{body}{m}")
                parts.append(f"{b}{m}alphamerge{out}")
            cur = out
            continue
        if isinstance(it, AlphaMul):
            out = f"[{namer('q')}]"
            a, x, g, g2, x2, gp, m = (f"[{namer(h)}]" for h in ("a", "x", "g", "g", "x", "g", "k"))
            if it.show:
                parts.append(f"{cur}format=yuva420p,alphaextract{x}")
            else:
                b = f"[{namer('b')}]"
                parts.append(f"{cur}format=yuva420p,split{a}{b}")
                parts.append(f"{a}alphaextract{x}")
            parts.append(f"{it.source}{g}")
            parts.append(f"{g}{x}scale2ref=flags=bilinear{g2}{x2}")
            parts.append(f"{g2}{','.join(['format=gray', *it.post])}{gp}")
            if it.show:
                parts.append(f"{x2}{gp}blend=all_mode=multiply:shortest=1,format=yuva420p{out}")
            else:
                parts.append(f"{x2}{gp}blend=all_mode=multiply:shortest=1{m}")
                parts.append(f"{b}{m}alphamerge{out}")
            cur = out
            continue
        a, b, bo, out = f"[{namer('a')}]", f"[{namer('b')}]", None, f"[{namer('m')}]"
        op = _f(min(max(it.opacity, 0.0), 1.0))
        if it.mode == "normal":
            parts.append(f"{cur}split{a}{b}")
            branch = _chain(it.items, b, namer, parts)
            parts.append(f"{a}{branch}blend=all_mode=normal:all_opacity={op}{out}")
        else:
            # Los modos (pantalla…) se calculan en RGB: en YUV mezclarían también los canales de color y teñirían la imagen.
            # El canal alfa del fondo se conserva tal cual.
            parts.append(f"{cur}format=gbrap,split{a}{b}")
            branch = _chain(it.items, b, namer, parts)
            parts.append(f"{a}{branch}blend=c0_mode={it.mode}:c1_mode={it.mode}:c2_mode={it.mode}:c0_opacity={op}:"
                         f"c1_opacity={op}:c2_opacity={op}:c3_mode=normal:c3_opacity=0,format=yuva420p{out}")
        cur = out
    flush()
    return cur


def _protect_alpha(items: List[Item], cur: str, namer: _Namer, parts: List[str]) -> str:
    """Aplica `items` a un fotograma con transparencia sin perder el canal alfa (se separa y se vuelve a pegar)."""
    a, b, m, out = f"[{namer('a')}]", f"[{namer('b')}]", f"[{namer('k')}]", f"[{namer('p')}]"
    parts.append(f"{cur}format=yuva420p,split{a}{b}")
    parts.append(f"{a}alphaextract{m}")
    body = _chain([ "format=yuv420p", *items], b, namer, parts)
    parts.append(f"{body}{m}alphamerge{out}")
    return out


def active_entries(clip) -> List[Tuple[dict, EffectDef]]:
    """Efectos del clip que se aplican en el render (encendidos y con los filtros disponibles), en orden."""
    out = []
    if not supports(getattr(clip, "kind", "")):
        return out
    media = media_of_clip(clip.kind)
    for e in getattr(clip, "effects", None) or []:
        defn = REGISTRY.get(e.get("type"))
        if defn is None or defn.media != media or not e.get("on", True):
            continue
        if missing_filters(defn):
            log.warning("Efecto «%s» omitido: faltan filtros %s", defn.label, missing_filters(defn))
            continue
        out.append((e, defn))
    return out


def has_video_effects(clip) -> bool:
    return clip.kind in PICTURE and bool(active_entries(clip))


def makes_alpha(clip) -> bool:
    return clip.kind in PICTURE and any(d.alpha for _, d in active_entries(clip))


def video_chain(clip, label_in: str, tag: str, ctx: Ctx) -> Tuple[List[str], str]:
    """Partes del filter_complex con los efectos de video del clip. Devuelve (partes, etiqueta de salida)."""
    entries = active_entries(clip)
    if not entries or clip.kind not in PICTURE:
        return [], label_in
    namer = _Namer(f"fx{tag}_")
    parts: List[str] = []
    cur = label_in
    alpha_live = False
    import dataclasses
    ctx = dataclasses.replace(ctx, src_in=float(getattr(clip, "src_in", 0.0) or 0.0),
                              speed=float(getattr(clip, "speed", 1.0) or 1.0))
    for entry, defn in entries:
        items = defn.build(resolved(entry), ctx)
        if not items:
            alpha_live = alpha_live or defn.alpha
            continue
        if alpha_live and not defn.alpha_safe:
            cur = _protect_alpha(items, cur, namer, parts)
        else:
            cur = _chain(items, cur, namer, parts)
        alpha_live = alpha_live or defn.alpha
    return parts, cur


def audio_filters(clip, ctx: Optional[Ctx] = None) -> List[str]:
    """Filtros de audio del clip, en orden (cadena lineal)."""
    if clip.kind not in SOUND:
        return []
    out: List[str] = []
    ctx = ctx or Ctx()
    for entry, defn in active_entries(clip):
        for it in defn.build(resolved(entry), ctx):
            if isinstance(it, str):
                out.append(it)
    return out


# --------------------------------------------------------------------------
# Efectos de VIDEO
# --------------------------------------------------------------------------

def _P(key, label, default, lo=0.0, hi=1.0, step=0.01, kind="float", unit="", choices=(), group="") -> Param:
    return Param(key, label, default, lo, hi, step, kind, unit, tuple(choices), group)


def _blur_sigma(v: float, c: Ctx) -> float:
    return v * c.scale


def _bc(p, c):
    if abs(p["brightness"]) < 1e-6 and abs(p["contrast"] - 1) < 1e-6:
        return []
    return [f"eq=brightness={_f(p['brightness'])}:contrast={_f(p['contrast'])}"]


def _hue_sat(p, c):
    if abs(p["hue"]) < 1e-6 and abs(p["saturation"] - 1) < 1e-6 and abs(p["lightness"]) < 1e-6:
        return []
    return [f"hue=h={_f(p['hue'])}:s={_f(p['saturation'])}:b={_f(p['lightness'] * 4)}"]


def _color_balance(p, c):
    return balance_curves((p["rs"], p["gs"], p["bs"]), (p["rm"], p["gm"], p["bm"]), (p["rh"], p["gh"], p["bh"]))


def _tint(p, c):
    r, g, b = _rgb(p["color"])
    cb = max(-1.0, min(1.0, 2 * (-0.168736 * r - 0.331264 * g + 0.5 * b)))
    cr = max(-1.0, min(1.0, 2 * (0.5 * r - 0.418688 * g - 0.081312 * b)))
    if p["amount"] <= 0:
        return []
    return [Blend("normal", p["amount"], [f"monochrome=cb={_f(cb)}:cr={_f(cr)}:size=1:high=0.4"])]


def _bw(p, c):
    return [f"hue=s={_f(1 - p['amount'])}"] if p["amount"] > 0 else []


def _invert(p, c):
    if p["amount"] <= 0:
        return []
    return ["negate"] if p["amount"] >= 0.999 else [Blend("normal", p["amount"], ["negate"])]


def _exposure(p, c):
    if abs(p["exposure"]) < 1e-6 and abs(p["offset"]) < 1e-6:
        return []
    return [f"exposure=exposure={_f(p['exposure'])}:black={_f(p['offset'])}"]


def _temperature(p, c):
    out: List[Item] = []
    if abs(p["temperature"]) > 1e-6:
        kelvin = 6500 - p["temperature"] * 35.0              # más alto = más cálido (menos kelvin)
        out.append(f"colortemperature=temperature={_f(kelvin, 0)}")
    if abs(p["tint"]) > 1e-6:
        out.append(f"colorchannelmixer=gg={_f(1 - 0.35 * p['tint'] / 100.0)}")
    return out


def _gblur(p, c):
    s = _blur_sigma(p["radius"], c)
    return [f"gblur=sigma={_f(s)}:steps=2"] if s > 0.05 else []


def _boxblur(p, c):
    r = int(round(p["radius"] * c.scale))
    return [f"boxblur=lr={r}:lp=2"] if r >= 1 else []


def _dblur(p, c):
    r = p["length"] * c.scale
    return [f"dblur=angle={_f(p['angle'])}:radius={_f(r)}"] if r >= 0.5 else []


def _sharpen(p, c):
    return [f"unsharp=lx=5:ly=5:la={_f(p['amount'])}:cx=5:cy=5:ca=0"] if p["amount"] > 0 else []


def _mosaic(p, c):
    s = max(2, int(round(p["size"] * c.scale)))
    return [f"pixelize=w={s}:h={s}"]


def _noise(p, c):
    return [f"noise=alls={_f(p['amount'])}:allf=t+u"] if p["amount"] > 0 else []


def _denoise(p, c):
    s = p["strength"]
    return [f"hqdn3d={_f(s)}:{_f(s * 0.75)}:{_f(s * 1.5)}:{_f(s * 1.1)}"] if s > 0 else []


def _edges(p, c):
    edge = f"edgedetect=mode=colormix:low={_f(p['threshold'] * 0.5)}:high={_f(p['threshold'])}"
    return [edge if p["amount"] >= 0.999 else Blend("normal", p["amount"], [edge])] if p["amount"] > 0 else []


def _flip_h(p, c):
    return ["hflip"]


def _flip_v(p, c):
    return ["vflip"]


def _crop(p, c):
    l, t, r, b = (p["left"] / 100.0, p["top"] / 100.0, p["right"] / 100.0, p["bottom"] / 100.0)
    out = []
    kw = "color=black@0:t=fill:replace=1"
    if l > 0:
        out.append(f"drawbox=x=0:y=0:w=iw*{_f(l)}:h=ih:{kw}")
    if r > 0:
        out.append(f"drawbox=x=iw*{_f(1 - r)}:y=0:w=iw*{_f(r)}+1:h=ih:{kw}")
    if t > 0:
        out.append(f"drawbox=x=0:y=0:w=iw:h=ih*{_f(t)}:{kw}")
    if b > 0:
        out.append(f"drawbox=x=0:y=ih*{_f(1 - b)}:w=iw:h=ih*{_f(b)}+1:{kw}")
    return out


def _lens(p, c):
    return [f"lenscorrection=k1={_f(p['k1'])}:k2={_f(p['k2'])}"] if abs(p["k1"]) + abs(p["k2"]) > 1e-6 else []


def _posterize(p, c):
    step = 256.0 / max(2, int(p["levels"]))
    e = f"trunc(val/{_f(step)})*{_f(step)}"
    return [f"lutrgb=r='{e}':g='{e}':b='{e}'"]


def _glow(p, c):
    if p["intensity"] <= 0 or p["radius"] <= 0:
        return []
    thr = p["threshold"]
    return [Blend("screen", p["intensity"],
                  [f"curves=all='0/0 {_f(thr)}/0 1/1'", f"gblur=sigma={_f(p['radius'] * c.scale)}:steps=2"])]


def _hue_of(color: str) -> float:
    r, g, b = _rgb(color)
    return colorsys.rgb_to_hsv(r, g, b)[0] * 360.0


def _chroma_key(p, c):
    col = _hex(p["color"])
    out: List[Item] = []
    hue = _hue_of(p["color"])
    name = "chromakey" if p["mode"] == "chroma" else "colorkey"
    out.append(f"{name}=color={col}:similarity={_f(p['similarity'], 3)}:blend={_f(p['blend'], 3)}")
    if p["despill"] > 0:                                   # DESPUÉS de la clave: si no, cambia el fondo y ya no coincide
        kind = "green" if 70 <= hue <= 170 else "blue" if 190 <= hue <= 280 else ""
        if kind:
            out.append(f"despill=type={kind}:mix={_f(p['despill'])}")
    refine = _matte_refine(p.get("choke", 0.0), p.get("soften", 0.0), False, c)
    if refine or p.get("view") == "matte":
        out.append(AlphaOp(refine, show=p.get("view") == "matte"))
    return out


def _matte_refine(expand: float, feather: float, invert: bool, c: Ctx) -> List[str]:
    """Ampliar (+) o contraer (−) el borde en píxeles del proyecto, suavizarlo e invertir la máscara."""
    out: List[str] = []
    px = int(round(abs(expand) * c.scale))
    if px:
        out += ["dilation" if expand > 0 else "erosion"] * min(px, 40)
    if feather > 0:
        out.append(f"gblur=sigma={_f(max(0.3, feather * c.scale / 2.0), 3)}")
    if invert:
        out.append("negate")
    return out


def _scratching_cat(p, c):
    """Máscara de Scratching Cat: el video en gris de la carpeta de trabajo, alineado con el tiempo del archivo."""
    import os
    path = p.get("matte") or ""
    if not path or not os.path.isfile(path):
        return []
    try:
        origin = float(p.get("origin") or 0.0)
    except ValueError:
        origin = 0.0
    speed = c.speed if c.speed > 0 else 1.0
    d = c.src_in - origin
    src = [f"movie=filename='{_fpath(path)}'", "format=gray", "setpts=PTS-STARTPTS"]
    if d > 1e-4:
        src += [f"trim=start={d:.4f}", "setpts=PTS-STARTPTS"]
    elif d < -1e-4:
        src.append(f"tpad=start_duration={-d:.4f}:start_mode=add:color=white")
    src += [f"setpts=PTS/{speed:.5f}", f"tpad=stop_mode=add:stop_duration={c.dur + 2:.3f}:color=white",
            f"fps={c.fps}", f"trim=duration={c.dur:.3f}", "setpts=PTS-STARTPTS"]
    post = _matte_refine(p["expand"], p["feather"], p["invert"], c)
    return [AlphaMul(",".join(src), post, show=p["view"] == "matte")]


def _luma_key(p, c):
    return [f"lumakey=threshold={_f(p['threshold'])}:tolerance={_f(p['tolerance'])}:softness={_f(p['softness'])}"]


def _reg_video() -> None:
    V = "video"
    register(EffectDef("brightness_contrast", "Brillo y contraste", "Corrección de color", V,
                       (_P("brightness", "Brillo", 0.0, -1, 1, 0.01), _P("contrast", "Contraste", 1.0, 0, 3, 0.01)),
                       _bc, needs=("eq",)))
    register(EffectDef("hue_saturation", "Tono y saturación", "Corrección de color", V,
                       (_P("hue", "Tono", 0.0, -180, 180, 1, unit="°"), _P("saturation", "Saturación", 1.0, 0, 3, 0.01),
                        _P("lightness", "Luminosidad", 0.0, -1, 1, 0.01)), _hue_sat, needs=("hue",)))
    register(EffectDef("color_balance", "Balance de color", "Corrección de color", V, tuple(
        _P(k, f"{rng} · {ch}", 0.0, -1, 1, 0.01)
        for rng, keys in (("Sombras", "rs gs bs"), ("Medios", "rm gm bm"), ("Luces", "rh gh bh"))
        for k, ch in zip(keys.split(), ("Rojo", "Verde", "Azul"))), _color_balance, needs=("curves",)))
    register(EffectDef("tint", "Tinte", "Corrección de color", V,
                       (_P("color", "Color", "#ffb060", kind="color"), _P("amount", "Cantidad", 1.0, 0, 1, 0.01)),
                       _tint, needs=("monochrome", "blend")))
    register(EffectDef("black_white", "Blanco y negro", "Corrección de color", V,
                       (_P("amount", "Cantidad", 1.0, 0, 1, 0.01),), _bw, needs=("hue",)))
    register(EffectDef("invert", "Invertir", "Corrección de color", V,
                       (_P("amount", "Cantidad", 1.0, 0, 1, 0.01),), _invert, needs=("negate",)))
    register(EffectDef("exposure", "Exposición", "Corrección de color", V,
                       (_P("exposure", "Exposición", 0.0, -3, 3, 0.01, unit=" EV"), _P("offset", "Desplazamiento", 0.0, -1, 1, 0.01)),
                       _exposure, needs=("exposure",)))
    register(EffectDef("color_temperature", "Temperatura de color", "Corrección de color", V,
                       (_P("temperature", "Temperatura", 0.0, -100, 100, 1), _P("tint", "Tinte", 0.0, -100, 100, 1)),
                       _temperature, needs=("colortemperature", "colorchannelmixer")))
    register(EffectDef("posterize", "Posterizar", "Estilizar", V,
                       (_P("levels", "Niveles", 6, 2, 32, 1, kind="int"),), _posterize, needs=("lutrgb",)))
    register(EffectDef("glow", "Resplandor", "Estilizar", V,
                       (_P("threshold", "Umbral", 0.55, 0, 0.95, 0.01), _P("radius", "Radio", 18.0, 0, 120, 0.5),
                        _P("intensity", "Intensidad", 0.6, 0, 1, 0.01)), _glow, needs=("gblur", "curves", "blend")))
    register(EffectDef("edges", "Detectar bordes", "Estilizar", V,
                       (_P("threshold", "Umbral", 0.2, 0.02, 1, 0.01), _P("amount", "Cantidad", 1.0, 0, 1, 0.01)),
                       _edges, alpha_safe=False, needs=("edgedetect",)))
    register(EffectDef("noise", "Ruido", "Estilizar", V,
                       (_P("amount", "Cantidad", 20.0, 0, 100, 1),), _noise, needs=("noise",)))
    register(EffectDef("mosaic", "Mosaico", "Estilizar", V,
                       (_P("size", "Tamaño del bloque", 24.0, 2, 300, 1, unit=" px"),), _mosaic, needs=("pixelize",)))
    register(EffectDef("gaussian_blur", "Desenfoque gaussiano", "Desenfoque y nitidez", V,
                       (_P("radius", "Radio", 8.0, 0, 100, 0.5),), _gblur, needs=("gblur",)))
    register(EffectDef("box_blur", "Desenfoque de caja", "Desenfoque y nitidez", V,
                       (_P("radius", "Radio", 6, 0, 60, 1, kind="int"),), _boxblur, needs=("boxblur",)))
    register(EffectDef("directional_blur", "Desenfoque direccional", "Desenfoque y nitidez", V,
                       (_P("angle", "Dirección", 0.0, 0, 360, 1, unit="°"), _P("length", "Longitud", 20.0, 0, 200, 1)),
                       _dblur, needs=("dblur",)))
    register(EffectDef("sharpen", "Enfocar", "Desenfoque y nitidez", V,
                       (_P("amount", "Cantidad", 1.0, 0, 5, 0.05),), _sharpen, needs=("unsharp",)))
    register(EffectDef("denoise", "Reducir ruido", "Desenfoque y nitidez", V,
                       (_P("strength", "Intensidad", 4.0, 0, 20, 0.1),), _denoise, alpha_safe=False, needs=("hqdn3d",)))
    register(EffectDef("flip_h", "Voltear horizontal", "Transformar", V, (), _flip_h, needs=("hflip",)))
    register(EffectDef("flip_v", "Voltear vertical", "Transformar", V, (), _flip_v, needs=("vflip",)))
    register(EffectDef("crop", "Recortar", "Transformar", V,
                       (_P("left", "Izquierda", 0.0, 0, 100, 0.5, unit=" %"), _P("top", "Arriba", 0.0, 0, 100, 0.5, unit=" %"),
                        _P("right", "Derecha", 0.0, 0, 100, 0.5, unit=" %"), _P("bottom", "Abajo", 0.0, 0, 100, 0.5, unit=" %")),
                       _crop, alpha=True, needs=("drawbox",),
                       description="Recorta los bordes: lo recortado deja ver las pistas de abajo."))
    register(EffectDef("lens_distortion", "Distorsión de lente", "Distorsión", V,
                       (_P("k1", "Curvatura", 0.0, -1, 1, 0.01), _P("k2", "Curvatura (borde)", 0.0, -1, 1, 0.01)),
                       _lens, needs=("lenscorrection",)))
    register(EffectDef("chroma_key", "Clave de croma", "Claves", V,
                       (_P("color", "Color a quitar", "#00ff00", kind="color"),
                        _P("mode", "Método", "chroma", kind="choice",
                           choices=(("chroma", "Croma (pantalla verde / azul)"), ("color", "Color exacto (RGB)"))),
                        _P("similarity", "Similitud", 0.12, 0.01, 1.0, 0.01),
                        _P("blend", "Suavizado de bordes", 0.08, 0.0, 1.0, 0.01),
                        _P("despill", "Quitar derrame de color", 0.0, 0.0, 1.0, 0.01),
                        _P("choke", "Ampliar / contraer borde", 0.0, -10, 10, 1, unit="px", group="Máscara"),
                        _P("soften", "Suavizar borde", 0.0, 0, 10, 0.5, unit="px", group="Máscara"),
                        _P("view", "Ver", "result", kind="choice", group="Máscara",
                           choices=(("result", "Resultado"), ("matte", "Máscara (blanco y negro)")))),
                       _chroma_key, alpha=True, needs=("chromakey", "colorkey", "despill"),
                       description="Hace transparente un color. Se puede añadir varias veces (una por color)."))
    register(EffectDef("luma_key", "Clave de luminancia", "Claves", V,
                       (_P("threshold", "Umbral", 0.0, 0, 1, 0.01), _P("tolerance", "Tolerancia", 0.1, 0, 1, 0.01),
                        _P("softness", "Suavidad", 0.0, 0, 1, 0.01)), _luma_key, alpha=True, needs=("lumakey",),
                       description="Quita las zonas más oscuras (umbral 0) o de una luminosidad concreta."))
    register(EffectDef("scratching_cat", "Scratching Cat", "Claves", V,
                       (_P("expand", "Ampliar / contraer", 0.0, -20, 20, 1, unit="px"),
                        _P("feather", "Suavizado", 2.0, 0, 30, 0.5, unit="px"),
                        _P("invert", "Invertir (quitar el sujeto)", False, kind="bool"),
                        _P("view", "Ver", "result", kind="choice",
                           choices=(("result", "Resultado"), ("matte", "Máscara (blanco y negro)"))),
                        _P("matte", "Máscara", "", kind="text"),
                        _P("origin", "Inicio de la máscara", "0", kind="text")),
                       _scratching_cat, alpha=True, unique=True, needs=("movie", "scale2ref", "alphamerge"),
                       description="Rotoscopia automática: pinta trazos sobre el sujeto en el monitor de Programa y "
                                   "el gato lo sigue fotograma a fotograma."))


# --------------------------------------------------------------------------
# Efectos de AUDIO
# --------------------------------------------------------------------------

def _lin(db: float) -> float:
    return 10 ** (db / 20.0)


def _eq3(p, c):
    out = []
    if abs(p["low_gain"]) > 0.05:
        out.append(f"bass=g={_f(p['low_gain'])}:f={_f(p['low_freq'], 0)}")
    if abs(p["mid_gain"]) > 0.05:
        out.append(f"equalizer=f={_f(p['mid_freq'], 0)}:t=q:w={_f(p['mid_q'])}:g={_f(p['mid_gain'])}")
    if abs(p["high_gain"]) > 0.05:
        out.append(f"treble=g={_f(p['high_gain'])}:f={_f(p['high_freq'], 0)}")
    return out


def _compressor(p, c):
    return [f"acompressor=threshold={_f(_lin(p['threshold']), 6)}:ratio={_f(p['ratio'])}:attack={_f(p['attack'], 1)}"
            f":release={_f(p['release'], 0)}:makeup={_f(_lin(p['makeup']), 4)}"]


def _limiter(p, c):
    return [f"alimiter=limit={_f(_lin(p['ceiling']), 5)}:attack=5:release=50:level=0"]


def _gate(p, c):
    return [f"agate=threshold={_f(_lin(p['threshold']), 6)}:ratio=6:attack={_f(p['attack'], 1)}:release={_f(p['release'], 0)}"]


def _afft(p, c):
    return [f"afftdn=nr={_f(p['reduction'], 1)}:nf={_f(p['floor'], 1)}"] if p["reduction"] > 0 else []


def _deesser(p, c):
    return [f"deesser=i={_f(p['intensity'])}:m=0.5:f=0.5"] if p["intensity"] > 0 else []


def _hp(p, c):
    return [f"highpass=f={_f(p['freq'], 0)}"]


def _lp(p, c):
    return [f"lowpass=f={_f(p['freq'], 0)}"]


def _echo(p, c):
    return [f"aecho=0.8:{_f(0.5 + 0.4 * p['mix'])}:{_f(p['delay'], 0)}:{_f(p['feedback'])}"]


def _reverb(p, c):
    room = p["room"]
    delays = "|".join(str(int(d * (0.5 + room))) for d in (23, 41, 67, 97, 131))
    decays = "|".join(_f(p["wet"] * d) for d in (0.55, 0.45, 0.35, 0.25, 0.18))
    return [f"aecho=0.85:0.8:{delays}:{decays}"]


def _chorus(p, c):
    k = p["depth"]
    return [f"chorus=0.5:0.9:50|60|40:{_f(0.4 * k + 0.1)}|{_f(0.32 * k + 0.1)}|{_f(0.3 * k + 0.1)}:0.25|0.4|0.3:2|2.3|1.3"]


def _flanger(p, c):
    return [f"flanger=delay={_f(p['delay'], 1)}:depth={_f(p['depth'], 1)}:speed={_f(p['speed'])}"]


def _phaser(p, c):
    return [f"aphaser=speed={_f(p['speed'])}:decay=0.5"]


def _tremolo(p, c):
    return [f"tremolo=f={_f(p['speed'])}:d={_f(p['depth'])}"]


def _vibrato(p, c):
    return [f"vibrato=f={_f(p['speed'])}:d={_f(p['depth'])}"]


def _dist(p, c):
    drive = p["drive"]
    return [f"volume={_f(_lin(drive), 4)}", "asoftclip=type=tanh", f"volume={_f(_lin(-drive * 0.6), 4)}"] if drive > 0 else []


def _pitch(p, c):
    return [f"rubberband=pitch={_f(2 ** (p['semitones'] / 12.0), 5)}"] if abs(p["semitones"]) > 0.01 else []


def _width(p, c):
    return [f"extrastereo=m={_f(p['width'])}"] if abs(p["width"] - 1) > 1e-3 else []


def _balance(p, c):
    return [f"stereotools=balance_out={_f(p['pan'])}"] if abs(p["pan"]) > 1e-3 else []


def _channels(p, c):
    mode = p["mode"]
    return {"stereo": [], "mono": ["pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1"],
            "swap": ["pan=stereo|c0=c1|c1=c0"], "left": ["pan=stereo|c0=c0|c1=c0"],
            "right": ["pan=stereo|c0=c1|c1=c1"], "invert": ["pan=stereo|c0=-1*c0|c1=-1*c1"]}[mode]


def _loudness(p, c):
    if p["method"] == "peak":
        return ["dynaudnorm=f=250:g=15:p=0.95"]
    return [f"loudnorm=I={_f(p['target'], 1)}:TP=-1.5:LRA=11"]


def _declick(p, c):
    return [f"adeclick=t={_f(p['threshold'], 1)}"]


def _hum(p, c):
    f0 = int(p["freq"])
    return [f"bandreject=f={f0 * k}:width_type=q:w=30" for k in (1, 2, 3)]


def _reg_audio() -> None:
    A = "audio"
    register(EffectDef("audio_eq3", "Ecualizador de 3 bandas", "Ecualización", A, (
        _P("low_gain", "Graves", 0.0, -20, 20, 0.1, unit=" dB"), _P("low_freq", "Frecuencia graves", 120.0, 30, 500, 1, unit=" Hz"),
        _P("mid_gain", "Medios", 0.0, -20, 20, 0.1, unit=" dB"), _P("mid_freq", "Frecuencia medios", 1000.0, 200, 6000, 10, unit=" Hz"),
        _P("mid_q", "Ancho de los medios (Q)", 1.0, 0.1, 10, 0.1),
        _P("high_gain", "Agudos", 0.0, -20, 20, 0.1, unit=" dB"), _P("high_freq", "Frecuencia agudos", 8000.0, 2000, 16000, 50, unit=" Hz"),
    ), _eq3, needs=("bass", "equalizer", "treble")))
    register(EffectDef("audio_highpass", "Filtro pasa altos", "Ecualización", A,
                       (_P("freq", "Frecuencia de corte", 80.0, 20, 2000, 1, unit=" Hz"),), _hp, needs=("highpass",)))
    register(EffectDef("audio_lowpass", "Filtro pasa bajos", "Ecualización", A,
                       (_P("freq", "Frecuencia de corte", 12000.0, 500, 20000, 10, unit=" Hz"),), _lp, needs=("lowpass",)))
    register(EffectDef("audio_hum", "Quitar zumbido", "Reducción de ruido", A,
                       (_P("freq", "Frecuencia de la red", "50", kind="choice", choices=(("50", "50 Hz"), ("60", "60 Hz"))),),
                       _hum, needs=("bandreject",)))
    register(EffectDef("audio_compressor", "Compresor", "Dinámica", A, (
        _P("threshold", "Umbral", -18.0, -60, 0, 0.5, unit=" dB"), _P("ratio", "Relación", 4.0, 1, 20, 0.1),
        _P("attack", "Ataque", 20.0, 0.1, 200, 0.5, unit=" ms"), _P("release", "Liberación", 250.0, 10, 2000, 5, unit=" ms"),
        _P("makeup", "Ganancia de compensación", 3.0, 0, 24, 0.1, unit=" dB")), _compressor, needs=("acompressor",)))
    register(EffectDef("audio_limiter", "Limitador", "Dinámica", A,
                       (_P("ceiling", "Techo", -1.0, -20, 0, 0.1, unit=" dB"),), _limiter, needs=("alimiter",)))
    register(EffectDef("audio_gate", "Puerta de ruido", "Dinámica", A, (
        _P("threshold", "Umbral", -45.0, -80, 0, 0.5, unit=" dB"), _P("attack", "Ataque", 10.0, 0.1, 200, 0.5, unit=" ms"),
        _P("release", "Liberación", 150.0, 10, 2000, 5, unit=" ms")), _gate, needs=("agate",)))
    register(EffectDef("audio_loudness", "Normalizar sonoridad", "Dinámica", A, (
        _P("method", "Método", "lufs", kind="choice", choices=(("lufs", "Sonoridad (LUFS)"), ("peak", "Dinámico"))),
        _P("target", "Objetivo", -16.0, -30, -5, 0.5, unit=" LUFS")), _loudness, needs=("loudnorm", "dynaudnorm")))
    register(EffectDef("audio_denoise", "Reducir ruido de fondo", "Reducción de ruido", A, (
        _P("reduction", "Reducción", 12.0, 0, 60, 0.5, unit=" dB"), _P("floor", "Nivel del ruido", -40.0, -80, -20, 0.5, unit=" dB")),
                       _afft, needs=("afftdn",)))
    register(EffectDef("audio_deesser", "De-esser", "Reducción de ruido", A,
                       (_P("intensity", "Intensidad", 0.5, 0, 1, 0.01),), _deesser, needs=("deesser",)))
    register(EffectDef("audio_declick", "Quitar chasquidos", "Reducción de ruido", A,
                       (_P("threshold", "Sensibilidad", 2.0, 1, 10, 0.1),), _declick, needs=("adeclick",)))
    register(EffectDef("audio_echo", "Eco", "Espacial", A, (
        _P("delay", "Retardo", 300.0, 20, 2000, 5, unit=" ms"), _P("feedback", "Repetición", 0.4, 0, 0.95, 0.01),
        _P("mix", "Mezcla", 0.5, 0, 1, 0.01)), _echo, needs=("aecho",)))
    register(EffectDef("audio_reverb", "Reverberación", "Espacial", A, (
        _P("room", "Tamaño de la sala", 0.6, 0, 1, 0.01), _P("wet", "Cantidad", 0.5, 0, 1, 0.01)), _reverb, needs=("aecho",)))
    register(EffectDef("audio_width", "Ancho estéreo", "Espacial", A,
                       (_P("width", "Ancho", 1.5, 0, 4, 0.05),), _width, needs=("extrastereo",)))
    register(EffectDef("audio_pan", "Panorama", "Espacial", A,
                       (_P("pan", "Izquierda ↔ derecha", 0.0, -1, 1, 0.01),), _balance, needs=("stereotools",)))
    register(EffectDef("audio_chorus", "Coro", "Modulación", A,
                       (_P("depth", "Profundidad", 0.6, 0, 1, 0.01),), _chorus, needs=("chorus",)))
    register(EffectDef("audio_flanger", "Flanger", "Modulación", A, (
        _P("delay", "Retardo", 5.0, 0, 30, 0.1, unit=" ms"), _P("depth", "Profundidad", 2.0, 0, 10, 0.1, unit=" ms"),
        _P("speed", "Velocidad", 0.5, 0.1, 10, 0.05, unit=" Hz")), _flanger, needs=("flanger",)))
    register(EffectDef("audio_phaser", "Phaser", "Modulación", A,
                       (_P("speed", "Velocidad", 0.5, 0.1, 2, 0.05, unit=" Hz"),), _phaser, needs=("aphaser",)))
    register(EffectDef("audio_tremolo", "Trémolo", "Modulación", A, (
        _P("speed", "Velocidad", 5.0, 0.1, 20, 0.1, unit=" Hz"), _P("depth", "Profundidad", 0.5, 0, 1, 0.01)),
                       _tremolo, needs=("tremolo",)))
    register(EffectDef("audio_vibrato", "Vibrato", "Modulación", A, (
        _P("speed", "Velocidad", 5.0, 0.1, 20, 0.1, unit=" Hz"), _P("depth", "Profundidad", 0.5, 0, 1, 0.01)),
                       _vibrato, needs=("vibrato",)))
    register(EffectDef("audio_distortion", "Distorsión", "Modulación", A,
                       (_P("drive", "Saturación", 12.0, 0, 36, 0.5, unit=" dB"),), _dist, needs=("asoftclip", "volume")))
    register(EffectDef("audio_pitch", "Cambio de tono", "Tono y canales", A,
                       (_P("semitones", "Semitonos", 0.0, -12, 12, 0.1),), _pitch, needs=("rubberband",)))
    register(EffectDef("audio_channels", "Canales", "Tono y canales", A, (
        _P("mode", "Modo", "mono", kind="choice", choices=(
            ("stereo", "Estéreo (sin cambios)"), ("mono", "Mono"), ("swap", "Intercambiar izquierda y derecha"),
            ("left", "Solo canal izquierdo"), ("right", "Solo canal derecho"), ("invert", "Invertir fase"))),),
                       _channels, needs=("pan",)))


_reg_video()
_reg_audio()

# Cat Color registra su propio efecto (módulo de color separado). Va al final: usa Param/EffectDef/Blend de arriba.
from . import catcolor  # noqa: E402,F401
