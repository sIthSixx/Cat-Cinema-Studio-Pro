"""
pyedit.subtitler - de lo que se dijo (frases con tiempos) a subtítulos legibles (SIN Qt).

Reglas de un buen subtítulo:
  * Normal: hasta 42 caracteres por línea y 2 líneas. Corto (para videos verticales): una línea de unas pocas
    palabras, que cambia más a menudo.
  * Se corta en la puntuación siempre que se puede y nunca a mitad de palabra; si una frase no cabe, se parte en
    trozos parecidos (no uno largo y uno de dos palabras).
  * Cada trozo dura lo que tarda en decirse (reparto por letras dentro de la frase) y el corte se mueve a la pausa
    real de la voz más cercana, si la hay.
  * Duración mínima para poder leerlo, sin pisar al siguiente.
"""
from __future__ import annotations

import math
import re
from typing import List, Optional, Sequence, Tuple

Cue = Tuple[float, float, str]

STYLES = {
    #          caracteres por línea, líneas, duración máxima, duración mínima
    "normal": (42, 2, 6.0, 0.9),
    "corto": (20, 1, 2.6, 0.5),
}
SNAP = 0.45                      # cuánto puede moverse un corte para caer en una pausa de la voz
_PUNCT = re.compile(r"(?<=[.,;:!?…])\s+")


def _phrases(text: str) -> List[str]:
    return [p for p in _PUNCT.split(text.strip()) if p]


# Palabras con las que no debe terminar una línea (artículos, preposiciones…) y con las que conviene empezarla
_WEAK_END = set("""el la los las un una unos unas lo al del de en a con por para sin sobre entre hacia hasta desde
y o u e ni que mi tu su mis tus sus nuestro nuestra este esta ese esa muy más no se me te le les nos
the a an of in on at to for from with by and or but my your his her its our their this that very not""".split())
_GOOD_START = set("""cuando pero porque que y o aunque mientras como si donde quien cual luego entonces pues
when but because and or although while as if where who which then so""".split())


def _break_cost(words: Sequence[str], i: int) -> float:
    """Lo que cuesta cortar entre words[i-1] y words[i] (más bajo = mejor sitio)."""
    prev, nxt = words[i - 1], words[i]
    cost = 0.0
    if prev[-1] in ".?!…":
        cost -= 30
    elif prev[-1] in ",;:":
        cost -= 18
    if prev.lower().strip("¿¡\"'") in _WEAK_END:
        cost += 25
    if nxt.lower().strip("¿¡\"'") in _GOOD_START:
        cost -= 8
    if prev[:1].isupper() and nxt[:1].isupper() or (prev[:1].isupper() and nxt[:1].isdigit()):
        cost += 30                                     # nombres propios juntos: «Final Fantasy 7»
    return cost


def _best_split(words: Sequence[str], parts: int, limit: int) -> Optional[Tuple[float, List[List[str]]]]:
    """Corta en `parts` trozos de como mucho `limit` letras, con largos parecidos y cortes en buenos sitios."""
    n = len(words)
    if parts > n:
        return None
    ideal = (sum(len(w) for w in words) + n - 1) / parts
    size = lambda a, b: sum(len(w) for w in words[a:b]) + (b - a - 1)          # noqa: E731
    inf = float("inf")
    best = [[inf] * (n + 1) for _ in range(parts + 1)]
    back = [[0] * (n + 1) for _ in range(parts + 1)]
    best[0][0] = 0.0
    for k in range(1, parts + 1):
        for b in range(k, n + 1):
            for a in range(k - 1, b):
                if best[k - 1][a] == inf:
                    continue
                L = size(a, b)
                if L > limit:
                    continue
                c = best[k - 1][a] + ((L - ideal) / max(6.0, ideal * 0.35)) ** 2 * 6
                if b < n:
                    c += _break_cost(words, b)
                if c < best[k][b]:
                    best[k][b], back[k][b] = c, a
    if best[parts][n] == inf:
        return None
    out, b = [], n
    for k in range(parts, 0, -1):
        a = back[k][b]
        out.append(list(words[a:b]))
        b = a
    return best[parts][n], out[::-1]


def pieces(text: str, limit: int) -> List[str]:
    """Trozos de como mucho `limit` caracteres, cortando primero en la puntuación."""
    out: List[str] = []
    for phrase in _phrases(text):
        if len(phrase) > limit:
            words = phrase.split()
            n = math.ceil(len(phrase) / limit)
            found = None
            while found is None and n <= len(words):
                found = _best_split(words, n, limit)
                n += 1
            for more in (n, n + 1):                    # un trozo más si así se evita un mal corte
                extra = _best_split(words, more, limit) if found and more <= len(words) else None
                if extra and extra[0] + 20 * (more - n + 1) < found[0]:
                    found = extra
            out.extend(" ".join(p) for p in (found[1] if found else [[w] for w in words]))
        elif out and len(out[-1]) + 1 + len(phrase) <= limit and not out[-1].endswith((".", "?", "!", "…")):
            out[-1] = out[-1] + " " + phrase                   # frases cortas seguidas van juntas
        else:
            out.append(phrase)
    return out


def wrap(text: str, width: int, lines: int) -> str:
    """Reparte el texto en líneas equilibradas y cortadas en buen sitio."""
    if len(text) <= width or lines < 2:
        return text
    found = _best_split(text.split(), 2, width)
    return "\n".join(" ".join(p) for p in found[1]) if found else text


def _pauses(speech: Sequence[Tuple[float, float]]) -> List[float]:
    """Centros de los silencios entre tramos con voz."""
    return [(speech[i][1] + speech[i + 1][0]) / 2 for i in range(len(speech) - 1)]


def _snap(t: float, pauses: Sequence[float], lo: float, hi: float) -> float:
    near = [p for p in pauses if abs(p - t) <= SNAP and lo < p < hi]
    return min(near, key=lambda p: abs(p - t)) if near else t


def build(segments, speech: Sequence[Tuple[float, float]] = (), style: str = "normal",
          offset: float = 0.0) -> List[Cue]:
    """[(inicio, fin, texto)] listos para la línea de tiempo. `segments`: objetos con start, end y text."""
    width, lines, max_dur, min_dur = STYLES.get(style, STYLES["normal"])
    limit = width * lines
    pauses = _pauses(list(speech))
    cues: List[List] = []
    for seg in segments:
        text = " ".join(seg.text.split())
        if not any(ch.isalnum() for ch in text):      # «.», «...», «♪»: lo que oye en música o silencio, no se lee
            continue
        dur = max(0.01, seg.end - seg.start)
        chunks = pieces(text, limit)
        need = math.ceil(dur / max_dur)                # una frase lenta tampoco se queda demasiado en pantalla
        if len(chunks) < need and len(text.split()) >= need:
            chunks = pieces(text, max(10, math.ceil(len(text) / need) + 4))
        letters = sum(len(c) for c in chunks)
        t = seg.start
        for k, c in enumerate(chunks):
            end = seg.end if k == len(chunks) - 1 else t + dur * len(c) / letters
            if k < len(chunks) - 1:
                end = _snap(end, pauses, t + 0.2, seg.end - 0.2)
            cues.append([t, end, c])
            t = end
    # duración mínima sin pisar al siguiente
    for i, c in enumerate(cues):
        nxt = cues[i + 1][0] if i + 1 < len(cues) else math.inf
        if c[1] - c[0] < min_dur:
            c[1] = min(c[0] + min_dur, nxt)
        c[1] = min(c[1], nxt)
    return [(round(a + offset, 3), round(b + offset, 3), wrap(txt, width, lines))
            for a, b, txt in cues if b - a > 0.05]
