"""
Seguimiento de movimiento sobre el monitor de Programa (Qt).

Dos usos, desde el menú Clip:
  * «Seguir un objeto con este clip»: el clip seleccionado (un título, una imagen, un video encima) recibe keyframes de
    Posición (y de Escala si el objeto se acerca o se aleja) para ir pegado al objeto del video que tiene debajo.
  * «Estabilizar este clip»: se sigue un punto del propio clip y se le aplica el movimiento contrario.
En los dos se dibuja un recuadro ajustado al objeto en el monitor; el cálculo va en un hilo y termina en UN paso de
deshacer. Los keyframes se simplifican (Douglas-Peucker) sin separarse del recorrido más de un cuarto de píxel.
"""
from __future__ import annotations

import logging
import math
import threading
import uuid
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from pyedit import catai, motion, tracking

from . import transform_handles as th
from .controller import Controller
from .scratch_overlay import widget_to_image
from .theme import current as theme_current

log = logging.getLogger(__name__)
SUB_PIXEL = 0.25                                       # error máximo de los keyframes simplificados (px de secuencia)


def _smoothed(vals, half: int):
    """Media móvil centrada (ventana 2·half+1, más corta en los bordes)."""
    if half <= 0 or len(vals) < 3:
        return list(vals)
    acc = [0.0]
    for v in vals:
        acc.append(acc[-1] + v)
    n = len(vals)
    out = []
    for i in range(n):
        a, b = max(0, i - half), min(n, i + half + 1)
        out.append((acc[b] - acc[a]) / (b - a))
    return out


MAX_CROP_ZOOM = 1.6                                    # el recorte automático nunca amplía más que esto


def follow_keys(samples: Dict[int, tracking.Sample], fps: float, tracked, follower, lw: float, lh: float,
                W: int, H: int, base: Tuple[float, float, float], start_frame: int, invert: bool = False,
                smooth: float = 0.0, crop: bool = False):
    """
    Convierte las muestras del seguimiento en keyframes (tiempo local del clip que sigue, valor) para pos_x, pos_y y
    scale. lw/lh: tamaño de la imagen seguida ya ajustada al encuadre (px de secuencia); base: (pos_x, pos_y, scale)
    del clip que sigue en el fotograma donde se marcó el recuadro.
    Estabilizar (invert): con smooth = 0 el punto queda clavado; con smooth > 0 (segundos) solo se quita el temblor y
    se conserva el movimiento de cámara lento (corrección = recorrido − recorrido suavizado). crop amplía lo justo
    para que no se vean bordes vacíos.
    """
    ref = samples[start_frame]
    k = motion.value_at(tracked, "scale", 0.0) / 100.0
    out = {"pos_x": [], "pos_y": [], "scale": []}
    rows = []
    for f in sorted(samples):
        s = samples[f]
        t_seq = tracked.start + (f / fps - tracked.src_in) / (tracked.speed or 1.0)
        tl = t_seq - follower.start
        if tl < -1e-6 or tl > follower.duration + 1e-6:
            continue
        rows.append((tl, (s.cx - ref.cx) * lw * k / W, (s.cy - ref.cy) * lh * k / H,
                     math.log(max(s.scale, 1e-6) / max(ref.scale, 1e-6))))
    if not rows:
        return out
    times = [r[0] for r in rows]
    dxs, dys, lss = ([r[i] for r in rows] for i in (1, 2, 3))
    if not invert:
        for t, dx, dy, ls in zip(times, dxs, dys, lss):
            out["pos_x"].append((t, base[0] + dx))
            out["pos_y"].append((t, base[1] + dy))
            out["scale"].append((t, base[2] * math.exp(ls)))
        return out
    half = int(round(smooth * fps / 2)) if smooth > 0 else 0
    if half:
        sx, sy, ss = _smoothed(dxs, half), _smoothed(dys, half), _smoothed(lss, half)
        dxs = [a - b for a, b in zip(dxs, sx)]
        dys = [a - b for a, b in zip(dys, sy)]
        lss = [a - b for a, b in zip(lss, ss)]
    zoom = 1.0
    if crop:
        # un desplazamiento d (fracción del cuadro) deja un borde de d por un lado: ampliar 1 + 2·d lo tapa
        for dx, dy, ls in zip(dxs, dys, lss):
            need = (1.0 + 2.0 * max(abs(dx), abs(dy))) / min(1.0, math.exp(-ls))
            zoom = max(zoom, need)
        zoom = min(zoom, MAX_CROP_ZOOM)
    for t, dx, dy, ls in zip(times, dxs, dys, lss):
        out["pos_x"].append((t, base[0] - dx))
        out["pos_y"].append((t, base[1] - dy))
        out["scale"].append((t, base[2] * zoom * math.exp(-ls)))
    return out


