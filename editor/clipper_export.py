"""
editor.clipper_export - Cat Clipper, segunda parte: edita y exporta cada momento elegido (sin Qt).

Cada clip se monta en un proyecto propio (no toca el de la persona), con las mismas piezas del editor:

* **Jump cuts:** quita las pausas dentro del momento (como EasyCut) y alterna el zoom 100 % / 115 % en cada corte.
* **Short 9:16:** secuencia 1080x1920 y el video llenando el cuadro (centrado). Horizontal: el tamaño del directo.
* **Subtítulos con Cat AI** (opcional) con la animación pop de EasyCap en los shorts.
* Exporta a MP4 (H.264 + AAC) con el motor de render del editor.
"""
from __future__ import annotations

import os
import subprocess
from typing import Callable, List, Optional, Sequence, Tuple

from pyedit import EditorError, clipper, easycut
from pyedit.core import NO_WINDOW, _bin

from .command_api import CommandAPI
from .controller import Controller

JUMP_DB = -35.0
JUMP_MIN_SILENCE = 0.5
QUALITY = ("draft", "normal", "high")


def inner_segments(path: str, a: float, b: float, db: float = JUMP_DB,
                   min_silence: float = JUMP_MIN_SILENCE) -> List[Tuple[float, float]]:
    """Lo que se conserva del tramo a..b del archivo al quitar las pausas (tiempos del archivo)."""
    cmd = [_bin("ffmpeg"), "-hide_banner", "-nostdin", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", path, "-vn",
           "-af", f"silencedetect=noise={db:g}dB:d={min_silence:g}", "-f", "null", "-"]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **NO_WINDOW)
    dur = b - a
    keep = easycut.keep_segments(easycut.parse_silences(res.stderr, dur), dur)
    segs = [(round(a + x, 3), round(a + y, 3)) for x, y in keep]
    return segs or [(a, b)]


def edit(source: str, start: float, end: float, fmt: str = "short", jumpcuts: bool = True,
         subtitles: bool = False, language: str = "auto", follow: bool = True) -> Tuple[Controller, dict]:
    """Un proyecto nuevo con el momento ya editado. Devuelve (controlador, resumen)."""
    from pyedit import motion
    c = Controller()
    c.auto_sequence = True
    segs = inner_segments(source, start, end) if jumpcuts else [(start, end)]
    media = easycut.Media(path=source, duration=end - start, has_audio=True, segments=segs)
    visual = c.build_montage([media], zoom="none", transition=0.0)
    api = CommandAPI(c)
    if fmt == "short":
        api.call("make_vertical", {"fill": True})
    if jumpcuts and len(visual) > 1:
        for k, cid in enumerate(visual):
            if k % 2 == 1:
                clip = c.project.clip(cid)
                motion._set_base(clip, "scale", motion.base_value(clip, "scale") * easycut.ZOOM_ALT)
    info = {"cuts": len(segs) - 1, "duration": round(sum(y - x for x, y in segs), 2), "subtitles": 0,
            "reframed": 0}
    if follow and fmt == "short":
        from pyedit import reframe
        if reframe.available():                         # el short sigue a las personas en vez de cortar al centro
            from .command_api import run_reframe
            info["reframed"] = run_reframe(api, visual)["reframed"]
    if subtitles:
        from pyedit import transcribe
        if transcribe.available():
            info["subtitles"] = api.call("auto_subtitles", {"language": language, "pop": fmt == "short"})["subtitles"]
    return c, info


def export(source: str, highlights: Sequence[clipper.Highlight], folder: str, formats: Sequence[str] = ("short",),
           jumpcuts: bool = True, subtitles: bool = False, language: str = "auto", quality: str = "high",
           progress: Optional[Callable[[float, str], bool]] = None, follow: bool = True) -> List[dict]:
    """Edita y exporta cada momento en cada formato. Devuelve [{path, format, start, end, cuts, subtitles}]."""
    os.makedirs(folder, exist_ok=True)
    jobs = [(k, h, f) for k, h in enumerate(highlights, 1) for f in formats]
    done: List[dict] = []
    for n, (k, h, fmt) in enumerate(jobs):
        if progress and progress(n / max(1, len(jobs)), f"Clip {k} ({'short' if fmt == 'short' else 'horizontal'})…") \
                is False:
            raise EditorError("Cancelado.")
        c, info = edit(source, h.start, h.end, fmt, jumpcuts, subtitles, language, follow)
        out = os.path.join(folder, clipper.clip_name(source, k, h, fmt))
        CommandAPI(c).call("render", {"path": out, "quality": quality if quality in QUALITY else "high"})
        done.append({"path": out, "format": fmt, "start": h.start, "end": h.end, **info})
    if progress:
        progress(1.0, "Listo")
    return done
