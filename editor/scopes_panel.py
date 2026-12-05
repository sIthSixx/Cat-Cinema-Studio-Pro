"""Panel «Ámbitos de video» (Qt, fino: toda la matemática está en scopes_logic).

Muestra, del fotograma del monitor de Programa, la forma de onda, la parada, el histograma y los vectorscopios YUV/HLS, en una
rejilla si hay varios. Pie con la llave (menú: qué ámbitos, tipo de onda/parada, espacio de color, brillo, marcas) y «Limitar señal».
Solo analiza: no cambia el video."""
from __future__ import annotations

import math
from typing import Callable, Dict, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QActionGroup, QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QMenu, QToolButton, QVBoxLayout, QWidget

from . import scopes_logic as sl

GRATICULE = QColor(0x3a, 0x3a, 0x3a)
LABEL = QColor(0xb0, 0xb0, 0xb0)
BG = QColor(0x0a, 0x0a, 0x0a)
LEFT_MARGIN = 28


def _image(w: int, h: int, px: bytes) -> QImage:
    img = QImage(px, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied)
    return img.copy()                                   # copia: no depende de que `px` siga vivo


class ScopeCanvas(QWidget):
    """Un ámbito. Se le da el resultado ya calculado (`set_data`) y lo dibuja con su retícula."""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setMinimumSize(120, 90)
        self.data: Optional[dict] = None

    def set_data(self, data: Optional[dict]) -> None:
        self.data = data
        self.update()

    # ---- pintura ------------------------------------------------------------------------------------------------

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), BG)
        d = self.data
        if d is None:
            p.setPen(LABEL)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Sin fotograma")
            return
        if self.kind in ("waveform", "parade"):
            self._paint_wave(p, d)
        elif self.kind == "histogram":
            self._paint_hist(p, d)
        else:
            self._paint_vector(p, d)

    def _plot_rect(self) -> QRectF:
        return QRectF(LEFT_MARGIN, 8, max(10, self.width() - LEFT_MARGIN - 8), max(10, self.height() - 16))

    def _paint_wave(self, p: QPainter, d: dict) -> None:
        r = self._plot_rect()
        lo, hi = d["lo"], d["hi"]
        font = QFont(p.font())
        font.setPointSize(7)
        p.setFont(font)
        for v, label in sl.level_ticks(d["clamp"]):
            y = r.bottom() - (v - lo) / (hi - lo) * r.height()
            p.setPen(QPen(GRATICULE, 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(LABEL)
            p.drawText(QRectF(0, y - 7, LEFT_MARGIN - 4, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
        images = d["images"]                         # [(QImage, ancho relativo)] de izquierda a derecha
        n = len(images)
        for i, img in enumerate(images):
            sub = QRectF(r.left() + r.width() * i / n, r.top(), r.width() / n, r.height())
            p.drawImage(sub, img)
            if n > 1:
                p.setPen(QPen(GRATICULE, 1))
                p.drawLine(QPointF(sub.right(), r.top()), QPointF(sub.right(), r.bottom()))

    def _paint_hist(self, p: QPainter, d: dict) -> None:
        r = self._plot_rect()
        p.setPen(QPen(GRATICULE, 1))
        for k in range(5):
            x = r.left() + r.width() * k / 4
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        hist: sl.Histogram = d["hist"]
        peak = max(max(c[1:-1]) if len(c) > 2 else 0 for c in (hist.r, hist.g, hist.b, hist.y)) or max(max(hist.r), 1)
        top = math.log(1.0 + peak)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for chan, color in ((hist.r, QColor(220, 40, 40, 150)), (hist.g, QColor(40, 200, 60, 150)), (hist.b, QColor(60, 90, 230, 150))):
            for x in range(int(r.width())):
                k = min(sl.BINS - 1, int(x / r.width() * sl.BINS))
                h = min(1.0, math.log(1.0 + chan[k]) / top) * r.height()
                if h > 0.5:
                    p.fillRect(QRectF(r.left() + x, r.bottom() - h, 1.0, h), color)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setPen(QPen(QColor(255, 255, 255, 170), 1))
        pts = []
        for x in range(int(r.width())):
            k = min(sl.BINS - 1, int(x / r.width() * sl.BINS))
            pts.append(QPointF(r.left() + x, r.bottom() - min(1.0, math.log(1.0 + hist.y[k]) / top) * r.height()))
        for a, b in zip(pts, pts[1:]):
            p.drawLine(a, b)
        p.setPen(LABEL)
        for k, label in enumerate(("0", "64", "128", "192", "255")):
            p.drawText(QRectF(r.left() + r.width() * k / 4 - 14, r.bottom() - 12, 28, 12), Qt.AlignmentFlag.AlignCenter, label)

    def _paint_vector(self, p: QPainter, d: dict) -> None:
        side = min(self.width(), self.height()) - 12
        cx, cy = self.width() / 2.0, self.height() / 2.0
        box = QRectF(cx - side / 2, cy - side / 2, side, side)
        extent = d["extent"]

        def pos(cb: float, cr: float) -> QPointF:
            return QPointF(cx + cb / extent * side / 2, cy - cr / extent * side / 2)

        p.setPen(QPen(GRATICULE, 1))
        for rad in (0.5 * 0.5, 0.5):                           # anillos a ¼ y ½ de saturación
            rr = rad / extent * side / 2
            p.drawEllipse(QPointF(cx, cy), rr, rr)
        p.drawLine(QPointF(box.left(), cy), QPointF(box.right(), cy))
        p.drawLine(QPointF(cx, box.top()), QPointF(cx, box.bottom()))
        p.drawImage(box, d["image"])
        if d["kind"] == "vectorscope_yuv":
            skin = math.radians(sl.SKIN_TONE_DEG)                # línea del tono de piel
            p.setPen(QPen(QColor(240, 190, 120, 140), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(cx, cy), pos(extent * math.cos(skin), extent * math.sin(skin)))
            marks = [(t["name"], t["cb"], t["cr"], t["rgb"]) for t in d["targets"]]
        else:
            marks = [(n, cb, cr, None) for n, cb, cr in d["targets"]]
        font = QFont(p.font())
        font.setPointSize(7)
        p.setFont(font)
        for name, cb, cr, rgb in marks:
            pt = pos(cb, cr)
            col = QColor(*(int(255 * c / max(rgb) if rgb and max(rgb) else 255) for c in (rgb or (1, 1, 1)))) if rgb else LABEL
            p.setPen(QPen(col, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(pt.x() - 5, pt.y() - 5, 10, 10))
            p.setPen(LABEL)
            p.drawText(QRectF(pt.x() + 6, pt.y() - 7, 22, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)


class ScopesPanel(QWidget):
    REFRESH_MS = 160

    def __init__(self, get_frame: Callable[[], Optional[Tuple[object, object]]], load_state: Callable[[], dict],
                 save_state: Callable[[dict], None], parent=None):
        super().__init__(parent)
        self.get_frame = get_frame                   # () -> ((clave, Frame)) del fotograma bajo el cabezal, o None
        self.save_state = save_state
        self.state = sl.ScopesState.from_dict(load_state())
        self._signal_key: object = None
        self._signal: Optional[sl.Signal] = None
        self._settings_key = None
        self.canvases: Dict[str, ScopeCanvas] = {}

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(4, 4, 4, 4)
        self.grid.setSpacing(4)

        self.info = QLabel("")
        self.info.setObjectName("Muted")
        self.wrench = QToolButton()
        self.wrench.setObjectName("Tool")
        self.wrench.setText("⚙")
        self.wrench.setToolTip("Ajustes de los ámbitos")
        self.wrench.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.wrench.setMenu(QMenu(self.wrench))
        self.wrench.menu().aboutToShow.connect(self._fill_menu)
        foot = QHBoxLayout()
        foot.setContentsMargins(6, 2, 6, 4)
        foot.addWidget(self.info, 1)
        foot.addWidget(self.wrench)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.grid_host, 1)
        root.addLayout(foot)
        self._layout_scopes()

        self._timer = QTimer(self)
        self._timer.setInterval(self.REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()

    # ---- ajustes ---------------------------------------------------------------------------------------------------

    def _changed(self) -> None:
        self.save_state(self.state.to_dict())
        self._layout_scopes()
        self._settings_key = None
        self.refresh()

    def _fill_menu(self) -> None:
        m = self.wrench.menu()
        m.clear()
        for kind in sl.KINDS:
            a = m.addAction(sl.KIND_LABELS[kind])
            a.setCheckable(True)
            a.setChecked(kind in self.state.shown)
            a.toggled.connect(lambda on, k=kind: self._set_shown(k, on))
        m.addSeparator()
        self._choice(m, "Tipo de forma de onda", sl.WAVEFORM_TYPES, self.state.waveform_type, "waveform_type")
        self._choice(m, "Tipo de parada", sl.PARADE_TYPES, self.state.parade_type, "parade_type")
        self._choice(m, "Espacio de color", sl.COLOR_SPACES, self.state.space, "space")
        self._choice(m, "Brillo", {k: v[0] for k, v in sl.BRIGHTNESS.items()}, self.state.brightness, "brightness")
        self._choice(m, "Marcas del vectorscopio", {k: v[0] for k, v in sl.TARGETS.items()}, self.state.targets, "targets")
        m.addSeparator()
        clamp = m.addAction("Limitar señal (0–100 %)")
        clamp.setCheckable(True)
        clamp.setChecked(self.state.clamp)
        clamp.toggled.connect(lambda on: self._set("clamp", bool(on)))

    def _choice(self, menu: QMenu, title: str, options: Dict[str, str], current: str, attr: str) -> None:
        sub = menu.addMenu(title)
        group = QActionGroup(sub)
        group.setExclusive(True)
        for key, label in options.items():
            a = sub.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == current)
            group.addAction(a)
            a.triggered.connect(lambda checked=False, k=key: self._set(attr, k))

    def _set(self, attr: str, value) -> None:
        if getattr(self.state, attr) != value:
            setattr(self.state, attr, value)
            self._changed()

    def _set_shown(self, kind: str, on: bool) -> None:
        if self.state.toggle(kind, on):
            self._changed()

    # ---- rejilla ----------------------------------------------------------------------------------------------------

    def _layout_scopes(self) -> None:
        for kind, cv in list(self.canvases.items()):
            if kind not in self.state.shown:
                cv.setParent(None)
                cv.deleteLater()
                del self.canvases[kind]
        shown = [k for k in sl.KINDS if k in self.state.shown]
        for k in shown:
            if k not in self.canvases:
                self.canvases[k] = ScopeCanvas(k)
        cols = 1 if len(shown) == 1 else 2
        for i, k in enumerate(shown):
            self.grid.addWidget(self.canvases[k], i // cols, i % cols)

    # ---- actualización ---------------------------------------------------------------------------------------------------

    def refresh(self) -> None:
        if not self.isVisible():
            return
        got = self.get_frame()
        if got is None:
            if self._signal is None:
                for cv in self.canvases.values():
                    cv.set_data(None)
                self.info.setText("Esperando el fotograma del monitor de Programa…")
            return
        key, frame = got
        sk = (key, self.state.space, self.state.clamp, self.state.waveform_type, self.state.parade_type,
              self.state.brightness, self.state.targets, tuple(self.state.shown))
        if sk == self._settings_key:
            return
        self._settings_key = sk
        self._signal = sl.Signal.from_rgb24(frame.w, frame.h, frame.data)
        self._compute()

    def _compute(self) -> None:
        sig, st = self._signal, self.state
        if sig is None or not len(sig):
            return
        p = st.params()
        gain = st.gain()
        amp = sl.TARGETS[st.targets][1]
        for kind, cv in self.canvases.items():
            if kind == "waveform":
                wf = sl.waveform(sig, st.waveform_type, p)
                layers = list(zip(wf.traces, sl.trace_colors([t.name for t in wf.traces])))
                w, h, px = sl.paint_grids(layers, sl.waveform_reference(wf.per_column), gain)
                cv.set_data({"lo": wf.lo, "hi": wf.hi, "clamp": st.clamp, "images": [_image(w, h, px)]})
            elif kind == "parade":
                wf = sl.parade(sig, st.parade_type, p)
                images = []
                for t, col in zip(wf.traces, sl.trace_colors([t.name for t in wf.traces])):
                    w, h, px = sl.paint_grids([(t, col)], sl.waveform_reference(wf.per_column), gain)
                    images.append(_image(w, h, px))
                cv.set_data({"lo": wf.lo, "hi": wf.hi, "clamp": st.clamp, "images": images})
            elif kind == "histogram":
                cv.set_data({"hist": sl.histogram(sig, p)})
            elif kind == "vectorscope_yuv":
                v = sl.vectorscope_yuv(sig, p)
                n, _, px = sl.paint_vectorscope(v, (0.3, 1.0, 0.3), gain, False, st.space)
                cv.set_data({"kind": kind, "extent": v.extent, "image": _image(n, n, px), "targets": sl.targets(st.space, amp)})
            else:
                v = sl.vectorscope_hls(sig, p)
                n, _, px = sl.paint_vectorscope(v, (0.3, 1.0, 0.3), gain, True, st.space)
                cv.set_data({"kind": kind, "extent": v.extent, "image": _image(n, n, px), "targets": sl.hls_targets(st.space)})
        self.info.setText(f"{sig.w}×{sig.h} muestras · {sl.COLOR_SPACES[st.space]}" + ("" if st.clamp else " · sin limitar"))
