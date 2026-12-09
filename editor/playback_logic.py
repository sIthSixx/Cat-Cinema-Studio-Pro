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
from pyedit.kinds import NEST_AUDIO
from pyedit.project import EPS, MAX_NEST_DEPTH, Project, TClip


@dataclass
class AudioCue:
    clip_id: str
    path: str
    position: float        # segundo dentro del archivo fuente
    gain: float            # volumen del clip por el fundido, 0..4
    speed: float
    key: str = ""          # un reproductor por clave: la pista ("3") o, dentro de un anidado, el camino ("5/1")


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
    _audio_cues(project, t, "", 1.0, 1.0, 0, st.audio)
    return st


_SEQ_CACHE: dict = {}      # id de la secuencia anidada -> (sus datos, el Project hecho con ellos)


def _nested(project: Project, seq_id: str) -> Optional[Project]:
    """La secuencia anidada como Project, sin rehacerla en cada fotograma mientras no cambie."""
    data = project.sequences.get(seq_id)
    if not isinstance(data, dict):
        return None
    hit = _SEQ_CACHE.get(seq_id)
    if hit is not None and hit[0] is data and hit[1].sequences is project.sequences:
        return hit[1]
    child = project.sequence(seq_id)
    _SEQ_CACHE[seq_id] = (data, child)
    return child


def _audio_cues(project: Project, t: float, key: str, gain: float, speed: float, depth: int,
                out: List[AudioCue]) -> None:
    """Lo que suena en t. El audio de un clip anidado se abre en los clips de dentro (con su volumen, fundidos
    y velocidad encima), así se oye igual que al exportar."""
    for c in project.clips:
        if c.kind not in ("audio", NEST_AUDIO) or not project.track_active(c.track):
            continue
        if not c.start - EPS <= t < c.end - EPS:
            continue
        vol = motion.value_at(c, "volume", t - c.start)          # con keyframes de volumen sigue la curva
        if vol <= 0:
            continue
        g = gain * vol * fade_gain(c, t)
        k = f"{key}{c.track}"
        if c.kind == "audio":
            out.append(AudioCue(c.id, c.path, source_position(c, t), g, c.speed * speed, k))
        elif depth < MAX_NEST_DEPTH:
            child = _nested(project, c.nest)
            if child is not None:
                _audio_cues(child, source_position(c, t), k + "/", g, c.speed * speed, depth + 1, out)
