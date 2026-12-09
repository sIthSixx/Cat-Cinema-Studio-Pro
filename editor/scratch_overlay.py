"""
Scratching Cat sobre el monitor de Programa (Qt): se pinta con la herramienta del gato y se analiza con seguimiento.

* Clic y arrastre = trazo de AÑADIR (lo que quieres aislar). Con Alt, clic derecho o el botón «Quitar» = trazo de QUITAR.
* La barra de arriba analiza hacia atrás, hacia delante o en ambos sentidos desde el fotograma actual.
* Al soltar cada trazo se calcula al momento la máscara de ESE fotograma (vista previa, en segundo plano) y lo
  seleccionado se sombrea de carmesí translúcido con el contorno marcado: se ve qué se va a quedar antes de analizar.
  Después se analiza hacia delante, hacia atrás o en los dos sentidos, y cada fotograma analizado se ve igual.
* Al terminar, el clip recibe (o actualiza) el efecto «Scratching Cat» en un solo paso de deshacer; se ajusta en
  Controles de efectos (ampliar/contraer, suavizado, invertir, ver la máscara).

El cálculo va en un hilo aparte, a resolución reducida, y se puede detener cuando se quiera (lo hecho se conserva).
"""
from __future__ import annotations

import glob
import logging
import math
import os
import copy
import threading
import time
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QWidget)

from pyedit import catai, motion, scratch

from . import transform_handles as th
from .controller import Controller
from .icons import apply_icon
from .theme import current as theme_current

log = logging.getLogger(__name__)
FX_TYPE = "scratching_cat"
SELECTION = QColor(220, 20, 60)                         # carmesí: lo seleccionado
SELECTION_OPACITY = 0.42                                # translúcido: se sigue viendo la imagen debajo


def stroke_signature(strokes) -> tuple:
    """Identifica los trazos de un fotograma (para saber si la vista previa sigue valiendo)."""
    return tuple((s.kind, round(s.radius, 4), len(s.points), tuple(round(v, 4) for v in s.points[0]),
                  tuple(round(v, 4) for v in s.points[-1])) for s in strokes)


def widget_to_image(pp: th.PaintParams, x: float, y: float) -> Tuple[float, float]:
    """Punto del monitor → coordenadas 0..1 de la imagen del clip (inverso de PaintParams.map_point)."""
    vx, vy = x - pp.tx, y - pp.ty
    a = math.radians(-pp.rot)
    ux, uy = vx * math.cos(a) - vy * math.sin(a), vx * math.sin(a) + vy * math.cos(a)
    qx = ux / (pp.sx or 1e-9) + pp.ax
    qy = uy / (pp.sy or 1e-9) + pp.ay
    return (qx - pp.rx) / max(pp.rw, 1e-9), (qy - pp.ry) / max(pp.rh, 1e-9)


def source_frame(clip, local_t: float, fps: float) -> int:
    """Fotograma del archivo que se ve en el instante local `local_t` del clip."""
    return int(round((clip.src_in + local_t * (clip.speed or 1.0)) * fps))


