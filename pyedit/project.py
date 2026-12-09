"""
pyedit.project - modelo multipista, operaciones de edición y render.

Esta capa NO usa Qt: se puede usar y probar sin interfaz gráfica.

Conceptos
---------
Project   la secuencia: resolución, fps, pistas y clips.
Track     una pista (video o audio). Orden en la lista: V1, V2, V3, A1, A2, A3.
          En video, un índice mayor se dibuja ENCIMA de uno menor.
TClip     un clip colocado en la línea de tiempo en un instante exacto.
          kind = "video" | "audio" | "image" | "text"
          Un video con audio se inserta como DOS clips enlazados (mismo `link`):
          uno en una pista de video y otro en una de audio.

Las operaciones (insert_media, move, trim, split, delete, set_props) modifican el
proyecto en el sitio. El deshacer se resuelve afuera con instantáneas (to_dict).
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import subprocess
import tempfile
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field, fields
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import easycap, effects, fonts, formats, layer, motion, transitions
from .hardware import CPU_ENCODERS, video_codec_args
from .core import (EditorError, MediaInfo, NO_WINDOW, _POS, _PROGRESS_KEYS, _atempo_chain,
                   _bin, _fpath, _fps_expr, default_font)
from .kinds import ADJUST, FILE_BASED, NEST, NEST_AUDIO, NESTED, SOUND, TIMED

__all__ = [
    "Track", "TClip", "Project", "RenderCancelled", "render_project",
    "build_render_command", "new_id", "is_image", "is_audio_file",
    "DEFAULT_IMAGE_DURATION", "DEFAULT_TEXT_DURATION",
]

EPS = 1e-6
DEFAULT_IMAGE_DURATION = 5.0
DEFAULT_TEXT_DURATION = 3.0
MAX_TRACKS_PER_KIND = 16
TRACK_SCALE_RANGE = (0.25, 8.0)   # alto propio de una pista respecto al estándar (la línea de tiempo lo acota en px)
# Etiquetas de color de los clips: clave → nombre visible. Los colores los pone el tema de la interfaz.
CLIP_LABELS = {"rojo": "Rojo", "naranja": "Naranja", "amarillo": "Amarillo", "verde": "Verde",
               "cian": "Cian", "violeta": "Violeta", "rosa": "Rosa"}
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
AUDIO_EXTS = (".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma", ".m4a")


class RenderCancelled(EditorError):
    """El usuario canceló la exportación."""


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def is_image(path: str) -> bool:
    return str(path).lower().endswith(IMAGE_EXTS)


def is_audio_file(path: str) -> bool:
    return str(path).lower().endswith(AUDIO_EXTS)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


# --------------------------------------------------------------------------
# Modelo
# --------------------------------------------------------------------------

@dataclass
class Track:
    name: str
    kind: str                    # "video" | "audio"
    enabled: bool = True         # False: video oculto / audio silenciado
    locked: bool = False         # True: no se puede editar
    solo: bool = False           # True: solo suenan / se ven las pistas «solo» de su tipo
    volume: float = 1.0          # fader de la pista en el Mezclador de pistas de audio (1 = 0 dB)
    pan: float = 0.0             # panorama de la pista: −1 izquierda … 1 derecha
    sync_lock: bool = True       # bloqueo de sincronía: sigue a las pistas que se abren o se cierran (insertar, extraer, borrar con ripple)
    target: bool = True          # pista de destino: levantar y extraer actúan sobre las pistas de destino (y las de sincronía)
    height_scale: float = 1.0    # alto en la línea de tiempo respecto al estándar (1 = el estándar): se cambia arrastrando
                                 # el borde de abajo de su cabecera; los botones de altura mueven el estándar y esto lo sigue


@dataclass
class TClip:
    id: str
    kind: str                    # "video" | "audio" | "image" | "text" | "adjust" | "nest" | "nest_audio" (ver pyedit.kinds)
    track: int                   # índice dentro de Project.tracks
    start: float                 # posición en la línea de tiempo (segundos)
    path: str = ""
    src_in: float = 0.0          # punto de entrada en el archivo fuente (s)
    src_out: float = 0.0         # punto de salida en el fuente (image/text: duración)
    src_len: float = 0.0         # duración total del fuente (0 = ilimitado)
    speed: float = 1.0
    volume: float = 1.0
    opacity: float = 1.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    link: str = ""               # clips con el mismo link se mueven/cortan juntos
    name: str = ""
    # --- solo para kind == "text" ---
    text: str = ""
    size: int = 64
    color: str = "white"
    position: str = "center"
    box: bool = True
    font: str = ""               # familia de la fuente ("" = la de siempre, Arial); ver pyedit.fonts
    bold: bool = True
    italic: bool = False
    enabled: bool = True         # False: el clip se ve atenuado y no se muestra ni suena ni se exporta (Mayús+E)
    label: str = ""              # etiqueta de color para organizar (clave de CLIP_LABELS; "" = sin etiqueta)
    motion: dict = field(default_factory=dict)   # Controles del clip: propiedad -> {"v": base, "k": keyframes} (ver pyedit.motion)
    uniform: bool = True         # escala uniforme (candado de Controles del clip); False = ancho y alto por separado
    effects: list = field(default_factory=list)   # efectos del clip, en orden (ver pyedit.effects); cada fragmento tiene los suyos
    trans_in: dict = field(default_factory=dict)   # transición de entrada {type, dur} (ver pyedit.transitions)
    trans_out: dict = field(default_factory=dict)  # transición de salida (solo si no hay un clip pegado detrás)
    anim: dict = field(default_factory=dict)       # animación de un texto (EasyCap: {"type": "pop", ...}, ver pyedit.easycap)
    trackings: list = field(default_factory=list)  # seguimientos guardados de un video (textos y clips se vinculan a ellos)
    nest: str = ""               # "nest" / "nest_audio": id de su secuencia en Project.sequences

    @property
    def duration(self) -> float:
        return max((self.src_out - self.src_in) / self.speed, 0.0)

    @property
    def end(self) -> float:
        return self.start + self.duration


def _default_tracks() -> List[Track]:
    return ([Track(f"V{i}", "video") for i in (1, 2, 3)]
            + [Track(f"A{i}", "audio") for i in (1, 2, 3)])


MARKER_KINDS = {"comment": "Comentario", "chapter": "Capítulo", "segment": "Segmentación", "weblink": "Enlace web",
                "flash": "Punto de referencia"}

_TCLIP_FIELDS = {f.name for f in fields(TClip)}
_TRACK_FIELDS = {f.name for f in fields(Track)}


def track_data(t: Track) -> dict:
    """Una pista para guardar. Su alto propio solo se escribe si se aparta del estándar: un proyecto sin altos propios
    se guarda igual que antes (y su huella de vista previa no cambia)."""
    d = asdict(t)
    if d.get("height_scale") == 1.0:
        del d["height_scale"]
    return d


@dataclass
class Project:
    name: str = "Sin título"
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    tracks: List[Track] = field(default_factory=_default_tracks)
    clips: List[TClip] = field(default_factory=list)
    media: List[str] = field(default_factory=list)        # panel de medios (bin)
    seq_in: Optional[float] = None                        # rango marcado para exportar
    seq_out: Optional[float] = None
    ripple_markers: bool = False                          # los marcadores se mueven con las ediciones ripple (preferencia)
    markers: List[dict] = field(default_factory=list)    # marcadores de la secuencia: {"t", "name", "color", "comment", "dur"}
    bins: List[dict] = field(default_factory=list)       # contenedores del panel Proyecto: {"id", "name", "parent"}
    media_bin: Dict[str, str] = field(default_factory=dict)   # ruta del medio -> id del contenedor (sin entrada = raíz)
    master_volume: float = 1.0                           # volumen general de la mezcla (Mezclador de pistas de audio)
    notes: str = ""                                      # panel Notas del proyecto: texto libre que viaja con el proyecto
    media_meta: Dict[str, Dict[str, str]] = field(default_factory=dict)   # panel Metadatos: ruta del medio -> campos de registro
    # Secuencias anidadas: id -> {"name", "tracks", "clips", "markers", "origin"}. «origin» dice de qué pista de la
    # secuencia de fuera vino cada pista de dentro (para desanidar y devolver los clips a su sitio).
    sequences: Dict[str, dict] = field(default_factory=dict)

    # ---- secuencias anidadas ---------------------------------------------

    def sequence(self, seq_id: str) -> "Project":
        """La secuencia anidada `seq_id` como un Project que comparte con este el formato, los medios, los
        contenedores y las demás secuencias anidadas (todas viven en el proyecto principal)."""
        data = self.sequences.get(seq_id)
        if not isinstance(data, dict):
            raise EditorError("Falta una secuencia anidada del proyecto.")
        child = Project.from_dict({"name": data.get("name", "Secuencia anidada"), "tracks": data.get("tracks", []),
                                   "clips": data.get("clips", []), "markers": data.get("markers", []),
                                   "width": self.width, "height": self.height, "fps": self.fps})
        child.sequences = self.sequences
        child.media, child.bins, child.media_bin, child.media_meta = (self.media, self.bins, self.media_bin,
                                                                       self.media_meta)
        return child

    def sequence_data(self, origin: Optional[List[int]] = None) -> dict:
        """Esta secuencia guardada como secuencia anidada (lo que va en Project.sequences)."""
        return {"name": self.name, "tracks": [track_data(t) for t in self.tracks],
                "clips": [asdict(c) for c in self.clips], "markers": copy.deepcopy(self.markers),
                "origin": list(origin or [])}

    def nested_ids(self, seq_id: str) -> Set[str]:
        """Las secuencias que hay dentro de `seq_id` (a cualquier profundidad), ella incluida."""
        out: Set[str] = set()
        todo = [seq_id]
        while todo:
            sid = todo.pop()
            if sid in out or sid not in self.sequences:
                continue
            out.add(sid)
            todo += [c.get("nest", "") for c in self.sequences[sid].get("clips", []) if c.get("nest")]
        return out

    # ---- contenedores (bins) del panel Proyecto ------------------------------

    def bin_by_id(self, bin_id: str) -> Optional[dict]:
        return next((b for b in self.bins if b["id"] == bin_id), None)

    def add_bin(self, name: str = "Contenedor", parent: str = "") -> str:
        if parent and self.bin_by_id(parent) is None:
            raise EditorError("El contenedor de destino no existe.")
        taken = {b["name"] for b in self.bins if b["parent"] == parent}
        base, n, label = (name.strip() or "Contenedor"), 1, (name.strip() or "Contenedor")
        while label in taken:
            n += 1
            label = f"{base} {n}"
        bid = new_id()
        self.bins.append({"id": bid, "name": label, "parent": parent})
        return bid

    def rename_bin(self, bin_id: str, name: str) -> None:
        b = self.bin_by_id(bin_id)
        name = (name or "").strip()
        if b is None:
            raise EditorError("Ese contenedor no existe.")
        if not name:
            raise EditorError("El nombre del contenedor no puede quedar vacío.")
        b["name"] = name[:60]

    def remove_bin(self, bin_id: str) -> None:
        """Quita el contenedor; lo que tenía dentro (medios y subcontenedores) pasa al contenedor padre."""
        b = self.bin_by_id(bin_id)
        if b is None:
            return
        for other in self.bins:
            if other["parent"] == bin_id:
                other["parent"] = b["parent"]
        for path, where in list(self.media_bin.items()):
            if where == bin_id:
                if b["parent"]:
                    self.media_bin[path] = b["parent"]
                else:
                    del self.media_bin[path]
        self.bins.remove(b)

    def bin_ancestors(self, bin_id: str) -> List[dict]:
        """Del contenedor raíz hasta `bin_id` (para la ruta «Proyecto › A › B»)."""
        chain: List[dict] = []
        seen = set()
        cur = self.bin_by_id(bin_id)
        while cur is not None and cur["id"] not in seen:
            seen.add(cur["id"])
            chain.append(cur)
            cur = self.bin_by_id(cur["parent"]) if cur["parent"] else None
        return list(reversed(chain))

    def move_bin(self, bin_id: str, parent: str) -> None:
        b = self.bin_by_id(bin_id)
        if b is None:
            raise EditorError("Ese contenedor no existe.")
        if parent and any(a["id"] == bin_id for a in self.bin_ancestors(parent)):
            raise EditorError("Un contenedor no puede ir dentro de sí mismo.")
        b["parent"] = parent

    def move_media(self, paths: Iterable[str], bin_id: str) -> None:
        if bin_id and self.bin_by_id(bin_id) is None:
            raise EditorError("Ese contenedor no existe.")
        for p in paths:
            if p not in self.media:
                continue
            if bin_id:
                self.media_bin[p] = bin_id
            else:
                self.media_bin.pop(p, None)

    def media_in(self, bin_id: str = "") -> List[str]:
        return [p for p in self.media if self.media_bin.get(p, "") == bin_id]

    def bins_in(self, parent: str = "") -> List[dict]:
        return [b for b in self.bins if b["parent"] == parent]

    def ensure_bin(self, name: str, parent: str = "") -> str:
        """Devuelve el id del contenedor `name` dentro de `parent` (lo crea si no existe)."""
        for b in self.bins:
            if b["parent"] == parent and b["name"] == name:
                return b["id"]
        bid = new_id()
        self.bins.append({"id": bid, "name": name, "parent": parent})
        return bid

    # ---- consultas ------------------------------------------------------

    @property
    def duration(self) -> float:
        return max((c.end for c in self.clips), default=0.0)

    def clip(self, clip_id: Optional[str]) -> Optional[TClip]:
        return next((c for c in self.clips if c.id == clip_id), None)

    def clips_on(self, track: int) -> List[TClip]:
        return sorted((c for c in self.clips if c.track == track), key=lambda c: c.start)

    def track_active(self, index: int) -> bool:
        """¿La pista se ve / suena? Activa y, si alguna pista de audio está en solo, solo si ella también lo está.
        El solo es cosa del audio (escuchar una pista aislada); una pista de video se oculta con su ojo."""
        tr = self.tracks[index]
        if not tr.enabled:
            return False
        if tr.kind == "audio" and any(t.solo and t.kind == "audio" for t in self.tracks):
            return tr.solo
        return True

    def track_indices(self, kind: str) -> List[int]:
        return [i for i, t in enumerate(self.tracks) if t.kind == kind]

    # ---- pistas -----------------------------------------------------------

    def add_track(self, kind: str, name: Optional[str] = None) -> int:
        """Añade una pista de video (arriba del todo) o de audio (abajo del todo). Devuelve su índice."""
        if kind not in ("video", "audio"):
            raise EditorError("El tipo de pista debe ser «video» o «audio».")
        if len(self.track_indices(kind)) >= MAX_TRACKS_PER_KIND:
            raise EditorError(f"Máximo {MAX_TRACKS_PER_KIND} pistas de {kind}.")
        label = name.strip() if name and name.strip() else ""
        if not label:
            prefix = "V" if kind == "video" else "A"
            n = len(self.track_indices(kind)) + 1
            taken = {t.name for t in self.tracks}
            while f"{prefix}{n}" in taken:
                n += 1
            label = f"{prefix}{n}"
        self.tracks.append(Track(label, kind))
        return len(self.tracks) - 1

    def set_track_height_scale(self, indices: Iterable[int], scale: float) -> None:
        """Alto de unas pistas en la línea de tiempo respecto al estándar (1 = el estándar). Solo cambia cómo se ven."""
        s = round(min(max(float(scale), TRACK_SCALE_RANGE[0]), TRACK_SCALE_RANGE[1]), 3)
        for i in indices:
            if 0 <= i < len(self.tracks):
                self.tracks[i].height_scale = s

    def remove_track(self, index: int, force: bool = False) -> int:
        """Quita una pista. Si tiene clips hace falta `force` (se borran con ella). Devuelve cuántos clips se borraron.
        Siempre queda al menos una pista de video y una de audio."""
        if not 0 <= index < len(self.tracks):
            raise EditorError("Esa pista no existe.")
        kind = self.tracks[index].kind
        if len(self.track_indices(kind)) <= 1:
            raise EditorError(f"Tiene que quedar al menos una pista de {kind}.")
        doomed = [c for c in self.clips if c.track == index]
        if doomed and not force:
            raise EditorError("La pista tiene clips; confirma para borrarla con ellos.")
        gone = {c.id for c in doomed}
        self.clips = [c for c in self.clips if c.id not in gone]
        for c in self.clips:
            if c.track > index:
                c.track -= 1
        del self.tracks[index]
        counts: dict = {}
        for c in self.clips:                       # un clip enlazado que se queda solo deja de estar enlazado
            if c.link:
                counts[c.link] = counts.get(c.link, 0) + 1
        for c in self.clips:
            if c.link and counts.get(c.link, 0) < 2:
                c.link = ""
        self._renumber_default_names()
        return len(doomed)

    def rename_track(self, index: int, name: str) -> None:
        name = (name or "").strip()
        if not 0 <= index < len(self.tracks):
            raise EditorError("Esa pista no existe.")
        if not name:
            raise EditorError("El nombre de la pista no puede quedar vacío.")
        self.tracks[index].name = name[:24]

    def _renumber_default_names(self) -> None:
        """V1, V2… y A1, A2… quedan seguidas tras quitar una pista (los nombres puestos a mano se respetan)."""
        for kind, prefix in (("video", "V"), ("audio", "A")):
            for n, i in enumerate(self.track_indices(kind), start=1):
                if re.fullmatch(rf"{prefix}\d+", self.tracks[i].name):
                    self.tracks[i].name = f"{prefix}{n}"

    def first_track(self, kind: str) -> int:
        idx = self.track_indices(kind)
        if not idx:
            raise EditorError(f"El proyecto no tiene pistas de {kind}.")
        return idx[0]

    @staticmethod
    def clip_class(clip: TClip) -> str:
        return "audio" if clip.kind in SOUND else "video"

    def expand_linked(self, ids: Iterable[str]) -> Set[str]:
        ids = set(ids)
        links = {c.link for c in self.clips if c.id in ids and c.link}
        return ids | {c.id for c in self.clips if c.link and c.link in links}

    def top_visual_at(self, t: float) -> Optional[TClip]:
        """Clip de video/imagen visible más arriba en el instante t."""
        best = None
        for c in self.clips:
            if c.kind in ("video", "image") and c.enabled and self.track_active(c.track) \
                    and c.start - EPS <= t < c.end - EPS:
                if best is None or c.track > best.track:
                    best = c
        return best

    def audio_at(self, t: float, track: int) -> Optional[TClip]:
        for c in self.clips:
            if c.kind == "audio" and c.enabled and c.track == track and c.start - EPS <= t < c.end - EPS:
                return c
        return None

    def texts_at(self, t: float) -> List[TClip]:
        return [c for c in self.clips if c.kind == "text" and c.enabled and self.track_active(c.track)
                and c.start - EPS <= t < c.end - EPS]

    # ---- primitivas internas -------------------------------------------

    def _split_clip(self, clip: TClip, t: float) -> TClip:
        """Parte `clip` en t. `clip` queda con la parte izquierda; devuelve la derecha."""
        offset = (t - clip.start) * clip.speed
        whole = clip.duration
        right = copy.copy(clip)
        right.motion = copy.deepcopy(clip.motion)         # cada fragmento conserva su propia curva (ligada al medio)
        right.effects = effects.clone_entries(clip.effects)   # y sus propios efectos: desde aquí son independientes
        motion.shift_keys(right, -(t - clip.start))
        right.id = new_id()
        right.start = t
        right.src_in = clip.src_in + offset
        clip.src_out = clip.src_in + offset
        clip.fade_out = 0.0
        right.fade_in = 0.0
        if clip.anim:                                      # un texto animado sigue donde iba, sin volver a entrar
            clip.anim, right.anim = easycap.split_anim(clip.anim, whole, t - clip.start)
        right.trans_in = {}                                # la transición de entrada se queda con la parte izquierda
        right.trans_out = dict(clip.trans_out)
        clip.trans_out = {}                                # y la de salida con la derecha
        self.clips.append(right)
        return right

    def _clear_range(self, track: int, t0: float, t1: float, ignore: Iterable[str] = ()) -> None:
        """Libera [t0, t1) en la pista: recorta, parte o elimina lo que estorbe (sobrescribir)."""
        ignore = set(ignore)
        for c in self.clips_on(track):
            if c.id in ignore or c.end <= t0 + EPS or c.start >= t1 - EPS:
                continue
            c.link = ""          # un clip tocado por una sobrescritura deja de estar enlazado
            if c.start >= t0 - EPS and c.end <= t1 + EPS:
                self.clips.remove(c)
            elif c.start < t0 - EPS and c.end > t1 + EPS:
                right = self._split_clip(c, t1)          # c = [start, t1), right = [t1, end)
                right.link = ""
                self._split_clip(c, t0)                  # c = [start, t0), mid = [t0, t1)
                mid = self.clips[-1]
                self.clips.remove(mid)
            elif c.start < t0 - EPS:
                c.src_out = c.src_in + (t0 - c.start) * c.speed
                c.fade_out = 0.0
            else:
                delta = t1 - c.start
                motion.shift_keys(c, -delta)
                c.start = t1
                c.src_in += delta * c.speed
                c.fade_in = 0.0

    def place(self, clip: TClip) -> None:
        """Coloca un clip ya armado, sobrescribiendo lo que haya debajo."""
        self._clear_range(clip.track, clip.start, clip.end, ignore={clip.id})
        self.clips.append(clip)

    _place = place

    # ---- operaciones de edición ----------------------------------------

    def insert_media(self, path: str, info: Optional[MediaInfo], track: int, start: float,
                     src_in: float = 0.0, src_out: Optional[float] = None, parts: str = "both") -> List[str]:
        """
        Coloca un archivo en la línea de tiempo (sobrescribiendo lo que haya debajo).
        Si es video con audio crea dos clips enlazados. Devuelve los ids creados.

        parts: «both» (lo normal), «video» (solo la imagen) o «audio» (solo el sonido). Con una sola parte no hay
        enlace; el otro componente se puede añadir después con el mismo rango y el mismo inicio y queda sincronizado.
        """
        if parts not in ("both", "video", "audio"):
            raise EditorError(f"Componente desconocido: {parts}")
        start = max(0.0, start)
        name = os.path.basename(path)
        track = _clamp(track, 0, len(self.tracks) - 1)
        track = int(track)

        if is_image(path):
            if parts == "audio":
                raise EditorError(f"{name} es una imagen: no tiene audio.")
            vt = track if self.tracks[track].kind == "video" else self.first_track("video")
            clip = TClip(new_id(), "image", vt, start, path, 0.0, DEFAULT_IMAGE_DURATION, name=name)
            self._place(clip)
            return [clip.id]

        if info is None:
            raise EditorError(f"No se pudo leer la información de {name}.")
        total = info.duration
        s_in = max(0.0, src_in)
        s_out = min(src_out if src_out is not None else total, total) if total > 0 else (src_out or 0.0)
        if s_out - s_in <= EPS:
            raise EditorError("El rango seleccionado del archivo está vacío.")

        want_v = info.has_video and parts in ("both", "video")
        want_a = info.has_audio and parts in ("both", "audio")
        if parts == "video" and not info.has_video:
            raise EditorError(f"{name} no tiene video.")
        if parts == "audio" and not info.has_audio:
            raise EditorError(f"{name} no tiene audio.")
        link = new_id() if (want_v and want_a) else ""
        ids: List[str] = []
        if want_v:
            vt = track if self.tracks[track].kind == "video" else self.first_track("video")
            v = TClip(new_id(), "video", vt, start, path, s_in, s_out, total, link=link, name=name)
            self._place(v)
            ids.append(v.id)
        if want_a:
            at = track if self.tracks[track].kind == "audio" else self.first_track("audio")
            a = TClip(new_id(), "audio", at, start, path, s_in, s_out, total, link=link, name=name)
            self._place(a)
            ids.append(a.id)
        if not ids:
            raise EditorError(f"{name} no tiene video ni audio.")
        return ids

    def make_gap(self, t: float, length: float, dest: Iterable[int] = ()) -> None:
        """Abre un hueco de `length` s en t desplazando todo lo posterior (insertar). Se mueven las pistas
        desbloqueadas con bloqueo de sincronía y las pistas `dest` donde se va a colocar lo insertado."""
        self.split(t)
        move = self._synced_tracks() | {i for i in dest if 0 <= i < len(self.tracks) and not self.tracks[i].locked}
        for c in self.clips:
            if c.track in move and c.start >= t - EPS:
                c.start += length
        self.shift_markers(t, length)

    def gap_at(self, t: float, track: int) -> Optional[Tuple[float, float]]:
        """El hueco vacío de la pista que contiene el instante t: (inicio, fin), o None si t cae sobre un clip
        o después del último clip."""
        clips = sorted(self.clips_on(track), key=lambda c: c.start)
        prev_end = 0.0
        for c in clips:
            if c.start - EPS > prev_end and prev_end - EPS <= t < c.start:
                return prev_end, c.start
            prev_end = max(prev_end, c.end)
        return None

    def close_gap(self, t: float, track: int) -> float:
        """Cerrar hueco (Borrar y cerrar el hueco): quita el hueco de la pista en t y acerca todo lo posterior de
        las pistas desbloqueadas, sin que ningún clip choque con otro. Devuelve los segundos que se cerraron
        (0 si no había hueco o el resto de pistas no deja moverse)."""
        gap = self.gap_at(t, track)
        if gap is None or self.tracks[track].locked:
            return 0.0
        return self._ripple_close(*gap, own=(track,))

    def _ripple_close(self, a: float, b: float, own: Iterable[int] = ()) -> float:
        """Cierra el tramo vacío [a, b): acerca todo lo posterior de las pistas desbloqueadas con bloqueo de sincronía (y de las
        pistas `own` donde se borró, aunque no lo tengan), sin que ningún clip choque con otro (en cada pista, lo que se mueve
        se detiene al tocar lo que queda antes). Devuelve los segundos cerrados."""
        shift = b - a
        follow = self._synced_tracks() | {i for i in own if 0 <= i < len(self.tracks) and not self.tracks[i].locked}
        moving = [c for c in self.clips if c.track in follow and c.start >= b - EPS]
        for tr in {c.track for c in moving}:
            before = [c.end for c in self.clips_on(tr) if c.start < b - EPS]
            first = min(c.start for c in moving if c.track == tr)
            shift = min(shift, first - max(before, default=0.0))
        if shift <= EPS:
            return 0.0
        for c in moving:
            c.start -= shift
        self.shift_markers(b, -shift)
        return shift

    def shift_markers(self, frm: float, shift: float) -> None:
        """Mueve los marcadores posteriores a `frm` (con shift negativo, borra los del tramo quitado), si el proyecto sigue
        ediciones ripple con marcadores (ripple_markers)."""
        if not self.ripple_markers or abs(shift) < 1e-9:
            return
        if shift < 0:
            self.markers = [m for m in self.markers if not (frm + shift - EPS <= m["t"] < frm - EPS)]
        for m in self.markers:
            if m["t"] >= frm - EPS:
                m["t"] = round(max(0.0, m["t"] + shift), 4)
        self.markers.sort(key=lambda mk: mk["t"])

    def close_all_gaps(self, track: int) -> float:
        """Cierra, de izquierda a derecha, todos los huecos de una pista. Devuelve el total cerrado."""
        total = 0.0
        for _ in range(len(self.clips) + 1):
            gap = None
            for c in sorted(self.clips_on(track), key=lambda c: c.start):
                gap = self.gap_at(max(c.start - 2 * EPS - 1e-6, 0.0), track)
                if gap:
                    break
            if gap is None:
                break
            moved = self.close_gap(gap[0], track)
            if moved <= EPS:
                break
            total += moved
        return total

    def freeze_clip(self, clip_id: str, t: float, still_path: str, seconds: float) -> Optional[str]:
        """Fotograma congelado: en el instante t de un clip de video mete la imagen `still_path` durante `seconds`
        y empuja lo posterior (el clip se parte en t). Devuelve el id del clip de imagen."""
        c = self.clip(clip_id)
        if c is None or c.kind != "video" or not (c.start + EPS < t < c.end - EPS) or seconds <= EPS:
            return None
        track = c.track
        effects_copy = copy.deepcopy(c.effects)
        self.make_gap(t, seconds)
        still = TClip(new_id(), "image", track, t, still_path, 0.0, seconds, effects=effects_copy,
                      name=f"Congelado {c.name or os.path.basename(c.path)}")
        self._place(still)
        return still.id

    def add_text(self, start: float, duration: float = DEFAULT_TEXT_DURATION,
                 text: str = "Texto", track: Optional[int] = None) -> str:
        if track is None or self.tracks[track].kind != "video":
            vids = self.track_indices("video")
            track = vids[1] if len(vids) > 1 else vids[0]      # por defecto V2
        clip = TClip(new_id(), "text", track, max(0.0, start), "", 0.0, duration,
                     name="Texto", text=text)
        self._place(clip)
        return clip.id

    def move(self, ids: Iterable[str], dt: float, dtrack: int = 0,
             primary: Optional[str] = None) -> Tuple[float, int]:
        """
        Mueve clips (y sus enlazados) dt segundos y, opcionalmente, dtrack pistas
        (solo los de la misma clase que `primary`: video con video, audio con audio).
        Sobrescribe lo que haya en el destino. Devuelve (dt, dtrack) realmente aplicados.
        """
        group = self.expand_linked(ids)
        moving = [c for c in self.clips if c.id in group]
        if not moving:
            return 0.0, 0
        dt = max(dt, -min(c.start for c in moving))

        prim = self.clip(primary) if primary else None
        if prim is None or prim.id not in group:
            prim = moving[0]
        cls = self.clip_class(prim)
        shifted = {c.id for c in moving if self.clip_class(c) == cls}

        applied = 0
        idxs: List[int] = []
        if dtrack and shifted:
            idxs = self.track_indices(self.tracks[prim.track].kind)
            pos = [idxs.index(c.track) for c in moving if c.id in shifted and c.track in idxs]
            if pos:
                lo, hi = -min(pos), len(idxs) - 1 - max(pos)
                applied = int(_clamp(dtrack, lo, hi))

        for c in moving:
            if applied and c.id in shifted and c.track in idxs:
                c.track = idxs[idxs.index(c.track) + applied]
            c.start += dt
        self.clips = [c for c in self.clips if c.id not in group]
        for c in moving:
            self._clear_range(c.track, c.start, c.end, ignore=group)
        self.clips.extend(moving)
        return dt, applied

    def duplicate(self, ids: Iterable[str]) -> Dict[str, str]:
        """Copia los clips (y sus enlazados) en el mismo sitio, encima, sin tocar nada: para moverlos después
        (Alt + arrastrar). Los pares enlazados siguen enlazados entre sí. Devuelve {id original: id de la copia}."""
        group = self.expand_linked(ids)
        links: Dict[str, str] = {}
        out: Dict[str, str] = {}
        for c in [c for c in self.clips if c.id in group]:
            d = TClip(**asdict(c))
            d.id = new_id()
            if c.link:
                d.link = links.setdefault(c.link, new_id())
            self.clips.append(d)
            out[c.id] = d.id
        return out

    def trim(self, clip_id: str, edge: str, delta: float) -> float:
        """
        Mueve el borde ('start' o 'end') de un clip `delta` segundos (positivo = a la
        derecha), junto con sus enlazados. Respeta vecinos y los límites del archivo.
        Devuelve el delta aplicado.
        """
        group = [c for c in self.clips if c.id in self.expand_linked([clip_id])]
        if not group:
            return 0.0
        gids = {c.id for c in group}
        min_dur = max(1.0 / max(self.fps, 1.0), 0.04)
        lo, hi = -1e9, 1e9
        for c in group:
            others = [o for o in self.clips_on(c.track) if o.id not in gids]
            if edge == "end":
                nxt = [o.start for o in others if o.start >= c.end - EPS]
                hi_c = (min(nxt) - c.end) if nxt else 1e9
                if c.src_len > 0:
                    hi_c = min(hi_c, (c.src_len - c.src_out) / c.speed)
                lo_c = (c.start + min_dur) - c.end
            else:
                prv = [o.end for o in others if o.end <= c.start + EPS]
                lo_c = (max(prv) if prv else 0.0) - c.start
                if c.kind in ("video", "audio"):
                    lo_c = max(lo_c, -c.src_in / c.speed)
                hi_c = (c.end - min_dur) - c.start
            lo, hi = max(lo, lo_c), min(hi, hi_c)
        d = _clamp(delta, lo, hi) if lo <= hi else 0.0
        for c in group:
            if edge == "end":
                c.src_out += d * c.speed
            elif c.kind in ("image", "text"):
                c.start += d
                c.src_out -= d
                motion.shift_keys(c, -d)
            else:
                c.start += d
                c.src_in += d * c.speed
                motion.shift_keys(c, -d)
            c.fade_in = min(c.fade_in, c.duration)
            c.fade_out = min(c.fade_out, c.duration)
        return d

    def ripple_edge(self, clip_id: str, edge: str, delta: float) -> float:
        """
        Edición ripple (herramienta B): mueve el borde `edge` ('start' o 'end') del clip y sus enlazados `delta` segundos y
        cierra o abre el hueco: los clips que van después se desplazan lo mismo. El inicio del clip no se mueve: lo que
        cambia es qué parte del archivo se usa. Devuelve el delta aplicado.
        """
        group = [c for c in self.clips if c.id in self.expand_linked([clip_id])]
        if not group:
            return 0.0
        gids = {c.id for c in group}
        min_dur = max(1.0 / max(self.fps, 1.0), 0.04)
        lo, hi = -1e9, 1e9
        for c in group:
            if edge == "end":
                lo = max(lo, min_dur - c.duration)
                if c.src_len > 0 and c.kind in ("video", "audio"):
                    hi = min(hi, (c.src_len - c.src_out) / c.speed)
            else:
                hi = min(hi, c.duration - min_dur)
                if c.kind in ("video", "audio"):
                    lo = max(lo, -c.src_in / c.speed)
        d = _clamp(delta, lo, hi) if lo <= hi else 0.0
        if abs(d) < 1e-9:
            return 0.0
        edge_t = max(c.end for c in group)
        later = [o for o in self.clips if o.id not in gids and o.start >= edge_t - EPS]
        for c in group:
            if edge == "end":
                c.src_out += d * c.speed
            elif c.kind in ("image", "text"):
                c.src_out -= d
                motion.shift_keys(c, -d)
            else:
                c.src_in += d * c.speed
                motion.shift_keys(c, -d)
            c.fade_in = min(c.fade_in, c.duration)
            c.fade_out = min(c.fade_out, c.duration)
        shift = d if edge == "end" else -d
        for o in later:
            o.start = max(0.0, o.start + shift)
        self.shift_markers(edge_t if edge == "end" else edge_t + EPS, shift)
        return d

    def slip(self, clip_id: str, delta: float) -> float:
        """Herramienta Deslizar (Y): cambia QUÉ parte del archivo se ve (entrada y salida juntas) sin mover el clip ni
        cambiar su duración. `delta` en segundos del archivo (positivo = más adelante). Devuelve lo aplicado."""
        group = [c for c in self.clips if c.id in self.expand_linked([clip_id]) and c.kind in ("video", "audio")]
        if not group:
            return 0.0
        lo, hi = -1e9, 1e9
        for c in group:
            lo = max(lo, -c.src_in)
            if c.src_len > 0:
                hi = min(hi, c.src_len - c.src_out)
        d = _clamp(delta, lo, hi) if lo <= hi else 0.0
        for c in group:
            c.src_in += d
            c.src_out += d
        return d

    # ---- recortes avanzados (rolling, slide, rate stretch) --------------------------------------------------------

    def _neighbour_bounds(self, c: TClip, ignore: Set[str]) -> Tuple[float, float]:
        """(fin del clip anterior, inicio del siguiente) en la pista de `c`, sin contar los de `ignore`."""
        others = [o for o in self.clips_on(c.track) if o.id not in ignore and o.id != c.id]
        prev_end = max([o.end for o in others if o.end <= c.start + EPS], default=0.0)
        next_start = min([o.start for o in others if o.start >= c.end - EPS], default=1e9)
        return prev_end, next_start

    def _media_room(self, c: TClip) -> Tuple[float, float]:
        """(cuánto se puede acortar la entrada hacia atrás, cuánto se puede alargar la salida), en segundos de secuencia."""
        if c.kind not in ("video", "audio"):
            return 1e9, 1e9
        head = c.src_in / c.speed
        tail = (c.src_len - c.src_out) / c.speed if c.src_len > 0 else 1e9
        return max(head, 0.0), max(tail, 0.0)

    def _set_start_edge(self, c: TClip, d: float) -> None:
        """Mueve el inicio del clip d segundos conservando su fin (lo recortado sale o entra por la entrada)."""
        c.start += d
        if c.kind in ("image", "text"):
            c.src_out -= d
        else:
            c.src_in += d * c.speed
        motion.shift_keys(c, -d)

    def _set_end_edge(self, c: TClip, d: float) -> None:
        c.src_out += d * c.speed

    def _tidy(self, c: TClip) -> None:
        c.fade_in = min(c.fade_in, c.duration)
        c.fade_out = min(c.fade_out, c.duration)
        for tr in (c.trans_in, c.trans_out):
            if tr and tr.get("dur", 0) > c.duration:
                tr["dur"] = c.duration

    def roll(self, clip_id: str, edge: str, delta: float) -> float:
        """Rolling edit (N): mueve el corte entre un clip y su vecino pegado; lo que uno gana lo pierde el otro y la
        duración total no cambia. `edge` ('start' o 'end') es el borde del clip que se agarra. Los enlazados que
        comparten el corte ruedan con él. Devuelve el delta aplicado (0 si el corte no tiene un clip al otro lado)."""
        c0 = self.clip(clip_id)
        if c0 is None:
            return 0.0
        cut = c0.start if edge == "start" else c0.end
        group = [c for c in self.clips if c.id in self.expand_linked([clip_id])]
        gids = {c.id for c in group}
        # todo clip pegado al corte en las pistas del grupo (y los vecinos de cada uno)
        lefts: List[TClip] = []
        rights: List[TClip] = []
        for tr in {c.track for c in group}:
            for o in self.clips_on(tr):
                if abs(o.end - cut) <= EPS:
                    lefts.append(o)
                elif abs(o.start - cut) <= EPS:
                    rights.append(o)
        if not lefts or not rights:
            return 0.0
        min_dur = max(1.0 / max(self.fps, 1.0), 0.04)
        lo, hi = -1e9, 1e9
        for c in lefts:
            lo = max(lo, min_dur - c.duration)
            hi = min(hi, self._media_room(c)[1])
        for c in rights:
            hi = min(hi, c.duration - min_dur)
            lo = max(lo, -self._media_room(c)[0])
        d = _clamp(delta, lo, hi) if lo <= hi else 0.0
        if abs(d) < 1e-9:
            return 0.0
        for c in lefts:
            self._set_end_edge(c, d)
            self._tidy(c)
        for c in rights:
            self._set_start_edge(c, d)
            self._tidy(c)
        return d

    def slide(self, clip_id: str, delta: float) -> float:
        """Slide (U): mueve el clip (y sus enlazados) entre sus vecinos pegados sin cambiar su contenido ni su duración;
        el clip anterior se alarga o acorta y el siguiente al revés, así que la secuencia no cambia de largo. Sin vecino
        pegado, el clip solo puede moverse por el hueco libre. Devuelve el delta aplicado."""
        group = [c for c in self.clips if c.id in self.expand_linked([clip_id])]
        if not group:
            return 0.0
        gids = {c.id for c in group}
        min_dur = max(1.0 / max(self.fps, 1.0), 0.04)
        lo, hi = -1e9, 1e9
        plan: List[Tuple[TClip, Optional[TClip], Optional[TClip]]] = []
        for c in group:
            others = [o for o in self.clips_on(c.track) if o.id not in gids]
            prev = next((o for o in others if abs(o.end - c.start) <= EPS), None)
            nxt = next((o for o in others if abs(o.start - c.end) <= EPS), None)
            prev_end, next_start = self._neighbour_bounds(c, gids)
            if prev is not None:
                lo = max(lo, min_dur - prev.duration)
                hi = min(hi, self._media_room(prev)[1])
            else:
                lo = max(lo, prev_end - c.start)
            if nxt is not None:
                hi = min(hi, nxt.duration - min_dur)
                lo = max(lo, -self._media_room(nxt)[0])
            else:
                hi = min(hi, next_start - c.end)
            plan.append((c, prev, nxt))
        d = _clamp(delta, lo, hi) if lo <= hi else 0.0
        if abs(d) < 1e-9:
            return 0.0
        for c, prev, nxt in plan:
            if prev is not None:
                self._set_end_edge(prev, d)
                self._tidy(prev)
            if nxt is not None:
                self._set_start_edge(nxt, d)
                self._tidy(nxt)
            c.start += d
        return d

    def rate_stretch(self, clip_id: str, edge: str, delta: float) -> float:
        """Rate stretch (R): arrastrar un borde cambia la duración del clip y su velocidad para que muestre el mismo
        tramo del archivo (más corto = más rápido). Los enlazados toman la misma velocidad. Limita por los vecinos y
        por la velocidad permitida (0.1×–16×). Devuelve el delta aplicado."""
        group = [c for c in self.clips if c.id in self.expand_linked([clip_id]) and c.kind in ("video", "audio")]
        if not group:
            return 0.0
        gids = {c.id for c in group}
        min_dur = max(1.0 / max(self.fps, 1.0), 0.04)
        lo, hi = -1e9, 1e9
        for c in group:
            prev_end, next_start = self._neighbour_bounds(c, gids)
            used = c.src_out - c.src_in
            dmin, dmax = used / 16.0, used / 0.1                    # duraciones que dan 16× y 0.1×
            if edge == "end":
                lo = max(lo, max(min_dur, dmin) - c.duration)
                hi = min(hi, min(next_start - c.start, dmax) - c.duration)
            else:
                hi = min(hi, c.duration - max(min_dur, dmin))
                lo = max(lo, -(c.start - prev_end), c.duration - dmax)
        d = _clamp(delta, lo, hi) if lo <= hi else 0.0
        if abs(d) < 1e-9:
            return 0.0
        for c in group:
            new_dur = c.duration + (d if edge == "end" else -d)
            new_speed = _clamp((c.src_out - c.src_in) / new_dur, 0.1, 16.0)
            motion.scale_key_times(c, c.speed / new_speed)
            if edge == "start":
                c.start += d
            c.speed = new_speed
            self._tidy(c)
        return d

    def split(self, t: float, ids: Optional[Iterable[str]] = None, tracks: Optional[Iterable[int]] = None) -> List[str]:
        """
        Corta en t (herramienta cuchilla). Sin `ids`: corta todos los clips de pistas
        desbloqueadas que pasen por t. Con `ids`: esos clips y sus enlazados.
        Con `tracks`: solo los clips de esas pistas (desbloqueadas). Devuelve los ids de las partes derechas nuevas.
        """
        if ids is None:
            only = None if tracks is None else set(tracks)
            targets = [c for c in self.clips if not self.tracks[c.track].locked and (only is None or c.track in only)]
        else:
            gid = self.expand_linked(ids)
            targets = [c for c in self.clips if c.id in gid]
        new_links: Dict[str, str] = {}
        rights: List[str] = []
        for c in list(targets):
            if not (c.start + EPS < t < c.end - EPS):
                continue
            old_link = c.link
            right = self._split_clip(c, t)
            if old_link:
                right.link = new_links.setdefault(old_link, new_id())
            rights.append(right.id)
        return rights

    @staticmethod
    def _minus(span: List[float], a: float, b: float) -> List[List[float]]:
        """El tramo `span` sin la parte [a, b)."""
        s0, e0 = span
        if b <= s0 + EPS or a >= e0 - EPS:
            return [[s0, e0]]
        out = []
        if a > s0 + EPS:
            out.append([s0, a])
        if b < e0 - EPS:
            out.append([b, e0])
        return out

    def delete(self, ids: Iterable[str], ripple: bool = False) -> int:
        """Elimina clips (y enlazados). Con ripple cierra el hueco en sus pistas."""
        group = self.expand_linked(ids)
        removed = [c for c in self.clips if c.id in group]
        if not removed:
            return 0
        self.clips = [c for c in self.clips if c.id not in group]
        if ripple:
            spans: List[List[float]] = []
            for c in removed:                     # el tramo de cada clip borrado que de verdad quedó vacío en su pista
                free = [[c.start, c.end]]
                for o in self.clips_on(c.track):
                    free = [piece for f in free for piece in self._minus(f, o.start, o.end)]
                spans += free
            merged: List[List[float]] = []
            for s_, e_ in sorted(spans):
                if merged and s_ <= merged[-1][1] + EPS:
                    merged[-1][1] = max(merged[-1][1], e_)
                else:
                    merged.append([s_, e_])
            for s_, e_ in reversed(merged):       # de derecha a izquierda; todas las pistas desbloqueadas se mueven juntas
                if e_ - s_ > EPS:
                    self._ripple_close(s_, e_, own={c.track for c in removed})
        return len(removed)


    # ---- operaciones de edición: levantar, extraer, recorte ripple, enlazar, marcadores -----------

    def _unlocked(self) -> List[TClip]:
        return [c for c in self.clips if not self.tracks[c.track].locked]

    def _synced_tracks(self) -> set:
        """Pistas que acompañan a las demás en los cortes con ripple: desbloqueadas y con bloqueo de sincronía."""
        return {i for i, t in enumerate(self.tracks) if not t.locked and t.sync_lock}

    def _lift_tracks(self) -> set:
        """Pistas sobre las que actúa Levantar: desbloqueadas y marcadas como destino."""
        return {i for i, t in enumerate(self.tracks) if not t.locked and t.target}

    def _extract_tracks(self) -> set:
        """Pistas sobre las que actúa Extraer: desbloqueadas y de destino o con bloqueo de sincronía."""
        return {i for i, t in enumerate(self.tracks) if not t.locked and (t.target or t.sync_lock)}

    def _cut_out(self, a: float, b: float, tracks: set) -> int:
        self.split(a, tracks=tracks)
        self.split(b, tracks=tracks)
        gone = [c for c in self.clips if c.track in tracks and c.start >= a - EPS and c.end <= b + EPS]
        ids = {c.id for c in gone}
        self.clips = [c for c in self.clips if c.id not in ids]
        return len(gone)

    def lift(self, a: float, b: float) -> int:
        """Levantar (;): borra el tramo [a, b) de las pistas de destino desbloqueadas y deja el hueco."""
        if b - a <= EPS:
            return 0
        return self._cut_out(a, b, self._lift_tracks())

    def extract(self, a: float, b: float) -> int:
        """Extraer ('): borra el tramo [a, b) de las pistas de destino y de sincronía desbloqueadas y cierra el hueco en ellas."""
        if b - a <= EPS:
            return 0
        tracks = self._extract_tracks()
        n = self._cut_out(a, b, tracks)
        gap = b - a
        for c in self.clips:
            if c.track in tracks and c.start >= b - EPS:
                c.start -= gap
        self.shift_markers(b, -gap)
        return n

    def ripple_trim(self, t: float, side: str) -> int:
        """
        Recorte ripple hasta el cabezal. side="previous" (Q): quita la parte del clip anterior al cabezal;
        side="next" (W): quita la parte posterior. Lo que viene después se acerca para cerrar el hueco.
        Solo afecta a los clips que el cabezal atraviesa, en pistas desbloqueadas. Devuelve cuántos.
        """
        hit = [c for c in self._unlocked() if c.start + EPS < t < c.end - EPS]
        moved = 0
        for c in sorted(hit, key=lambda c: c.start):
            if side == "previous":
                cut = t - c.start
                if c.kind in ("image", "text"):
                    c.src_out -= cut
                else:
                    c.src_in += cut * c.speed
                motion.shift_keys(c, -cut)
                c.fade_in = 0.0
                c.fade_out = min(c.fade_out, c.duration)
                shift_from, shift = c.end + cut - EPS, cut
            else:
                cut = c.end - t
                c.src_out -= cut * c.speed
                c.fade_out = 0.0
                c.fade_in = min(c.fade_in, c.duration)
                shift_from, shift = c.end + cut - EPS, cut
            for o in self.clips:
                if o.track == c.track and o is not c and o.start >= shift_from:
                    o.start -= shift
            self.shift_markers(shift_from, -shift)
            moved += 1
        return moved

    # ---- anidar / desanidar ---------------------------------------------

    def _free_track(self, kind: str, preferred: Iterable[int], t0: float, t1: float,
                    ignore: Iterable[str] = ()) -> int:
        """La primera pista de `kind` libre en [t0, t1): primero las preferidas (en orden), luego las demás de abajo
        arriba y, si ninguna lo está, una nueva. Así anidar o desanidar nunca pisa clips que no son suyos."""
        ignore = set(ignore)
        own = [i for i in self.track_indices(kind)]

        def free(i: int) -> bool:
            return not self.tracks[i].locked and all(
                c.id in ignore or c.end <= t0 + EPS or c.start >= t1 - EPS for c in self.clips_on(i))
        for i in [p for p in preferred if p in own] + own:
            if free(i):
                return i
        return self.add_track(kind)

    def nest_clips(self, ids: Iterable[str], name: str = "") -> List[str]:
        """Anidar: cambia los clips por UN clip con una secuencia nueva que los contiene tal cual (mismas pistas y
        tiempos relativos), en vivo y sin renderizar. Si había sonido, el clip anidado lleva su parte de audio
        enlazada. Devuelve los ids de los clips anidados nuevos (video y/o audio)."""
        group = [c for c in self.clips if c.id in set(ids)]
        if not group:
            raise EditorError("Elige los clips que quieres anidar.")
        if any(self.tracks[c.track].locked for c in group):
            raise EditorError("Hay clips en una pista bloqueada: desbloquéala para anidar.")
        t0 = min(c.start for c in group)
        t1 = max(c.end for c in group)
        if t1 - t0 <= EPS:
            raise EditorError("Los clips elegidos no tienen duración.")
        used = sorted({c.track for c in group})
        inner_v = [i for i in used if self.tracks[i].kind == "video"]
        inner_a = [i for i in used if self.tracks[i].kind == "audio"]
        origin = (inner_v or [-1]) + (inner_a or [-1])
        tracks = []
        for i in origin:
            if i >= 0:
                t = self.tracks[i]
                tracks.append(Track(t.name, t.kind, enabled=t.enabled, solo=False, volume=t.volume, pan=t.pan))
            else:
                tracks.append(Track("V1" if not tracks else "A1", "video" if not tracks else "audio"))
        remap = {old: new for new, old in enumerate(origin) if old >= 0}
        inner = []
        for c in sorted(group, key=lambda c: (c.track, c.start)):
            d = copy.deepcopy(c)
            d.start -= t0
            d.track = remap[c.track]
            inner.append(d)
        seq_id = new_id()
        while seq_id in self.sequences:
            seq_id = new_id()
        n = len(self.sequences) + 1
        label = " ".join((name or "").split()) or f"Secuencia anidada {n}"
        self.sequences[seq_id] = {"name": label, "tracks": [track_data(t) for t in tracks],
                                  "clips": [asdict(c) for c in inner], "markers": [], "origin": origin}
        gone = {c.id for c in group}
        self.clips = [c for c in self.clips if c.id not in gone]
        length = t1 - t0
        link = new_id() if (inner_v and inner_a) else ""
        out: List[str] = []
        for kind, tracks_used in ((NEST, inner_v), (NEST_AUDIO, inner_a)):
            if not tracks_used:
                continue
            track = self._free_track("video" if kind == NEST else "audio", tracks_used[:1], t0, t1)
            clip = TClip(id=new_id(), kind=kind, track=track, start=t0, src_in=0.0, src_out=length, src_len=length,
                         name=label, nest=seq_id, link=link)
            self.clips.append(clip)
            out.append(clip.id)
        return out

    def nest_parts(self, clip_id: str) -> List[TClip]:
        """El clip anidado y su otra parte enlazada (video y audio de la misma secuencia)."""
        c = self.clip(clip_id)
        if c is None or c.kind not in NESTED:
            return []
        return [o for o in self.clips if o.kind in NESTED and o.nest == c.nest
                and (o.id == c.id or (c.link and o.link == c.link))]

    def unnest(self, clip_id: str) -> List[str]:
        """Desanidar: cambia el clip anidado (y su parte de audio enlazada) por los clips de dentro, en sus pistas
        originales y en el mismo sitio, solo el tramo que el clip mostraba. Si su pista original está ocupada por
        otros clips, van a la siguiente libre (nunca pisa nada). Lo que se puso AL clip anidado (efectos, movimiento,
        opacidad) no pasa a los clips. Devuelve los ids de los clips devueltos."""
        parts = self.nest_parts(clip_id)
        if not parts:
            raise EditorError("Ese clip no es una secuencia anidada.")
        seq_id = parts[0].nest
        child = self.sequence(seq_id)
        origin = list(self.sequences[seq_id].get("origin") or [])
        ignore = {p.id for p in parts}
        placed: List[TClip] = []
        links: Dict[str, str] = {}
        for p in parts:
            want = "audio" if p.kind == NEST_AUDIO else "video"
            window = child.cropped(p.src_in, p.src_out)          # solo lo que se veía, empezando en 0
            speed = p.speed if p.speed > EPS else 1.0
            by_track: Dict[int, List[TClip]] = {}
            for c in window.clips:
                if window.tracks[c.track].kind == want:
                    by_track.setdefault(c.track, []).append(c)
            for itrack in sorted(by_track):
                clips = by_track[itrack]
                a = min(p.start + c.start / speed for c in clips)
                b = max(p.start + c.end / speed for c in clips)
                pref = [origin[itrack]] if itrack < len(origin) and origin[itrack] >= 0 else []
                dest = self._free_track(want, pref, a, b, ignore)
                for c in clips:
                    d = copy.deepcopy(c)
                    d.id = new_id()
                    d.track = dest
                    d.start = p.start + c.start / speed
                    if abs(speed - 1.0) > 1e-9:
                        if d.kind in ("video", "audio", NEST, NEST_AUDIO):
                            d.speed = c.speed * speed
                        else:                                     # imagen, texto, ajuste: misma duración visible
                            d.src_out = d.src_in + c.duration / speed
                    if d.link:
                        d.link = links.setdefault(d.link, new_id())
                    placed.append(d)
                    ignore.add(d.id)
                    self.clips.append(d)
        self.clips = [c for c in self.clips if c.id not in {p.id for p in parts}]
        return [c.id for c in placed]

    def prune_sequences(self) -> int:
        """Quita las secuencias anidadas que ya no usa ningún clip (ni de fuera ni de otras anidadas). Solo en la
        secuencia principal: una anidada no ve los clips de fuera."""
        alive: Set[str] = set()
        for c in self.clips:
            if c.kind in NESTED and c.nest:
                alive |= self.nested_ids(c.nest)
        dead = [k for k in self.sequences if k not in alive]
        for k in dead:
            del self.sequences[k]
        return len(dead)

    def link_clips(self, ids: Iterable[str]) -> bool:
        """Enlaza los clips (se mueven y cortan juntos). Solo tiene sentido con 2 o más."""
        group = [c for c in self.clips if c.id in set(ids)]
        if len(group) < 2:
            return False
        link = new_id()
        for c in group:
            c.link = link
        return True

    def unlink_clips(self, ids: Iterable[str]) -> int:
        n = 0
        for c in self.clips:
            if c.id in set(ids) and c.link:
                c.link = ""
                n += 1
        return n

    def add_marker(self, t: float, name: str = "", color: str = "verde", comment: str = "", dur: float = 0.0,
                   kind: str = "comment") -> dict:
        marker = {"t": round(max(0.0, t), 4), "name": name, "color": color if color in CLIP_LABELS else "verde",
                  "comment": comment, "dur": round(max(0.0, dur), 4), "kind": kind if kind in MARKER_KINDS else "comment"}
        self.markers = sorted([m for m in self.markers if abs(m["t"] - marker["t"]) > EPS] + [marker],
                              key=lambda m: m["t"])
        return marker

    def update_marker(self, at: float, **fields) -> Optional[dict]:
        """Cambia nombre, color, comentario, duración o instante de un marcador."""
        m = next((m for m in self.markers if abs(m["t"] - at) <= 1e-3), None)
        if m is None:
            return None
        for key, value in fields.items():
            if key == "t":
                m["t"] = round(max(0.0, float(value)), 4)
            elif key == "dur":
                m["dur"] = round(max(0.0, float(value)), 4)
            elif key == "color":
                m["color"] = value if value in CLIP_LABELS else m.get("color", "verde")
            elif key in ("name", "comment"):
                m[key] = str(value)
            elif key == "kind":
                m["kind"] = value if value in MARKER_KINDS else m.get("kind", "comment")
            else:
                raise KeyError(f"Campo de marcador desconocido: {key}")
        self.markers.sort(key=lambda mk: mk["t"])
        return m

    def remove_marker(self, t: float) -> bool:
        before = len(self.markers)
        self.markers = [m for m in self.markers if abs(m["t"] - t) > 1e-3]
        return len(self.markers) != before

    def next_marker(self, t: float) -> Optional[float]:
        return next((m["t"] for m in self.markers if m["t"] > t + EPS), None)

    def prev_marker(self, t: float) -> Optional[float]:
        return next((m["t"] for m in reversed(self.markers) if m["t"] < t - EPS), None)

    def set_label(self, clip_ids, key: str) -> int:
        """Etiqueta de color de organización ("" la quita). Devuelve cuántos clips cambió."""
        if key and key not in CLIP_LABELS:
            raise KeyError(f"Etiqueta desconocida: {key}")
        ids = set(clip_ids)
        n = 0
        for c in self.clips:
            if c.id in ids and c.label != key:
                c.label = key
                n += 1
        return n

    def set_props(self, clip_id: str, **props) -> None:
        """Cambia propiedades de un clip (velocidad, volumen, fades, texto...)."""
        c = self.clip(clip_id)
        if c is None:
            return
        allowed = {"speed", "volume", "opacity", "fade_in", "fade_out", "name",
                   "text", "size", "color", "position", "box", "duration", "enabled", "anim",
                   "font", "bold", "italic"}
        bad = set(props) - allowed
        if bad:
            raise KeyError(f"Propiedad no editable: {', '.join(sorted(bad))}")

        group = [c]
        if "speed" in props:
            group = [g for g in self.clips if g.id in self.expand_linked([clip_id])]
            speed = _clamp(float(props["speed"]), 0.1, 16.0)
            for g in group:
                new_speed = speed if g.kind in TIMED else 1.0
                motion.scale_key_times(g, g.speed / new_speed)      # el mismo punto del medio, en otro instante
                g.speed = new_speed
        if "duration" in props and c.kind in ("image", "text", ADJUST):
            c.src_out = c.src_in + max(0.1, float(props["duration"]))
        if "volume" in props:
            c.volume = _clamp(float(props["volume"]), 0.0, 4.0)
        if "opacity" in props:
            c.opacity = _clamp(float(props["opacity"]), 0.0, 1.0)
        for key in ("name", "text", "color", "position", "font"):
            if key in props:
                setattr(c, key, str(props[key]))
        if "size" in props:
            c.size = int(_clamp(float(props["size"]), 8, 400))
        if "box" in props:
            c.box = bool(props["box"])
        for key in ("bold", "italic"):
            if key in props:
                setattr(c, key, bool(props[key]))
        if "anim" in props and c.kind == "text":
            c.anim = dict(props["anim"] or {})
        if "enabled" in props:
            for g in self.clips:
                if g.id in self.expand_linked([clip_id]):         # el par enlazado se activa/desactiva junto
                    g.enabled = bool(props["enabled"])
        if "fade_in" in props:
            c.fade_in = _clamp(float(props["fade_in"]), 0.0, c.duration)
        if "fade_out" in props:
            c.fade_out = _clamp(float(props["fade_out"]), 0.0, c.duration)

        gids = {g.id for g in group}
        for g in group:
            g.fade_in = min(g.fade_in, g.duration)
            g.fade_out = min(g.fade_out, g.duration)
            self._clear_range(g.track, g.start, g.end, ignore=gids)

    # ---- Controles del clip (movimiento, opacidad, volumen y keyframes) ----

    MOTION_OPS = ("set", "animate", "add", "remove", "interp", "move", "reset", "uniform")

    def motion_edit(self, clip_id: str, op: str, prop: str = "", t: float = 0.0, value=None,
                    interp: Optional[str] = None, new_t: Optional[float] = None) -> Optional[float]:
        """
        Edita una propiedad animable del clip (ver pyedit.motion). `t` es tiempo local del clip (s).
          set      cambia el valor; si la propiedad está animada crea/actualiza el keyframe de t
          animate  enciende (value=True) o apaga (False) el cronómetro de la propiedad
          add / remove / interp / move   keyframes
          reset    valor por defecto y sin keyframes
          uniform  candado de escala uniforme (value=True/False)
        """
        c = self.clip(clip_id)
        if c is None:
            raise KeyError(f"No existe el clip {clip_id}")
        if op not in self.MOTION_OPS:
            raise KeyError(f"Operación desconocida: {op}")
        if op == "uniform":
            if c.kind not in ("video", "image"):
                raise ValueError("Solo los videos e imágenes tienen escala.")
            c.uniform = bool(value)
            return None
        if prop not in motion.PROPS:
            raise KeyError(f"Propiedad desconocida: {prop}")
        if c.kind not in motion.PROPS[prop].kinds:
            raise ValueError(f"«{motion.PROPS[prop].label}» no existe en un clip de {c.kind}.")
        t = _clamp(float(t), -1e6, 1e6)
        if op == "set":
            motion.set_value(c, prop, float(value), t)
        elif op == "animate":
            motion.toggle_animation(c, prop, bool(value), t)
        elif op == "add":
            return motion.add_key(c, prop, t, None if value is None else float(value), interp)
        elif op == "remove":
            motion.remove_key(c, prop, t)
        elif op == "interp":
            motion.set_interp(c, prop, t, str(interp))
        elif op == "move":
            motion.move_key(c, prop, t, float(new_t if new_t is not None else t),
                            None if value is None else float(value))
        elif op == "reset":
            motion.reset_prop(c, prop)
        return None

    # ---- efectos ---------------------------------------------------------------

    def set_transition(self, clip_id: str, side: str, type: str = "", dur: float = transitions.DEFAULT_DURATION) -> bool:
        """Pone (o quita, si type == "") una transición en el inicio («in») o el final («out») de un clip de video/imagen.
        «out» con un clip pegado detrás es la transición de ENTRADA de ese clip. Devuelve False si no se pudo."""
        c = self.clip(clip_id)
        if c is None or c.kind not in ("video", "image") or side not in ("in", "out"):
            return False
        if type and type not in transitions.TYPES:
            raise KeyError(f"Transición desconocida: {type}")
        entry = transitions.clean({"type": type, "dur": dur}) if type else {}
        if side == "out":
            nxt = transitions.next_adjacent(self.clips, c)
            if nxt is not None:
                c.trans_out = {}
                nxt.trans_in = entry
                return True
            c.trans_out = entry
            return True
        c.trans_in = entry
        return True

    FX_OPS = ("add", "remove", "move", "set", "reset", "toggle", "replace", "look")

    def fx_edit(self, clip_id: str, op: str, fx_id: str = "", type: str = "", key: str = "", value=None,
                index: Optional[int] = None) -> Optional[str]:
        """
        Edita los efectos de UN clip (cada fragmento tiene los suyos). Operaciones:
          add      añade un efecto del tipo `type` (en `index` o al final) y devuelve su id
          remove   quita el efecto `fx_id`
          move     lo pasa a la posición `index` (el orden cambia el resultado)
          set      cambia el parámetro `key` a `value`
          reset    devuelve el efecto (o solo `key`) a sus valores por defecto
          toggle   enciende o apaga el efecto (`value` = True/False)
          replace  sustituye todos los efectos por la lista `value` (pegar atributos)
          look     aplica el look `value` de Cat Color (crea el efecto si falta)
        """
        c = self.clip(clip_id)
        if c is None:
            raise KeyError(f"No existe el clip {clip_id}")
        if op not in self.FX_OPS:
            raise KeyError(f"Operación desconocida: {op}")
        if not effects.supports(c.kind):
            raise ValueError("Los textos no admiten efectos.")
        media = effects.media_of_clip(c.kind)
        if op == "add":
            defn = effects.get(type)
            if defn is None:
                raise KeyError(f"Efecto desconocido: {type}")
            if defn.media != media:
                raise ValueError(f"«{defn.label}» es un efecto de {defn.media} y este clip es de {media}.")
            if defn.unique and any(e["type"] == type for e in c.effects):
                return next(e["id"] for e in c.effects if e["type"] == type)
            entry = effects.new_entry(type)
            pos = len(c.effects) if index is None else int(_clamp(index, 0, len(c.effects)))
            c.effects.insert(pos, entry)
            return entry["id"]
        if op == "replace":
            c.effects = [e for e in effects.clone_entries(value or []) if effects.get(e.get("type")) is not None
                         and effects.get(e["type"]).media == media]
            return None
        if op == "look":
            from . import catcolor
            entry = next((e for e in c.effects if e["type"] == "cat_color"), None)
            if entry is None:
                entry = effects.new_entry("cat_color")
                c.effects.append(entry)
            catcolor.apply_look(entry, str(value), float(entry.get("p", {}).get("mix", 100.0)))
            return entry["id"]
        entry = next((e for e in c.effects if e["id"] == fx_id), None)
        if entry is None:
            raise KeyError(f"El clip no tiene el efecto {fx_id}")
        if op == "remove":
            c.effects.remove(entry)
        elif op == "move":
            c.effects.remove(entry)
            c.effects.insert(int(_clamp(index if index is not None else len(c.effects), 0, len(c.effects))), entry)
        elif op == "set":
            effects.set_param(entry, key, value)
            entry.pop("look", None)
        elif op == "reset":
            if key:
                effects.reset_param(entry, key)
            else:
                entry["p"] = {}
                entry.pop("look", None)
        elif op == "toggle":
            entry["on"] = bool(value)
        return fx_id

    # ---- rango de exportación ------------------------------------------

    def cropped(self, a: float, b: float) -> "Project":
        """Copia del proyecto con solo el tramo [a, b) desplazado a empezar en 0."""
        p = self.clone()
        whole = [(c.track, c.start, c.end, c.fade_in, c.fade_out) for c in p.clips]
        p.split(a)
        p.split(b)
        keep = []
        for c in p.clips:
            if c.end <= a + EPS or c.start >= b - EPS:
                continue
            for track, s, e, fi, fo in whole:              # el trozo sigue en su punto del fundido (no lo pierde)
                if track == c.track and s - EPS <= c.start and c.end <= e + EPS and (fi > 0 or fo > 0):
                    if c.start > s + EPS or c.end < e - EPS:
                        c.fade_in, c.fade_out = fi, fo
                        c._fade_shift, c._fade_span = c.start - s, e - s
                    break
            c.start -= a
            keep.append(c)
        p.clips = keep
        p.seq_in = p.seq_out = None
        p.markers = []
        return p

    # ---- guardar / cargar ----------------------------------------------

    def to_dict(self) -> dict:
        data = asdict(self)
        data["tracks"] = [track_data(t) for t in self.tracks]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Project":
        data = dict(data)
        tracks = [Track(**{k: v for k, v in t.items() if k in _TRACK_FIELDS})
                  for t in data.pop("tracks", [])] or _default_tracks()
        clips = [TClip(**{k: v for k, v in c.items() if k in _TCLIP_FIELDS})
                 for c in data.pop("clips", [])]
        known = {f.name for f in fields(cls)} - {"tracks", "clips"}
        extra = {k: v for k, v in data.items() if k in known}
        return cls(tracks=tracks, clips=clips, **extra)

    def clone(self) -> "Project":
        return Project.from_dict(self.to_dict())

    def save(self, path: str) -> None:
        """Escribe primero un archivo temporal y lo cambia por el real al final: si el equipo se apaga a mitad,
        el proyecto anterior queda intacto en lugar de a medio escribir."""
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.to_dict(), fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    @classmethod
    def load(cls, path: str) -> "Project":
        try:
            with open(path, encoding="utf-8") as fh:
                return cls.from_dict(json.load(fh))
        except (OSError, ValueError, TypeError) as exc:
            raise EditorError(f"No se pudo abrir el proyecto: {exc}") from exc


# --------------------------------------------------------------------------
# Render
# --------------------------------------------------------------------------

def _ffmpeg_major_version() -> Optional[int]:
    try:
        out = subprocess.run([_bin("ffmpeg"), "-version"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", **NO_WINDOW).stdout
        m = re.search(r"ffmpeg version n?(\d+)", out)
        return int(m.group(1)) if m else None
    except (OSError, ValueError, EditorError):
        return None


def _filter_args(graph: str, workdir: str) -> List[str]:
    """Pasa el grafo en la línea de comandos; si es enorme (límite de Windows) usa un archivo."""
    if len(graph) < 20000:
        return ["-filter_complex", graph]
    with open(os.path.join(workdir, "graph.txt"), "w", encoding="utf-8") as fh:
        fh.write(graph)
    major = _ffmpeg_major_version()
    if major is not None and major < 7:
        return ["-filter_complex_script", "graph.txt"]
    return ["-/filter_complex", "graph.txt"]


# Exportar solo audio: extensión -> argumentos del codificador (reciben la tasa de bits elegida; ver pyedit.formats)
AUDIO_OUTPUT_CODECS = {ext: (lambda br, _ext=ext: formats.audio_only_args(_ext, br)) for ext in formats.AUDIO_ONLY}


def _default_video_args(output: str, crf: int, preset: str) -> List[str]:
    """Sin codificador elegido: el primero que admite el formato, en la CPU (H.264 en MP4/MOV/MKV, VP9 en WebM)."""
    codec = formats.VIDEO_CODECS.get(formats.ext_of(output), ("h264",))[0]
    return video_codec_args(CPU_ENCODERS.get(codec, "libx264"), crf, preset)


MAX_NEST_DEPTH = 8                     # secuencias anidadas dentro de anidadas: de sobra para cualquier montaje
VISUAL_RENDER = ("video", "image", "text", NEST, ADJUST)


class _Graph:
    """Lo que comparten todas las capas al armar el filter_complex (también las de dentro de una secuencia anidada):
    el comando con sus entradas, las partes del grafo y la pila de secuencias que se están componiendo."""

    def __init__(self, cmd: List[str], W: int, H: int, fps: str, scale: float, workdir: str,
                 hwaccel_args: Optional[List[str]], stills: Optional[Callable[["TClip"], Optional[str]]] = None):
        self.cmd, self.parts = cmd, []
        self.W, self.H, self.fps, self.scale, self.workdir = W, H, fps, scale, workdir
        self.hwaccel = list(hwaccel_args or [])
        self.stills = stills                    # clip -> su fotograma ya decodificado (o None); ver build_render_command
        self.n_inputs = 0
        self.stack: List[str] = []
        self._nests = 0

    def nest_prefix(self) -> str:
        self._nests += 1
        return f"q{self._nests}_"

    def enter(self, seq_id: str) -> None:
        if seq_id in self.stack:
            raise EditorError("Una secuencia anidada no puede contenerse a sí misma.")
        if len(self.stack) >= MAX_NEST_DEPTH:
            raise EditorError(f"Demasiados niveles de secuencias anidadas (como mucho {MAX_NEST_DEPTH}).")
        self.stack.append(seq_id)

    def leave(self) -> None:
        self.stack.pop()


def _mask_opts(opts: List[str]) -> List[str]:
    """Las mismas opciones de drawtext, pero todo en blanco (conservando la transparencia de cada color): dibujadas
    sobre negro dan la máscara de alfa del texto con su fondo y su borde."""
    out = []
    for o in opts:
        key, sep, value = o.partition("=")
        if sep and key in ("fontcolor", "boxcolor", "bordercolor"):
            alpha = value.partition("@")[2]
            o = f"{key}=white" + (f"@{alpha}" if alpha else "")
        out.append(o)
    return out


def _missing_media(proj: "Project", seen: Optional[Set[str]] = None) -> Set[str]:
    """Archivos que faltan, también dentro de las secuencias anidadas."""
    seen = set() if seen is None else seen
    out = {c.path for c in proj.clips if c.kind in FILE_BASED and not os.path.isfile(c.path)}
    for c in proj.clips:
        if c.kind in NESTED and c.nest in proj.sequences and c.nest not in seen:
            seen.add(c.nest)
            out |= _missing_media(proj.sequence(c.nest), seen)
    return out


def fade_window(c, dur: float) -> Tuple[float, float]:
    """(segundos ya pasados del clip original, duración del clip original). Un trozo de un rango (`cropped`: vista
    previa desde el cabezal, exportar entrada/salida) sigue en el punto de su fundido donde estaba, no lo reinicia."""
    return float(getattr(c, "_fade_shift", 0.0)), float(getattr(c, "_fade_span", dur))


def _fade_filters(c, dur: float, audio: bool = False) -> List[str]:
    """Filtros de fundido de entrada y salida del clip (desde / hacia negro con transparencia, o el sonido)."""
    shift, span = fade_window(c, dur)
    name, extra = ("afade", "") if audio else ("fade", ":alpha=1")
    out = []
    if c.fade_in > 0 and shift < c.fade_in - EPS:
        out.append(f"{name}=t=in:st=0:d={c.fade_in:.3f}{extra}")
    if c.fade_out > 0 and shift + dur > span - c.fade_out + EPS:
        out.append(f"{name}=t=out:st={max(span - c.fade_out, 0):.3f}:d={c.fade_out:.3f}{extra}")
    if out and shift > EPS:                         # el reloj del trozo empieza donde iba el del clip entero
        pts = "asetpts" if audio else "setpts"
        out = [f"{pts}=PTS+{shift:.6f}/TB", *out, f"{pts}=PTS-STARTPTS"]
    return out


def _compose_video(proj: "Project", g: _Graph, total: float, prefix: str = "", transparent: bool = False,
                   layers: bool = True) -> str:
    """Lienzo (negro, o transparente dentro de una secuencia anidada) + las capas por orden de pista. Devuelve la
    etiqueta del resultado."""
    W, H, fps, scale, parts = g.W, g.H, g.fps, g.scale, g.parts
    if transparent:
        parts.append(f"color=c=black@0:s={W}x{H}:r={fps}:d={total:.3f},format=yuva420p[{prefix}base]")
    else:
        parts.append(f"color=c=black:s={W}x{H}:r={fps}:d={total:.3f},format=yuv420p[{prefix}base]")
    cur = f"[{prefix}base]"
    visual = sorted((c for c in proj.clips
                     if c.kind in VISUAL_RENDER and c.enabled and proj.track_active(c.track) and layers),
                    key=lambda c: (c.track, c.start))
    trans_plan = transitions.plan([c for c in visual if c.kind in ("video", "image", NEST)])
    for n, c in enumerate(visual):
        dur = c.duration
        if dur <= EPS:
            continue
        k = f"{prefix}{n}"
        label = f"[ov{k}]"
        if c.kind == "text":
            fname = f"text{k}.txt"
            # newline="\n": con \r\n FFmpeg dibuja una línea vacía de más entre cada línea
            with open(os.path.join(g.workdir, fname), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(c.text)
            x, y = _POS.get(c.position, _POS["center"])
            opts = []
            font = fonts.font_file(c.font, c.bold, c.italic) if (c.font or not c.bold or c.italic) else None
            font = font or default_font()                                # Arial negrita: la de siempre
            if font:
                opts.append(f"fontfile='{_fpath(font)}'")
            size = max(8, int(c.size * scale))
            grow = easycap.scale_expr(c.anim, c.start, dur)              # EasyCap: el texto entra con un rebote
            shift, span = fade_window(c, dur)
            fade = easycap.alpha_expr(c.anim, c.start, dur, c.fade_in, c.fade_out, fade_shift=shift, fade_span=span)
            tv = f"(t-{c.start:.3f})"                                   # Controles: desplazamiento y escala (seguimiento)
            zoom = motion.to_expr(c, "scale", tv, dur, 0.01) if motion.is_animated(c, "scale") else \
                (f"{motion.base_value(c, 'scale') / 100.0:.6g}" if abs(motion.base_value(c, "scale") - 100.0) > 1e-6 else "")
            if zoom:
                grow = f"({grow})*({zoom})" if grow else f"({zoom})"
            if motion.is_animated(c, "pos_x") or abs(motion.base_value(c, "pos_x")) > 1e-9:
                x = f"({x})+({motion.to_expr(c, 'pos_x', tv, dur)})*w"
            if motion.is_animated(c, "pos_y") or abs(motion.base_value(c, "pos_y")) > 1e-9:
                y = f"({y})+({motion.to_expr(c, 'pos_y', tv, dur)})*h"
            opts += [f"textfile={fname}", "expansion=none",
                     f"fontsize='max(8,{size}*{grow})'" if grow else f"fontsize={size}", f"fontcolor={c.color}",
                     f"x='{x}'", f"y='{y}'",
                     f"enable='between(t,{c.start:.3f},{c.end:.3f})'"]
            if motion.is_animated(c, "opacity") or motion.base_value(c, "opacity") < 1.0 - 1e-6:
                op = motion.to_expr(c, "opacity", tv, dur)                # opacidad con keyframes de Propiedades
                fade = f"({fade})*({op})" if fade else op
            if fade:
                opts.append(f"alpha='{fade}'")
            if c.box:
                opts += ["box=1", "boxcolor=black@0.5", f"boxborderw={max(4, int(16 * scale))}"]
            else:
                opts += ["borderw=3", "bordercolor=black@0.8"]
            if not transparent:
                parts.append(f"{cur}drawtext={':'.join(opts)}{label}")
            else:
                # Sobre un lienzo transparente drawtext no deja bien la transparencia del fondo: se dibuja el texto
                # en negro opaco y, aparte, su máscara en blanco; juntos dan la capa con el alfa exacto.
                canvas = f"color=c=black:s={W}x{H}:r={fps}:d={total:.3f}"
                parts.append(f"{canvas},format=yuv420p,drawtext={':'.join(opts)}[tc{k}]")
                parts.append(f"{canvas},format=gray,drawtext={':'.join(_mask_opts(opts))}[tm{k}]")
                parts.append(f"[tc{k}][tm{k}]alphamerge,format=yuva420p[tl{k}]")
                parts.append(f"{cur}[tl{k}]overlay=format=auto:eof_action=pass{label}")
            cur = label
            continue

        if c.kind == "video":
            still = (g.stills(c) if g.stills is not None and not prefix and c.id not in trans_plan
                     and dur <= 1.5 / max(1.0, proj.fps) else None)
            if still:                           # un solo fotograma: el ya decodificado (mismos píxeles, sin buscar)
                g.cmd += ["-i", still]
            else:
                g.cmd += [*g.hwaccel, "-ss", f"{c.src_in:.3f}", "-t", f"{c.src_out - c.src_in:.3f}",
                          "-i", os.path.abspath(c.path)]
            chain = [f"[{g.n_inputs}:v:0]setpts=(PTS-STARTPTS)/{c.speed:.5f}"]
            g.n_inputs += 1
        elif c.kind == "image":
            g.cmd += ["-loop", "1", "-framerate", fps, "-t", f"{dur:.3f}",
                      "-i", os.path.abspath(c.path)]
            chain = [f"[{g.n_inputs}:v:0]setpts=PTS-STARTPTS"]
            g.n_inputs += 1
        elif c.kind == NEST:                    # la secuencia de dentro, compuesta en vivo sobre transparente
            inner = _nested_video(proj, c, g)
            chain = [f"{inner}trim=start={c.src_in:.3f}:end={c.src_out:.3f}",
                     f"setpts=(PTS-STARTPTS)/{c.speed:.5f}"]
        else:                                   # capa de ajuste: su «imagen» es todo lo de debajo en su tramo
            if not (effects.has_video_effects(c) or layer.needs_motion(c)):
                continue                        # sin efectos ni movimiento no cambia nada
            under, own = f"[ua{k}]", f"[ub{k}]"
            parts.append(f"{cur}split=2{under}{own}")
            cur = under
            chain = [f"{own}trim=start={c.start:.3f}:end={c.end:.3f}", "setpts=PTS-STARTPTS"]

        fx = effects.has_video_effects(c)
        anim_op = motion.is_animated(c, "opacity")
        moving = layer.needs_motion(c) or (fx and anim_op)
        layered = moving or fx or c.kind in (NEST, ADJUST)   # anidada y ajuste conservan su transparencia
        static_op = (not anim_op) and c.opacity < 0.999
        needs_alpha = c.fade_in > 0 or c.fade_out > 0 or static_op or anim_op or layered
        if layered:       # la imagen queda del tamaño ajustado (sin barras) para poder escalarla, moverla o aplicarle efectos
            chain += [f"scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                      "setsar=1", f"fps={fps}", f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS"]
            if fx:
                parts.append(",".join(chain) + f"[fi{k}]")
                fx_parts, fx_out = effects.video_chain(c, f"[fi{k}]", k, effects.Ctx(W, H, fps, dur, scale))
                parts += fx_parts
                chain = [f"{fx_out}format=yuva420p"]
            else:
                chain.append("format=yuva420p")
        else:
            chain += [
                f"scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black",
                "setsar=1", f"fps={fps}", f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS",
                "format=yuva420p" if needs_alpha else "format=yuv420p",
            ]
        chain += _fade_filters(c, dur)
        if static_op:
            chain.append(f"colorchannelmixer=aa={c.opacity:.3f}")
        ox, oy = "0", "0"
        eval_arg = ""
        if moving:
            parts.append(",".join(chain) + f"[ly{k}]")
            extra, last, ox, oy = layer.transformed_layer(c, f"[ly{k}]", k, W, H, fps, dur, c.start)
            parts += extra
            parts.append(f"{last}setpts=PTS+{c.start:.3f}/TB[cv{k}]")
            eval_arg = "eval=frame:"
            ox, oy = f"'{ox}'", f"'{oy}'"
        elif fx:          # con efectos pero sin movimiento: la capa va centrada en el encuadre
            chain.append(f"setpts=PTS+{c.start:.3f}/TB")
            parts.append(",".join(chain) + f"[cv{k}]")
            ox, oy = "'(main_w-overlay_w)/2'", "'(main_h-overlay_h)/2'"
        elif anim_op:
            parts.append(",".join(chain) + f"[ly{k}]")
            parts += layer.opacity_parts(f"[ly{k}]", f"[lo{k}]", k, c, W, H, fps, dur)
            parts.append(f"[lo{k}]setpts=PTS+{c.start:.3f}/TB[cv{k}]")
        else:
            chain.append(f"setpts=PTS+{c.start:.3f}/TB")
            parts.append(",".join(chain) + f"[cv{k}]")
        win0, win1, cvl = c.start, c.end, f"[cv{k}]"
        pl = trans_plan.get(c.id)
        if pl is not None:                      # transición: márgenes congelados, máscara de alfa y/o desplazamiento
            tparts, cvl, tx, ty, win0, win1 = transitions.layer_parts(c, pl, f"[cv{k}]", k, W, H, fps)
            parts += tparts
            if tx or ty:
                bx, by = ox.strip("'"), oy.strip("'")
                ox = f"'({bx})+({tx or '0'})'"
                oy = f"'({by})+({ty or '0'})'"
                eval_arg = "eval=frame:"
        parts.append(f"{cur}{cvl}overlay=x={ox}:y={oy}:{eval_arg}eof_action=pass:format=auto:"
                     f"enable='between(t,{win0:.3f},{win1:.3f})'{label}")
        cur = label
    return cur


def _nested_video(proj: "Project", c: TClip, g: _Graph) -> str:
    child = proj.sequence(c.nest)
    g.enter(c.nest)
    try:
        return _compose_video(child, g, max(child.duration, c.src_out, 0.04), g.nest_prefix(), transparent=True)
    finally:
        g.leave()


def _compose_audio(proj: "Project", g: _Graph, total: float, prefix: str = "", layers: bool = True) -> List[str]:
    """Silencio base + cada clip que suena con su retardo. Devuelve las etiquetas a mezclar."""
    parts = g.parts
    parts.append(f"anullsrc=r=48000:cl=stereo:d={total:.3f},"
                 f"aformat=sample_fmts=fltp:channel_layouts=stereo[{prefix}asil]")
    labels = [f"[{prefix}asil]"]
    clips = sorted((c for c in proj.clips if c.kind in SOUND and c.enabled and proj.track_active(c.track) and layers),
                   key=lambda c: (c.track, c.start))
    for n, c in enumerate(clips):
        dur = c.duration
        if dur <= EPS:
            continue
        k = f"{prefix}{n}"
        if c.kind == NEST_AUDIO:                # la mezcla de la secuencia anidada
            inner = _nested_audio(proj, c, g)
            chain = [f"{inner}atrim=start={c.src_in:.3f}:end={c.src_out:.3f}", "asetpts=PTS-STARTPTS",
                     *_atempo_chain(c.speed)]
        else:
            g.cmd += ["-ss", f"{c.src_in:.3f}", "-t", f"{c.src_out - c.src_in:.3f}", "-i", os.path.abspath(c.path)]
            chain = [f"[{g.n_inputs}:a:0]asetpts=PTS-STARTPTS", *_atempo_chain(c.speed)]
            g.n_inputs += 1
        if motion.is_animated(c, "volume"):
            chain.append(f"volume=volume='{motion.to_expr(c, 'volume', 't', dur)}':eval=frame")
        elif abs(c.volume - 1.0) > 1e-6:
            chain.append(f"volume={c.volume:.3f}")
        chain += ["aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo",
                  *effects.audio_filters(c), "aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo"]
        tr = proj.tracks[c.track]
        if abs(tr.volume - 1.0) > 1e-6:
            chain.append(f"volume={tr.volume:.4f}")
        if abs(tr.pan) > 1e-6:
            chain.append(f"stereotools=balance_out={_clamp(tr.pan, -1.0, 1.0):.3f}")
        chain += [f"apad=whole_dur={dur:.3f}", f"atrim=duration={dur:.3f}", "asetpts=PTS-STARTPTS"]
        chain += _fade_filters(c, dur, audio=True)
        ms = int(round(c.start * 1000))
        chain.append(f"adelay={ms}|{ms}")
        parts.append(",".join(chain) + f"[au{k}]")
        labels.append(f"[au{k}]")
    return labels


def _nested_audio(proj: "Project", c: TClip, g: _Graph) -> str:
    child = proj.sequence(c.nest)
    g.enter(c.nest)
    try:
        prefix = g.nest_prefix()
        labels = _compose_audio(child, g, max(child.duration, c.src_out, 0.04), prefix)
        out = f"[{prefix}amix]"
        g.parts.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:dropout_transition=0:"
                       f"normalize=0{out}")
        return out
    finally:
        g.leave()


def build_render_command(project: Project, output: str, workdir: str,
                         crf: int = 20, preset: str = "medium", scale: float = 1.0,
                         audio_bitrate: Optional[str] = None,
                         in_out: Optional[Tuple[float, float]] = None,
                         video_args: Optional[List[str]] = None,
                         hwaccel_args: Optional[List[str]] = None,
                         fallback_video_args: Optional[List[str]] = None,
                         gif_fps: Optional[float] = None,
                         audio_rate: Optional[int] = None,
                         audio_channels: Optional[int] = None,
                         audio_bits: Optional[int] = None,
                         stream: str = "",
                         stills: Optional[Callable[[TClip], Optional[str]]] = None):
    """
    Devuelve (comando_ffmpeg, duración_total). Arma un solo filter_complex.

    stream: "" = exportación normal. «video» / «audio» = el mismo montaje, pero solo esa mitad y en crudo por la salida
    estándar (video rgb24 o audio s16le estéreo a 48 kHz): lo usa el servidor de fotogramas de los monitores.

    video_args: argumentos del codificador de video (-c:v …); por defecto el códec del formato en la CPU con crf/preset.
    audio_bitrate: «192k»…; None = la de siempre de ese audio (pyedit.formats).
    gif_fps: imágenes por segundo de un GIF (como mucho las de la secuencia y 25).
    audio_rate / audio_channels / audio_bits: 44100 o 48000 (None = 48000), 1 = mono (None = estéreo) y 24 bits para el
    PCM (None = 16). Solo cambian el archivo exportado; los monitores siguen a 48 kHz estéreo.
    hwaccel_args: se anteponen a cada entrada de video (p. ej. ["-hwaccel", "cuda"] para NVDEC).
    fallback_video_args: solo los usa render_project (reintento en CPU si el codificador por GPU falla).
    stills: solo para componer UN fotograma (el monitor, al arrastrar un valor): clip de video -> archivo con su fotograma
    ya decodificado (sin pérdida, ver pyedit.framesrv) o None. Ahorra buscar y decodificar en el original.
    """
    proj = project
    lead = 0.0                                      # segundos de más al principio (se quitan al final del grafo)
    total = project.duration
    if in_out is not None:
        a, b = in_out
        if b - a <= EPS:
            raise EditorError("El rango de exportación está vacío.")
        # un borde dentro de una transición la acortaría: se compone un poco más y se recorta lo que sobra
        a2, b2 = transitions.safe_range(project.clips, a, b, project.fps)
        proj = project.cropped(a2, b2)
        lead = a - a2
        total = min(proj.duration - lead, b - a)
    if total <= EPS:
        raise EditorError("La secuencia está vacía: agrega clips a la línea de tiempo.")

    missing = sorted(_missing_media(proj))
    W = max(2, int(proj.width * scale) // 2 * 2)
    H = max(2, int(proj.height * scale) // 2 * 2)
    fps = _fps_expr(proj.fps)

    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-nostdin"]
    if not stream:
        cmd += ["-progress", "pipe:1", "-nostats"]
    g = _Graph(cmd, W, H, fps, scale, workdir, hwaccel_args, stills)
    parts = g.parts

    # --- video: lienzo negro + capas por orden de pista (las secuencias anidadas se componen dentro) ---
    vout = _compose_video(proj, g, total + lead, layers=stream != "audio")
    if lead > EPS:
        parts.append(f"{vout}trim=start_frame={int(round(lead * proj.fps))},setpts=PTS-STARTPTS[vlead]")
        vout = "[vlead]"

    # --- audio: silencio base + cada clip que suena con su retardo ---------
    audio_labels = _compose_audio(proj, g, total + lead, layers=stream != "video")
    parts.append(f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=first:"
                 f"dropout_transition=0:normalize=0"
                 f"{',volume=%.4f' % proj.master_volume if abs(proj.master_volume - 1.0) > 1e-6 else ''}"
                 f",alimiter=limit=0.97"
                 f"{',atrim=start_sample=%d,asetpts=PTS-STARTPTS' % round(lead * 48000) if lead > EPS else ''}[aout]")

    audio_file = not stream and formats.is_audio_only(output)              # exportar solo el sonido
    gif = not stream and formats.is_gif(output)                            # GIF animado: sin sonido
    if stream == "video":
        parts.append("[aout]anullsink")
    elif stream == "audio" or audio_file:
        parts.append(f"{vout}nullsink")
    elif gif:
        parts.append("[aout]anullsink")
        parts.append(formats.gif_chain(vout, min(proj.fps, gif_fps or formats.GIF_MAX_FPS, formats.GIF_MAX_FPS)))
    cmd += _filter_args(";".join(parts), workdir)
    if stream == "video":
        cmd += ["-map", vout, "-an", "-f", "rawvideo", "-pix_fmt", "rgb24", "-t", f"{total:.3f}", "pipe:1"]
        return cmd, total
    if stream == "audio":
        cmd += ["-map", "[aout]", "-vn", "-f", "s16le", "-ar", "48000", "-ac", "2", "-t", f"{total:.3f}", "pipe:1"]
        return cmd, total
    if audio_file:
        cmd += ["-map", "[aout]", "-vn", *formats.audio_only_args(output, audio_bitrate, audio_bits),
                *formats.sample_args(output, audio_rate, audio_channels),
                *formats.container_args(output, project.name), "-t", f"{total:.3f}", output]
        return cmd, total
    from .budget import current as _budget
    threads = _budget().export_threads                             # equipos ligeros: dejar un núcleo libre
    if gif:
        cmd += ["-map", "[gif]", "-an", *(["-threads", str(threads)] if threads > 0 else []), "-loop", "0",
                "-t", f"{total:.3f}", output]
        return cmd, total
    vargs = video_args or _default_video_args(output, crf, preset)
    cmd += ["-map", vout, "-map", "[aout]", *(["-threads", str(threads)] if threads > 0 else []), *vargs,
            *formats.audio_args(output, audio_bitrate, vargs, audio_bits),
            *formats.sample_args(output, audio_rate, audio_channels, vargs),
            *formats.container_args(output), "-t", f"{total:.3f}", output]       # sin título: igual que siempre
    return cmd, total


def render_project(project: Project, output: str,
                   on_progress: Optional[Callable[[float], None]] = None,
                   should_cancel: Optional[Callable[[], bool]] = None,
                   in_out: Optional[Tuple[float, float]] = None,
                   **options) -> str:
    """
    Exporta la secuencia a un archivo. on_progress recibe 0.0-1.0.
    should_cancel se consulta periódicamente; si devuelve True se aborta (RenderCancelled).
    """
    enhance = options.pop("enhance", None)
    on_status = options.pop("on_status", None)
    on_stats = options.pop("on_stats", None)
    enhancer = options.pop("enhancer", None)
    if enhance is not None and getattr(enhance, "enabled", False):
        from .enhance.export import render_enhanced        # importación tardía: la mejora es opcional
        return render_enhanced(project, output, enhance, on_progress=on_progress, should_cancel=should_cancel,
                               in_out=in_out, on_status=on_status, on_stats=on_stats, enhancer=enhancer, **options)
    fallback = options.pop("fallback_video_args", None)
    if fallback:
        try:
            return render_project(project, output, on_progress, should_cancel, in_out, **options)
        except RenderCancelled:
            raise
        except EditorError as exc:                         # el codificador por GPU falló: reintenta en CPU
            logging.warning("Falló el codificador por GPU, reintentando con la CPU: %s", exc)
            retry = dict(options)
            retry["video_args"] = fallback
            retry["hwaccel_args"] = []
            return render_project(project, output, on_progress, should_cancel, in_out, **retry)
    out = os.path.abspath(os.fspath(output))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cancelled = False
    with tempfile.TemporaryDirectory(prefix="pyedit_") as work:
        cmd, total = build_render_command(project, out, work, in_out=in_out, **options)
        errors: deque = deque(maxlen=30)
        with subprocess.Popen(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", **NO_WINDOW) as proc:
            for raw in proc.stdout:
                line = raw.strip()
                key, _, value = line.partition("=")
                if key in ("out_time_us", "out_time_ms"):
                    try:
                        seconds = int(value) / 1_000_000
                    except ValueError:
                        seconds = None
                    if seconds is not None and on_progress and total > 0:
                        on_progress(max(0.0, min(seconds / total, 1.0)))
                elif key in _PROGRESS_KEYS or key.startswith("stream_"):
                    pass
                elif line:
                    errors.append(line)
                if should_cancel and should_cancel():
                    cancelled = True
                    proc.terminate()
                    break
            code = proc.wait()      # al salir del with, se cierran las tuberías
    if cancelled:
        try:
            os.remove(out)
        except OSError:
            pass
        raise RenderCancelled("Exportación cancelada.")
    if code != 0:
        raise EditorError("FFmpeg falló:\n" + "\n".join(errors))
    if on_progress:
        on_progress(1.0)
    return out
