"""
Lógica (SIN Qt) de los paneles nativos: Proyecto (contenedores), Efectos, Marcadores, Historial e Información.
Los paneles de Qt (editor/panels.py) solo dibujan lo que calculan estas funciones.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional, Tuple

from pyedit import catcolor, effects
from pyedit.project import CLIP_LABELS, Project, TClip

from .timeline_logic import fmt_tc

# --------------------------------------------------------------------------
# Proyecto (contenedores)
# --------------------------------------------------------------------------


@dataclass
class ProjectView:
    bins: List[dict]
    media: List[str]
    crumbs: List[Tuple[str, str]]          # (id del contenedor o "", nombre) desde «Proyecto» hasta el actual


def project_view(project: Project, bin_id: str = "", needle: str = "") -> ProjectView:
    """Contenido de un contenedor. Con texto de búsqueda se mira en TODO el proyecto."""
    needle = needle.strip().lower()
    if needle:
        bins = [b for b in project.bins if needle in b["name"].lower()]
        media = [p for p in project.media if needle in os.path.basename(p).lower()]
    else:
        bins = project.bins_in(bin_id)
        media = project.media_in(bin_id)
    crumbs = [("", "Proyecto")] + [(b["id"], b["name"]) for b in project.bin_ancestors(bin_id)] if bin_id else [("", "Proyecto")]
    return ProjectView(bins, media, crumbs)


def bin_label(project: Project, bin_id: str) -> str:
    b = project.bin_by_id(bin_id)
    return b["name"] if b else "Proyecto"


def count_text(view: ProjectView) -> str:
    n = len(view.bins) + len(view.media)
    return f"{n} elemento" + ("" if n == 1 else "s")


# --------------------------------------------------------------------------
# Efectos
# --------------------------------------------------------------------------

@dataclass
class FxNode:
    label: str
    kind: str                       # "group" | "effect" | "look" | "transition" | "preset"
    key: str = ""                   # tipo de efecto / nombre del look / id de transición / id de preset
    media: str = ""
    children: Optional[List["FxNode"]] = None
    tip: str = ""


def effects_tree(needle: str = "", transitions: Optional[List[Tuple[str, str, str]]] = None,
                 user_presets: Optional[List[dict]] = None) -> List[FxNode]:
    """Árbol del panel Efectos: Ajustes preestablecidos, Efectos de audio, Efectos de video, Transiciones de video."""
    needle = needle.strip().lower()

    def keep(label: str) -> bool:
        return not needle or needle in label.lower()

    def group(label: str, kids: List[FxNode]) -> Optional[FxNode]:
        return FxNode(label, "group", children=kids) if kids else None

    roots: List[Optional[FxNode]] = []
    presets: List[FxNode] = [FxNode(n, "look", n, "video", tip="Look de Cat Color: se aplica al clip y se puede retocar")
                             for n in catcolor.LOOK_NAMES if keep(n)]
    saved = [FxNode(p["name"], "preset", p["name"], p.get("media", "video"), tip="Ajuste guardado por ti")
             for p in (user_presets or []) if keep(p["name"])]
    roots.append(group("Ajustes preestablecidos", [g for g in (group("Looks de Cat Color", presets),
                                                                group("Mis ajustes", saved)) if g]))
    for media, title in (("audio", "Efectos de audio"), ("video", "Efectos de video")):
        cats = []
        for cat, defs in effects.categories(media):
            kids = [FxNode(d.label, "effect", d.type, media, tip=d.description) for d in defs if keep(d.label) and effects.usable(d)]
            cats.append(group(cat, kids))
        roots.append(group(title, [c for c in cats if c]))
    trans = [FxNode(label, "transition", key, "video", tip=tip) for key, label, tip in (transitions or []) if keep(label)]
    roots.append(group("Transiciones de video", trans))
    return [r for r in roots if r]


def flatten(nodes: List[FxNode]) -> List[FxNode]:
    out: List[FxNode] = []
    for n in nodes:
        out.append(n)
        if n.children:
            out += flatten(n.children)
    return out


# --------------------------------------------------------------------------
# Marcadores
# --------------------------------------------------------------------------

@dataclass
class MarkerRow:
    t: float
    name: str
    color: str
    comment: str
    dur: float
    time_text: str
    dur_text: str
    kind: str = "comment"


def marker_rows(project: Project) -> List[MarkerRow]:
    return [MarkerRow(m["t"], m.get("name", ""), m.get("color", "verde"), m.get("comment", ""), m.get("dur", 0.0),
                      fmt_tc(m["t"], project.fps), fmt_tc(m.get("dur", 0.0), project.fps), m.get("kind", "comment"))
            for m in project.markers]


def marker_label(color: str) -> str:
    return CLIP_LABELS.get(color, "Verde")


# --------------------------------------------------------------------------
# Historial
# --------------------------------------------------------------------------

def history_rows(done: List[str], current: str, undone: List[str]) -> List[Tuple[str, str]]:
    """Filas (texto, estado) con estado «hecho» | «actual» | «deshecho»; la primera fila es el estado inicial."""
    rows: List[Tuple[str, str]] = [("Estado inicial", "hecho" if done else "actual")]
    for i, label in enumerate(done):
        rows.append((label, "actual" if i == len(done) - 1 else "hecho"))
    for label in undone:
        rows.append((label, "deshecho"))
    return rows


# --------------------------------------------------------------------------
# Información
# --------------------------------------------------------------------------

def _tc(project: Project, t: float) -> str:
    return fmt_tc(max(t, 0.0), project.fps)


def clip_info(project: Project, clip: TClip) -> List[Tuple[str, str]]:
    kinds = {"video": "Video", "audio": "Audio", "image": "Imagen", "text": "Texto"}
    rows = [("Nombre", clip.name or os.path.basename(clip.path) or "Texto"), ("Tipo", kinds.get(clip.kind, clip.kind)),
            ("Pista", project.tracks[clip.track].name if 0 <= clip.track < len(project.tracks) else "?"),
            ("Inicio", _tc(project, clip.start)), ("Fin", _tc(project, clip.end)), ("Duración", _tc(project, clip.duration))]
    if clip.kind in ("video", "audio"):
        rows += [("Velocidad", f"{clip.speed * 100:g} %"), ("Entrada del medio", _tc(project, clip.src_in)),
                 ("Salida del medio", _tc(project, clip.src_out))]
    if clip.path:
        rows.append(("Archivo", clip.path))
    fx = [effects.get(e["type"]).label for e in clip.effects if effects.get(e.get("type"))]
    if fx:
        rows.append(("Efectos", ", ".join(fx)))
    if clip.label:
        rows.append(("Etiqueta", CLIP_LABELS.get(clip.label, clip.label)))
    if not clip.enabled:
        rows.append(("Estado", "Desactivado"))
    return rows


from .props_logic import _channels, _codec  # noqa: E402


def media_info(project: Project, path: str, info) -> List[Tuple[str, str]]:
    rows = [("Nombre", os.path.basename(path)), ("Archivo", path)]
    if info is not None:
        kinds = []
        if info.has_video:
            kinds.append("video")
        if info.has_audio:
            kinds.append("audio")
        rows.append(("Contiene", " + ".join(kinds) or "—"))
        rows.append(("Formato", os.path.splitext(path)[1][1:].upper() or "—"))
        if info.has_video:
            rows += [("Resolución", f"{info.width}×{info.height}"), ("Fotogramas", f"{info.fps:g} fps")]
            if getattr(info, "vcodec", ""):
                rows.append(("Video", _codec(info.vcodec)))
        if info.has_audio and getattr(info, "acodec", ""):
            extra = [x for x in (f"{info.sample_rate / 1000:g} kHz" if info.sample_rate else "",
                                 _channels(info.channels)) if x]
            rows.append(("Audio", " · ".join([_codec(info.acodec)] + extra)))
        rows.append(("Duración", _tc(project, info.duration)))
    try:
        rows.append(("Tamaño", f"{os.path.getsize(path) / 1_048_576:.1f} MB"))
    except OSError:
        rows.append(("Estado", "No encontrado"))
    return rows


def sequence_info(project: Project, playhead: float) -> List[Tuple[str, str]]:
    return [("Secuencia", project.name), ("Resolución", f"{project.width}×{project.height}"),
            ("Fotogramas", f"{project.fps:g} fps"), ("Duración", _tc(project, project.duration)),
            ("Cabezal", _tc(project, playhead)), ("Clips", str(len(project.clips))),
            ("Pistas", f"{len(project.track_indices('video'))} de video, {len(project.track_indices('audio'))} de audio"),
            ("Marcadores", str(len(project.markers)))]