class ScratchOverlay(QWidget):
    status = Signal(str)
    _progress = Signal(int, int)
    _finished = Signal(str, object)              # id del clip, (ruta, inicio) o mensaje de error
    _previewed = Signal()                        # la vista previa de un fotograma está lista

    def __init__(self, controller: Controller, stage, work_root: str, parent=None):
        super().__init__(parent)
        self.setObjectName("ScratchOverlay")
        self.c = controller
        self.stage = stage
        self.work_root = work_root
        self.accent = QColor(theme_current()["accent"])
        self.red = QColor(theme_current().get("accent2", "#e8233f"))
        self.radius = 0.014
        self.use_ai = True                       # Cat AI si está instalado
        self._jobs: dict = {}                    # id del clip -> (carpeta, Job)
        self._points: List[Tuple[float, float]] = []
        self._kind = "add"
        self._busy = False
        self._cancel = False
        self._mask_cache: Tuple[Optional[str], Optional[tuple]] = (None, None)
        self._preview: dict = {}                 # id del clip -> (fotograma, firma de los trazos) ya calculado
        self._preview_busy = False
        self._preview_next = None                # la última petición mientras se calculaba otra
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self._build_bar()
        self._progress.connect(self._on_progress)
        self._finished.connect(self._on_finished)
        self._previewed.connect(self.update)
        controller.subscribe(self._on_event)
        self.hide()

    # ---- barra ----------------------------------------------------------------------------------

    def _build_bar(self) -> None:
        bar = QFrame(self)
        bar.setObjectName("ScratchBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(10, 5, 8, 5)
        lay.setSpacing(4)
        self.title = QLabel("Scratching Cat")
        self.title.setObjectName("ScratchTitle")
        lay.addWidget(self.title)
        self.btn_add = self._seg("Añadir", "Trazo de AÑADIR: pinta sobre lo que quieres aislar")
        self.btn_sub = self._seg("Quitar", "Trazo de QUITAR: pinta sobre lo que no debe entrar (o mantén Alt)")
        self.btn_add.setChecked(True)
        grp = QButtonGroup(bar)
        grp.addButton(self.btn_add)
        grp.addButton(self.btn_sub)
        self.btn_add.toggled.connect(lambda on: setattr(self, "_kind", "add" if on else "sub"))
        for b in (self.btn_add, self.btn_sub):
            lay.addWidget(b)
        self.btn_ai = self._seg("Cat AI", "")
        self.btn_ai.toggled.connect(self._on_ai_toggled)
        lay.addSpacing(4)
        lay.addWidget(self.btn_ai)
        self._sync_ai()
        self.size = QSlider(Qt.Orientation.Horizontal)
        self.size.setRange(4, 50)
        self.size.setValue(14)
        self.size.setFixedWidth(64)
        lay.addSpacing(10)
        self.size.setToolTip("Grosor del pincel")
        self.size.valueChanged.connect(lambda v: setattr(self, "radius", v / 1000.0))
        lay.addWidget(self.size)
        self.btn_back = self._action("step_back", "Analizar hacia atrás desde este fotograma", lambda: self.run("backward"))
        self.btn_both = self._action("fit", "Analizar en ambos sentidos", lambda: self.run("both"))
        self.btn_fwd = self._action("step_fwd", "Analizar hacia delante desde este fotograma", lambda: self.run("forward"))
        self.btn_undo = self._action("history", "Quitar el último trazo de este fotograma", self.undo_stroke)
        self.btn_clear = self._action("trash", "Borrar todos los trazos y el análisis de este clip", self.clear_all)
        self.btn_stop = self._action("close", "Detener el análisis (lo hecho se conserva)", self.stop)
        for b in (self.btn_back, self.btn_both, self.btn_fwd, self.btn_undo, self.btn_clear, self.btn_stop):
            lay.addWidget(b)
        self.btn_stop.hide()
        self.info = QLabel("")
        self.info.setObjectName("Hint")
        lay.addWidget(self.info)
        self.bar = bar

    def _sync_ai(self) -> None:
        """Cat AI se usa si está instalado (y no se apagó a mano). Sin él, el motor clásico."""
        ok = catai.available()
        self.btn_ai.blockSignals(True)
        self.btn_ai.setEnabled(ok)
        self.btn_ai.setChecked(ok and self.use_ai)
        self.btn_ai.blockSignals(False)
        if ok:
            where = "la tarjeta gráfica" if catai.gpu_available() else "el procesador"
            self.btn_ai.setToolTip("Cat AI: inteligencia artificial local para recortar y seguir el sujeto con precisión "
                                   f"(se ejecuta en {where}). Apágalo para usar el motor clásico, más ligero.")
        else:
            self.btn_ai.setToolTip("Cat AI no está instalado: se usa el motor clásico (por color y movimiento).")

    def _on_ai_toggled(self, on: bool) -> None:
        self.use_ai = on
        self.status.emit("Scratching Cat usará Cat AI." if on else "Scratching Cat usará el motor clásico.")

    def _seg(self, text: str, tip: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("SegButton")
        b.setCheckable(True)
        b.setToolTip(tip)
        b.setMinimumWidth(b.fontMetrics().horizontalAdvance(text) + 26)   # el estilo añade relleno: sin pisarse
        return b

    def _action(self, icon: str, tip: str, slot) -> QPushButton:
        b = QPushButton()
        b.setObjectName("Transport")
        apply_icon(b, icon, "·", 16)
        b.setToolTip(tip)
        b.clicked.connect(lambda checked=False: slot())
        return b

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_bar()

    def _place_bar(self) -> None:
        room = max(self.width() - 16, 50)
        self.title.show()
        self.info.show()
        if self.bar.sizeHint().width() > room:            # monitor estrecho: primero el texto de estado…
            self.info.hide()
        if self.bar.sizeHint().width() > room:            # …y luego el nombre (sigue en la herramienta)
            self.title.hide()
        self.bar.adjustSize()
        w = min(self.bar.sizeHint().width(), max(self.width() - 16, 50))
        h = self.bar.sizeHint().height()
        self.bar.setGeometry(int((self.width() - w) / 2), 6, int(w), h)
        if self.isVisible():
            self.stage.set_top_reserve(h + 12)           # la imagen baja: la barra no tapa cabezas ni títulos

    # ---- estado --------------------------------------------------------------------------------

    def _on_event(self, event: str) -> None:
        if event == "tool":
            self.setVisible(self.c.tool == "scratch")
            if not self.isVisible():
                self.stage.set_top_reserve(0)
                if not self._busy:
                    catai.release()              # fuera de la herramienta: la memoria de la red vuelve al equipo
            if self.isVisible():
                self._sync_ai()
                self.raise_()
                self._place_bar()
                if self._target() is None:
                    self.status.emit("Scratching Cat: selecciona un clip de video en la línea de tiempo y pinta sobre "
                                     "lo que quieres aislar.")
        if self.isVisible() and event in ("selection", "project", "playhead", "tool"):
            self._refresh_info()
            self.update()

    def _target(self):
        """(clip, PaintParams, tiempo local) del clip seleccionado de video bajo el cabezal."""
        clip = self.c.inspected_clip()
        if clip is None or clip.kind != "video":
            return None
        t = self.c.playhead
        if not (clip.start - 1e-6 <= t < clip.end):
            return None
        proj = self.c.project
        fr = self.stage.frame_rect()
        g = th.Geometry(fr.x(), fr.y(), max(fr.width(), 1), max(fr.height(), 1), proj.width, proj.height)
        try:
            info = self.c.info(clip.path)
            lw, lh = th.fit_size(info.width, info.height, proj.width, proj.height)
        except Exception:                                         # noqa: BLE001
            lw, lh = float(proj.width), float(proj.height)
        tl = self.c.local_time(clip)
        return clip, th.paint_params(motion.transform_at(clip, tl), g, lw, lh), tl

    def job_for(self, clip) -> Tuple[str, scratch.Job]:
        folder = os.path.join(self.work_root, clip.id)
        cached = self._jobs.get(clip.id)
        if cached is not None and cached[1].path == os.path.abspath(clip.path):
            return cached
        job = scratch.Job.load(folder)
        if job is None or job.path != os.path.abspath(clip.path):
            job = scratch.new_job(clip.path)
        os.makedirs(folder, exist_ok=True)
        self._jobs[clip.id] = (folder, job)
        return folder, job

    def _refresh_info(self) -> None:
        if self._busy:
            return
        tgt = self._target()
        if tgt is None:
            self.info.setText("Selecciona un clip de video")
        else:
            try:
                _folder, job = self.job_for(tgt[0])
                idx = source_frame(tgt[0], tgt[2], job.fps)
                n = sum(1 for s in job.strokes if s.frame == idx)
                first, last = scratch.clip_range(tgt[0].src_in, tgt[0].src_out, job.fps)
                done = scratch.coverage(job, first, last)
                self.info.setText(f"{n} trazo(s) aquí · {done}/{last - first + 1} fotogramas analizados")
            except Exception as exc:                              # noqa: BLE001
                self.info.setText(str(exc))
        self._place_bar()

    # ---- pintar --------------------------------------------------------------------------------

    def mousePressEvent(self, e) -> None:
        if self._busy or self.bar.geometry().contains(e.position().toPoint()):
            return super().mousePressEvent(e)
        tgt = self._target()
        if tgt is None:
            self.status.emit("Scratching Cat: selecciona un clip de video y pon el cabezal sobre él.")
            return
        alt = bool(e.modifiers() & Qt.KeyboardModifier.AltModifier) or e.button() == Qt.MouseButton.RightButton
        self._stroke_kind = "sub" if (alt or self._kind == "sub") else "add"
        self._points = [widget_to_image(tgt[1], e.position().x(), e.position().y())]
        self.update()

    def mouseMoveEvent(self, e) -> None:
        if not self._points:
            return
        tgt = self._target()
        if tgt is None:
            return
        p = widget_to_image(tgt[1], e.position().x(), e.position().y())
        last = self._points[-1]
        if math.hypot(p[0] - last[0], p[1] - last[1]) > 0.004:
            self._points.append(p)
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if not self._points:
            return
        pts = [(min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)) for x, y in self._points]
        self._points = []
        tgt = self._target()
        if tgt is None:
            return
        try:
            folder, job = self.job_for(tgt[0])
        except Exception as exc:                                  # noqa: BLE001
            self.status.emit(str(exc))
            return
        idx = source_frame(tgt[0], tgt[2], job.fps)
        job.strokes.append(scratch.Stroke(idx, self._stroke_kind, pts, self.radius))
        job.save(folder)
        self._request_preview(tgt[0].id, folder, job, idx)
        self._refresh_info()
        self.update()

    def undo_stroke(self) -> None:
        tgt = self._target()
        if tgt is None or self._busy:
            return
        folder, job = self.job_for(tgt[0])
        idx = source_frame(tgt[0], tgt[2], job.fps)
        for i in range(len(job.strokes) - 1, -1, -1):
            if job.strokes[i].frame == idx:
                del job.strokes[i]
                job.save(folder)
                break
        self._request_preview(tgt[0].id, folder, job, idx)
        self._refresh_info()
        self.update()

    def clear_all(self) -> None:
        tgt = self._target()
        if tgt is None or self._busy:
            return
        folder, job = self.job_for(tgt[0])
        scratch.clear_from(folder, job, 0, "all")
        job.strokes = []
        job.save(folder)
        self._mask_cache = (None, None)
        self._preview.pop(tgt[0].id, None)
        self.status.emit("Scratching Cat: trazos y análisis borrados (el efecto del clip sigue hasta que lo quites).")
        self._refresh_info()
        self.update()

    # ---- vista previa de la selección (un solo fotograma, al soltar cada trazo) ----------------------

    def _request_preview(self, clip_id: str, folder: str, job: scratch.Job, idx: int) -> None:
        if not scratch.available():
            return
        own = [s for s in job.strokes if s.frame == idx]
        if not any(s.kind == "add" for s in own):
            self._preview.pop(clip_id, None)
            return
        req = (clip_id, folder, copy.deepcopy(job), idx, stroke_signature(own))
        if self._preview_busy:
            self._preview_next = req                    # se calcula al terminar la que está en curso
            return
        self._preview_busy = True
        ai = self.use_ai and catai.available()

        def work(r=req) -> None:
            while r is not None:
                cid, fold, jb, i, sig = r
                pfold = os.path.join(fold, "seleccion")
                try:
                    jb.done = []
                    if ai:
                        catai.analyze(pfold, jb, i, i, i, "forward")
                    else:
                        scratch.analyze(pfold, jb, i, i, i, "forward")
                    self._preview[cid] = (i, sig)
                except Exception:                                 # noqa: BLE001 - la vista previa es una ayuda
                    log.exception("Scratching Cat: vista previa")
                self._previewed.emit()
                r, self._preview_next = self._preview_next, None
            self._preview_busy = False

        threading.Thread(target=work, daemon=True, name="scratching-cat-preview").start()

    def _mask_path(self, clip_id: str, folder: str, job: scratch.Job, idx: int) -> Optional[str]:
        """La máscara que se enseña: la vista previa si corresponde a los trazos actuales de este fotograma; si no,
        el fotograma ya analizado."""
        own = [s for s in job.strokes if s.frame == idx]
        if own and self._preview.get(clip_id) == (idx, stroke_signature(own)):
            path = scratch.frame_file(os.path.join(folder, "seleccion"), idx)
            if os.path.exists(path):
                return path
        path = scratch.frame_file(folder, idx)
        return path if os.path.exists(path) else None

    def _mask_image(self, path: Optional[str]) -> Optional[tuple]:
        """(imagen carmesí translúcida, contornos) de la máscara: así se ve qué está seleccionado."""
        if not path:
            return None
        key = f"{path}:{os.path.getmtime(path)}"
        if self._mask_cache[0] == key:
            return self._mask_cache[1]
        gray = QImage(path)
        if gray.isNull():
            return None
        gray = gray.convertToFormat(QImage.Format.Format_Grayscale8)
        tint = QImage(gray.size(), QImage.Format.Format_ARGB32_Premultiplied)
        tint.fill(SELECTION)
        tint.setAlphaChannel(gray)                                 # solo se tiñe lo que está dentro de la máscara
        img = QImage(tint.size(), QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setOpacity(SELECTION_OPACITY)
        p.drawImage(0, 0, tint)
        p.end()
        outlines = []
        try:
            import cv2
            m = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
            contours, _h = cv2.findContours((m > 127).astype("uint8"), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            hgt, wid = m.shape[:2]
            for cnt in contours:
                if len(cnt) >= 3 and cv2.contourArea(cnt) > 4:
                    outlines.append([(float(x) / wid, float(y) / hgt) for x, y in cnt.reshape(-1, 2)])
        except Exception:                                          # noqa: BLE001 - sin contorno, solo el tinte
            outlines = []
        self._mask_cache = (key, (img, outlines))
        return img, outlines

    def paintEvent(self, event) -> None:
        tgt = self._target()
        if tgt is None:
            return
        clip, pp, tl = tgt
        try:
            folder, job = self.job_for(clip)
        except Exception:                                         # noqa: BLE001
            return
        idx = source_frame(clip, tl, job.fps)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(pp.tx, pp.ty)
        p.rotate(pp.rot)
        p.scale(pp.sx, pp.sy)
        p.translate(-pp.ax, -pp.ay)
        rect = QRectF(pp.rx, pp.ry, pp.rw, pp.rh)
        shown = self._mask_image(self._mask_path(clip.id, folder, job, idx))
        if shown is not None:
            img, outlines = shown
            p.drawImage(rect, img)
            edge = QColor(SELECTION)
            edge.setAlpha(230)
            p.setPen(QPen(edge, 2.0 / max(abs(pp.sx), 1e-6)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for pts in outlines:
                path = QPainterPath(QPointF(pp.rx + pts[0][0] * pp.rw, pp.ry + pts[0][1] * pp.rh))
                for x, y in pts[1:]:
                    path.lineTo(pp.rx + x * pp.rw, pp.ry + y * pp.rh)
                path.closeSubpath()
                p.drawPath(path)
        strokes = [(s.kind, s.points, s.radius) for s in job.strokes if s.frame == idx]
        if self._points:
            strokes.append((self._stroke_kind, self._points, self.radius))
        for kind, pts, radius in strokes:
            col = QColor(self.accent if kind == "add" else self.red)
            col.setAlpha(200)
            pen = QPen(col, max(1.5, 2 * radius * pp.rw), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            path = QPainterPath(QPointF(pp.rx + pts[0][0] * pp.rw, pp.ry + pts[0][1] * pp.rh))
            for x, y in pts[1:]:
                path.lineTo(pp.rx + x * pp.rw, pp.ry + y * pp.rh)
            if len(pts) == 1:
                path.lineTo(pp.rx + pts[0][0] * pp.rw + 0.1, pp.ry + pts[0][1] * pp.rh)
            p.drawPath(path)
        p.end()

    # ---- análisis --------------------------------------------------------------------------------

    def run(self, direction: str) -> None:
        if self._busy:
            return
        if not scratch.available():
            self.status.emit("Scratching Cat necesita OpenCV, que no está disponible en esta instalación.")
            return
        tgt = self._target()
        if tgt is None:
            self.status.emit("Scratching Cat: selecciona un clip de video y pon el cabezal sobre él.")
            return
        clip, _pp, tl = tgt
        folder, job = self.job_for(clip)
        idx = source_frame(clip, tl, job.fps)
        if not any(s.frame == idx and s.kind == "add" for s in job.strokes):
            self.status.emit("Scratching Cat: pinta al menos un trazo de «Añadir» sobre el sujeto en este fotograma.")
            return
        first, last = scratch.clip_range(clip.src_in, clip.src_out, job.fps)
        idx = min(max(idx, first), last)
        self._busy, self._cancel = True, False
        self._set_running(True)
        clip_id = clip.id

        def progress(done: int, total: int) -> bool:
            self._progress.emit(done, total)
            return not self._cancel

        def work() -> None:
            try:
                if self.use_ai and catai.available():
                    catai.analyze(folder, job, idx, first, last, direction, progress)
                else:
                    scratch.analyze(folder, job, idx, first, last, direction, progress)
                for old in glob.glob(os.path.join(folder, "matte_*.mkv")):
                    try:
                        os.remove(old)
                    except OSError:
                        pass
                path, origin = scratch.assemble(folder, job)
                final = os.path.join(folder, f"matte_{int(time.time() * 1000)}.mkv")
                os.replace(path, final)                            # nombre nuevo: la vista previa se recalcula
                self._finished.emit(clip_id, (final, origin))
            except Exception as exc:                              # noqa: BLE001
                log.exception("Scratching Cat")
                self._finished.emit(clip_id, str(exc))

        threading.Thread(target=work, daemon=True, name="scratching-cat").start()

    def stop(self) -> None:
        self._cancel = True

    def _set_running(self, on: bool) -> None:
        for b in (self.btn_back, self.btn_both, self.btn_fwd, self.btn_undo, self.btn_clear):
            b.setEnabled(not on)
        self.btn_stop.setVisible(on)
        self._place_bar()

    def _on_progress(self, done: int, total: int) -> None:
        engine = "Cat AI" if self.use_ai and catai.available() else "clásico"
        self.info.setText(f"Analizando ({engine})… {done}/{total}")
        self._place_bar()
        self.update()

    def _on_finished(self, clip_id: str, result) -> None:
        self._busy = False
        self._set_running(False)
        if isinstance(result, str):
            self.status.emit(f"Scratching Cat: {result}")
            self._refresh_info()
            return
        path, origin = result
        clip = self.c.project.clip(clip_id) if hasattr(self.c.project, "clip") else None
        if clip is None:
            self._refresh_info()
            return
        with self.c.transaction("Scratching Cat"):
            p = self.c.project
            fx_id = next((e["id"] for e in clip.effects if e.get("type") == FX_TYPE), None)
            if fx_id is None:
                fx_id = p.fx_edit(clip_id, "add", type=FX_TYPE)
            p.fx_edit(clip_id, "set", fx_id=fx_id, key="matte", value=path)
            p.fx_edit(clip_id, "set", fx_id=fx_id, key="origin", value=f"{origin:.6f}")
        msg = ("Scratching Cat: listo. Ajusta el borde en Controles de efectos; para corregir, pinta en el fotograma "
               "que falle y vuelve a analizar desde ahí.")
        cached = self._jobs.get(clip_id)
        if cached is not None:                                     # solo una parte del clip: que se sepa (no «falló»)
            first, last = scratch.clip_range(clip.src_in, clip.src_out, cached[1].fps)
            done, total = scratch.coverage(cached[1], first, last), last - first + 1
            if done < total:
                msg = (f"Scratching Cat: máscara en {done} de {total} fotogramas del clip; en el resto el clip se ve "
                       "entero. Para cubrirlo todo, analiza en ambos sentidos desde el fotograma donde pintaste.")
        self.status.emit(msg)
        self._refresh_info()
        self.update()
