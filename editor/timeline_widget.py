"""
Línea de tiempo multipista (Qt). Solo dibuja y traduce eventos: toda la lógica de
geometría, imán, arrastres y selección está en timeline_logic.TimelineView (sin Qt).
"""
from __future__ import annotations

import math
import os
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox,
                               QScrollBar, QToolButton, QVBoxLayout, QWidget)

from pyedit import EditorError
from pyedit.media import PEAKS_PER_SECOND, MediaCache
from pyedit.project import CLIP_LABELS, DEFAULT_IMAGE_DURATION, MARKER_KINDS, TClip, is_image

from .clip_colors import LABEL_COLORS, color_key
from .controller import Controller
from .drag_logic import DRAG_MIME, MIME_EFFECT, DragPayload, drop_components
from .icons import apply_icon, paint_icon
from .strip_logic import detail_level
from .strip_paint import SheetStore, paint_filmstrip, paint_wave
from .studio_state import MEDIA_EXTS
from .theme import timeline_palette
from .timeline_logic import CLIP_HEAD_H, HEADER_W, MIN_TRACK_H, RULER_H, TimelineView, fmt_tc

AUTO_TRACK_MAX_H = 64.0               # tope de la altura automática (las pistas no se vuelven enormes en pantallas grandes)

_CURSORS = {
    "arrow": Qt.CursorShape.ArrowCursor,
    "resize": Qt.CursorShape.SizeHorCursor,
    "move": Qt.CursorShape.SizeAllCursor,
    "razor": Qt.CursorShape.CrossCursor,
    "pointing": Qt.CursorShape.PointingHandCursor,
    "vertical": Qt.CursorShape.SizeVerCursor,
    "hand": Qt.CursorShape.OpenHandCursor,
    "zoom": Qt.CursorShape.PointingHandCursor,
    "slip": Qt.CursorShape.SizeHorCursor,
    "forward": Qt.CursorShape.PointingHandCursor,
    "roll": Qt.CursorShape.SplitHCursor,
    "stretch": Qt.CursorShape.SizeHorCursor,
    "slide": Qt.CursorShape.SizeHorCursor,
}


