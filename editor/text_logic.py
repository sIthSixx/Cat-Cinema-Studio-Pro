"""Panel Texto (SIN Qt): los clips de texto de la secuencia como lista de subtítulos, y cómo se editan."""
from __future__ import annotations

from typing import List, Tuple

from pyedit import srt
from pyedit.project import Project

Cue = Tuple[str, float, float, str]          # (id del clip, inicio, fin, texto)


def cues(project: Project) -> List[Cue]:
    """Todos los clips de texto, por orden de aparición."""
    rows = [(c.id, c.start, c.end, c.text or "") for c in project.clips if c.kind == "text"]
    return sorted(rows, key=lambda r: (r[1], r[2]))


def to_srt(project: Project) -> str:
    return srt.to_srt([(s, e, t) for _, s, e, t in cues(project)])


def clock(seconds: float) -> str:
    """Tiempo corto para la tabla: M:SS.mmm."""
    ms = int(round(max(0.0, seconds) * 1000))
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{m}:{s:02d}.{ms:03d}"


def summary(project: Project) -> str:
    n = len(cues(project))
    return "Sin textos en la secuencia." if not n else f"{n} texto{'s' if n != 1 else ''} en la secuencia."
