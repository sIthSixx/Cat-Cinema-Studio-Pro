"""
pyedit.transitions - transiciones de video entre clips (SIN Qt). Se dibujan con el MISMO grafo de FFmpeg que la exportación.

Una transición vive en el clip que ENTRA (`trans_in`) o, si el clip es el último de su tramo, en el que SALE (`trans_out`):
  * Entre dos clips pegados de la misma pista (un corte): el clip de entrada empieza medio tiempo antes del corte y el de salida
    se alarga medio tiempo después. Como las capas ya vienen procesadas (efectos, movimiento…), los márgenes se obtienen
    congelando el último fotograma del que sale y el primero del que entra.
  * Sin vecino pegado: el clip aparece (o desaparece) sobre lo que haya debajo.
Tipos: disolvencia cruzada, fundido a negro, barridos (4 direcciones) y deslizamientos (4 direcciones).
"""
from __future__ import annotations

import math

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

DEFAULT_DURATION = 1.0
MIN_DURATION, MAX_DURATION = 0.1, 10.0
ADJ_EPS = 0.04                                   # dos clips están «pegados» si el hueco es menor que un fotograma

TRANSITIONS: List[Tuple[str, str, str]] = [
    ("dissolve", "Disolvencia cruzada", "Un clip se funde con el otro (congela los bordes si no hay margen)"),
    ("dip", "Fundido a negro", "El clip que sale se apaga y el que entra aparece desde la imagen de abajo"),
    ("wipe_lr", "Barrido ➜ (de izquierda a derecha)", "El clip nuevo se descubre desde la izquierda"),
    ("wipe_rl", "Barrido ⬅ (de derecha a izquierda)", "El clip nuevo se descubre desde la derecha"),
    ("wipe_tb", "Barrido ⬇ (de arriba abajo)", "El clip nuevo se descubre desde arriba"),
    ("wipe_bt", "Barrido ⬆ (de abajo arriba)", "El clip nuevo se descubre desde abajo"),
    ("slide_lr", "Deslizar ➜ (entra por la izquierda)", "El clip nuevo entra deslizándose por la izquierda"),
    ("slide_rl", "Deslizar ⬅ (entra por la derecha)", "El clip nuevo entra deslizándose por la derecha"),
    ("slide_tb", "Deslizar ⬇ (entra por arriba)", "El clip nuevo entra deslizándose por arriba"),
    ("slide_bt", "Deslizar ⬆ (entra por abajo)", "El clip nuevo entra deslizándose por abajo"),
]
TYPES = {k for k, _l, _t in TRANSITIONS}
LABELS = {k: l for k, l, _t in TRANSITIONS}


def label(type_: str) -> str:
    return LABELS.get(type_, type_)


def clean(entry: Optional[dict]) -> dict:
    """{} si no es una transición válida; si lo es, {"type","dur"} con la duración acotada."""
    if not isinstance(entry, dict) or entry.get("type") not in TYPES:
        return {}
    try:
        dur = float(entry.get("dur", DEFAULT_DURATION))
    except (TypeError, ValueError):
        dur = DEFAULT_DURATION
    return {"type": entry["type"], "dur": round(min(max(dur, MIN_DURATION), MAX_DURATION), 3)}


@dataclass
class Plan:
    pre: float = 0.0                              # segundos que el clip empieza ANTES de su inicio (margen congelado)
    post: float = 0.0                             # segundos que se alarga DESPUÉS de su final (último fotograma congelado)
    tin: Optional[Tuple[str, float]] = None       # (tipo, duración) de la entrada
    tout: Optional[Tuple[str, float]] = None      # (tipo, duración) de la salida

    @property
    def active(self) -> bool:
        return bool(self.pre or self.post or self.tin or self.tout)


def _visual(c) -> bool:
    return c.kind in ("video", "image", "nest") and c.enabled


def previous_adjacent(clips: Iterable, clip) -> Optional[object]:
    best = None
    for o in clips:
        if o is clip or o.track != clip.track or not _visual(o) or o.duration <= 0:
            continue
        if abs(o.end - clip.start) <= ADJ_EPS and (best is None or o.start > best.start):
            best = o
    return best


