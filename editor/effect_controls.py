"""
Controles del clip (Qt): posición, escala, rotación, punto de anclaje, opacidad y volumen, con cronómetro y keyframes.

Cada fila tiene el cronómetro (encenderlo anima la propiedad; apagarlo
borra sus keyframes), los botones ◀ ◆ ▶ (keyframe anterior / agregar o quitar / siguiente), un botón para restablecer y,
debajo, un carril con los keyframes del clip: clic = ir a ese instante, arrastrar un diamante = moverlo en el tiempo,
clic derecho = interpolación o eliminar. Si cambias un valor en una propiedad animada se crea un keyframe en el cabezal.

Toda la lógica está en controls_logic.py (sin Qt) y en pyedit/motion.py; aquí solo se dibuja y se conectan los eventos.
Los cambios escritos a mano se agrupan unos instantes (un paso de deshacer por ajuste).
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QMenu, QToolButton,
                               QVBoxLayout, QWidget)

from pyedit import EditorError, motion

from . import controls_logic as cl
from .controller import Controller
from .icons import apply_icon
from .scrub_field import ScrubField
from .theme import current as theme_current

LANE_H = 18
GROUP_ORDER = ("Movimiento", "Opacidad", "Volumen")


class KeyLaneWidget(QWidget):
    """Carril de keyframes de una fila (dibujo y ratón; los cálculos los hace controls_logic.KeyLane)."""

    seek = Signal(float)                       # tiempo local
    key_moved = Signal(float, float)           # (antes, después)
    key_menu = Signal(float, object)           # (tiempo, posición global)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lane = cl.KeyLane()
        self.interps: Dict[float, str] = {}
        self.fps = 25.0
        self.accent = QColor(theme_current()["accent"])
        self.setFixedHeight(LANE_H)
        self.setMinimumWidth(80)
        self.setMouseTracking(False)

    def update_state(self, duration: float, times: List[float], playhead: float, interps: Dict[float, str], fps: float):
        self.lane.configure(float(self.width()), duration, times, playhead)
        self.interps, self.fps = interps, fps
        self.update()

    def resizeEvent(self, event) -> None:
        self.lane.width = float(self.width())
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        p.fillRect(self.rect(), QColor(0, 0, 0, 60))
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.drawLine(int(self.lane.margin), h // 2, int(self.width() - self.lane.margin), h // 2)
        xs = []
        for i, t in enumerate(self.lane.times):
            t_draw = self.lane.drag_time if self.lane.drag_index == i else t
            xs.append((self.lane.x_of(t_draw), t))
        if len(xs) > 1:                                         # tramos «Mantener» se dibujan como línea punteada
            for (xa, ta), (xb, _) in zip(xs, xs[1:]):
                if self.interps.get(ta) == "hold":
                    pen = QPen(self.accent, 1, Qt.PenStyle.DashLine)
                    p.setPen(pen)
                    p.drawLine(int(xa), h // 2, int(xb), h // 2)
        for x, t in xs:
            r = h * 0.32
            kind = self.interps.get(t, "linear")
            poly = QPolygonF([QPointF(x, h / 2 - r), QPointF(x + r, h / 2), QPointF(x, h / 2 + r), QPointF(x - r, h / 2)])
            if kind in ("bezier", "auto_bezier", "ease_in", "ease_out"):
                p.setBrush(self.accent)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QRectF(x - r, h / 2 - r, 2 * r, 2 * r))      # las curvas suaves se dibujan redondas
            else:
                p.setBrush(self.accent)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawPolygon(poly)
        x = self.lane.x_of(self.lane.playhead)
        p.setPen(QPen(QColor("#e2e2e6"), 1))
        p.drawLine(int(x), 1, int(x), h - 1)
        p.end()

    def mousePressEvent(self, e) -> None:
        x = e.position().x()
        if e.button() == Qt.MouseButton.RightButton:
            i = self.lane.hit(x)
            if i is not None:
                self.key_menu.emit(self.lane.times[i], e.globalPosition().toPoint())
            return
        if e.button() == Qt.MouseButton.LeftButton:
            t = self.lane.press(x)
            self.seek.emit(t if t is not None else self.lane.t_of(x))

    def mouseMoveEvent(self, e) -> None:
        if self.lane.drag_index is not None:
            self.lane.move(e.position().x(), self.fps)
            self.update()
        elif e.buttons() & Qt.MouseButton.LeftButton:
            self.seek.emit(self.lane.t_of(e.position().x()))

    def mouseReleaseEvent(self, e) -> None:
        moved = self.lane.release()
        self.update()
        if moved:
            self.key_moved.emit(*moved)


class RowWidget(QWidget):
    """Una propiedad (o un par X/Y) con cronómetro, valores, navegación de keyframes y su carril."""

    def __init__(self, panel: "EffectControls", row: cl.RowDef, clip_id: str, parent=None):
        super().__init__(parent)
        self.panel, self.row, self.clip_id = panel, row, clip_id
        self.setObjectName("EffectRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)      # fondo propio: se ilumina al pasar el ratón

        self.watch = QToolButton()
        self.watch.setObjectName("Tool")
        self.watch.setCheckable(True)
        self.watch.setToolTip("Animar: crea keyframes al cambiar el valor. Apagarlo borra los keyframes de esta propiedad.")
        apply_icon(self.watch, "stopwatch", "⏱", 16)
        self.watch.clicked.connect(lambda checked=False: self.panel.on_stopwatch(self, self.watch.isChecked()))

        self.label = QLabel(row.label)
        self.label.setMinimumWidth(92)

        # Valores arrastrables: arrastrar cambia el video en vivo y suelta = un paso de deshacer;
        # doble clic para escribir. Sustituyen a la caja con flechas + el deslizador de debajo.
        self.spins: Dict[str, ScrubField] = {}
        self._dragging = False
        self._shown = None                  # lo último que se enseñó: si no cambió, no se toca nada (al reproducir)
        for i, prop in enumerate(row.props):
            sp = ScrubField(decimals=1)
            lo, hi = cl.display_range(prop, 1920, 1080)
            sp.setRange(lo, hi)
            sp.setSoftRange(*cl.soft_range(prop, 1920, 1080))
            sp.setSingleStep(cl.display_step(prop))
            sp.setSuffix(cl.display_suffix(prop))
            if row.labels:
                sp.setPrefix(row.labels[i] + " ")
            sp.setToolTip(f"{row.label}: arrastra para cambiar (Mayús rápido · Ctrl fino), doble clic para escribir")
            sp.pressed.connect(self._drag_start)
            sp.live.connect(lambda v, pr=prop: self.panel.on_scrub_live(self, pr, v))
            sp.released.connect(self._drag_end)
            sp.valueChanged.connect(lambda _v, pr=prop: self._dragging or self.panel.on_value_changed(self, pr))
            self.spins[prop] = sp

        self.btn_prev = QToolButton()
        self.btn_next = QToolButton()
        self.btn_key = QToolButton()
        self.btn_reset = QToolButton()
        for b, icon, fb, tip in ((self.btn_prev, "step_back", "◀", "Keyframe anterior"),
                                 (self.btn_key, "keyframe", "◆", "Agregar o quitar keyframe en el cabezal"),
                                 (self.btn_next, "step_fwd", "▶", "Keyframe siguiente"),
                                 (self.btn_reset, "reset", "↺", "Restablecer (valor por defecto y sin keyframes)")):
            b.setObjectName("Tool")
            b.setToolTip(tip)
            apply_icon(b, icon, fb, 14)
        self.btn_prev.clicked.connect(lambda checked=False: self.panel.on_navigate(self, -1))
        self.btn_next.clicked.connect(lambda checked=False: self.panel.on_navigate(self, +1))
        self.btn_key.clicked.connect(lambda checked=False: self.panel.on_toggle_key(self))
        self.btn_reset.clicked.connect(lambda checked=False: self.panel.on_reset(self))

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(3)
        top.addWidget(self.watch)
        top.addWidget(self.label)
        for sp in self.spins.values():
            top.addWidget(sp, 1)
        top.addWidget(self.btn_prev)
        top.addWidget(self.btn_key)
        top.addWidget(self.btn_next)
        top.addWidget(self.btn_reset)

        self.lane = KeyLaneWidget()
        self.lane.seek.connect(lambda t: self.panel.on_lane_seek(self, t))
        self.lane.key_moved.connect(lambda a, b: self.panel.on_key_moved(self, a, b))
        self.lane.key_menu.connect(lambda t, pos: self.panel.on_key_menu(self, t, pos))

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(3)
        root.addLayout(top)
        root.addWidget(self.lane)

    def _drag_start(self) -> None:
        self._dragging = True
        self._shown = None
        self.panel.on_slider_press(self)

    def _drag_end(self) -> None:
        self._dragging = False
        self._shown = None
        self.panel.on_slider_release(self)

    def show_state(self, st: cl.RowState, duration: float, playhead: float, fps: float, w: int, h: int) -> None:
        shown = (st, duration, fps, w, h, self._dragging)
        if shown == self._shown:
            if self.lane.isVisible():                     # solo se mueve el cabezal dentro de la pista de keyframes
                self.lane.update_state(duration, st.keys, playhead, st.interps, fps)
            return                                        # nada más cambió (al reproducir llega 60 veces por segundo)
        self._shown = shown
        if not self._dragging:
            for prop, sp in self.spins.items():
                sp.setSoftRange(*cl.soft_range(prop, w, h))
                sp.blockSignals(True)
                try:
                    sp.setValue(cl.to_display(prop, st.values[prop], w, h))
                finally:
                    sp.blockSignals(False)
        self.watch.blockSignals(True)
        self.watch.setChecked(st.animated)
        self.watch.blockSignals(False)
        apply_icon(self.btn_key, "keyframe_on" if st.key_here else "keyframe", "◆", 14)
        self.btn_prev.setEnabled(st.prev_t is not None)
        self.btn_next.setEnabled(st.next_t is not None)
        self.btn_reset.setEnabled(not st.default)
        self.lane.setVisible(bool(st.animated or st.keys))   # la pista de keyframes solo si la propiedad está animada
        self.lane.update_state(duration, st.keys, playhead, st.interps, fps)


class EffectControls(QWidget):
    COMMIT_MS = 350

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self._clip_id: Optional[str] = None
        self._signature = None
        self._rows: List[RowWidget] = []
        self._pending: Dict[str, Dict[str, float]] = {}        # clave de fila -> {propiedad: valor guardado}
        self._pending_row: Dict[str, RowWidget] = {}
        self._loading = False
        self._slide_token: Optional[str] = None
        self._slide_row: Optional[RowWidget] = None

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.COMMIT_MS)
        self._timer.timeout.connect(self.flush)

        self.title = QLabel("Movimiento y animación")
        self.title.setObjectName("MonitorTitle")
        self.hint = QLabel("")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        self.hint.setContentsMargins(8, 6, 8, 6)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(8, 4, 8, 8)
        self.body.setSpacing(0)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.title)
        root.addWidget(self.hint)
        root.addLayout(self.body)

        controller.subscribe(self._on_event)
        self.refresh(force=True)

    # ---- eventos ----------------------------------------------------------------

    def _on_event(self, event: str) -> None:
        if event in ("selection", "project"):
            if event == "project" and self._pending:
                return
            self.refresh(force=(event == "selection"))
        elif event in ("playhead", "drag"):
            self.refresh()

    def _clip(self):
        return self.c.inspected_clip()

    def _clear_body(self) -> None:
        """Quita filas, títulos de grupo y la casilla de escala (sin clip no debe quedar nada suelto)."""
        while self.body.count():
            item = self.body.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._rows = []

    def _build(self, clip, audio) -> None:
        while self.body.count():
            item = self.body.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._rows = []
        current_group = None
        group_lay = None
        for row, owner in cl.rows_for(clip, audio):
            if row.group != current_group:                 # cada grupo (Movimiento, Opacidad…) es una tarjeta
                current_group = row.group
                card = QFrame()
                card.setObjectName("FxGroup")
                group_lay = QVBoxLayout(card)
                group_lay.setContentsMargins(6, 8, 6, 6)
                group_lay.setSpacing(1)
                head = QLabel(row.group)
                head.setObjectName("CardHead")
                head.setContentsMargins(8, 0, 0, 4)
                group_lay.addWidget(head)
                if self.body.count():
                    self.body.addSpacing(8)
                self.body.addWidget(card)
            rw = RowWidget(self, row, owner.id)
            self._rows.append(rw)
            group_lay.addWidget(rw)
            if row.key == "scale":
                chk = QCheckBox("Escala uniforme")
                chk.setChecked(motion.effective_uniform(clip))
                chk.toggled.connect(self.on_uniform)
                chk.setContentsMargins(34, 0, 0, 4)
                self.uniform_box = chk
                group_lay.addWidget(chk)
        self.body.addStretch(1)

    def refresh(self, force: bool = False) -> None:
        clip = self._clip()
        if clip is None:
            self._clip_id = None
            self._signature = None
            self._clear_body()
            self.title.hide()                              # el aviso de abajo (efectos) ya pide elegir un clip
            self.hint.hide()
            return
        self.title.show()
        audio = cl.linked_audio_of(self.c.project, clip)
        rows = cl.rows_for(clip, audio)
        if not rows:
            self._clip_id = clip.id
            self._signature = None
            self._clear_body()
            self.hint.setText("Este tipo de clip no tiene controles de movimiento.")
            self.hint.show()
            return
        self.hint.hide()
        signature = (clip.id, clip.kind, motion.effective_uniform(clip), tuple(o.id for _, o in rows))
        if force or signature != self._signature:
            self._signature = signature
            self._clip_id = clip.id
            self._build(clip, audio)
        proj = self.c.project
        self.title.setText(f"Movimiento y animación — {clip.name or clip.kind}")
        self._loading = True
        try:
            for rw, (row, owner) in zip(self._rows, rows):
                t = self.c.local_time(owner)
                st = cl.row_state(row, owner, t)
                rw.show_state(st, owner.duration, t, proj.fps, proj.width, proj.height)
                rw.show()
        finally:
            self._loading = False

    # ---- acciones del usuario ----------------------------------------------------------

    def _apply(self, rw: RowWidget, *ops) -> None:
        self.flush()
        try:
            self.c.edit_motion(*ops)
        except (KeyError, ValueError, EditorError):
            logging.exception("No pude aplicar el cambio de Controles del clip")
        self.refresh()

    def _owner(self, rw: RowWidget):
        return self.c.project.clip(rw.clip_id)

    def on_stopwatch(self, rw: RowWidget, on: bool) -> None:
        owner = self._owner(rw)
        if owner is not None:
            self._apply(rw, cl.op_stopwatch(rw.clip_id, rw.row, on, self.c.local_time(owner)))

    def on_toggle_key(self, rw: RowWidget) -> None:
        owner = self._owner(rw)
        if owner is not None:
            self._apply(rw, cl.op_toggle_key(rw.clip_id, rw.row, self.c.local_time(owner)))

    def on_navigate(self, rw: RowWidget, direction: int) -> None:
        owner = self._owner(rw)
        if owner is None:
            return
        st = cl.row_state(rw.row, owner, self.c.local_time(owner))
        target = st.prev_t if direction < 0 else st.next_t
        if target is not None:
            self.c.set_playhead(owner.start + target)

    def on_reset(self, rw: RowWidget) -> None:
        self._apply(rw, cl.op_reset(rw.clip_id, rw.row))

    def on_uniform(self, on: bool) -> None:
        if self._loading or self._clip_id is None:
            return
        self.flush()
        try:
            self.c.edit_motion(cl.op_uniform(self._clip_id, bool(on)))
        except (KeyError, ValueError, EditorError):
            logging.exception("No pude cambiar la escala uniforme")
        self.refresh(force=True)

    def on_value_changed(self, rw: RowWidget, prop: str) -> None:
        if self._loading:
            return
        proj = self.c.project
        shown = rw.spins[prop].value()
        key = f"{rw.clip_id}:{rw.row.key}"
        self._pending.setdefault(key, {})[prop] = cl.from_display(prop, shown, proj.width, proj.height)
        self._pending_row[key] = rw
        self._timer.start()

    # ---- valores arrastrados: el video cambia mientras arrastras; un solo paso de deshacer al soltar ---------------

    def on_slider_press(self, rw: RowWidget) -> None:
        self.flush()
        self._slide_token = self.c.begin_drag()
        self._slide_row = rw

    def on_scrub_live(self, rw: RowWidget, prop: str, shown: float) -> None:
        """Un valor arrastrado: el video cambia en vivo, todo el arrastre es un solo paso de deshacer."""
        if self._loading:
            return
        proj = self.c.project
        value = cl.from_display(prop, shown, proj.width, proj.height)
        token = getattr(self, "_slide_token", None)
        if token is None or getattr(self, "_slide_row", None) is not rw:      # teclado o rueda: pasa por el agrupador normal
            self._pending.setdefault(f"{rw.clip_id}:{rw.row.key}", {})[prop] = value
            self._pending_row[f"{rw.clip_id}:{rw.row.key}"] = rw
            self._timer.start()
            return
        owner = proj.clip(rw.clip_id)
        if owner is None:
            return
        t = self.c.local_time(owner)
        op = cl.op_set_values(rw.clip_id, rw.row, {prop: value}, t)
        try:
            self.c.apply_drag(token, op)
        except (KeyError, ValueError, EditorError):
            logging.exception("No pude aplicar el deslizador")

    def on_slider_release(self, rw: RowWidget) -> None:
        token, self._slide_token = getattr(self, "_slide_token", None), None
        if token is not None:
            self.c.end_drag(token)
        self.refresh()

    def flush(self) -> None:
        """Aplica ya los valores escritos a mano (un paso de deshacer por fila)."""
        self._timer.stop()
        if not self._pending:
            return
        pending, rows = self._pending, self._pending_row
        self._pending, self._pending_row = {}, {}
        for key, values in pending.items():
            rw = rows[key]
            owner = self.c.project.clip(rw.clip_id)
            if owner is None:
                continue
            try:
                self.c.edit_motion(cl.op_set_values(rw.clip_id, rw.row, values, self.c.local_time(owner)))
            except (KeyError, ValueError, EditorError):
                logging.exception("No pude aplicar %s", values)
        self.refresh()

    def on_lane_seek(self, rw: RowWidget, t: float) -> None:
        owner = self._owner(rw)
        if owner is not None:
            self.c.set_playhead(owner.start + t)

    def on_key_moved(self, rw: RowWidget, old_t: float, new_t: float) -> None:
        self._apply(rw, cl.op_move_key(rw.clip_id, rw.row, old_t, new_t))

    def on_key_menu(self, rw: RowWidget, t: float, pos) -> None:
        menu = QMenu(self)
        current = None
        owner = self._owner(rw)
        if owner is not None:
            current = cl.row_state(rw.row, owner, t).interps.get(round(t, 4))
        for key in motion.INTERPS:
            act = menu.addAction(motion.INTERP_NAMES[key])
            act.setCheckable(True)
            act.setChecked(key == current)
            act.triggered.connect(lambda checked=False, k=key: self._apply(rw, cl.op_set_interp(rw.clip_id, rw.row, t, k)))
        menu.addSeparator()
        menu.addAction("Eliminar keyframe").triggered.connect(
            lambda checked=False: self._apply(rw, cl.op_remove_key(rw.clip_id, rw.row, t)))
        menu.exec(pos)
