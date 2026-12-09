"""
Vista previa renderizada (SIN Qt): para ver los efectos y las transiciones EN MOVIMIENTO sin exportar.

Se renderiza la secuencia (o el rango marcado con I/O) a baja resolución con el mismo motor de la exportación y el monitor de
Programa la reproduce mientras el proyecto no cambie. Cualquier edición la invalida (hay que volver a renderizarla).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from pyedit import effects
from pyedit.project import EPS, Project, RenderCancelled, render_project

PREVIEW_HEIGHT = 480


def signature(project: Project, in_out: Optional[Tuple[float, float]] = None) -> str:
    """Huella de TODO lo que cambia la imagen (el audio no cuenta: el monitor sigue usando los clips de audio)."""
    data = project.to_dict()
    tracks = [{k: v for k, v in t.items() if k != "height_scale"} for t in data["tracks"]]   # el alto en la línea de tiempo es vista
    visual = {"w": data["width"], "h": data["height"], "fps": data["fps"], "tracks": tracks,
              "clips": [c for c in data["clips"] if c["kind"] in ("video", "image", "text")], "range": list(in_out or [])}
    return hashlib.sha1(json.dumps(visual, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


@dataclass
class Preview:
    path: str
    start: float
    end: float
    sig: str

    def covers(self, t: float) -> bool:
        return self.start - EPS <= t < self.end - EPS


def has_anything_to_preview(project: Project) -> bool:
    """Solo vale la pena renderizar si hay efectos, transiciones o movimiento que el reproductor en vivo no muestra."""
    from pyedit import motion
    for c in project.clips:
        if c.kind in ("video", "image") and (effects.has_video_effects(c) or c.trans_in or c.trans_out
                                              or not motion.is_default_motion(c) or c.opacity < 0.999):
            return True
    return False


def render_preview(project: Project, folder: str, in_out: Optional[Tuple[float, float]] = None,
                   on_progress: Optional[Callable[[float], None]] = None,
                   should_cancel: Optional[Callable[[], bool]] = None) -> Preview:
    """Renderiza la vista previa y devuelve sus datos. Lanza EditorError / RenderCancelled."""
    start, end = in_out if in_out else (0.0, project.duration)
    end = min(end, project.duration)
    sig = signature(project, in_out)
    os.makedirs(folder, exist_ok=True)
    for name in os.listdir(folder):                              # solo se guarda una vista previa a la vez
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            shutil.rmtree(os.path.join(folder, name), ignore_errors=True)
    out = os.path.join(folder, f"preview_{sig}.mp4")
    scale = min(1.0, PREVIEW_HEIGHT / max(project.height, 1))
    render_project(project, out, on_progress=on_progress, should_cancel=should_cancel,
                   in_out=(start, end) if in_out else None, scale=scale, preset="ultrafast", crf=23)
    return Preview(out, start, end, sig)