def next_adjacent(clips: Iterable, clip) -> Optional[object]:
    best = None
    for o in clips:
        if o is clip or o.track != clip.track or not _visual(o) or o.duration <= 0:
            continue
        if abs(o.start - clip.end) <= ADJ_EPS and (best is None or o.start < best.start):
            best = o
    return best


def plan(clips: List) -> Dict[str, Plan]:
    """Plan de transiciones de los clips visibles (solo contiene los clips afectados)."""
    out: Dict[str, Plan] = {}

    def get(c) -> Plan:
        return out.setdefault(c.id, Plan())

    for c in clips:
        if not _visual(c) or c.duration <= 0:
            continue
        tin = clean(getattr(c, "trans_in", None))
        if tin:
            prev = previous_adjacent(clips, c)
            if prev is not None:
                h = min(tin["dur"] / 2.0, c.duration, prev.duration)
                if tin["type"] == "dip":                       # sin solapamiento: sale y entra
                    get(prev).tout = ("dissolve", h)
                    get(c).tin = ("dissolve", h)
                else:
                    get(c).pre = h
                    get(c).tin = (tin["type"], 2 * h)
                    get(prev).post = max(get(prev).post, h)
            else:
                get(c).tin = (tin["type"], min(tin["dur"], c.duration))
        tout = clean(getattr(c, "trans_out", None))
        if tout and next_adjacent(clips, c) is None:
            p = get(c)
            if p.tout is None:
                p.tout = (tout["type"], min(tout["dur"], c.duration))
    return {k: v for k, v in out.items() if v.active}


def windows(clips: List) -> List[Tuple[float, float]]:
    """Tramos de la secuencia (inicio, fin) que ocupa cada transición, con la misma cuenta que plan()."""
    out: List[Tuple[float, float]] = []
    for c in clips:
        if not _visual(c) or c.duration <= 0:
            continue
        tin = clean(getattr(c, "trans_in", None))
        if tin:
            prev = previous_adjacent(clips, c)
            if prev is not None:                           # centrada en el corte (también el fundido a negro)
                h = min(tin["dur"] / 2.0, c.duration, prev.duration)
                out.append((c.start - h, c.start + h))
            else:
                out.append((c.start, c.start + min(tin["dur"], c.duration)))
        tout = clean(getattr(c, "trans_out", None))
        if tout and next_adjacent(clips, c) is None:
            out.append((c.end - min(tout["dur"], c.duration), c.end))
    return out


def safe_range(clips: List, a: float, b: float, fps: float) -> Tuple[float, float]:
    """Amplía el tramo [a, b] en fotogramas enteros hasta que ningún borde caiga dentro de una transición.
    Cortar la secuencia dentro de una transición la acorta o la quita, y ese tramo ya no se vería como el
    render completo (visor en pausa, reproducción por trozos, exportar entre entrada y salida)."""
    wins = windows(clips)
    if not wins:
        return a, b
    step = 1.0 / max(fps, 1.0)
    eps = 1e-6

    def outward(t: float, side: int) -> float:
        for _ in range(4 * len(wins) + 4):                  # transiciones encadenadas: hasta que no quede ninguna
            hit = next(((s, e) for s, e in wins if s + eps < t < e - eps), None)
            if hit is None:
                break
            edge = hit[0] if side < 0 else hit[1]
            t += side * math.ceil(abs(t - edge) * max(fps, 1.0) - eps) * step
        return t

    a2, b2 = outward(a, -1), outward(b, 1)
    if a2 < 0.0:                                            # nunca antes del inicio, sin perder la rejilla de a
        a2 = a - math.floor(a * max(fps, 1.0) + eps) * step
    return a2, b2


# --------------------------------------------------------------------------
# Grafo de FFmpeg
# --------------------------------------------------------------------------

