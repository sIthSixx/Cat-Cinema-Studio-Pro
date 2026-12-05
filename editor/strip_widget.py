"""Línea de tiempo reutilizable (Qt): regla + tira de miniaturas + onda + rango Entrada/Salida + cabezal.

Estilo de la línea de tiempo del rescalador. Un solo componente con dos modos:
  * set_media(...)    un archivo (monitor de origen),
  * set_sequence(...) la secuencia entera, en carriles (selector del rango de exportación).
Zoom con la rueda alrededor del cursor, Mayús+rueda o botón derecho para desplazar, doble clic en la regla para
ajustar todo, banderas de entrada/salida arrastrables y la barra inferior mueve el rango completo.
Toda la lógica está en strip_logic.StripView (sin Qt); aquí solo se dibuja y se reenvían los eventos.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from pyedit.media import MediaCache
from pyedit.project import Project

from .clip_colors import audio_key, color_key
from .strip_logic import StripView, detail_level
from .strip_paint import SheetStore, paint_filmstrip, paint_wave
from .theme import timeline_palette

RULER_H = 18
BAR_H = 9
MIN_HEIGHT = 84


class MediaStrip(QWidget):
    seek_requested = Signal(float)              # segundos: el usuario hizo clic o arrastró sobre la tira
    scrub_started = Signal()
    scrub_ended = Signal()
    marks_changed = Signal(object, object)      # (entrada, salida) en segundos, None = sin marca

    def __init__(self, cache: MediaCache, theme: str, parent=None):
        super().__init__(parent)
        self.cache = cache
        self.sheets = SheetStore(cache)
        self.view = StripView(0.0, 600)
        self.pal = timeline_palette(theme)
        self._media: Optional[dict] = None
        self._project: Optional[Project] = None
        self.setMouseTracking(True)
        self.setMinimumHeight(MIN_HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # la caché avisa cuando termina de generar miniaturas/onda: esta tira tiene su propio suscriptor
        self._sub = cache.subscribe()
        self.destroyed.connect(lambda *_a, c=cache, t=self._sub: c.unsubscribe(t))
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(500)
        self._poll_timer.timeout.connect(self._poll_cache)
        self._poll_timer.start()

    def _poll_cache(self) -> None:
        for path in self.cache.drain_for(self._sub):
            self.refresh_media(path)

    # ---- contenido --------------------------------------------------------------------------------------------

    def set_theme(self, theme: str) -> None:
        self.pal = timeline_palette(theme)
        self.update()

    def set_media(self, path: Optional[str], duration: float, has_video: bool = True, has_audio: bool = True) -> None:
        self._project = None
        self._media = None if not path else {"path": path, "video": has_video, "audio": has_audio}
        self.view.set_duration(duration if path else 0.0)
        self.view.set_marks(None, None)
        self.view.playhead = 0.0
        if path:
            self.cache.request(path)
        self.update()

    def set_duration(self, duration: float) -> None:
        """La duración real llega después de abrir el archivo (la da el reproductor)."""
        if abs(duration - self.view.duration) > 1e-6:
            marks = (self.view.mark_in, self.view.mark_out)
            self.view.set_duration(duration)
            self.view.set_marks(*marks)
            self.update()

    def set_sequence(self, project: Optional[Project]) -> None:
        self._media = None
        self._project = project
        self.view.set_duration(project.duration if project is not None else 0.0)
        self.update()

    def set_position(self, seconds: float, follow: bool = True) -> None:
        self.view.playhead = max(0.0, min(self.view.duration, float(seconds)))
        if follow and self.view._drag is None and self.view.is_zoomed():
            self.view.ensure_visible(self.view.playhead)
        self.update()

    def set_marks(self, a: Optional[float], b: Optional[float]) -> None:
        self.view.set_marks(a, b)
        self.update()

    def refresh_media(self, path: str) -> None:
        """La caché terminó de generar miniaturas/onda de `path`: se vuelve a dibujar."""
        self.sheets.invalidate(path)
        self.update()

    # ---- eventos -------------------------------------------------------------------------------------------------

    def resizeEvent(self, event) -> None:
        self.view.set_width(self.width())

    def _body_bottom(self) -> float:
        return self.height() - BAR_H

    def mousePressEvent(self, e) -> None:
        if self.view.duration <= 0:
            return
        x, y = e.position().x(), e.position().y()
        btn = {Qt.MouseButton.LeftButton: "left", Qt.MouseButton.RightButton: "right",
               Qt.MouseButton.MiddleButton: "middle"}.get(e.button(), "left")
        ev = self.view.press(x, btn, on_range_bar=y >= self._body_bottom())
        if btn == "left" and self.view._drag == "scrub":
            self.scrub_started.emit()
        self._dispatch(ev)
        self.update()

    def mouseMoveEvent(self, e) -> None:
        x = e.position().x()
        if self.view._drag is None:
            what = self.view.hit(x)
            self.setCursor(Qt.CursorShape.SizeHorCursor if what in ("in", "out")
                           else Qt.CursorShape.PointingHandCursor)
            return
        self._dispatch(self.view.move(x))
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        what = self.view.release()
        if what == "scrub":
            self.scrub_ended.emit()
        self.update()

    def mouseDoubleClickEvent(self, e) -> None:
        if e.position().y() <= RULER_H:
            self.view.fit()
            self.update()

    def wheelEvent(self, e) -> None:
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self.view.wheel(e.position().x(), e.angleDelta().y(), shift=shift)
        self.update()
        e.accept()

    def _dispatch(self, ev) -> None:
        if not ev:
            return
        if ev[0] == "seek":
            self.seek_requested.emit(ev[1])
        elif ev[0] == "marks":
            self.marks_changed.emit(self.view.mark_in, self.view.mark_out)

    # ---- dibujo ----------------------------------------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        pal = self.pal
        p.fillRect(QRectF(0, 0, w, h), QColor(pal["bg"]))
        body = QRectF(0, RULER_H, w, max(0.0, h - RULER_H - BAR_H))
        if self.view.duration <= 0:
            p.setPen(QPen(QColor(pal["muted"])))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "Sin medio cargado")
            p.end()
            return
        if self._media is not None:
            self._paint_media(p, body)
        elif self._project is not None:
            self._paint_sequence(p, body)
        self._paint_range(p, body, w, h)
        self._paint_ruler(p, w)
        self._paint_playhead(p, h)
        p.end()

    def _paint_ruler(self, p: QPainter, w: int) -> None:
        pal = self.pal
        p.fillRect(QRectF(0, 0, w, RULER_H), QColor(pal["ruler"]))
        p.setPen(QPen(QColor(pal["grid"])))
        p.drawLine(0, RULER_H, w, RULER_H)
        font = QFont(p.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        p.setFont(font)
        for t, major, label in self.view.ticks():
            x = self.view.x_of(t)
            p.setPen(QPen(QColor(pal["muted"] if major else pal["grid"])))
            p.drawLine(QPointF(x, RULER_H - (8 if major else 4)), QPointF(x, RULER_H))
            if label:
                p.setPen(QPen(QColor(pal["text"])))
                p.drawText(QPointF(x + 3, RULER_H - 6), label)

    def _paint_media(self, p: QPainter, body: QRectF) -> None:
        v, m, pal = self.view, self._media, self.pal
        pps = v.pps
        x0, total = v.x_of(0.0), v.duration * v.pps
        both = m["video"] and m["audio"]
        vh = body.height() * 0.64 if both else body.height()
        y = body.top()
        if m["video"]:
            rect = QRectF(x0, y, total, vh)
            p.fillRect(rect, QColor(pal["video"]))
            if detail_level(pps, total, vh) == "full":
                paint_filmstrip(p, self.sheets, m["path"], x0, y, total, vh, 0.0, body.width(), 0.0, 1.0, pps)
            y += vh
        if m["audio"]:
            ah = body.bottom() - y
            p.fillRect(QRectF(x0, y, total, ah), QColor(pal[audio_key(m["path"])]))
            if detail_level(pps, total, ah) == "full":
                peaks = self.cache.peaks(m["path"])
                if peaks is None:
                    self.cache.request(m["path"])
                else:
                    paint_wave(p, peaks, QColor(pal["wave"]), x0, y, total, ah, 0.0, body.width(), 0.0, 1.0, pps)

    def _paint_sequence(self, p: QPainter, body: QRectF) -> None:
        proj, v, pal = self._project, self.view, self.pal
        lanes = [t for t in (list(reversed(proj.track_indices("video"))) + proj.track_indices("audio"))
                 if any(c.track == t for c in proj.clips)]
        if not lanes:
            return
        lane_h = body.height() / len(lanes)
        for n, tr in enumerate(lanes):
            y = body.top() + n * lane_h
            p.fillRect(QRectF(0, y, body.width(), lane_h), QColor(pal["lane_a"] if n % 2 == 0 else pal["lane_b"]))
            for c in proj.clips:
                if c.track != tr or c.duration <= 0:
                    continue
                x, cw = v.x_of(c.start), c.duration * v.pps
                if x > body.width() or x + cw < 0:
                    continue
                rect = QRectF(x, y + 1, cw, max(2.0, lane_h - 2))
                base = QColor(pal.get(color_key(c, proj), pal["video"]))
                if not c.enabled:
                    base = base.darker(220)
                p.fillRect(rect, base)
                if detail_level(v.pps, cw, rect.height()) == "full" and c.enabled:
                    vis0, vis1 = max(x, 0.0), min(x + cw, body.width())
                    if c.kind == "video":
                        paint_filmstrip(p, self.sheets, c.path, x, rect.top(), cw, rect.height(), vis0, vis1,
                                        c.src_in, c.speed, v.pps)
                    elif c.kind == "audio":
                        peaks = self.cache.peaks(c.path)
                        if peaks is not None:
                            paint_wave(p, peaks, QColor(pal["wave"]), x, rect.top(), cw, rect.height(), vis0, vis1,
                                       c.src_in, c.speed, v.pps, c.volume)
                p.setPen(QPen(base.darker(160)))
                p.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

    def _paint_range(self, p: QPainter, body: QRectF, w: int, h: int) -> None:
        v, pal = self.view, self.pal
        m = v.marks()
        accent = QColor(pal["accent"])
        bar = QRectF(0, h - BAR_H, w, BAR_H)
        p.fillRect(bar, QColor(pal["ruler"]))
        if m is None:
            return
        xa, xb = v.x_of(m[0]), v.x_of(m[1])
        shade = QColor(0, 0, 0, 135)                                  # lo que queda fuera del rango, atenuado
        if xa > 0:
            p.fillRect(QRectF(0, body.top(), min(xa, w), body.height()), shade)
        if xb < w:
            p.fillRect(QRectF(max(xb, 0.0), body.top(), w - max(xb, 0.0), body.height()), shade)
        band = QColor(accent)
        band.setAlpha(210)
        p.fillRect(QRectF(max(xa, 0.0), h - BAR_H + 2, max(1.0, min(xb, w) - max(xa, 0.0)), BAR_H - 3), band)
        p.setPen(QPen(accent, 2))
        for x, is_in in ((xa, True), (xb, False)):
            if -2 <= x <= w + 2:
                p.drawLine(QPointF(x, RULER_H), QPointF(x, h))
                flag = QPolygonF([QPointF(x, RULER_H), QPointF(x + (9 if is_in else -9), RULER_H),
                                  QPointF(x, RULER_H + 9)])
                p.setBrush(accent)
                p.drawPolygon(flag)

    def _paint_playhead(self, p: QPainter, h: int) -> None:
        x = self.view.x_of(self.view.playhead)
        color = QColor(self.pal["playhead"])
        p.setPen(QPen(color, 1))
        p.drawLine(QPointF(x, 0), QPointF(x, h))
        p.setBrush(color)
        p.drawPolygon(QPolygonF([QPointF(x - 5, 0), QPointF(x + 5, 0), QPointF(x, 7)]))
