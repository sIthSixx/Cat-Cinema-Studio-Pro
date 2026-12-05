"""
Qué debe verse y oírse en el monitor en un instante t (SIN Qt).

El motor de reproducción (Qt) solo consulta `frame_at` cada pocos milisegundos y
ajusta sus reproductores a lo que devuelve.

Nota: el audio de un video viene de su clip de audio enlazado (pistas A), así que el
reproductor de video del monitor va siempre en silencio.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from pyedit import motion
from pyedit.project import EPS, Project, TClip


@dataclass
class AudioCue:
    clip_id: str
    path: str
    position: float        # segundo dentro del archivo fuente
    gain: float            # volumen del clip por el fundido, 0..4
    speed: float


@dataclass
class FrameState:
    t: float
    visual: Optional[TClip] = None       # clip de video/imagen que se muestra (el de arriba)
    visual_position: float = 0.0         # segundo dentro del archivo fuente
    texts: List[TClip] = field(default_factory=list)
    audio: List[AudioCue] = field(default_factory=list)


def source_position(c: TClip, t: float) -> float:
    return c.src_in + max(0.0, t - c.start) * c.speed


def fade_gain(c: TClip, t: float) -> float:
    g = 1.0
    local = t - c.start
    remaining = c.end - t
    if c.fade_in > EPS and local < c.fade_in:
        g *= max(0.0, local / c.fade_in)
    if c.fade_out > EPS and remaining < c.fade_out:
        g *= max(0.0, remaining / c.fade_out)
    return g


def frame_at(project: Project, t: float) -> FrameState:
    st = FrameState(t)
    st.visual = project.top_visual_at(t)
    if st.visual is not None:
        st.visual_position = source_position(st.visual, t)
    st.texts = project.texts_at(t)
    for c in project.clips:
        if c.kind != "audio" or not project.track_active(c.track):
            continue
        if c.start - EPS <= t < c.end - EPS:
            vol = motion.value_at(c, "volume", t - c.start)          # con keyframes de volumen sigue la curva
            if vol > 0:
                st.audio.append(AudioCue(c.id, c.path, source_position(c, t),
                                         vol * fade_gain(c, t), c.speed))
    return st
