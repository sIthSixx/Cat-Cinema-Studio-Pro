"""Lógica sin Qt del panel Propiedades: reparto en secciones plegables.

Cada sección agrupa campos del Inspector (nombre, velocidad, texto…) y/o filas animables (posición, escala, opacidad, volumen…)
con keyframes. Aquí solo se decide qué sección existe para cada tipo de clip y cuáles están abiertas."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable, List, Tuple

from .sync_logic import inspector_fields

CLIP_FIELDS = ("name", "speed", "duration", "fade_in", "fade_out")
TEXT_FIELDS = ("text", "font", "style", "size", "color", "position", "box")
FIELD_GROUPS = {"style": ("bold", "italic")}       # una fila de Propiedades que cambia varias propiedades del clip


def _offered(field: str, allowed) -> bool:
    group = FIELD_GROUPS.get(field)
    return all(g in allowed for g in group) if group else field in allowed


def engine_fields(fields) -> set:
    """Las propiedades del clip que cambian estas filas (la fila «Estilo» = negrita + cursiva)."""
    out = set()
    for f in fields:
        out.update(FIELD_GROUPS.get(f, (f,)))
    return out
TRANSFORM_ROWS = ("pos", "anchor", "scale", "scale_w", "rotation", "opacity")      # orden: posición, anclaje, escala, rotación, opacidad
TEXT_TRANSFORM_ROWS = ("pos", "scale", "opacity")
AUDIO_ROWS = ("volume",)


@dataclass(frozen=True)
class PropsSection:
    key: str
    title: str
    fields: Tuple[str, ...] = ()
    rows: Tuple[str, ...] = ()


def props_sections(kind: str, uniform: bool = True, has_audio: bool = False) -> List[PropsSection]:
    """Secciones del clip, en el orden en que se muestran. `uniform`: escala uniforme (si no, aparece «Escala ancho»);
    `has_audio`: video con audio enlazado.

    Transformar va SIEMPRE primero en lo que se ve (video, imagen, texto): es lo primero que se busca. En un audio, lo
    primero es su sección Audio. Los datos del clip (nombre, velocidad, fundidos) van al final."""
    allowed = set(inspector_fields(kind))
    out: List[PropsSection] = []
    if kind in ("video", "image", "nest", "adjust"):
        rows = TRANSFORM_ROWS if not uniform else tuple(r for r in TRANSFORM_ROWS if r != "scale_w")
        out.append(PropsSection("transform", "Transformar", rows=rows))
    elif kind == "text":                           # posición, escala y opacidad con keyframes (animar, seguir un objeto)
        out.append(PropsSection("transform", "Transformar", rows=TEXT_TRANSFORM_ROWS))
    text = tuple(f for f in TEXT_FIELDS if _offered(f, allowed))
    if text:
        out.append(PropsSection("text", "Texto", fields=text))
    if kind in ("audio", "nest_audio") or (kind in ("video", "nest") and has_audio):
        out.append(PropsSection("audio", "Audio", rows=AUDIO_ROWS))
    clip = tuple(f for f in CLIP_FIELDS if f in allowed)
    if clip:
        out.append(PropsSection("clip", "Clip", fields=clip))
    return out


CODEC_NAMES = {"h264": "H.264", "hevc": "H.265", "av1": "AV1", "vp9": "VP9", "vp8": "VP8", "prores": "ProRes",
               "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2", "dnxhd": "DNxHD", "mjpeg": "MJPEG",
               "aac": "AAC", "mp3": "MP3", "opus": "Opus", "vorbis": "Vorbis", "flac": "FLAC", "alac": "ALAC",
               "ac3": "AC-3", "eac3": "E-AC-3", "pcm_s16le": "PCM 16 bits", "pcm_s24le": "PCM 24 bits",
               "pcm_s32le": "PCM 32 bits", "pcm_f32le": "PCM 32 bits flotante", "pcm_s16be": "PCM 16 bits"}
VIDEO_CONTAINERS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".ts", ".wmv", ".flv", ".3gp")


def _codec(name: str) -> str:
    return CODEC_NAMES.get(name, name.upper()) if name else ""


def _channels(n: int) -> str:
    return {0: "", 1: "Mono", 2: "Estéreo", 6: "5.1", 8: "7.1"}.get(n, f"{n} canales")


def describe_media(kind: str, path: str, info=None) -> str:
    """Qué es el medio, en una línea: «Video MP4 · H.264 · 1920×1080 · 30 fps», «Audio WAV · 48 kHz · Estéreo»,
    «Imagen PNG · 320×180». El audio que viene de un video se nombra por su códec («Audio AAC»), no por el .mp4."""
    ext = os.path.splitext(path or "")[1].lower()
    fmt = ext[1:].upper() if ext else ""
    if kind == "text":
        return "Texto"
    if kind == "adjust":
        return "Capa de ajuste · sus efectos y su color afectan a todo lo de abajo"
    if kind == "nest":
        return "Secuencia anidada · doble clic en la línea de tiempo para abrirla"
    if kind == "nest_audio":
        return "Audio de una secuencia anidada"
    parts: List[str] = []
    if kind == "video":
        parts.append(f"Video {fmt}".strip())
        if info is not None:
            if getattr(info, "vcodec", ""):
                parts.append(_codec(info.vcodec))
            if info.width and info.height:
                parts.append(f"{info.width}×{info.height}")
            if info.fps:
                parts.append(f"{info.fps:.3g} fps")
    elif kind == "image":
        parts.append(f"Imagen {fmt}".strip())
        if info is not None and info.width and info.height:
            parts.append(f"{info.width}×{info.height}")
    elif kind == "audio":
        codec = _codec(getattr(info, "acodec", "")) if info is not None else ""
        from_video = ext in VIDEO_CONTAINERS
        parts.append(f"Audio {codec or fmt}".strip() if from_video else f"Audio {fmt}".strip())
        if info is not None:
            if not from_video and codec and codec != fmt:
                parts.append(codec)
            rate = getattr(info, "sample_rate", 0)
            if rate:
                parts.append(f"{rate / 1000:g} kHz")
            ch = _channels(getattr(info, "channels", 0))
            if ch:
                parts.append(ch)
    else:
        parts.append(kind)
    return " · ".join(p for p in parts if p)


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