# ---- seguimientos guardados en el video -------------------------------------------------------------
# Un seguimiento se analiza UNA vez sobre el video y queda guardado en ese clip (con el proyecto). Después cualquier
# texto, imagen o video se vincula a él y se mueve con el objeto, sin volver a analizar.

def pack_samples(samples: Dict[int, tracking.Sample]) -> dict:
    fs = sorted(samples)
    # float() siempre: el seguimiento devuelve números de NumPy y el proyecto se guarda en JSON
    return {"f": [int(f) for f in fs], "x": [round(float(samples[f].cx), 6) for f in fs],
            "y": [round(float(samples[f].cy), 6) for f in fs], "s": [round(float(samples[f].scale), 5) for f in fs]}


def unpack_samples(data: dict) -> Dict[int, tracking.Sample]:
    return {int(f): tracking.Sample(float(x), float(y), float(s))
            for f, x, y, s in zip(data.get("f", ()), data.get("x", ()), data.get("y", ()), data.get("s", ()))}


def project_tracks(project) -> List[Tuple[object, dict]]:
    """Todos los seguimientos guardados del proyecto: (clip de video, seguimiento)."""
    return [(c, tr) for c in project.clips if c.kind == "video" for tr in (getattr(c, "trackings", None) or [])]


def store_track(project, clip, samples: Dict[int, tracking.Sample], fps: float, ref: int) -> dict:
    n = len(project_tracks(project)) + 1
    used = {tr.get("name") for _c, tr in project_tracks(project)}
    while f"Seguimiento {n}" in used:
        n += 1
    entry = {"id": uuid.uuid4().hex[:8], "name": f"Seguimiento {n}", "fps": float(fps), "ref": int(ref),
             "data": pack_samples(samples)}
    clip.trackings = list(getattr(clip, "trackings", None) or []) + [entry]
    return entry


def ref_time(tracked, entry: dict) -> float:
    """Instante de la secuencia del fotograma donde se marcó el recuadro."""
    return tracked.start + (entry["ref"] / entry["fps"] - tracked.src_in) / (tracked.speed or 1.0)


def apply_keys(clip, keys: dict, base: Tuple[float, float, float], W: int, H: int) -> None:
    """Pone los keyframes del seguimiento en el clip (simplificados a un cuarto de píxel)."""
    tol = {"pos_x": SUB_PIXEL / W, "pos_y": SUB_PIXEL / H, "scale": 0.05}
    scale_moves = any(abs(v - base[2]) > 0.5 for _t, v in keys["scale"])
    for prop in ("pos_x", "pos_y") + (("scale",) if scale_moves else ()):
        pts = tracking.simplify(keys[prop], tol[prop])
        motion.reset_prop(clip, prop)
        for t, v in pts:
            motion.add_key(clip, prop, t, v, "linear")