def _factor(kind: str, direction: str, p: str, q: str, entering: bool) -> Optional[str]:
    """Expresión (0..1) de la máscara de alfa para ese tipo; None = sin máscara (deslizar)."""
    if kind == "slide":
        return None
    if kind == "wipe":
        axis = "X/W" if direction in ("lr", "rl") else "Y/H"
        fwd = direction in ("lr", "tb")
        if entering:
            return f"lt({axis},{p})" if fwd else f"gte({axis},1-{p})"
        return f"gte({axis},{q})" if fwd else f"lte({axis},1-{q})"
    return f"(1-{q})" if not entering else p                    # disolvencia


def _kind(type_: str) -> Tuple[str, str]:
    if type_ in ("dissolve", "dip"):
        return "dissolve", ""
    k, _, d = type_.partition("_")
    return k, d


def layer_parts(c, pl: Plan, cv: str, tag: str, W: int, H: int, fps: str) -> Tuple[List[str], str, str, str, float, float]:
    """Procesa la capa terminada `cv` (tiempo absoluto) del clip `c`.
    Devuelve (partes, etiqueta final, desplazamiento x, desplazamiento y, inicio de la ventana, fin de la ventana)."""
    dur = c.duration
    s0 = c.start - pl.pre
    length = pl.pre + dur + pl.post
    chain = [f"{cv}format=yuva420p", "setpts=PTS-STARTPTS"]
    if pl.pre > 0:
        chain.append(f"tpad=start_mode=clone:start_duration={pl.pre:.3f}")
    if pl.post > 0:
        chain.append(f"tpad=stop_mode=clone:stop_duration={pl.post:.3f}")
    parts: List[str] = []
    mask_terms: List[str] = []
    offx: List[str] = []
    offy: List[str] = []
    if pl.tin:
        kind, d = _kind(pl.tin[0])
        dd = max(pl.tin[1], 0.05)
        f = _factor(kind, d, f"min(T/{dd:.3f},1)", "0", True)
        if f:
            mask_terms.append(f)
        else:
            pe = f"min(max((t-{s0:.3f})/{dd:.3f},0),1)"
            sign = {"lr": "-", "rl": "", "tb": "-", "bt": ""}[d]
            (offx if d in ("lr", "rl") else offy).append(f"{sign}{W if d in ('lr', 'rl') else H}*(1-{pe})")
    if pl.tout:
        kind, d = _kind(pl.tout[0])
        dd = max(pl.tout[1], 0.05)
        t_out = length - dd
        f = _factor(kind, d, "0", f"min(max((T-{t_out:.3f})/{dd:.3f},0),1)", False)
        if f:
            mask_terms.append(f)
        else:
            qe = f"min(max((t-{s0 + t_out:.3f})/{dd:.3f},0),1)"
            sign = {"lr": "", "rl": "-", "tb": "", "bt": "-"}[d]
            (offx if d in ("lr", "rl") else offy).append(f"{sign}{W if d in ('lr', 'rl') else H}*{qe}")
    if mask_terms:
        expr = "*".join(mask_terms)
        parts.append(",".join(chain) + f",split[sa{tag}][sb{tag}]")
        parts.append(f"[sa{tag}]alphaextract[ax{tag}]")
        parts.append(f"color=c=white:s=128x72:r={fps}:d={length + 0.5:.3f},format=gray,"
                     f"geq=lum='255*({expr})'[mk{tag}]")
        parts.append(f"[mk{tag}][ax{tag}]scale2ref=flags=bilinear[ms{tag}][ar{tag}]")      # la máscara toma el tamaño de la capa
        parts.append(f"[ar{tag}][ms{tag}]blend=all_mode=multiply:shortest=1[am{tag}]")
        parts.append(f"[sb{tag}][am{tag}]alphamerge,setpts=PTS+{s0:.3f}/TB[tr{tag}]")
    else:
        chain.append(f"setpts=PTS+{s0:.3f}/TB")
        parts.append(",".join(chain) + f"[tr{tag}]")
    return parts, f"[tr{tag}]", "+".join(offx), "+".join(offy), s0, c.end + pl.post