class TimelineCanvas(QWidget):
    viewport_changed = Signal()          # cambió zoom, desplazamiento o largo: hay que ajustar la barra
    status = Signal(str)
    effect_dropped = Signal(str, str, str, str)   # tipo («effect», «look», «preset», «transition»), clave, id del clip, lado («in»/«out»)

    def __init__(self, controller: Controller, cache: MediaCache, theme: str, parent=None):
        super().__init__(parent)
        self.c = controller
        self.cache = cache
        self.view = TimelineView(controller)
        self.follow_playhead = True
        self._pix: Dict[str, QPixmap] = {}
        self.sheets = SheetStore(cache)                       # tiras de fotogramas (miniaturas a lo largo del clip)
        self._pan: Optional[Tuple[float, float]] = None
        self._drop: Optional[Tuple[str, float]] = None          # (tipo de pista, duración) del archivo que se arrastra
        self._drop_paths: List[str] = []
        self._drop_payload: Optional[DragPayload] = None        # arrastre desde el monitor de origen (video/audio/ambos)
        self._drop_parts: List[str] = []
        self.auto_fit_tracks = True          # mientras no se toque la altura a mano, caben todas las pistas
        self.set_theme(theme)

        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(int(RULER_H + 2 * MIN_TRACK_H))

        controller.subscribe(self._on_event)
        self._poll = QTimer(self)                                # miniaturas y ondas llegan desde un hilo
        self._poll.setInterval(250)
        self._poll.timeout.connect(self._poll_media)
        self._poll.start()

    # ---- tema -----------------------------------------------------------------

    def set_theme(self, theme: str) -> None:
        self.pal = {k: QColor(v) for k, v in timeline_palette(theme).items()}
        self.update()

    # ---- eventos del controlador ------------------------------------------------

    def _on_event(self, event: str) -> None:
        if event == "playhead":
            if self.follow_playhead and self.view.mode is None and self.view.ensure_visible(self.c.playhead):
                self.viewport_changed.emit()
        elif event in ("project", "media"):
            if self.auto_fit_tracks:
                self.view.fit_tracks(AUTO_TRACK_MAX_H)
            self.view.scroll_to(self.view.scroll_x)
            self.view.scroll_y_to(self.view.scroll_y)
            self.viewport_changed.emit()
        self.update()

    def _poll_media(self) -> None:
        updated = self.cache.drain_updates()
        if updated:
            for path in updated:
                self._pix.pop(path, None)
                self.sheets.invalidate(path)
            self.update()

    # ---- tamaño / zoom ----------------------------------------------------------

    def resizeEvent(self, event) -> None:
        self.view.set_viewport(self.width(), self.height())
        if self.auto_fit_tracks:
            self.view.fit_tracks(AUTO_TRACK_MAX_H)
        self.viewport_changed.emit()
        super().resizeEvent(event)

    def set_scroll(self, px: float) -> None:
        self.view.scroll_to(px)
        self.update()

    def set_scroll_y(self, px: float) -> None:
        self.view.scroll_y_to(px)
        self.update()

    def zoom(self, factor: float) -> None:
        self.view.zoom(factor)
        self.viewport_changed.emit()
        self.update()

    def zoom_tracks(self, factor: float) -> None:
        self.auto_fit_tracks = False
        self.view.zoom_tracks(factor)
        self.viewport_changed.emit()
        self.update()

    def fit_tracks(self) -> None:
        self.auto_fit_tracks = True
        self.view.fit_tracks(AUTO_TRACK_MAX_H)
        self.viewport_changed.emit()
        self.update()

    def fit(self) -> None:
        self.view.fit()
        self.viewport_changed.emit()
        self.update()

    # ---- dibujo ---------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, self.pal["bg"])
        self._paint_lanes(p, w)
        for clip in self.c.project.clips:
            x, _, cw, _ = self.view.clip_rect(clip)
            if x + cw >= HEADER_W and x <= w:
                self._paint_clip(p, clip, w, h)
        if not self.c.project.clips:
            self._paint_empty_hint(p, w, h)
        self._paint_overlays(p, w, h)
        self._paint_ruler(p, w)
        self._paint_headers(p)
        p.end()

    def _paint_empty_hint(self, p: QPainter, w: int, h: int) -> None:
        p.setPen(QPen(self.pal["muted"]))
        area = QRectF(HEADER_W + 20, RULER_H, w - HEADER_W - 40, max(0.0, h - RULER_H))
        p.drawText(area, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                   "Arrastra aquí los archivos desde el panel Proyecto\n"
                   "o usa Insertar / Sobrescribir en el monitor de origen (teclas , y .)")

    def _paint_lanes(self, p: QPainter, w: int) -> None:
        for n, tr in enumerate(self.view.display_order()):
            y = self.view.row_top(tr)
            th = self.view.track_h
            p.fillRect(QRectF(HEADER_W, y, w - HEADER_W, th),
                       self.pal["lane_a"] if n % 2 == 0 else self.pal["lane_b"])
            p.setPen(QPen(self.pal["grid"]))
            p.drawLine(HEADER_W, int(y + th), w, int(y + th))
            if not self.c.project.tracks[tr].enabled:
                p.fillRect(QRectF(HEADER_W, y, w - HEADER_W, th), QColor(0, 0, 0, 90))

    def _thumb(self, path: str) -> Optional[QPixmap]:
        if path in self._pix:
            pm = self._pix[path]
            return None if pm.isNull() else pm
        f = self.cache.thumb_path(path)
        if f is None:
            self.cache.request(path)
            return None
        pm = QPixmap(f)
        self._pix[path] = pm
        return None if pm.isNull() else pm

    def _paint_clip(self, p: QPainter, c: TClip, w: int, h: int) -> None:
        x, y, cw, ch = self.view.clip_rect(c)
        track = self.c.project.tracks[c.track]
        selected = c.id in self.c.selection
        base = QColor(self.pal.get(color_key(c, self.c.project), self.pal["video"]))
        if not track.enabled or not c.enabled:
            base = base.darker(220)
        elif selected:
            base = base.lighter(130)
        rect = QRectF(x, y, cw, ch)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(base)
        p.drawRoundedRect(rect, 3, 3)

        p.save()
        p.setClipRect(rect.intersected(QRectF(HEADER_W, 0, w - HEADER_W, h)))
        head = QRectF(x, y, cw, CLIP_HEAD_H)
        p.fillRect(head, QColor(0, 0, 0, 70))
        body_top = y + CLIP_HEAD_H
        body_h = ch - CLIP_HEAD_H

        # zoom adaptativo: muy alejado (o pista/clip diminutos) = bloque de color sólido, como en Premiere
        level = detail_level(self.view.pps, cw, body_h)
        if level == "full" and c.kind == "video":
            vis0, vis1 = max(x, HEADER_W), min(x + cw, w)
            if not paint_filmstrip(p, self.sheets, c.path, x, body_top, cw, body_h, vis0, vis1,
                                   c.src_in, c.speed, self.view.pps):
                pm = self._thumb(c.path)                       # la tira aún se está generando: una miniatura al inicio
                if pm is not None and body_h > 4:
                    tw = pm.width() * body_h / max(1, pm.height())
                    p.drawPixmap(QRectF(x, body_top, tw, body_h), pm, QRectF(0, 0, pm.width(), pm.height()))
        elif level == "full" and c.kind == "image":
            pm = self._thumb(c.path)
            if pm is not None and body_h > 4:
                tw = pm.width() * body_h / max(1, pm.height())
                p.drawPixmap(QRectF(x, body_top, tw, body_h), pm, QRectF(0, 0, pm.width(), pm.height()))
        elif c.kind == "audio" and level == "full":
            self._paint_wave(p, c, x, body_top, cw, body_h, w)
        elif c.kind == "text":
            p.setPen(QPen(self.pal["clip_text"]))
            line = (c.text or "").split("\n")[0]
            fm = QFontMetrics(p.font())
            p.drawText(QRectF(x + 6, body_top, cw - 10, body_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(line, Qt.TextElideMode.ElideRight, max(1, int(cw - 12))))

        # rampas de fundido
        ramp = QColor(self.pal["clip_text"])
        ramp.setAlpha(170)
        p.setPen(QPen(ramp, 1))
        if c.fade_in > 0:
            p.drawLine(QPointF(x, y + ch), QPointF(x + c.fade_in * self.view.pps, body_top))
        if c.fade_out > 0:
            p.drawLine(QPointF(x + cw - c.fade_out * self.view.pps, body_top), QPointF(x + cw, y + ch))

        if c.label in LABEL_COLORS:                              # etiqueta de color: franja a la izquierda y raya en la cabecera
            lc = QColor(LABEL_COLORS[c.label])
            p.fillRect(QRectF(x, y, min(5.0, cw), ch), lc)
            p.fillRect(QRectF(x, y, cw, 2), lc)

        # nombre
        p.setPen(QPen(self.pal["clip_text"]))
        label = c.name or os.path.basename(c.path) or c.kind
        if c.speed != 1.0 and c.kind in ("video", "audio"):
            label += f"  [{c.speed:g}x]"
        fm = QFontMetrics(p.font())
        p.drawText(QRectF(x + 5, y, cw - 8, CLIP_HEAD_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(label, Qt.TextElideMode.ElideRight, max(1, int(cw - 10))))
        if c.kind == "audio" and body_h >= 22 and cw >= 40:
            ly = self.view.volume_line_y(c)                      # línea de volumen arrastrable (como en Premiere)
            p.setPen(QPen(QColor("#fbbf24") if self.view.mode == "volume" and self.view._clip_id == c.id
                          else QColor(250, 204, 21, 190), 1.5))
            p.drawLine(QPointF(max(x, HEADER_W), ly), QPointF(min(x + cw, w), ly))
        if track.locked:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(0, 0, 0, 110), Qt.BrushStyle.BDiagPattern))
            p.drawRect(rect)
        for side, entry in (("in", c.trans_in), ("out", c.trans_out)):                # transiciones: banda translúcida en el borde
            if entry:
                tw = min(max(entry.get("dur", 1.0) * self.view.pps, 8.0), cw)
                band = QRectF(x if side == "in" else x + cw - tw, y + CLIP_HEAD_H, tw, ch - CLIP_HEAD_H)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 90))
                p.drawRect(band)
                p.setPen(QPen(QColor(255, 255, 255, 220), 1.5))
                p.drawLine(band.bottomLeft() if side == "in" else band.bottomRight(),
                           band.topRight() if side == "in" else band.topLeft())
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#ffffff") if selected else base.darker(160), 2 if selected else 1))
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)

    def _paint_wave(self, p: QPainter, c: TClip, x: float, top: float, cw: float, ch: float, w: int) -> None:
        peaks = self.cache.peaks(c.path)
        if peaks is None:
            self.cache.request(c.path)
            return
        paint_wave(p, peaks, self.pal["wave"], x, top, cw, ch, HEADER_W, w, c.src_in, c.speed, self.view.pps, c.volume)

    def _paint_overlays(self, p: QPainter, w: int, h: int) -> None:
        v = self.view
        p.save()
        p.setClipRect(QRectF(HEADER_W, 0, w - HEADER_W, h))
        if v.drop_hints:                                   # arrastre desde el monitor: un indicador por componente
            accent = QColor(self.pal["accent"])
            for t, tr, dur, label in v.drop_hints:
                rect = QRectF(v.x_of(t), v.row_top(tr) + 2, max(2.0, dur * v.pps), v.track_h - 4)
                fill = QColor(accent)
                fill.setAlpha(70)
                p.fillRect(rect, fill)
                p.setPen(QPen(accent, 1, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(rect)
                p.setPen(QPen(QColor(self.pal["text"])))
                p.drawText(rect.adjusted(5, 0, -3, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        elif v.drop_hint:
            t, tr, dur = v.drop_hint
            p.fillRect(QRectF(v.x_of(t), v.row_top(tr) + 2, max(2.0, dur * v.pps), v.track_h - 4), QColor(255, 255, 255, 60))
        if v.snap_guide is not None:
            p.setPen(QPen(self.pal["snap"], 1))
            x = int(v.x_of(v.snap_guide))
            p.drawLine(x, RULER_H, x, h)
        gap = self.c.selected_gap()
        if gap is not None:                                  # hueco seleccionado
            gt, ga, gb = gap
            gr = QRectF(v.x_of(ga), v.row_top(gt) + 2, max(2.0, (gb - ga) * v.pps), v.track_h - 4)
            p.setBrush(QColor(245, 196, 0, 40))
            p.setPen(QPen(self.pal["accent"], 1, Qt.PenStyle.DashLine))
            p.drawRect(gr)
        if v.marquee:
            x0, y0, x1, y1 = v.marquee
            r = QRectF(QPointF(x0, y0), QPointF(x1, y1)).normalized()
            p.setPen(QPen(self.pal["accent"], 1))
            p.setBrush(QColor(245, 196, 0, 45))
            p.drawRect(r)
        for m in self.c.project.markers:                     # marcadores de la secuencia: línea tenue en las pistas
            mx = v.x_of(m["t"])
            tint = QColor(LABEL_COLORS.get(m.get("color", "verde"), LABEL_COLORS["verde"]))
            tint.setAlpha(110)
            p.setPen(QPen(tint, 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(mx, RULER_H), QPointF(mx, h))
        px = v.x_of(self.c.playhead)
        p.setPen(QPen(self.pal["playhead"], 1))
        p.drawLine(QPointF(px, 0), QPointF(px, h))
        if v.volume_readout is not None:
            vol, vx, vy = v.volume_readout
            db = "−∞ dB" if vol <= 0.001 else f"{20 * math.log10(vol):+.1f} dB"
            text = f"{round(vol * 100)} %  ({db})"
            r = QRectF(vx + 12, vy - 22, 118, 20)
            p.fillRect(r, QColor(0, 0, 0, 200))
            p.setPen(QPen(QColor("#fde68a")))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()

    def _paint_ruler(self, p: QPainter, w: int) -> None:
        v = self.view
        proj = self.c.project
        p.fillRect(QRectF(HEADER_W, 0, w - HEADER_W, RULER_H), self.pal["ruler"])
        p.save()
        p.setClipRect(QRectF(HEADER_W, 0, w - HEADER_W, RULER_H))
        a, b = proj.seq_in, proj.seq_out
        if a is not None or b is not None:
            xa = v.x_of(a if a is not None else 0.0)
            xb = v.x_of(b if b is not None else max(proj.duration, a or 0.0))
            p.fillRect(QRectF(xa, RULER_H - 7, xb - xa, 7), QColor(245, 196, 0, 200))
        p.setPen(QPen(self.pal["muted"]))
        for x, label, major in v.ruler_ticks():
            p.drawLine(int(x), RULER_H - (12 if major else 6), int(x), RULER_H)
            if label:
                p.drawText(int(x) + 4, 13, label)
        p.setPen(Qt.PenStyle.NoPen)
        for m in proj.markers:                               # marcadores de la secuencia sobre la regla, con su color
            mx = v.x_of(m["t"])
            col = QColor(LABEL_COLORS.get(m.get("color", "verde"), LABEL_COLORS["verde"]))
            dur = m.get("dur", 0.0)
            if dur > 0:                                      # marcador de rango: banda con la duración
                band = QColor(col)
                band.setAlpha(150)
                p.fillRect(QRectF(mx, 2, max(2.0, dur * v.pps), 8), band)
            p.setBrush(col)
            if m.get("kind") == "chapter":                   # los capítulos, en rombo
                p.drawPolygon(QPolygonF([QPointF(mx, 0), QPointF(mx + 6, 6), QPointF(mx, 13), QPointF(mx - 6, 6)]))
            else:
                p.drawPolygon(QPolygonF([QPointF(mx - 5, 1), QPointF(mx + 5, 1), QPointF(mx + 5, 8), QPointF(mx, 13),
                                         QPointF(mx - 5, 8)]))
        px = v.x_of(self.c.playhead)
        p.setBrush(self.pal["playhead"])
        p.drawPolygon(QPolygonF([QPointF(px - 6, RULER_H - 13), QPointF(px + 6, RULER_H - 13), QPointF(px, RULER_H - 1)]))
        p.restore()

    def _paint_headers(self, p: QPainter) -> None:
        v = self.view
        proj = self.c.project
        for tr in v.display_order():
            track = proj.tracks[tr]
            y = v.row_top(tr)
            p.fillRect(QRectF(0, y, HEADER_W, v.track_h), self.pal["header"])
            p.fillRect(QRectF(0, y, 4, v.track_h), self.pal[track.kind])
            p.setPen(QPen(self.pal["grid"]))
            p.drawLine(0, int(y + v.track_h), HEADER_W, int(y + v.track_h))
            p.setPen(QPen(self.pal["text"]))
            p.drawText(QRectF(12, y, 60, v.track_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, track.name)
            for button, icon_on, icon_off, glyph_on, glyph_off, active in (
                    ("target", "target", "target", "D", "d", track.target),
                    ("sync_lock", "link", "link", "⇄", "⇄", track.sync_lock),
                    ("solo", "solo", "solo", "S", "S", track.solo),
                    ("enabled", "eye" if track.kind == "video" else "volume", "eye_off" if track.kind == "video" else "mute",
                     "◉" if track.kind == "video" else "♪", "○" if track.kind == "video" else "✕", track.enabled),
                    ("locked", "lock", "unlock", "L", "·", track.locked)):
                bx, by, bw, bh = v.button_rect(tr, button)
                highlighted = active and button in ("locked", "solo", "target", "sync_lock")
                p.setPen(QPen(self.pal["grid"]))
                p.setBrush(self.pal["accent"] if highlighted else QColor(255, 255, 255, 14))
                p.drawRoundedRect(QRectF(bx, by, bw, bh), 3, 3)
                color = self.pal["on_accent"].name() if highlighted else (self.pal["text"] if active or button in ("solo", "target", "sync_lock") else self.pal["muted"])
                side = 14.0
                if not paint_icon(p, icon_on if active else icon_off,
                                  QRectF(bx + (bw - side) / 2, by + (bh - side) / 2, side, side), QColor(color).name()):
                    p.setPen(QPen(QColor(color)))
                    p.drawText(QRectF(bx, by, bw, bh), Qt.AlignmentFlag.AlignCenter, glyph_on if active else glyph_off)
        # la esquina del contador va al final: tapa las pistas que se desplazan por debajo de la regla
        p.fillRect(QRectF(0, 0, HEADER_W, RULER_H), self.pal["header"])
        p.setPen(QPen(self.pal["playhead"]))
        p.drawText(QRectF(6, 0, HEADER_W - 8, RULER_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fmt_tc(self.c.playhead, proj.fps))

    # ---- ratón ---------------------------------------------------------------------------

    def mousePressEvent(self, e) -> None:
        self.setFocus()
        pos = e.position()
        if e.button() == Qt.MouseButton.LeftButton:
            mods = e.modifiers()
            self.view.press(pos.x(), pos.y(),
                            shift=bool(mods & Qt.KeyboardModifier.ShiftModifier),
                            ctrl=bool(mods & Qt.KeyboardModifier.ControlModifier))
        elif e.button() == Qt.MouseButton.RightButton:
            self._context_menu(e)
        elif e.button() == Qt.MouseButton.MiddleButton:
            self._pan = (pos.x(), self.view.scroll_x)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.update()

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        if self._pan is not None:
            x0, s0 = self._pan
            self.view.scroll_to(s0 - (pos.x() - x0))
            self.viewport_changed.emit()
        elif e.buttons() & Qt.MouseButton.LeftButton:
            self.view.drag(pos.x(), pos.y())
        else:
            self.setCursor(_CURSORS.get(self.view.cursor_for(pos.x(), pos.y()), Qt.CursorShape.ArrowCursor))
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        pos = e.position()
        if e.button() == Qt.MouseButton.MiddleButton:
            self._pan = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif e.button() == Qt.MouseButton.LeftButton:
            self.view.release(pos.x(), pos.y())
            self.viewport_changed.emit()
        self.update()

    def wheelEvent(self, e) -> None:
        mods = e.modifiers()
        dy, dx = e.angleDelta().y(), e.angleDelta().x()
        if mods & Qt.KeyboardModifier.AltModifier and (dy or dx):
            self.zoom_tracks(1.15 if (dy or dx) > 0 else 1 / 1.15)       # Alt + rueda: altura de las pistas
            e.accept()
        elif mods & Qt.KeyboardModifier.ControlModifier and dy:
            self.view.zoom(1.25 if dy > 0 else 0.8, e.position().x())
            self.viewport_changed.emit()
            self.update()
            e.accept()
        elif (mods & Qt.KeyboardModifier.ShiftModifier) or abs(dx) > abs(dy):
            delta = dx if abs(dx) > abs(dy) else dy
            self.view.scroll_to(self.view.scroll_x - delta)
            self.viewport_changed.emit()
            self.update()
            e.accept()
        elif dy:                             # rueda sola: desplazamiento vertical entre pistas (la regla queda fija)
            self.view.scroll_y_to(self.view.scroll_y - dy * 0.5)
            self.viewport_changed.emit()
            self.update()
            e.accept()
        else:
            e.ignore()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.view.cancel()
            self.update()
        else:
            super().keyPressEvent(e)

    # ---- menú contextual ---------------------------------------------------------------------

    def _context_menu(self, e) -> None:
        pos = e.position()
        hit = self.view.hit(pos.x(), pos.y())
        marker = self.view.marker_at(pos.x(), pos.y())
        if marker is not None:
            self._marker_menu(marker, e.globalPosition().toPoint())
            return
        if hit.kind in ("header", "button") and hit.track >= 0:
            self._track_menu(hit.track, e.globalPosition().toPoint())
            return
        if hit.clip_id and hit.clip_id not in self.c.selection:
            self.c.select([hit.clip_id])
        has_sel = bool(self.c.selection)
        menu = QMenu(self)

        def add(text, fn, enabled=True):
            act = menu.addAction(text)
            act.setEnabled(enabled)
            act.triggered.connect(lambda checked=False: fn())

        add("Dividir en el cabezal", self.c.split_at_playhead)
        menu.addSeparator()
        add("Cortar", self.c.cut_selection, has_sel)
        add("Copiar", self.c.copy_selection, has_sel)
        add("Pegar en el cabezal", self.c.paste, bool(self.c._clipboard))
        menu.addSeparator()
        add("Eliminar", self.c.delete_selection, has_sel)
        add("Eliminar y cerrar hueco (ripple)", lambda: self.c.delete_selection(ripple=True), has_sel or self.c.selected_gap() is not None)
        menu.addSeparator()
        add("Enlazar / desenlazar video y audio", self.c.toggle_link, has_sel)
        add("Activar / desactivar clip", self.c.toggle_enable, has_sel)
        lab = menu.addMenu("Etiqueta de color")
        lab.setEnabled(has_sel)
        for key, name in CLIP_LABELS.items():
            lab.addAction(name).triggered.connect(lambda checked=False, k=key: self.c.set_label(k))
        lab.addSeparator()
        lab.addAction("Sin etiqueta").triggered.connect(lambda checked=False: self.c.set_label(""))
        menu.addSeparator()
        add("Añadir marcador aquí", self.c.add_marker)
        menu.exec(e.globalPosition().toPoint())

    def _marker_menu(self, marker: dict, global_pos) -> None:
        """Clic derecho sobre un marcador de la regla: editar, color, tipo, duración y borrar."""
        t = marker["t"]
        menu = QMenu(self)
        menu.addAction("Editar nombre y comentario…").triggered.connect(lambda checked=False: self._edit_marker(marker))
        menu.addAction("Ir al marcador").triggered.connect(lambda checked=False: self.c.set_playhead(t))
        col = menu.addMenu("Color")
        for key, name in CLIP_LABELS.items():
            col.addAction(name).triggered.connect(lambda checked=False, k=key: self.c.edit_marker(t, color=k))
        kinds = menu.addMenu("Tipo")
        for key, name in MARKER_KINDS.items():
            kinds.addAction(name).triggered.connect(lambda checked=False, k=key: self.c.edit_marker(t, kind=k))
        menu.addAction("Hacer de rango hasta el cabezal").triggered.connect(
            lambda checked=False: self.c.edit_marker(t, dur=max(0.0, self.c.playhead - t)))
        menu.addAction("Quitar la duración").triggered.connect(lambda checked=False: self.c.edit_marker(t, dur=0.0))
        menu.addSeparator()
        menu.addAction("Borrar el marcador").triggered.connect(lambda checked=False: self._delete_marker(t))
        menu.exec(global_pos)

    def _edit_marker(self, marker: dict) -> None:
        name, ok = QInputDialog.getText(self, "Marcador", "Nombre:", text=marker.get("name", ""))
        if not ok:
            return
        comment, ok = QInputDialog.getText(self, "Marcador", "Comentario:", text=marker.get("comment", ""))
        if ok:
            self.c.edit_marker(marker["t"], name=name, comment=comment)

    def _delete_marker(self, t: float) -> None:
        with self.c.transaction("Borrar marcador"):
            self.c.project.remove_marker(t)

    # ---- pistas: añadir, quitar, renombrar --------------------------------------------------------

    def _track_menu(self, track: int, global_pos) -> None:
        tr = self.c.project.tracks[track]
        menu = QMenu(self)
        menu.addAction("Añadir pista de video").triggered.connect(lambda checked=False: self.add_track("video"))
        menu.addAction("Añadir pista de audio").triggered.connect(lambda checked=False: self.add_track("audio"))
        menu.addSeparator()
        for flag, text in (("target", "Pista de destino (levantar, extraer, insertar)"),
                           ("sync_lock", "Bloqueo de sincronía (sigue a las demás pistas)")):
            act = menu.addAction(text)
            act.setCheckable(True)
            act.setChecked(getattr(tr, flag))
            act.triggered.connect(lambda checked=False, f=flag: self.c.toggle_track(track, f))
        menu.addSeparator()
        menu.addAction(f"Renombrar «{tr.name}»…").triggered.connect(lambda checked=False: self.rename_track(track))
        can_remove = len(self.c.project.track_indices(tr.kind)) > 1
        act = menu.addAction(f"Eliminar la pista «{tr.name}»…")
        act.setEnabled(can_remove)
        act.triggered.connect(lambda checked=False: self.remove_track(track))
        menu.exec(global_pos)

    def add_track(self, kind: str) -> None:
        try:
            idx = self.c.add_track(kind)
        except EditorError as exc:
            self.status.emit(str(exc))
            return
        self.view.ensure_track_visible(idx)
        self.viewport_changed.emit()
        self.update()
        self.status.emit(f"Pista {self.c.project.tracks[idx].name} añadida.")

    def remove_track(self, track: int) -> None:
        proj = self.c.project
        name = proj.tracks[track].name
        n = len(proj.clips_on(track))
        force = False
        if n:
            answer = QMessageBox.question(self, "Eliminar pista",
                                          f"La pista {name} tiene {n} clip(s). ¿Eliminarla junto con ellos?\n(Puedes deshacerlo con Ctrl+Z.)")
            if answer != QMessageBox.StandardButton.Yes:
                return
            force = True
        try:
            self.c.remove_track(track, force)
        except EditorError as exc:
            self.status.emit(str(exc))
            return
        self.status.emit(f"Pista {name} eliminada.")

    def rename_track(self, track: int) -> None:
        old = self.c.project.tracks[track].name
        text, ok = QInputDialog.getText(self, "Renombrar pista", "Nombre:", text=old)
        if ok and text.strip():
            try:
                self.c.rename_track(track, text)
            except EditorError as exc:
                self.status.emit(str(exc))

    # ---- soltar archivos desde el panel de medios ---------------------------------------------

    @staticmethod
    def _mime_paths(mime) -> List[str]:
        if not mime.hasUrls():
            return []
        return [u.toLocalFile() for u in mime.urls()
                if u.isLocalFile() and u.toLocalFile().lower().endswith(MEDIA_EXTS)]

    def _kind_and_duration(self, path: str) -> Tuple[str, float]:
        if is_image(path):
            return "video", DEFAULT_IMAGE_DURATION
        try:
            info = self.c.info(path)
        except EditorError:
            return "video", 3.0
        return ("video" if info.has_video else "audio"), max(0.1, info.duration)

    @staticmethod
    def _mime_payload(mime) -> Optional[DragPayload]:
        if not mime.hasFormat(DRAG_MIME):
            return None
        return DragPayload.from_bytes(mime.data(DRAG_MIME).data())

    def _payload_geometry(self, payload: DragPayload) -> Tuple[List[str], float]:
        """Componentes que se crearán y su duración (para los indicadores de destino)."""
        if is_image(payload.path):
            return drop_components(payload.mode, True, False, True), DEFAULT_IMAGE_DURATION
        try:
            info = self.c.info(payload.path)
        except EditorError:
            return [], 0.0
        end = min(payload.src_out, info.duration) if payload.src_out is not None else info.duration
        return drop_components(payload.mode, info.has_video, info.has_audio), max(0.1, end - payload.src_in)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasFormat(MIME_EFFECT):                  # un efecto del panel Efectos: se suelta SOBRE un clip
            e.acceptProposedAction()
            return
        payload = self._mime_payload(e.mimeData())
        if payload is not None:
            parts, dur = self._payload_geometry(payload)
            if not parts:
                e.ignore()
                self.status.emit(f"«{os.path.basename(payload.path)}» no tiene lo que intentas arrastrar ({payload.label.lower()}).")
                return
            self._drop_payload, self._drop_parts, self._drop = payload, parts, ("video", dur)
            e.acceptProposedAction()
            return
        paths = self._mime_paths(e.mimeData())
        if not paths:
            e.ignore()
            return
        self._drop_paths = paths
        self._drop = self._kind_and_duration(paths[0])
        e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        if e.mimeData().hasFormat(MIME_EFFECT):
            e.acceptProposedAction()
            return
        if self._drop:
            pos = e.position()
            if self._drop_payload is not None:
                self.view.drop_preview_parts(pos.x(), pos.y(), self._drop[1], self._drop_parts)
            else:
                self.view.drop_preview(pos.x(), pos.y(), self._drop[1], self._drop[0])
            self.update()
        e.acceptProposedAction()

    def dragLeaveEvent(self, e) -> None:
        self.view.clear_drop_preview()
        self._drop = None
        self._drop_payload, self._drop_parts = None, []
        self.update()

    def dropEvent(self, e) -> None:
        pos = e.position()
        if e.mimeData().hasFormat(MIME_EFFECT):
            kind, _, key = bytes(e.mimeData().data(MIME_EFFECT)).decode("utf-8").partition(":")
            hit = self.view.hit(pos.x(), pos.y())
            if hit.clip_id:
                clip = self.c.project.clip(hit.clip_id)
                cx, _y, cw, _h = self.view.clip_rect(clip)
                self.effect_dropped.emit(kind, key, hit.clip_id, "in" if pos.x() < cx + cw / 2 else "out")
            else:
                self.status.emit("Suelta el efecto encima de un clip.")
            e.acceptProposedAction()
            return
        payload = self._drop_payload or self._mime_payload(e.mimeData())
        if payload is not None:
            self.view.clear_drop_preview()
            self._drop, self._drop_payload, self._drop_parts = None, None, []
            try:
                self.view.drop_payload(payload.path, pos.x(), pos.y(), payload.mode, payload.src_in, payload.src_out)
                self.status.emit(f"{payload.label} añadido a la secuencia.")
            except EditorError as exc:
                self.status.emit(str(exc))
            e.acceptProposedAction()
            self.update()
            return
        paths = self._drop_paths or self._mime_paths(e.mimeData())
        self.view.clear_drop_preview()
        self._drop = None
        self._drop_paths = []
        next_start: Optional[float] = None
        try:
            for path in paths:
                kind, _ = self._kind_and_duration(path)
                if next_start is None:
                    ids = self.view.drop_media(path, pos.x(), pos.y(), kind)
                else:                                              # varios archivos: uno detrás de otro
                    track = self.view.nearest_track_at_y(pos.y(), kind)
                    ids = self.c.insert_media(path, track, next_start)
                ends = [c.end for c in (self.c.project.clip(i) for i in ids) if c is not None]
                next_start = max(ends) if ends else next_start
        except EditorError as exc:
            self.status.emit(str(exc))
        e.acceptProposedAction()
        self.update()


class TimelinePanel(QWidget):
    """Barra de herramientas + línea de tiempo con desplazamiento vertical y barra horizontal propia."""

    status = Signal(str)
    effect_dropped = Signal(str, str, str, str)

    def __init__(self, controller: Controller, cache: MediaCache, theme: str, parent=None):
        super().__init__(parent)
        self.c = controller
        self.canvas = TimelineCanvas(controller, cache, theme)
        self.canvas.status.connect(self.status)
        self.canvas.effect_dropped.connect(self.effect_dropped)

        def tool_button(text, tip, checkable=True, icon_name=""):
            b = QToolButton()
            b.setText(text)
            if icon_name:
                apply_icon(b, icon_name, text, 16)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            return b

        self.btn_select = tool_button("Selección", "Herramienta de selección (V)")
        self.btn_razor = tool_button("Cuchilla", "Cuchilla: clic en un clip para cortarlo (C)")
        self.btn_snap = tool_button("Imán", "Pegar los bordes a otros clips y al cabezal (S)")
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.btn_select)
        group.addButton(self.btn_razor)
        self.btn_select.setChecked(True)
        self.btn_snap.setChecked(controller.snap_enabled)
        self.btn_select.clicked.connect(lambda: controller.set_tool("select"))
        self.btn_razor.clicked.connect(lambda: controller.set_tool("razor"))
        self.btn_snap.clicked.connect(self._toggle_snap)

        btn_out = tool_button("−", "Alejar (Ctrl + rueda)", checkable=False, icon_name="zoom_out")
        btn_in = tool_button("+", "Acercar (Ctrl + rueda)", checkable=False, icon_name="zoom_in")
        btn_fit = tool_button("Ajustar", "Ajustar la secuencia a la ventana (\\)", checkable=False, icon_name="fit")
        btn_fit_tracks = tool_button("Pistas", "Ajustar la altura para ver todas las pistas", checkable=False, icon_name="fit_tracks")
        btn_tall = tool_button("▮+", "Pistas más altas (Alt + rueda)", checkable=False, icon_name="track_taller")
        btn_short = tool_button("▮−", "Pistas más bajas (Alt + rueda)", checkable=False, icon_name="track_shorter")
        btn_fit_tracks.clicked.connect(self.canvas.fit_tracks)
        btn_tall.clicked.connect(lambda: self.canvas.zoom_tracks(1.25))
        btn_short.clicked.connect(lambda: self.canvas.zoom_tracks(0.8))
        btn_out.clicked.connect(lambda: self.canvas.zoom(0.8))
        btn_in.clicked.connect(lambda: self.canvas.zoom(1.25))
        btn_fit.clicked.connect(self.canvas.fit)

        btn_tracks = tool_button("Pistas", "Añadir pistas de video o de audio", checkable=False, icon_name="plus")
        btn_tracks.setText(" Pista")
        btn_tracks.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn_tracks.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu_tracks = QMenu(btn_tracks)
        menu_tracks.addAction("Añadir pista de video").triggered.connect(lambda checked=False: self.canvas.add_track("video"))
        menu_tracks.addAction("Añadir pista de audio").triggered.connect(lambda checked=False: self.canvas.add_track("audio"))
        btn_tracks.setMenu(menu_tracks)

        self.lbl_info = QLabel("")
        self.lbl_info.setObjectName("Hint")

        bar = QHBoxLayout()
        bar.setContentsMargins(6, 4, 6, 4)
        for w in (self.btn_select, self.btn_razor, self.btn_snap):
            w.setParent(self)
            w.hide()                      # las herramientas viven en la barra vertical (ToolsPanel), como en Premiere
        for w in (btn_out, btn_in, btn_fit):
            bar.addWidget(w)
        bar.addSpacing(8)
        for w in (btn_short, btn_tall, btn_fit_tracks):
            bar.addWidget(w)
        bar.addSpacing(8)
        bar.addWidget(btn_tracks)
        bar.addStretch()
        bar.addWidget(self.lbl_info)

        self.vbar = QScrollBar(Qt.Orientation.Vertical)             # desplazamiento entre pistas; la regla no se mueve
        self.vbar.valueChanged.connect(self.canvas.set_scroll_y)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.canvas, 1)
        body.addWidget(self.vbar)

        self.hbar = QScrollBar(Qt.Orientation.Horizontal)
        self.hbar.valueChanged.connect(self.canvas.set_scroll)
        self.canvas.viewport_changed.connect(self._sync_hbar)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(bar)
        layout.addLayout(body, 1)
        layout.addWidget(self.hbar)

        controller.subscribe(self._on_event)
        self._refresh_info()

    def _toggle_snap(self) -> None:
        self.c.snap_enabled = self.btn_snap.isChecked()

    def set_snap(self, on: bool) -> None:
        self.c.snap_enabled = bool(on)
        self.btn_snap.setChecked(bool(on))

    def _sync_hbar(self) -> None:
        v = self.canvas.view
        self.hbar.blockSignals(True)
        self.hbar.setRange(0, int(v.max_scroll()))
        self.hbar.setPageStep(max(1, v.width - HEADER_W))
        self.hbar.setValue(int(v.scroll_x))
        self.hbar.blockSignals(False)
        self.vbar.blockSignals(True)
        self.vbar.setRange(0, int(v.max_scroll_y()))
        self.vbar.setPageStep(max(1, v.height - RULER_H))
        self.vbar.setSingleStep(max(1, int(v.track_h / 2)))
        self.vbar.setValue(int(v.scroll_y))
        self.vbar.blockSignals(False)
        self.vbar.setVisible(v.max_scroll_y() > 0)

    def _on_event(self, event: str) -> None:
        if event == "tool":
            self.btn_razor.setChecked(self.c.tool == "razor")
            self.btn_select.setChecked(self.c.tool == "select")
        elif event in ("project", "title"):
            self._refresh_info()

    def _refresh_info(self) -> None:
        p = self.c.project
        mins, secs = divmod(int(round(p.duration)), 60)
        self.lbl_info.setText(f"{p.width}×{p.height} · {p.fps:g} fps · duración {mins}:{secs:02d}")
