"""
Controles directos sobre el monitor de programa (Qt): caja del clip seleccionado con asas para moverlo, escalarlo, girarlo
y mover su punto de anclaje. La geometría y los cálculos están en transform_handles.py (sin Qt).

Cada arrastre es UN solo paso de deshacer y escribe en Controles del clip (si la propiedad está animada, crea un keyframe).
Si el clic no cae sobre la caja, el evento pasa al monitor (doble clic = pantalla completa, etc.).
"""
from __future__ import annotations

import logging
from typing import Dict, Optional, Tuple

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from pyedit import motion

from . import controls_logic as cl
from . import transform_handles as th
from .controller import Controller
from .theme import current as theme_current

PROP_ROW = {"pos_x": "pos", "pos_y": "pos", "scale": "scale", "scale_w": "scale_w", "rotation": "rotation",
            "anchor_x": "anchor", "anchor_y": "anchor"}
CURSORS = {"rotate": Qt.CursorShape.CrossCursor, "anchor": Qt.CursorShape.CrossCursor,
           "move": Qt.CursorShape.SizeAllCursor}


class TransformOverlay(QWidget):
    def __init__(self, controller: Controller, stage, parent=None):
        super().__init__(parent or stage)
        self.c = controller
        self.stage = stage
        self.enabled = True
        self.accent = QColor(theme_current()["accent"])
        self._drag: Optional[th.DragState] = None
        self._token: Optional[str] = None
        self._clip_id: Optional[str] = None
        self._t_local = 0.0
        self._hover: Optional[str] = None
        self.on_double_click = None                                   # doble clic sobre un texto: escribir ahí
        self.text_mover = None                                        # agarrar y mover textos (TextToolOverlay)
        self._text_drag = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        controller.subscribe(self._on_event)

    def _on_event(self, event: str) -> None:
        if event in ("selection", "project", "playhead", "drag"):
            self.update()
            self.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        for name in ("ScratchOverlay", "TrackOverlay", "TextToolOverlay"):                # capas que ocupan lo mismo
            for child in self.findChildren(QWidget, name):
                child.setGeometry(self.rect())

    def set_enabled(self, on: bool) -> None:
        self.enabled = bool(on)
        self.update()

    # ---- qué clip y dónde ------------------------------------------------------------------------

    def _target(self):
        """(clip, geometría, lw, lh, tf, t_local) del clip seleccionado si es de video/imagen y está bajo el cabezal."""
        if not self.enabled or self.c.tool == "scratch":
            return None
        clip = self.c.inspected_clip()
        if clip is None or clip.kind not in ("video", "image"):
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
        except Exception:                                           # noqa: BLE001 - sin datos, se usa el encuadre entero
            lw, lh = float(proj.width), float(proj.height)
        tl = self.c.local_time(clip)
        return clip, g, lw, lh, motion.transform_at(clip, tl), tl

    # ---- dibujo ----------------------------------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        box = self.text_mover.selected_box() if self.text_mover is not None else None
        if box is not None:                                           # texto seleccionado: su recuadro
            p = QPainter(self)
            self.text_mover.paint_moving(p)                           # el texto que arrastras, al instante
            p.setPen(QPen(self.accent, 1.5, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(box)
            p.end()
        tgt = self._target()
        if tgt is None:
            return
        clip, g, lw, lh, tf, _ = tgt
        if self._drag is not None:
            tf = {**tf, **getattr(self, "_live", {})}
        box = th.layer_box(tf, g, lw, lh)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(self.accent, 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(QPolygonF([QPointF(*c) for c in box.corners]))
        p.setBrush(QBrush(QColor("#0b0b0c")))
        r = th.HANDLE_PX / 2
        for x, y in box.corners:
            p.drawRect(int(x - r), int(y - r), int(2 * r), int(2 * r))
        if not motion.effective_uniform(clip):
            for x, y in box.edges:
                p.drawRect(int(x - r + 1), int(y - r + 1), int(2 * r - 2), int(2 * r - 2))
        top = box.edges[0]
        p.drawLine(int(top[0]), int(top[1]), int(box.rotate[0]), int(box.rotate[1]))
        p.drawEllipse(QPointF(*box.rotate), r, r)
        px, py = box.pivot
        p.drawLine(int(px - 8), int(py), int(px + 8), int(py))
        p.drawLine(int(px), int(py - 8), int(px), int(py + 8))
        p.drawEllipse(QPointF(px, py), 4.0, 4.0)
        p.end()

    # ---- ratón ---------------------------------------------------------------------------------------------------

    def _hit(self, pos) -> Optional[Tuple[str, tuple]]:
        tgt = self._target()
        if tgt is None:
            return None
        clip, g, lw, lh, tf, tl = tgt
        box = th.layer_box(tf, g, lw, lh)
        kind = th.hit_test(box, (pos.x(), pos.y()), motion.effective_uniform(clip))
        if kind is None:
            return None
        return kind, tgt

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            e.ignore()
            return
        if self.enabled and self.text_mover is not None and self.text_mover.begin_move(e.position()):
            self._text_drag = True                                    # el texto va encima: se agarra antes que el video
            e.accept()
            return
        hit = self._hit(e.position())
        if hit is None:
            e.ignore()
            return
        kind, (clip, g, lw, lh, tf, tl) = hit
        self._clip_id, self._t_local = clip.id, tl
        self._drag = th.begin_drag(kind, (e.position().x(), e.position().y()), tf, g, lw, lh, motion.effective_uniform(clip))
        self._token = self.c.begin_drag()
        self._live = {}
        e.accept()

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.on_double_click is not None \
                and self.on_double_click(e.position()):
            e.accept()
            return
        e.ignore()

    def mouseMoveEvent(self, e) -> None:
        if self._text_drag:
            self.text_mover.move_to(e.position(), bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            e.accept()
            return
        if self._drag is None:
            if self.enabled and self.text_mover is not None and self.text_mover.text_at(e.position()) is not None:
                kind = "move"                                         # sobre un texto: se puede agarrar
            else:
                hit = self._hit(e.position())
                kind = hit[0] if hit else None
            if kind != self._hover:
                self._hover = kind
                self.setCursor(CURSORS.get(kind, Qt.CursorShape.SizeFDiagCursor) if kind else Qt.CursorShape.ArrowCursor)
            e.ignore()
            return
        snap = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        values = th.drag_update(self._drag, (e.position().x(), e.position().y()), snap)
        self._live = values
        self._apply(values)
        e.accept()

    def _apply(self, values: Dict[str, float]) -> None:
        by_row: Dict[str, Dict[str, float]] = {}
        for prop, v in values.items():
            by_row.setdefault(PROP_ROW[prop], {})[prop] = v
        clip_id, t = self._clip_id, self._t_local

        def run(project) -> None:
            for key, vals in by_row.items():
                cl.op_set_values(clip_id, cl.ROW_DEFS[key], vals, t)(project)
        try:
            self.c.apply_drag(self._token, run)
        except Exception:                                           # noqa: BLE001
            logging.exception("No pude aplicar el arrastre")

    def mouseReleaseEvent(self, e) -> None:
        if self._text_drag:
            self._text_drag = False
            self.text_mover.end_move()
            e.accept()
            return
        if self._drag is None:
            e.ignore()
            return
        self._drag = None
        token, self._token = self._token, None
        if token is not None:
            self.c.end_drag(token)
        self.update()
        e.accept()
