"""
pyedit.easycut - EasyCut: montaje automático (SIN Qt).

La misma lógica de EasyCut (del mismo autor), ahora nativa:

  1. Ordena los clips por fecha de grabación (metadato creation_time; si no hay, la fecha del archivo) o por nombre.
  2. Quita silencios y tiempos muertos: FFmpeg silencedetect con umbral en dB y duración mínima; se conserva lo que
     queda entre silencios con un margen de 0.12 s y se descartan los trozos de menos de 0.6 s.
  3. Coloca los trozos uno detrás de otro (ver `Controller.build_montage`), con zoom alternado 100 % / 115 % o un
     empuje lento, y disolvencias cortas entre cortes.

`plan` es puro (sin tocar el proyecto): sirve también para «Solo analizar».
"""
from __future__ import annotations

import datetime
import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

from .core import NO_WINDOW, EditorError, _bin
from .project import DEFAULT_IMAGE_DURATION, is_image

PAD = 0.12                       # margen que se deja antes y después de la voz
MIN_KEEP = 0.6                   # trozos más cortos no merecen un corte
DEFAULT_DB = -35.0
DEFAULT_MIN_SILENCE = 0.6
ZOOM_ALT = 1.15                  # zoom alternado: un clip al 100 %, el siguiente al 115 %
ZOOM_PUSH = 1.10                 # empuje lento: de 100 % a 110 % (o al revés) a lo largo del clip
Progress = Callable[[int, int, str], bool]


@dataclass
class Media:
    path: str
    duration: float = 0.0
    created: float = 0.0                         # segundos desde 1970 (0 = desconocida)
    has_audio: bool = False
    silences: List[Tuple[float, float]] = field(default_factory=list)
    segments: List[Tuple[float, float]] = field(default_factory=list)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def kept(self) -> float:
        return sum(b - a for a, b in self.segments)


_DUR = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_CREATED = re.compile(r"creation_time\s*:\s*(\S+)")
_AUDIO = re.compile(r"Stream #\d+:\d+.*Audio:")
_SIL = re.compile(r"silence_(start|end):\s*(-?[\d.]+(?:e-?\d+)?)")


def parse_duration(txt: str) -> float:
    m = _DUR.search(txt)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


def parse_created(txt: str) -> float:
    m = _CREATED.search(txt)
    if not m:
        return 0.0
    raw = m.group(1).replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return 0.0


def parse_silences(txt: str, duration: float) -> List[Tuple[float, float]]:
    """Tramos de silencio [(inicio, fin)] de la salida de silencedetect (uno abierto al final llega hasta el final)."""
    out: List[List[float]] = []
    cur: Optional[List[float]] = None
    for kind, value in _SIL.findall(txt):
        v = float(value)
        if kind == "start":
            cur = [max(0.0, v), duration]
            out.append(cur)
        elif cur is not None:
            cur[1] = v
            cur = None
    return [(a, b) for a, b in out]


def keep_segments(silences: Sequence[Tuple[float, float]], duration: float, pad: float = PAD,
                  min_keep: float = MIN_KEEP) -> List[Tuple[float, float]]:
    """Lo que se conserva: lo que hay entre silencios, con margen, unido si se toca y sin trozos demasiado cortos."""
    segs: List[List[float]] = []
    cur = 0.0
    for a, b in silences:
        if a > cur:
            segs.append([cur, a])
        cur = max(cur, b)
    if cur < duration:
        segs.append([cur, duration])
    segs = [[max(0.0, a - pad), min(duration, b + pad)] for a, b in segs]
    merged: List[List[float]] = []
    for a, b in segs:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(round(a, 3), round(b, 3)) for a, b in merged if b - a >= min_keep]


def sort_media(items: List[Media], mode: str = "date") -> List[Media]:
    if mode == "name":
        return sorted(items, key=lambda m: m.name.lower())
    return sorted(items, key=lambda m: (m.created, m.name.lower()))


def analyze(path: str, silence: bool = True, db: float = DEFAULT_DB,
            min_silence: float = DEFAULT_MIN_SILENCE) -> Media:
    """Duración, fecha de grabación, si tiene audio y (si se pide) sus silencios. Una sola pasada de FFmpeg."""
    if is_image(path):                                   # una foto: entra entera con la duración de siempre
        try:
            created = os.path.getmtime(path)
        except OSError:
            created = 0.0
        return Media(path=path, duration=DEFAULT_IMAGE_DURATION, created=created,
                     segments=[(0.0, DEFAULT_IMAGE_DURATION)])
    cmd =[_bin("ffmpeg"), "-hide_banner", "-nostdin", "-i", path]
    if silence:
        cmd += ["-vn", "-af", f"silencedetect=noise={db:g}dB:d={min_silence:g}", "-f", "null", "-"]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **NO_WINDOW)
    txt = res.stderr
    m = Media(path=path, duration=parse_duration(txt), created=parse_created(txt), has_audio=bool(_AUDIO.search(txt)))
    if m.duration <= 0:
        raise EditorError(f"No pude leer «{m.name}».")
    if not m.created:
        try:
            m.created = os.path.getmtime(path)
        except OSError:
            pass
    if silence and m.has_audio:
        m.silences = parse_silences(txt, m.duration)
        m.segments = keep_segments(m.silences, m.duration)
    else:
        m.segments = [(0.0, round(m.duration, 3))]
    return m


def plan(paths: Sequence[str], order: str = "date", silence: bool = True, db: float = DEFAULT_DB,
         min_silence: float = DEFAULT_MIN_SILENCE, progress: Optional[Progress] = None) -> List[Media]:
    """Analiza y ordena. Devuelve los medios con sus trozos a conservar (sin tocar el proyecto)."""
    out: List[Media] = []
    for k, p in enumerate(paths):
        if progress and not progress(k, len(paths), os.path.basename(p)):
            raise EditorError("Cancelado.")
        out.append(analyze(p, silence, db, min_silence))
    if progress:
        progress(len(paths), len(paths), "")
    return sort_media(out, order)


def summary(items: Sequence[Media]) -> str:
    """Resumen legible de lo que haría el montaje («Solo analizar»)."""
    total = sum(m.duration for m in items)
    kept = sum(m.kept for m in items)
    cuts = sum(len(m.segments) for m in items)
    lines = [f"{len(items)} clips · {cuts} cortes · quedan {kept:.1f} s de {total:.1f} s "
             f"(se quitan {max(0.0, total - kept):.1f} s de silencios)"]
    for m in items:
        lines.append(f"  {m.name}: {len(m.segments)} trozo(s), {m.kept:.1f} de {m.duration:.1f} s"
                     + ("" if m.has_audio else " (sin audio: entero)"))
    return "\n".join(lines)
