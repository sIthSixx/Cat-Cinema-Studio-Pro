"""Qué color lleva cada clip en la línea de tiempo (SIN Qt).

Video: color de video. Audio suelto: rojo. Audio que viene de un video (par enlazado, p. ej. un MP4): variación sutil.
WAV, MP3 y otros audios: variaciones discretas del rojo. Imágenes: azul con matiz magenta. Texto: su propio color.
Los colores concretos salen de la paleta del tema (theme.timeline_palette); aquí solo se elige la clave.
"""
from __future__ import annotations

import os
from typing import Optional

from pyedit.kinds import ADJUST, NEST, NEST_AUDIO
from pyedit.project import Project, TClip

# extensión de audio → clave de la paleta
_AUDIO_BY_EXT = {
    ".wav": "audio_wav", ".mp3": "audio_mp3",
    ".flac": "audio_other", ".aac": "audio_other", ".m4a": "audio_other", ".ogg": "audio_other", ".wma": "audio_other",
}


def audio_key(path: str) -> str:
    """Clave de color de un archivo de audio suelto según su extensión (rojo con variaciones discretas)."""
    return _AUDIO_BY_EXT.get(os.path.splitext(path or "")[1].lower(), "audio")


def color_key(clip: TClip, project: Optional[Project] = None) -> str:
    if clip.kind == "text":
        return "textclip"
    if clip.kind in (NEST, NEST_AUDIO, ADJUST):              # secuencia anidada (índigo) y capa de ajuste (gris)
        return clip.kind
    if clip.kind != "audio":
        return clip.kind if clip.kind in ("video", "image") else "video"
    if clip.link and project is not None and any(
            c is not clip and c.link == clip.link and c.kind in ("video", "image") for c in project.clips):
        return "audio_linked"                                    # el audio de un video: se distingue del audio suelto
    return audio_key(clip.path)


# Colores de las etiquetas (clip.label y marcadores): los mismos en todos los temas, legibles sobre fondo oscuro.
LABEL_COLORS = {"rojo": "#ef4444", "naranja": "#f97316", "amarillo": "#facc15", "verde": "#22c55e",
                "cian": "#22d3ee", "violeta": "#a855f7", "rosa": "#ec4899"}


def label_color(key: str, theme: str = "") -> str:
    return LABEL_COLORS.get(key, LABEL_COLORS["verde"])
