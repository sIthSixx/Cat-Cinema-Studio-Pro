"""
Controlador del editor: proyecto + selección + cabezal + deshacer/rehacer.

NO usa Qt. Las vistas se suscriben con `subscribe(callback)` y reciben el nombre del
evento: "project" (cambió la secuencia), "drag" (cambio en vivo mientras se arrastra),
"selection", "playhead", "tool", "media" (panel de medios), "title".
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import sys
from contextlib import contextmanager
from dataclasses import asdict
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from pyedit import EditorError, Project, probe
from pyedit.core import MediaInfo
from pyedit.project import (DEFAULT_IMAGE_DURATION, DEFAULT_TEXT_DURATION, EPS, TClip,
                            is_image, new_id)
from pyedit.kinds import ADJUST, NESTED

ADJUST_DEFAULT_DURATION = 5.0          # segundos de una capa de ajuste nueva sin marcas I/O

Listener = Callable[[str], None]

# Nombre (en español) de cada paso del panel Historial según el método que lo provocó.
HISTORY_LABELS = {
    "relink_media": "Volver a enlazar medios", "close_gap": "Cerrar hueco", "set_speed": "Velocidad", "freeze_frame": "Fotograma congelado",
    "insert_media": "Insertar medio", "razor": "Cuchilla", "split_at_playhead": "Añadir edición",
    "delete_selection": "Borrar", "unlink_selection": "Desenlazar", "set_props": "Cambiar propiedades",
    "edit_motion": "Controles del clip", "add_text": "Añadir texto", "import_srt": "Importar subtítulos",
    "add_subtitles": "Subtítulos", "apply_easycap": "EasyCap", "remove_easycap": "Quitar EasyCap",
    "build_montage": "EasyCut", "nudge": "Empujar clips", "fill_frame": "Rellenar el cuadro",
    "make_vertical": "Secuencia vertical 9:16", "place_highlights": "Cat Clipper",
    "apply_reframe": "Reencuadre automático",
    "toggle_track": "Cambiar pista", "add_track": "Añadir pista", "remove_track": "Quitar pista",
    "rename_track": "Renombrar pista", "paste": "Pegar", "paste_insert": "Pegar insertando",
    "set_seq_in": "Marcar entrada", "set_seq_out": "Marcar salida", "clear_seq_range": "Borrar entrada y salida",
    "clear_seq_in": "Borrar entrada", "clear_seq_out": "Borrar salida", "lift_range": "Levantar",
    "extract_range": "Extraer", "ripple_trim_previous": "Recorte ripple", "ripple_trim_next": "Recorte ripple",
    "extend_edit": "Extender edición", "add_edit_all_tracks": "Añadir edición a todas las pistas",
    "toggle_link": "Enlazar / desenlazar", "toggle_enable": "Activar / desactivar clip",
    "mark_clip": "Marcar clip", "mark_selection": "Marcar selección", "add_marker": "Añadir marcador",
    "delete_marker": "Borrar marcador", "clear_markers": "Borrar marcadores", "edit_marker": "Editar marcador",
    "edit_fx": "Efectos", "set_track_mix": "Mezclador de pistas", "set_master_volume": "Volumen general",
    "set_notes": "Notas del proyecto", "set_media_meta": "Metadatos del medio",
    "set_transition": "Transición", "apply_effect_to_selection": "Aplicar efecto",
}


class Controller:
    MAX_UNDO = 100

    def __init__(self, project: Optional[Project] = None):
        self.project: Project = project or Project()
        self.selection: Set[str] = set()
        self.gap: Optional[Tuple[int, float, float]] = None      # hueco seleccionado: (pista, inicio, fin)
        self.playhead: float = 0.0
        self.path: Optional[str] = None
        self.dirty: bool = False
        self.tool: str = "select"            # "select" | "razor" | "track_forward" | "ripple" | "rolling" | "rate" | "slip" | "slide" | "hand" | "zoom"
        self.snap_enabled: bool = True
        # La interfaz lo activa: el primer video de una secuencia vacía fija su resolución y fps.
        # size_locked=True (el usuario eligió la resolución a propósito) lo desactiva.
        self.auto_sequence: bool = False
        self.size_locked: bool = False
        self._undo: List[str] = []
        self._redo: List[str] = []
        self._undo_labels: List[str] = []       # nombre de cada paso (panel Historial), en paralelo a _undo
        self._redo_labels: List[str] = []
        self._listeners: List[Listener] = []
        self._info: Dict[str, MediaInfo] = {}
        self._clipboard: List[Tuple[dict, float]] = []
        self._nest_stack: List[dict] = []      # secuencias de fuera mientras se edita una anidada

    # ---- eventos -------------------------------------------------------

    def subscribe(self, fn: Listener) -> None:
        self._listeners.append(fn)

    def notify(self, event: str = "project") -> None:
        for fn in list(self._listeners):
            fn(event)

    # ---- información de medios ----------------------------------------

    def info(self, path: str) -> MediaInfo:
        key = os.path.abspath(path)
        if key not in self._info:
            self._info[key] = probe(path)
        return self._info[key]

    # ---- instantáneas / deshacer --------------------------------------

    def snapshot(self) -> str:
        return json.dumps(self.project.to_dict(), separators=(",", ":"))

    def _load_snapshot(self, snap: str) -> None:
        keep = (self.project.media, self.project.bins, self.project.media_bin)   # el panel Proyecto no se deshace
        heights = [(t.kind, t.height_scale) for t in self.project.tracks]       # ni el alto de las pistas (es vista)
        self.project = Project.from_dict(json.loads(snap))
        self.project.media, self.project.bins, self.project.media_bin = keep
        if [t.kind for t in self.project.tracks] == [k for k, _ in heights]:
            for t, (_, scale) in zip(self.project.tracks, heights):
                t.height_scale = scale
        if self._nest_stack:                  # dentro de una anidada: las secuencias son las del proyecto principal
            outer = self._nest_stack[-1]["parent"]
            self.project.sequences = outer.sequences
            self.project.media_meta = outer.media_meta
            self.project.width, self.project.height, self.project.fps = outer.width, outer.height, outer.fps
        alive = {c.id for c in self.project.clips}
        self.selection &= alive

    def _push_undo(self, before: str, label: str = "Edición") -> None:
        self._undo.append(before)
        self._undo_labels.append(label)
        del self._undo[:-self.MAX_UNDO]
        del self._undo_labels[:-self.MAX_UNDO]
        self._redo.clear()
        self._redo_labels.clear()

    def history(self) -> Tuple[List[str], str, List[str]]:
        """(pasos hechos, estado actual, pasos deshechos) con su nombre, para el panel Historial."""
        return list(self._undo_labels), (self._undo_labels[-1] if self._undo_labels else "Estado inicial"), \
            list(reversed(self._redo_labels))

    def history_jump(self, index: int) -> None:
        """Lleva el proyecto al paso `index` del historial (0 = estado inicial; len(hechos) = el actual)."""
        done = len(self._undo)
        total = done + len(self._redo)
        index = max(0, min(index, total))
        while len(self._undo) > index:
            self.undo()
        while len(self._undo) < index and self._redo:
            self.redo()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        if not self._undo:
            return
        self._redo.append(self.snapshot())
        self._redo_labels.append(self._undo_labels.pop())
        self._load_snapshot(self._undo.pop())
        self.dirty = True
        self.notify("project")

    def redo(self) -> None:
        if not self._redo:
            return
        self._undo.append(self.snapshot())
        self._undo_labels.append(self._redo_labels.pop())
        self._load_snapshot(self._redo.pop())
        self.dirty = True
        self.notify("project")

    @contextmanager
    def transaction(self, label: Optional[str] = None):
        """Agrupa cambios en UN paso de deshacer. Si algo falla, revierte. `label` aparece en el panel Historial."""
        if label is None:
            label = HISTORY_LABELS.get(sys._getframe(2).f_code.co_name, "Edición")
        before = self.snapshot()
        try:
            yield
        except Exception:
            self._load_snapshot(before)
            raise
        if self.snapshot() != before:
            self._push_undo(before, label)
            self.dirty = True
            self.notify("project")

    # ---- arrastres (cambio en vivo; un solo paso de deshacer al soltar) -----

    def begin_drag(self) -> str:
        return self.snapshot()

    def apply_drag(self, token: str, fn: Callable[[Project], None]) -> None:
        self._load_snapshot(token)
        fn(self.project)
        self.notify("drag")

    def end_drag(self, token: str, label: str = "Mover / ajustar") -> bool:
        if self.snapshot() != token:
            self._push_undo(token, label)
            self.dirty = True
            self.notify("project")
            return True
        return False

    def cancel_drag(self, token: str) -> None:
        self._load_snapshot(token)
        self.notify("project")

    # ---- alto de las pistas: vista, no edición ----------------------------

    def set_track_heights(self, indices: Iterable[int], scale: float, live: bool = False) -> bool:
        """Alto propio de unas pistas (borde de abajo de su cabecera, o doble clic en ella). Es vista, no edición: la
        imagen y el sonido no cambian, así que no entra en deshacer ni avisa como cambio de la secuencia (el visor no
        recompone nada y la vista previa renderizada sigue valiendo). Se guarda con el proyecto. `live`: mientras se
        arrastra, sin avisar (al soltar, `track_heights_done`). True si cambió algo."""
        before = [t.height_scale for t in self.project.tracks]
        self.project.set_track_height_scale(list(indices), scale)
        changed = [t.height_scale for t in self.project.tracks] != before
        if changed and not live:
            self.track_heights_done()
        return changed

    def track_heights_done(self) -> None:
        """Cambió el alto de alguna pista: el proyecto queda «sin guardar» y nada más."""
        self.dirty = True
        self.notify("title")

    # ---- selección / cabezal / herramientas ---------------------------

    def select(self, ids: Iterable[str], additive: bool = False, toggle: bool = False) -> None:
        ids = set(ids)
        self.gap = None
        if ids:
            ids = self.project.expand_linked(ids)
        if toggle:
            if ids and ids <= self.selection:
                self.selection -= ids
            else:
                self.selection |= ids
        elif additive:
            self.selection |= ids
        else:
            self.selection = ids
        self.notify("selection")

    def select_gap(self, track: int, t: float) -> bool:
        """Selecciona el hueco vacío de la pista `track` que contiene t. False si ahí hay un clip."""
        gap = self.project.gap_at(t, track) if 0 <= track < len(self.project.tracks) else None
        if gap is None:
            return False
        self.selection = set()
        self.gap = (track, gap[0], gap[1])
        self.notify("selection")
        return True

    def selected_gap(self) -> Optional[Tuple[int, float, float]]:
        """El hueco seleccionado, si sigue existiendo tal cual (si la edición lo cambió, se descarta)."""
        if self.gap is None:
            return None
        track, a, b = self.gap
        cur = self.project.gap_at((a + b) / 2, track) if track < len(self.project.tracks) else None
        if cur is None or abs(cur[0] - a) > 1e-6 or abs(cur[1] - b) > 1e-6:
            self.gap = None
            return None
        return self.gap

    def selected_clips(self) -> List[TClip]:
        return [c for c in self.project.clips if c.id in self.selection]

    def inspected_clip(self) -> Optional[TClip]:
        """Clip que muestra el inspector: el de video si hay un par enlazado."""
        sel = self.selected_clips()
        if not sel:
            return None
        sel.sort(key=lambda c: (c.kind == "audio", c.start))
        return sel[0]

    def set_playhead(self, t: float) -> None:
        self.playhead = max(0.0, float(t))
        self.notify("playhead")

    def step_playhead(self, seconds: float) -> None:
        self.set_playhead(self.playhead + seconds)

    TOOLS = ("select", "razor", "track_forward", "ripple", "rolling", "rate", "slip", "slide", "hand", "zoom", "scratch",
             "text")

    @property
    def timeline_tool(self) -> str:
        """La herramienta tal como la entiende la línea de tiempo (Scratching Cat pinta en el monitor; ahí selecciona)."""
        return "select" if self.tool in ("scratch", "text") else self.tool   # (Texto dibuja su recuadro en el monitor)

    def set_tool(self, tool: str) -> None:
        if tool in self.TOOLS and tool != self.tool:
            self.tool = tool
            self.notify("tool")

    def snap_points(self, exclude: Iterable[str] = ()) -> List[float]:
        exclude = set(exclude)
        pts = {0.0, round(self.playhead, 4)}
        for c in self.project.clips:
            if c.id not in exclude:
                pts.add(round(c.start, 4))
                pts.add(round(c.end, 4))
        for m in (self.project.seq_in, self.project.seq_out):
            if m is not None:
                pts.add(round(m, 4))
        return sorted(pts)

    # ---- panel de medios -------------------------------------------------

    def add_media(self, paths: Iterable[str], bin_id: str = "") -> List[str]:
        added = []
        for p in paths:
            ap = os.path.abspath(p)
            if ap not in self.project.media:
                self.project.media.append(ap)
                if bin_id and self.project.bin_by_id(bin_id) is not None:
                    self.project.media_bin[ap] = bin_id
                added.append(ap)
        if added:
            self.dirty = True
            self.notify("media")
        return added

    def remove_media(self, path: str) -> None:
        path = os.path.abspath(path)                          # la misma forma que al añadirlo
        if path in self.project.media:
            self.project.media.remove(path)
            self.project.media_bin.pop(path, None)
            self.dirty = True
            self.notify("media")

    def relink_media(self, mapping: Dict[str, str]) -> int:
        """Vuelve a enlazar medios movidos o renombrados: cada ruta vieja pasa a la nueva en los clips, el panel
        Proyecto, sus contenedores y sus metadatos (se puede deshacer). Devuelve cuántos archivos cambiaron."""
        mapping = {old: os.path.abspath(new) for old, new in mapping.items() if new and old != new}
        if not mapping:
            return 0
        p = self.project
        with self.transaction():
            for c in p.clips:
                if c.path in mapping:
                    c.path = mapping[c.path]
            p.media = list(dict.fromkeys(mapping.get(m, m) for m in p.media))
            p.media_bin = {mapping.get(k, k): v for k, v in p.media_bin.items()}
            p.media_meta = {mapping.get(k, k): v for k, v in p.media_meta.items()}
        for old in mapping:
            self._info.pop(os.path.abspath(old), None)
        self.notify("media")
        return len(mapping)

    # ---- contenedores del panel Proyecto (no entran en el historial, como los medios) ----

    def new_bin(self, name: str = "Contenedor", parent: str = "") -> str:
        bid = self.project.add_bin(name, parent)
        self.dirty = True
        self.notify("media")
        return bid

    def rename_bin(self, bin_id: str, name: str) -> None:
        self.project.rename_bin(bin_id, name)
        self.dirty = True
        self.notify("media")

    def delete_bin(self, bin_id: str) -> None:
        self.project.remove_bin(bin_id)
        self.dirty = True
        self.notify("media")

    def move_media_to_bin(self, paths: Iterable[str], bin_id: str) -> None:
        self.project.move_media([os.path.abspath(p) for p in paths], bin_id)   # misma forma que al añadirlos
        self.dirty = True
        self.notify("media")

    def move_bin_to(self, bin_id: str, parent: str) -> None:
        self.project.move_bin(bin_id, parent)
        self.dirty = True
        self.notify("media")

    # ---- efectos y mezcla -----------------------------------------------------

    def edit_fx(self, clip_id: str, op: str, **kw):
        """Operación sobre los efectos de UN clip (ver Project.fx_edit) como un paso de deshacer."""
        with self.transaction():
            return self.project.fx_edit(clip_id, op, **kw)

    def apply_effect_to_selection(self, type_: str, params: Optional[dict] = None) -> List[str]:
        """Añade un efecto a cada clip seleccionado del tipo adecuado (video/imagen o audio). Devuelve los clips tocados."""
        from pyedit import effects as fx
        defn = fx.get(type_)
        if defn is None:
            raise EditorError(f"Efecto desconocido: {type_}")
        done: List[str] = []
        with self.transaction():
            for c in self.selected_clips():
                if fx.supports(c.kind) and fx.media_of_clip(c.kind) == defn.media:
                    eid = self.project.fx_edit(c.id, "add", type=type_)
                    for k, v in (params or {}).items():
                        self.project.fx_edit(c.id, "set", fx_id=eid, key=k, value=v)
                    done.append(c.id)
        return done

    def set_transition(self, clip_ids: List[str], side: str, type_: str = "", dur: float = 1.0) -> int:
        """Pone o quita (type_ == "") una transición en el inicio o el final de cada clip. Devuelve cuántos cambió."""
        done = 0
        with self.transaction():
            for cid in clip_ids:
                if self.project.set_transition(cid, side, type_, dur):
                    done += 1
        return done

    def set_track_mix(self, index: int, volume: Optional[float] = None, pan: Optional[float] = None) -> None:
        with self.transaction():
            tr = self.project.tracks[index]
            if volume is not None:
                tr.volume = max(0.0, min(float(volume), 4.0))
            if pan is not None:
                tr.pan = max(-1.0, min(float(pan), 1.0))

    def set_master_volume(self, volume: float) -> None:
        with self.transaction():
            self.project.master_volume = max(0.0, min(float(volume), 4.0))

    # ---- operaciones de edición (cada una = un paso de deshacer) -----------

    def insert_media(self, path: str, track: int, start: float, src_in: float = 0.0,
                     src_out: Optional[float] = None, ripple: bool = False, parts: str = "both") -> List[str]:
        """Coloca un archivo en la secuencia (sobrescribe, o inserta empujando con ripple).
        parts: «both» | «video» | «audio» (arrastre desde el monitor de origen)."""
        path = os.path.abspath(path)
        info = None if is_image(path) else self.info(path)
        if ripple:
            if info is not None:
                length = (min(src_out, info.duration) if src_out is not None else info.duration) - src_in
            else:
                length = DEFAULT_IMAGE_DURATION
        adopt = (self.auto_sequence and not self.size_locked and info is not None and not self.project.clips)
        with self.transaction():
            if adopt:                                    # crear la secuencia a partir del primer clip = un solo paso de deshacer
                self._adopt_sequence(info)
            self.add_media([path])
            if ripple:
                self.project.make_gap(max(0.0, start), max(length, 0.0), dest=[track])
            ids = self.project.insert_media(path, info, track, start, src_in, src_out, parts)
        self.select(ids)
        return ids

    def _adopt_sequence(self, info: MediaInfo) -> None:
        """Primer video en una secuencia vacía: toma su resolución (par) y sus fps."""
        if not info.has_video or info.width <= 0 or info.height <= 0:
            return
        p = self.project
        p.width = max(2, info.width // 2 * 2)
        p.height = max(2, info.height // 2 * 2)
        if info.fps > 0:
            fps = max(1.0, min(info.fps, 120.0))
            for ntsc in (24000 / 1001, 30000 / 1001, 60000 / 1001):     # 23.976, 29.97, 59.94 exactos
                if abs(fps - ntsc) < 0.01:
                    fps = ntsc
                    break
            else:
                fps = round(fps, 3)
            p.fps = fps

    def set_notes(self, text: str) -> bool:
        from .inspector_logic import clamp_notes
        text = clamp_notes(text)
        if text == self.project.notes:
            return False
        with self.transaction():
            self.project.notes = text
        return True

    def set_media_meta(self, path: str, values: Dict[str, str]) -> bool:
        from .inspector_logic import clean_meta
        clean = clean_meta(values)
        if clean == self.project.media_meta.get(path, {}):
            return False
        with self.transaction():
            if clean:
                self.project.media_meta[path] = clean
            else:
                self.project.media_meta.pop(path, None)
        return True

    def match_sequence_to(self, path: str) -> Tuple[int, int, float]:
        """«Nueva secuencia a partir del clip»: la secuencia toma resolución y fps del medio (un paso de deshacer).
        Los textos y movimientos están en proporción al cuadro, así que se reescalan solos con el nuevo tamaño."""
        info = self.info(os.path.abspath(path))
        if not info.has_video or info.width <= 0 or info.height <= 0:
            raise EditorError("Ese medio no tiene video: no hay resolución ni fps que copiar.")
        with self.transaction():
            self._adopt_sequence(info)
        self.size_locked = True
        p = self.project
        return p.width, p.height, p.fps

    # ---- vertical y relleno del cuadro ----

    def cover_scale(self, clip: TClip) -> Optional[float]:
        """Escala (%) con la que el clip llena todo el cuadro, recortando lo que sobra (sin bandas negras).
        None si no se puede saber el tamaño del medio."""
        p = self.project
        try:
            info = self.info(os.path.abspath(clip.path))
        except EditorError:
            return None
        iw, ih = info.width, info.height
        if iw <= 0 or ih <= 0 or p.width <= 0 or p.height <= 0:
            return None
        fit = min(p.width / iw, p.height / ih)              # así entra el clip con escala 100 %
        fw = max(2, int(iw * fit) // 2 * 2)                 # el render lo ajusta a pares hacia abajo
        fh = max(2, int(ih * fit) // 2 * 2)
        if fw >= p.width and fh >= p.height:
            return 100.0
        need = max((p.width + 2) / fw, (p.height + 2) / fh)  # 2 px de más: el escalado también redondea a pares
        return math.ceil(need * 10000) / 100.0

    def _fill(self, clips: Iterable[TClip]) -> int:
        from pyedit import motion
        n = 0
        for c in clips:
            if c.kind not in ("video", "image") or motion.is_animated(c, "scale"):
                continue
            k = self.cover_scale(c)
            if k is None:
                continue
            motion._set_base(c, "scale", k)
            if not motion.is_animated(c, "pos_x"):
                motion._set_base(c, "pos_x", 0.0)              # centrado; luego se encuadra a mano
            if not motion.is_animated(c, "pos_y"):
                motion._set_base(c, "pos_y", 0.0)
            n += 1
        return n

    def fill_frame(self, clip_ids: Optional[Iterable[str]] = None) -> int:
        """Escala los clips de video e imagen para que llenen el cuadro (los de escala animada no se tocan)."""
        ids = set(clip_ids if clip_ids is not None else self.selection)
        with self.transaction():
            return self._fill([c for c in self.project.clips if c.id in ids])

    def make_vertical(self, width: int = 1080, height: int = 1920, fill: bool = True) -> int:
        """Convierte la secuencia en vertical (9:16) y, si `fill`, hace que cada clip llene el cuadro. Un solo
        deshacer. Devuelve cuántos clips se reencuadraron."""
        with self.transaction():
            self.project.width, self.project.height = int(width) // 2 * 2, int(height) // 2 * 2
            n = self._fill(list(self.project.clips)) if fill else 0
        self.size_locked = True
        return n

    def reframe_jobs(self, clip_ids: Optional[Iterable[str]] = None) -> List[dict]:
        """Reencuadre automático: qué hay que analizar de cada clip de video (los que sobresalen a lo ancho del
        cuadro, como un horizontal llenando un vertical). Sin tocar nada: el análisis va en segundo plano."""
        from pyedit import motion
        ids = set(clip_ids if clip_ids is not None else self.selection)
        p = self.project
        jobs = []
        for c in p.clips:
            if c.id not in ids or c.kind != "video":
                continue
            try:
                info = self.info(os.path.abspath(c.path))
            except EditorError:
                continue
            if info.width <= 0 or info.height <= 0 or p.width <= 0:
                continue
            fit = min(p.width / info.width, p.height / info.height)
            ks = motion.keys(c, "scale")
            scale = min(v for _, v, _ in ks) if ks else motion.base_value(c, "scale")
            wide = info.width * fit * scale / 100.0 / p.width          # ancho del clip en anchos de secuencia
            if wide <= 1.02:
                continue
            jobs.append({"id": c.id, "path": os.path.abspath(c.path), "start": c.src_in,
                         "end": c.src_in + c.duration * max(c.speed, 1e-6), "speed": max(c.speed, 1e-6),
                         "width": info.width, "height": info.height, "wide": wide, "visible": 1.0 / wide})
        return jobs

    def apply_reframe(self, results: Dict[str, Tuple[dict, List[Tuple[float, float, str]]]]) -> int:
        """Pone la posición X que sigue a las personas: {id: (job, [(t del archivo desde job.start, centro 0..1,
        interpolación)])}. Un solo deshacer. Devuelve cuántos clips cambió."""
        from pyedit import motion
        n = 0
        with self.transaction():
            for cid, (job, keys) in results.items():
                c = self.project.clip(cid)
                if c is None or not keys:
                    continue
                wide = job["wide"]
                limit = (wide - 1) / 2
                to_pos = lambda x: max(-limit, min(limit, -(x - 0.5) * wide))      # noqa: E731
                motion.reset_prop(c, "pos_x")
                if len(keys) == 1:
                    motion._set_base(c, "pos_x", to_pos(keys[0][1]))
                else:
                    for t, x, interp in keys:
                        local = t / job["speed"]
                        if local <= c.duration + 1e-6:
                            motion.add_key(c, "pos_x", local, to_pos(x), interp)
                n += 1
        return n

    def razor(self, t: float, clip_id: str) -> None:
        with self.transaction():
            self.project.split(t, [clip_id])

    def split_at_playhead(self) -> None:
        with self.transaction():
            ids = set(self.selection) if self.selection else None
            self.project.split(self.playhead, ids)

    def delete_selection(self, ripple: bool = False) -> None:
        gap = self.selected_gap()
        if gap is not None:                       # con un hueco seleccionado: Mayús+Supr lo cierra; Supr a secas no hace nada
            if ripple:
                track, a, b = gap
                if not self.project.tracks[track].locked:
                    with self.transaction("Cerrar hueco"):
                        self.project.close_gap((a + b) / 2, track)
                self.gap = None
                self.notify("selection")
            return
        locked = {c.id for c in self.selected_clips() if self.project.tracks[c.track].locked}
        ids = self.selection - locked
        if not ids:
            return
        with self.transaction():
            self.project.delete(ids, ripple=ripple)
        self.selection = set()
        self.notify("selection")

    def unlink_selection(self) -> None:
        with self.transaction():
            for c in self.project.clips:
                if c.id in self.selection:
                    c.link = ""

    def set_label(self, key: str, clip_ids=None) -> int:
        """Etiqueta de color en los clips seleccionados (o en los indicados); "" la quita."""
        ids = list(clip_ids if clip_ids is not None else self.selection)
        with self.transaction("Etiqueta de color"):
            return self.project.set_label(ids, key)

    def set_props(self, clip_id: str, **props) -> None:
        with self.transaction():
            self.project.set_props(clip_id, **props)

    def close_gap(self, track: Optional[int] = None, all_gaps: bool = False) -> float:
        """Cierra el hueco bajo el cabezal en `track` (o la pista del clip seleccionado / V1). Con all_gaps cierra
        todos los de esa pista. Devuelve los segundos cerrados."""
        if track is None:
            sel = self.selected_clips()
            track = sel[0].track if sel else self.project.first_track("video")
        with self.transaction():
            moved = (self.project.close_all_gaps(track) if all_gaps
                     else self.project.close_gap(self.playhead, track))
        return moved

    def set_speed(self, clip_id: str, speed: float, ripple: bool = False) -> None:
        """Velocidad de un clip (y su par enlazado). Con ripple, lo que viene después se acerca o se aleja."""
        self.set_speeds([clip_id], speed, ripple)

    def set_speeds(self, clip_ids: Sequence[str], speed: float, ripple: bool = False) -> int:
        """La misma velocidad para varios clips (cada par enlazado cuenta una vez), en UN paso de deshacer.
        Devuelve cuántos cambiaron."""
        done: Set[str] = set()
        changed = 0
        with self.transaction("Velocidad"):
            ordered = sorted((c for c in (self.project.clip(i) for i in clip_ids) if c is not None),
                             key=lambda c: -c.start)        # de derecha a izquierda: el ripple no mueve lo pendiente
            for clip in ordered:
                if clip.id in done:
                    continue
                group = set(self.project.expand_linked([clip.id]))
                done |= group
                old_end = clip.end
                self.project.set_props(clip.id, speed=speed)
                delta = clip.end - old_end
                changed += 1
                if ripple and abs(delta) > 1e-6:
                    for c in self.project.clips:
                        if c.id not in group and c.start >= old_end - 1e-6 and not self.project.tracks[c.track].locked:
                            c.start = max(0.0, c.start + delta)
                elif delta > 1e-6:                              # sin ripple: lo alargado sobrescribe lo que haya detrás
                    for g in [x for x in self.project.clips if x.id in group]:
                        self.project._clear_range(g.track, old_end, g.end, ignore=group)
        return changed

    def freeze_frame(self, seconds: float = 2.0) -> Optional[str]:
        """Congela el fotograma bajo el cabezal del clip de video seleccionado (o el de arriba) durante `seconds`."""
        from pyedit.preview import extract_frame
        t = self.playhead
        cands = [c for c in self.selected_clips() if c.kind == "video"] or \
                [c for c in sorted(self.project.clips, key=lambda c: -c.track) if c.kind == "video" and c.start < t < c.end]
        clip = next((c for c in cands if c.start < t < c.end), None)
        if clip is None:
            raise EditorError("Pon el cabezal sobre un clip de video (no en su primer ni último fotograma).")
        folder = os.path.join(os.path.dirname(self.path), "Fotogramas congelados") if self.path \
            else os.path.join(tempfile.gettempdir(), "CatCinemaStudio", "Fotogramas congelados")
        os.makedirs(folder, exist_ok=True)
        src_t = clip.src_in + (t - clip.start) * clip.speed
        out = os.path.join(folder, f"{os.path.splitext(os.path.basename(clip.path))[0]}_{src_t:.3f}s.png")
        info = self.info(clip.path)
        if not extract_frame(clip.path, src_t, out, width=max(int(info.width) or 0, 2) // 2 * 2):
            raise EditorError("No pude extraer el fotograma del archivo.")
        with self.transaction():
            cid = self.project.freeze_clip(clip.id, t, out, seconds)
        if cid:
            self.add_media([out])
            self.select([cid])
        return cid

    def edit_motion(self, *ops: Callable[[Project], None]) -> None:
        """Aplica operaciones de Controles del clip (editor.controls_logic) como UN solo paso de deshacer."""
        with self.transaction():
            for op in ops:
                op(self.project)

    def local_time(self, clip: TClip) -> float:
        """Instante del clip bajo el cabezal (para crear/leer keyframes)."""
        return min(max(self.playhead - clip.start, 0.0), max(clip.duration, 0.0))

    def add_text(self, start: Optional[float] = None, text: str = "Texto") -> str:
        t = self.playhead if start is None else start
        with self.transaction():
            cid = self.project.add_text(t, DEFAULT_TEXT_DURATION, text)
        self.select([cid])
        return cid

    # ---- capa de ajuste --------------------------------------------------

    def add_adjustment_layer(self, start: Optional[float] = None, duration: Optional[float] = None) -> str:
        """Capa de ajuste en la primera pista de video libre por encima de lo que se ve en ese tramo (si no hay, una
        nueva arriba). Por defecto cubre lo marcado con I y O o, si no hay marcas, 5 s desde el cabezal."""
        p = self.project
        if start is None and duration is None and p.seq_in is not None and p.seq_out is not None \
                and p.seq_out - p.seq_in > EPS:
            start, duration = p.seq_in, p.seq_out - p.seq_in
        t0 = self.playhead if start is None else max(0.0, start)
        dur = ADJUST_DEFAULT_DURATION if duration is None or duration <= EPS else duration
        t1 = t0 + dur
        with self.transaction("Añadir capa de ajuste"):
            vids = p.track_indices("video")
            busy = [c.track for c in p.clips if p.tracks[c.track].kind == "video"
                    and c.start < t1 - EPS and c.end > t0 + EPS]
            above = [i for i in vids if not busy or i > max(busy)]
            track = p._free_track("video", above, t0, t1) if above else p.add_track("video")
            if busy and track <= max(busy):
                track = p.add_track("video")
            clip = TClip(id=new_id(), kind=ADJUST, track=track, start=t0, src_out=dur, name="Capa de ajuste")
            p.clips.append(clip)
        self.select([clip.id])
        return clip.id

    # ---- secuencias anidadas ---------------------------------------------

    @property
    def in_nest(self) -> bool:
        return bool(self._nest_stack)

    def sequence_path(self) -> List[str]:
        """Nombres desde la secuencia principal hasta la que se está editando («Principal › Escena 1»)."""
        names = [e["parent"].name for e in self._nest_stack] + [self.project.name]
        return names if self._nest_stack else [self.project.name]

    def root_project(self) -> Project:
        """La secuencia principal con lo que se esté editando dentro de una anidada ya guardado en ella (para
        guardar el proyecto, las copias automáticas y exportar)."""
        if not self._nest_stack:
            return self.project
        self._sync_nests()
        return self._nest_stack[0]["parent"]

    def _sync_nests(self) -> None:
        """Escribe cada secuencia abierta en su sitio de Project.sequences (el diccionario es compartido)."""
        child = self.project
        for entry in reversed(self._nest_stack):
            data = self.project.sequences.get(entry["id"], {})
            child_data = child.sequence_data(data.get("origin"))
            self.project.sequences[entry["id"]] = child_data
            length = child.duration
            for c in entry["parent"].clips:
                if c.kind in NESTED and c.nest == entry["id"]:
                    c.src_len = length
            child = entry["parent"]

    def nest_selection(self, name: str = "") -> List[str]:
        """Anidar lo seleccionado (un solo paso de deshacer; Ctrl+Z lo devuelve todo como estaba)."""
        ids = sorted(self.project.expand_linked(self.selection))
        if not ids:
            raise EditorError("Selecciona los clips que quieres anidar.")
        with self.transaction("Anidar"):
            new = self.project.nest_clips(ids, name)
        self.select(new)
        return new

    def unnest_clip(self, clip_id: str) -> List[str]:
        """Desanidar: los clips de dentro vuelven a sus pistas y a su sitio (un solo paso de deshacer)."""
        with self.transaction("Desanidar"):
            back = self.project.unnest(clip_id)
            if not self._nest_stack:
                self.project.prune_sequences()
        self.select(back)
        return back

    def open_nest(self, clip_id: str) -> bool:
        """Entra a editar la secuencia anidada del clip. La de fuera queda guardada con su historial; al volver,
        lo hecho dentro es UN paso de deshacer de la de fuera («Editar secuencia anidada»)."""
        clip = self.project.clip(clip_id)
        if clip is None or clip.kind not in NESTED or clip.nest not in self.project.sequences:
            return False
        parent = self.project
        child = parent.sequence(clip.nest)
        self._nest_stack.append({
            "id": clip.nest, "parent": parent, "before": self.snapshot(),
            "undo": (self._undo, self._redo, self._undo_labels, self._redo_labels),
            "selection": set(self.selection), "playhead": self.playhead,
            "offset": clip.start - clip.src_in / max(clip.speed, EPS)})
        self.project = child
        self._undo, self._redo, self._undo_labels, self._redo_labels = [], [], [], []
        self.selection = set()
        self.gap = None
        inner = clip.src_in + max(0.0, self.playhead - clip.start) * clip.speed
        self.playhead = min(max(0.0, inner), child.duration)
        self.notify("sequence")
        self.notify("project")
        self.notify("playhead")
        return True

    def close_nest(self) -> bool:
        """Vuelve a la secuencia de fuera."""
        if not self._nest_stack:
            return False
        self._sync_nests()
        entry = self._nest_stack.pop()
        parent = entry["parent"]
        changed = bool(self._undo) or bool(self._redo)
        self.project = parent
        self._undo, self._redo, self._undo_labels, self._redo_labels = entry["undo"]
        if changed and self.snapshot() != entry["before"]:
            self._push_undo(entry["before"], "Editar secuencia anidada")
            self.dirty = True
        self.selection = {i for i in entry["selection"] if parent.clip(i) is not None}
        self.gap = None
        self.playhead = entry["playhead"]
        self.notify("sequence")
        self.notify("project")
        self.notify("playhead")
        return True

    def close_all_nests(self) -> None:
        while self._nest_stack:
            self.close_nest()

    def import_srt(self, path: str, size: int = 44) -> int:
        """Convierte un .srt o .vtt en clips de texto (abajo, en la pista V3). Devuelve cuántos."""
        from pyedit.srt import load_subtitles
        try:
            cues = load_subtitles(path)
        except OSError as exc:
            raise EditorError(f"No pude leer el archivo de subtítulos: {exc}") from exc
        if not cues:
            raise EditorError("El archivo no tiene subtítulos válidos (.srt o .vtt).")
        return self.add_subtitles(cues, size)

    def add_subtitles(self, cues, size: int = 44, position: str = "bottom", anim: Optional[dict] = None) -> int:
        """Coloca subtítulos [(inicio, fin, texto)] como clips de texto en la pista V3 (un solo deshacer).
        `anim`: animación de EasyCap para cada subtítulo (ver pyedit.easycap.text_anim)."""
        vids = self.project.track_indices("video")
        track = vids[2] if len(vids) > 2 else vids[-1]
        with self.transaction():
            for start, end, text in cues:
                cid = self.project.add_text(start, end - start, text, track)
                self.project.set_props(cid, position=position, size=size,
                                       name=text.split("\n")[0][:28])
                if anim:
                    self.project.set_props(cid, anim=anim)
        return len(cues)

    # ---- EasyCap y EasyCut (las herramientas Easy del mismo autor, nativas) ----

    def apply_easycap(self, pop: float = 0.2, fade_out: bool = True,
                      clip_ids: Optional[Iterable[str]] = None) -> Tuple[int, int]:
        """Animación «pop» en los clips (textos, video e imagen). Devuelve (animados, omitidos: audio)."""
        from pyedit import easycap
        done = skipped = 0
        with self.transaction():
            for cid in list(clip_ids if clip_ids is not None else self.selection):
                c = self.project.clip(cid)
                if c is None:
                    continue
                if c.kind == "text":
                    c.anim = easycap.text_anim(pop, fade_out)
                    done += 1
                elif easycap.animate_clip(c, pop, fade_out):
                    done += 1
                else:
                    skipped += 1
        return done, skipped

    def remove_easycap(self, clip_ids: Optional[Iterable[str]] = None) -> int:
        """Quita la animación: en textos, la de EasyCap; en video e imagen, los keyframes de escala y opacidad."""
        from pyedit import motion
        n = 0
        with self.transaction():
            for cid in list(clip_ids if clip_ids is not None else self.selection):
                c = self.project.clip(cid)
                if c is None:
                    continue
                if c.kind == "text" and c.anim:
                    c.anim = {}
                    n += 1
                elif c.kind in ("video", "image") and (motion.is_animated(c, "scale")
                                                       or motion.is_animated(c, "opacity")):
                    motion.reset_prop(c, "scale")
                    motion.reset_prop(c, "opacity")
                    n += 1
        return n

    def build_montage(self, items, zoom: str = "alt", transition: float = 0.2,
                      start: Optional[float] = None) -> List[str]:
        """EasyCut: pone uno detrás de otro los trozos que el plan conserva (ver pyedit.easycut), al final de la
        secuencia, con zoom y disolvencias. Un solo paso de deshacer. Devuelve los ids de los clips de imagen."""
        from pyedit import easycut, motion
        from .studio_state import target_track
        t = self.project.duration if start is None else max(0.0, start)
        visual: List[str] = []
        with self.transaction():
            for m in items:
                info = None if is_image(m.path) else self.info(m.path)
                if (self.auto_sequence and not self.size_locked and info is not None and not self.project.clips
                        and info.has_video):
                    self._adopt_sequence(info)
                self.add_media([m.path])
                track = target_track(self.project, m.path, True if info is None else info.has_video)
                for a, b in m.segments:
                    ids = self.project.insert_media(m.path, info, track, t, a, b)
                    visual += [i for i in ids if self.project.clip(i).kind in ("video", "image")]
                    t += b - a
            for k, cid in enumerate(visual):
                c = self.project.clip(cid)
                base = motion.base_value(c, "scale")
                if zoom == "alt" and k % 2 == 1:
                    motion._set_base(c, "scale", base * easycut.ZOOM_ALT)
                elif zoom == "push":
                    a, b = (base, base * easycut.ZOOM_PUSH) if k % 2 == 0 else (base * easycut.ZOOM_PUSH, base)
                    motion.add_key(c, "scale", 0.0, a, "linear")
                    motion.add_key(c, "scale", max(0.0, c.duration - 0.04), b, "linear")
            if transition > 0:
                for cid in visual[1:]:
                    self.project.set_transition(cid, "in", "dissolve", transition)
        self.select(visual)
        return visual

    def place_highlights(self, path: str, windows: Sequence[Tuple[float, float, str]],
                         gap: float = 1.0) -> List[str]:
        """Cat Clipper: pone los momentos elegidos (inicio, fin, título) al final de la secuencia, uno detrás de otro
        con `gap` segundos entre ellos y un marcador con el título en cada uno. Un solo paso de deshacer."""
        from .studio_state import target_track
        info = self.info(path)
        t = self.project.duration + (gap if self.project.clips else 0.0)
        placed: List[str] = []
        with self.transaction():
            if self.auto_sequence and not self.size_locked and not self.project.clips and info.has_video:
                self._adopt_sequence(info)
            self.add_media([path])
            track = target_track(self.project, path, info.has_video)
            for a, b, title in windows:
                placed += self.project.insert_media(path, info, track, t, a, b)
                self.project.add_marker(t, title, "naranja",
                                        f"Cat Clipper · {a:.1f}-{b:.1f} s del directo", b - a)
                t += (b - a) + gap
        self.select(placed)
        return placed

    def import_timeline_items(self, items: List[dict], search_dirs: Optional[List[str]] = None) -> Tuple[int, List[str]]:
        """Coloca en la secuencia los elementos de un EDL / OTIO (ver pyedit.interchange). Un solo paso de deshacer.

        Los archivos se buscan en su ruta, en la carpeta indicada y entre los medios del proyecto (por nombre).
        Devuelve (clips colocados, nombres que no se encontraron)."""
        from pyedit import interchange as ix
        known = {os.path.basename(m).lower(): m for m in self.project.media}
        found_cache: Dict[str, str] = {}

        def resolve(item: dict) -> str:
            raw = item.get("path") or ""
            names = [os.path.basename(raw.replace("\\", "/"))] if raw else []
            for guess in (item.get("name"), item.get("reel")):
                if guess:
                    names.append(guess)
            for cand in ([raw] if raw else []):
                if os.path.isfile(cand):
                    return cand
            for n in names:
                if n in found_cache:
                    return found_cache[n]
                low = n.lower()
                hit = known.get(low) or next((m for k, m in known.items() if os.path.splitext(k)[0] == os.path.splitext(low)[0]), "")
                for d in (search_dirs or []):
                    if hit:
                        break
                    cand = os.path.join(d, n)
                    if os.path.isfile(cand):
                        hit = cand
                if hit and os.path.isfile(hit):
                    found_cache[n] = hit
                    return hit
            return ""

        placed, missing = 0, []
        slots: Dict[Tuple[str, str], int] = {}
        with self.transaction("Importar línea de tiempo"):
            for item in sorted(items, key=lambda i: (i["kind"], str(i.get("track_name", "")), i["start"])):
                path = resolve(item)
                if not path:
                    missing.append(str(item.get("name") or item.get("reel") or "?"))
                    continue
                kind = "audio" if item["kind"] == "audio" else "video"
                key = (kind, str(item.get("track_name", "")))
                if key not in slots:
                    existing = [v for (k, _n), v in slots.items() if k == kind]
                    want = len(existing)
                    tracks = self.project.track_indices(kind)
                    while len(tracks) <= want:
                        self.project.add_track(kind)
                        tracks = self.project.track_indices(kind)
                    slots[key] = want
                track = self.project.track_indices(kind)[slots[key]]
                info = None if is_image(path) else self.info(path)
                self.add_media([path])
                speed = float(item.get("speed") or 1.0) or 1.0
                src_in = float(item.get("src_in") or 0.0)
                src_out = src_in + float(item["dur"]) * speed
                parts = "both" if item.get("both") else kind
                ids = self.project.insert_media(path, info, track, float(item["start"]), src_in, src_out, parts)
                for cid in ids:
                    if abs(speed - 1.0) > 1e-6 and self.project.clip(cid).kind in ("video", "audio"):
                        self.project.set_props(cid, speed=speed)
                    if item.get("dissolve") and kind == "video":
                        self.project.set_transition(cid, "in", "dissolve", float(item["dissolve"]))
                placed += len(ids)
        return placed, missing

    def toggle_track(self, index: int, flag: str) -> None:
        if flag not in ("enabled", "locked", "solo", "sync_lock", "target"):
            raise ValueError(flag)
        if flag == "solo" and self.project.tracks[index].kind != "audio":
            return                                          # el solo es de las pistas de audio
        with self.transaction():
            track = self.project.tracks[index]
            setattr(track, flag, not getattr(track, flag))

    def add_track(self, kind: str) -> int:
        with self.transaction():
            return self.project.add_track(kind)

    def remove_track(self, index: int, force: bool = False) -> int:
        """Quita la pista (con sus clips si `force`). Devuelve cuántos clips se borraron."""
        with self.transaction():
            removed = self.project.remove_track(index, force)
            self.selection &= {c.id for c in self.project.clips}
        return removed

    def rename_track(self, index: int, name: str) -> None:
        with self.transaction():
            self.project.rename_track(index, name)

    def nudge(self, frames: int) -> bool:
        """Alt + flechas: mueve los clips seleccionados unos fotogramas (sobrescribe lo que pisen, como arrastrar).
        Los de pistas bloqueadas no se mueven. False si no había nada que mover."""
        clips = [c for c in self.selected_clips() if not self.project.tracks[c.track].locked]
        if not clips or not frames:
            return False
        ids = {c.id for c in clips}
        first = self.inspected_clip()
        primary = first.id if first is not None and first.id in ids else clips[0].id
        with self.transaction():
            dt, _ = self.project.move(ids, frames / max(1.0, self.project.fps), 0, primary)
        return abs(dt) > 1e-9

    def copy_selection(self) -> None:
        clips = self.selected_clips()
        if not clips:
            return
        t0 = min(c.start for c in clips)
        self._clipboard = [(asdict(c), c.start - t0) for c in clips]

    def cut_selection(self) -> None:
        self.copy_selection()
        self.delete_selection()

    def paste(self) -> List[str]:
        if not self._clipboard:
            return []
        links: Dict[str, str] = {}
        new_ids: List[str] = []
        inside = {e["id"] for e in self._nest_stack}         # secuencias abiertas: no pueden quedar dentro de sí mismas
        with self.transaction():
            for data, offset in self._clipboard:
                c = TClip(**data)
                if c.kind in NESTED:
                    if c.nest not in self.project.sequences:
                        continue                                  # de otro proyecto: su secuencia no está aquí
                    if inside & self.project.nested_ids(c.nest):
                        raise EditorError("No se puede pegar una secuencia anidada dentro de sí misma.")
                c.id = new_id()
                c.start = self.playhead + offset
                if c.link:
                    c.link = links.setdefault(c.link, new_id())
                self.project.place(c)
                new_ids.append(c.id)
        self.select(new_ids)
        return new_ids

    # ---- marcas de entrada/salida de la secuencia --------------------------

    def set_seq_in(self, t: Optional[float] = None) -> None:
        t = self.playhead if t is None else t
        with self.transaction():
            self.project.seq_in = max(0.0, t)
            if self.project.seq_out is not None and self.project.seq_out <= self.project.seq_in:
                self.project.seq_out = None

    def set_seq_out(self, t: Optional[float] = None) -> None:
        t = self.playhead if t is None else t
        with self.transaction():
            self.project.seq_out = max(0.0, t)
            if self.project.seq_in is not None and self.project.seq_in >= self.project.seq_out:
                self.project.seq_in = None

    def clear_seq_range(self) -> None:
        with self.transaction():
            self.project.seq_in = self.project.seq_out = None

    def export_range(self) -> Optional[Tuple[float, float]]:
        p = self.project
        if p.seq_in is None and p.seq_out is None:
            return None
        a = p.seq_in or 0.0
        b = p.seq_out if p.seq_out is not None else p.duration
        return (a, b) if b - a > EPS else None


    # ---- edición: levantar, extraer, recorte ripple, enlazar, marcadores ---------------

    def _range_or_none(self) -> Optional[Tuple[float, float]]:
        rng = self.export_range()
        return rng if rng and rng[1] - rng[0] > EPS else None

    def lift_range(self) -> int:
        """Levantar (;): borra lo marcado entre entrada y salida y deja el hueco. Devuelve cuántos clips afectó."""
        rng = self._range_or_none()
        if rng is None:
            return 0
        with self.transaction():
            n = self.project.lift(*rng)
        self.selection = {i for i in self.selection if self.project.clip(i) is not None}
        self.notify("selection")
        return n

    def extract_range(self) -> int:
        """Extraer ('): borra lo marcado y cierra el hueco."""
        rng = self._range_or_none()
        if rng is None:
            return 0
        with self.transaction():
            n = self.project.extract(*rng)
        self.selection = {i for i in self.selection if self.project.clip(i) is not None}
        self.notify("selection")
        return n

    def ripple_trim_previous(self) -> int:
        """Q: recorta (con ripple) el inicio del clip bajo el cabezal hasta el cabezal."""
        with self.transaction():
            return self.project.ripple_trim(self.playhead, "previous")

    def ripple_trim_next(self) -> int:
        """W: recorta (con ripple) el final del clip bajo el cabezal desde el cabezal."""
        with self.transaction():
            return self.project.ripple_trim(self.playhead, "next")

    def extend_edit(self) -> bool:
        """E: lleva al cabezal el borde (inicio o final) más cercano del clip seleccionado."""
        clip = self.inspected_clip()
        if clip is None or self.project.tracks[clip.track].locked:
            return False
        t = self.playhead
        edge = "start" if abs(t - clip.start) <= abs(t - clip.end) else "end"
        delta = t - (clip.start if edge == "start" else clip.end)
        if abs(delta) <= EPS:
            return False
        with self.transaction():
            applied = self.project.trim(clip.id, edge, delta)
        return abs(applied) > EPS

    def add_edit_all_tracks(self) -> None:
        """Ctrl+Mayús+K: corta TODAS las pistas desbloqueadas en el cabezal, haya o no selección."""
        with self.transaction():
            self.project.split(self.playhead)

    def paste_insert(self) -> List[str]:
        """Ctrl+Mayús+V: pega abriendo hueco (empuja lo que sigue) en vez de sobrescribir."""
        if not self._clipboard:
            return []
        span = max((off + (d["src_out"] - d["src_in"]) / (d.get("speed") or 1.0))
                   for d, off in self._clipboard)
        with self.transaction():
            self.project.make_gap(self.playhead, span)
        return self.paste()

    def toggle_link(self) -> str:
        """Ctrl+L: desenlaza los clips seleccionados si están enlazados; si no, los enlaza. Devuelve 'link'/'unlink'/''."""
        ids = set(self.selection)
        clips = [c for c in self.project.clips if c.id in ids]
        if not clips:
            return ""
        with self.transaction():
            if any(c.link for c in clips):
                self.project.unlink_clips(ids)
                return "unlink"
            return "link" if self.project.link_clips(ids) else ""

    def toggle_enable(self) -> bool:
        """Mayús+E: activa/desactiva los clips seleccionados (desactivado = no se ve, no suena, no se exporta)."""
        clips = self.selected_clips()
        if not clips:
            return False
        new_state = not all(c.enabled for c in clips)
        with self.transaction():
            for c in clips:
                self.project.set_props(c.id, enabled=new_state)
        return new_state

    def mark_clip(self) -> bool:
        """X: marca entrada y salida con los bordes del clip seleccionado (o del visible bajo el cabezal)."""
        clip = self.inspected_clip() or self.project.top_visual_at(self.playhead)
        if clip is None:
            return False
        with self.transaction():
            self.project.seq_in = clip.start
            self.project.seq_out = clip.end
        return True

    def mark_selection(self) -> bool:
        """/ : entrada y salida abarcan todos los clips seleccionados."""
        clips = self.selected_clips()
        if not clips:
            return False
        with self.transaction():
            self.project.seq_in = min(c.start for c in clips)
            self.project.seq_out = max(c.end for c in clips)
        return True

    def go_to_seq_in(self) -> None:
        if self.project.seq_in is not None:
            self.set_playhead(self.project.seq_in)

    def go_to_seq_out(self) -> None:
        if self.project.seq_out is not None:
            self.set_playhead(self.project.seq_out)

    def clear_seq_in(self) -> None:
        with self.transaction():
            self.project.seq_in = None

    def clear_seq_out(self) -> None:
        with self.transaction():
            self.project.seq_out = None

    def add_marker(self, name: str = "", dur: float = 0.0, kind: str = "comment") -> None:
        with self.transaction():
            self.project.add_marker(self.playhead, name, dur=dur, kind=kind)

    def set_ripple_markers(self, on: bool) -> None:
        """Los marcadores acompañan a las ediciones ripple (Extraer, ripple delete, recorte ripple, insertar…)."""
        with self.transaction("Marcadores con ripple"):
            self.project.ripple_markers = bool(on)

    def edit_marker(self, at: float, **fields) -> bool:
        """Cambia nombre, color, comentario, duración o instante del marcador que está en `at`."""
        with self.transaction():
            return self.project.update_marker(at, **fields) is not None

    def delete_marker(self) -> bool:
        """Borra el marcador que está en el cabezal (o el más cercano a menos de 0,5 s)."""
        near = [m for m in self.project.markers if abs(m["t"] - self.playhead) <= 0.5]
        if not near:
            return False
        target = min(near, key=lambda m: abs(m["t"] - self.playhead))["t"]
        with self.transaction():
            self.project.remove_marker(target)
        return True

    def clear_markers(self) -> None:
        if self.project.markers:
            with self.transaction():
                self.project.markers = []

    def go_to_next_marker(self) -> bool:
        t = self.project.next_marker(self.playhead)
        if t is None:
            return False
        self.set_playhead(t)
        return True

    def go_to_prev_marker(self) -> bool:
        t = self.project.prev_marker(self.playhead)
        if t is None:
            return False
        self.set_playhead(t)
        return True

    # ---- proyecto: nuevo / abrir / guardar ----------------------------------

    def _reset(self, project: Project, path: Optional[str]) -> None:
        self._nest_stack = []
        self.project = project
        self.path = path
        self.selection = set()
        self.playhead = 0.0
        self.dirty = False
        self.size_locked = False
        self._undo.clear()
        self._redo.clear()
        self._undo_labels.clear()
        self._redo_labels.clear()
        self.notify("project")
        self.notify("media")
        self.notify("title")

    def new_project(self, width: int = 1920, height: int = 1080, fps: float = 30.0) -> None:
        self._reset(Project(width=width, height=height, fps=fps), None)

    def open_project(self, path: str) -> None:
        self._reset(Project.load(path), os.path.abspath(path))

    def save_project(self, path: Optional[str] = None) -> str:
        path = path or self.path
        if not path:
            raise EditorError("El proyecto no tiene ruta: usa Guardar como.")
        self.root_project().save(path)
        self.path = os.path.abspath(path)
        self.dirty = False
        self.notify("title")
        return self.path

    def title(self) -> str:
        name = os.path.basename(self.path) if self.path else self.project.name
        return f"{name}{' *' if self.dirty else ''}"