class TrackOverlay(QWidget):
    status = Signal(str)
    _done = Signal(object)

    def __init__(self, controller: Controller, stage, parent=None):
        super().__init__(parent)
        self.setObjectName("TrackOverlay")
        self.c = controller
        self.stage = stage
        self.accent = QColor(theme_current()["accent"])
        self.mode = ""                                 # "follow" | "stabilize"
        self.follower_id = ""
        self._a: Optional[QPointF] = None
        self._b: Optional[QPointF] = None
        self._busy = False
        self.use_ai = True                                 # Cat AI vigila el seguimiento si está instalado
        self.stab_smooth = 0.0                             # estabilizar: 0 = fijo; >0 = suavizar (segundos)
        self.stab_crop = True                              # estabilizar: ampliar para ocultar los bordes
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._done.connect(self._on_done)
        self.hide()

    # ---- entrar / salir ---------------------------------------------------------------------------

    def start(self, mode: str) -> None:
        if self._busy:
            self.status.emit("Ya hay un seguimiento en curso.")
            return
        clip = self.c.inspected_clip()
        if clip is None or clip.kind not in ("video", "image", "text"):
            self.status.emit("Selecciona en la línea de tiempo el clip (texto, imagen o video) que va a moverse.")
            return
        if mode == "stabilize" and clip.kind != "video":
            self.status.emit("Solo se puede estabilizar un clip de video.")
            return
        if mode == "track" and clip.kind != "video":
            self.status.emit("Selecciona el clip de video donde está el objeto (la mano, una cara…).")
            return
        if not (clip.start - 1e-6 <= self.c.playhead < clip.end):
            self.status.emit("Pon el cabezal sobre el clip seleccionado.")
            return
        self.mode, self.follower_id = mode, clip.id
        self._a = self._b = None
        self.setGeometry(self.parentWidget().rect() if self.parentWidget() else self.stage.rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.status.emit("Dibuja un recuadro ajustado al objeto que quieres seguir (Esc para cancelar).")

    def cancel(self) -> None:
        self.hide()
        self.mode = ""

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.cancel()
            self.status.emit("Seguimiento cancelado.")
            return
        super().keyPressEvent(e)

    # ---- qué se sigue ---------------------------------------------------------------------------

    def _tracked_clip(self):
        """El clip cuyo contenido se sigue: el propio (estabilizar) o el video visible más alto por debajo."""
        follower = self.c.project.clip(self.follower_id)
        if follower is None:
            return None, None
        if self.mode in ("stabilize", "track"):
            return follower, follower
        t = self.c.playhead
        below = [c for c in self.c.project.clips
                 if c.kind == "video" and c.id != follower.id and c.enabled and c.start - 1e-6 <= t < c.end
                 and c.track < follower.track and self.c.project.track_active(c.track)]
        if not below:
            below = [c for c in self.c.project.clips if c.kind == "video" and c.id != follower.id
                     and c.start - 1e-6 <= t < c.end]
        return follower, (max(below, key=lambda c: c.track) if below else None)

    def _paint_params(self, clip):
        proj = self.c.project
        fr = self.stage.frame_rect()
        g = th.Geometry(fr.x(), fr.y(), max(fr.width(), 1), max(fr.height(), 1), proj.width, proj.height)
        try:
            info = self.c.info(clip.path)
            lw, lh = th.fit_size(info.width, info.height, proj.width, proj.height)
        except Exception:                                         # noqa: BLE001
            info, lw, lh = None, float(proj.width), float(proj.height)
        tl = min(max(self.c.playhead - clip.start, 0.0), clip.duration)
        return th.paint_params(motion.transform_at(clip, tl), g, lw, lh), lw, lh, info

    # ---- ratón ------------------------------------------------------------------------------------

    def mousePressEvent(self, e) -> None:
        if self._busy:
            return
        self._a = self._b = e.position()
        self.update()

    def mouseMoveEvent(self, e) -> None:
        if self._a is not None:
            self._b = e.position()
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._a is None or self._busy:
            return
        a, b = self._a, e.position()
        if abs(a.x() - b.x()) < 6 or abs(a.y() - b.y()) < 6:
            self.status.emit("El recuadro es muy pequeño: arrastra alrededor del objeto.")
            self._a = self._b = None
            self.update()
            return
        self._b = b
        self._run(a, b)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 40))
        if self._a is not None and self._b is not None:
            r = QRectF(self._a, self._b).normalized()
            p.setPen(QPen(self.accent, 1.6, Qt.PenStyle.DashLine))
            p.drawRect(r)
            c = r.center()
            p.drawLine(QPointF(c.x() - 6, c.y()), QPointF(c.x() + 6, c.y()))
            p.drawLine(QPointF(c.x(), c.y() - 6), QPointF(c.x(), c.y() + 6))
        p.end()

    # ---- cálculo --------------------------------------------------------------------------------------

    def _run(self, a: QPointF, b: QPointF) -> None:
        follower, tracked = self._tracked_clip()
        if tracked is None:
            self.status.emit("No hay ningún video debajo del clip seleccionado en este punto para seguir.")
            self.cancel()
            return
        pp, lw, lh, info = self._paint_params(tracked)
        u0, v0 = widget_to_image(pp, a.x(), a.y())
        u1, v1 = widget_to_image(pp, b.x(), b.y())
        box = ((u0 + u1) / 2, (v0 + v1) / 2, abs(u1 - u0), abs(v1 - v0))
        if not (0 <= box[0] <= 1 and 0 <= box[1] <= 1):
            self.status.emit("El recuadro debe estar dentro de la imagen del video.")
            return
        fps = (info.fps if info is not None and info.fps else self.c.project.fps) or 30.0
        tl = self.c.playhead - tracked.start
        start = int(round((tracked.src_in + tl * (tracked.speed or 1.0)) * fps))
        first = int(math.floor(tracked.src_in * fps + 1e-6))
        last = max(first, int(math.ceil(tracked.src_out * fps - 1e-6)) - 1)
        start = min(max(start, first), last)
        f_tl = self.c.playhead - follower.start
        base = (motion.value_at(follower, "pos_x", f_tl), motion.value_at(follower, "pos_y", f_tl),
                motion.value_at(follower, "scale", f_tl))
        self._busy = True
        mode, follower_id, tracked_id = self.mode, follower.id, tracked.id
        stab = (self.stab_smooth, self.stab_crop)
        path, W, H = tracked.path, self.c.project.width, self.c.project.height
        ai = self.use_ai and catai.available()
        label = "Siguiendo el objeto con Cat AI…" if ai else "Siguiendo el objeto…"
        self.status.emit(label)

        def progress(done: int, total: int) -> bool:
            if done % 15 == 0:
                self.status.emit(f"{label} {done}/{total}")
            return True

        def work() -> None:
            try:
                if ai:
                    samples = tracking.track_ai(path, start, first, last, box, "both", progress)
                else:
                    samples = tracking.track(path, start, first, last, box, "both", progress)
                self._done.emit((mode, follower_id, tracked_id, samples, fps, lw, lh, W, H, base, start, stab))
            except Exception as exc:                              # noqa: BLE001
                log.exception("Seguimiento")
                self._done.emit(str(exc))

        threading.Thread(target=work, daemon=True, name="tracking").start()

    def _on_done(self, result) -> None:
        self._busy = False
        self.cancel()
        if self.c.tool != "scratch":
            catai.release()                                # la memoria de la red vuelve al equipo
        if isinstance(result, str):
            self.status.emit(f"Seguimiento: {result}")
            return
        mode, follower_id, tracked_id, samples, fps, lw, lh, W, H, base, start, stab = result
        follower = self.c.project.clip(follower_id)
        tracked = self.c.project.clip(tracked_id)
        if follower is None or tracked is None or start not in samples:
            self.status.emit("Seguimiento: el clip cambió mientras se calculaba; vuelve a intentarlo.")
            return
        if mode == "track":                                 # solo se guarda: luego se vinculan textos y clips
            holder = {}
            self.c.edit_motion(lambda p: holder.update(e=store_track(p, p.clip(tracked_id), samples, fps, start)))
            self.status.emit(f"«{holder['e']['name']}» guardado ({len(samples)} fotogramas). Ahora selecciona uno o "
                             "varios textos (o clips) y pulsa «Vincular al seguimiento».")
            return
        keys = follow_keys(samples, fps, tracked, follower, lw, lh, W, H, base, start, invert=(mode == "stabilize"),
                           smooth=stab[0], crop=stab[1])
        holder = {}

        def op(project) -> None:
            apply_keys(project.clip(follower_id), keys, base, W, H)
            if mode == "follow":                           # el seguimiento queda guardado para vincular más textos
                holder["e"] = store_track(project, project.clip(tracked_id), samples, fps, start)

        self.c.edit_motion(op)
        n = len(keys["pos_x"])
        if mode == "stabilize":
            self.status.emit(f"Seguimiento listo: {n} fotogramas, clip estabilizado. Ajusta o borra los keyframes en "
                             "Controles de efectos si hace falta.")
        else:
            self.status.emit(f"Clip pegado al objeto ({n} fotogramas). Queda guardado como «{holder['e']['name']}»: "
                             "puedes vincularle más textos.")

    # ---- vincular clips a un seguimiento guardado -------------------------------------------------

    def _fit(self, tracked) -> Tuple[float, float]:
        proj = self.c.project
        try:
            info = self.c.info(tracked.path)
            return th.fit_size(info.width, info.height, proj.width, proj.height)
        except Exception:                                  # noqa: BLE001
            return float(proj.width), float(proj.height)

    def link(self, ids, tracked_id: str, track_id: str) -> Tuple[int, int]:
        """Vincula los clips `ids` (textos, imágenes, videos) al seguimiento guardado: se mueven con el objeto desde
        donde están ahora. Un solo paso de deshacer. Devuelve (vinculados, sin tiempo en común con el video)."""
        proj = self.c.project
        tracked = proj.clip(tracked_id)
        entry = next((tr for tr in (getattr(tracked, "trackings", None) or []) if tr.get("id") == track_id), None)
        if tracked is None or entry is None:
            return 0, 0
        samples, fps, ref = unpack_samples(entry["data"]), float(entry["fps"]), int(entry["ref"])
        if ref not in samples:
            return 0, 0
        lw, lh = self._fit(tracked)
        W, H = proj.width, proj.height
        t_ref = ref_time(tracked, entry)
        plan, skipped = [], 0
        for cid in ids:
            f = proj.clip(cid)
            if f is None or f.id == tracked_id or f.kind not in ("video", "image", "text"):
                continue
            tl = min(max(t_ref - f.start, 0.0), f.duration)
            base = (motion.value_at(f, "pos_x", tl), motion.value_at(f, "pos_y", tl),
                    motion.value_at(f, "scale", tl))
            keys = follow_keys(samples, fps, tracked, f, lw, lh, W, H, base, ref)
            if len(keys["pos_x"]) < 2:
                skipped += 1
                continue
            plan.append((f.id, keys, base))
        if plan:
            self.c.edit_motion(lambda p: [apply_keys(p.clip(fid), k, b, W, H) for fid, k, b in plan])
        return len(plan), skipped
