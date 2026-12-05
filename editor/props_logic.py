"""Lógica sin Qt del panel Propiedades: reparto en secciones plegables (a la manera del panel de propiedades de FilmCraft).

Cada sección agrupa campos del Inspector (nombre, velocidad, texto…) y/o filas animables (posición, escala, opacidad, volumen…)
con keyframes. Aquí solo se decide qué sección existe para cada tipo de clip y cuáles están abiertas."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Tuple

from .sync_logic import inspector_fields

CLIP_FIELDS = ("name", "speed", "duration", "fade_in", "fade_out")
TEXT_FIELDS = ("text", "size", "color", "position", "box")
TRANSFORM_ROWS = ("pos", "anchor", "scale", "scale_w", "rotation", "opacity")      # orden de FilmCraft: posición, anclaje, escala, rotación, opacidad
AUDIO_ROWS = ("volume",)


@dataclass(frozen=True)
class PropsSection:
    key: str
    title: str
    fields: Tuple[str, ...] = ()
    rows: Tuple[str, ...] = ()


def props_sections(kind: str, uniform: bool = True, has_audio: bool = False) -> List[PropsSection]:
    """Secciones del clip, en orden. `uniform`: escala uniforme (si no, aparece «Escala ancho»); `has_audio`: video con audio enlazado."""
    allowed = set(inspector_fields(kind))
    out: List[PropsSection] = []
    clip = tuple(f for f in CLIP_FIELDS if f in allowed)
    if clip:
        out.append(PropsSection("clip", "Clip", fields=clip))
    text = tuple(f for f in TEXT_FIELDS if f in allowed)
    if text:
        out.append(PropsSection("text", "Texto", fields=text))
    if kind in ("video", "image"):
        rows = TRANSFORM_ROWS if not uniform else tuple(r for r in TRANSFORM_ROWS if r != "scale_w")
        out.append(PropsSection("transform", "Transformar", rows=rows))
    if kind == "audio" or (kind == "video" and has_audio):
        out.append(PropsSection("audio", "Audio", rows=AUDIO_ROWS))
    return out


class SectionMemory:
    """Qué secciones están plegadas (se guarda en los ajustes y es común a todos los clips)."""

    def __init__(self, collapsed: Iterable[str] = ()):
        self._collapsed = {str(k) for k in collapsed}

    def is_open(self, key: str) -> bool:
        return key not in self._collapsed

    def set_open(self, key: str, on: bool) -> bool:
        """True si cambió."""
        before = key in self._collapsed
        if on:
            self._collapsed.discard(key)
        else:
            self._collapsed.add(key)
        return before != (key in self._collapsed)

    def to_list(self) -> List[str]:
        return sorted(self._collapsed)
