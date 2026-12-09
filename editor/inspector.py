"""
Inspector (Qt): propiedades del clip seleccionado.

Solo muestra lo que el render realmente aplica (sync_logic.inspector_fields). Los cambios se
agrupan: mientras escribes o giras una rueda se espera un instante y se aplican de una vez,
así cada ajuste es UN solo paso de "deshacer".
"""
from __future__ import annotations

import logging
import os
from typing import Dict, Optional, Tuple

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QCompleter, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from pyedit import EditorError, fonts, motion
from pyedit.project import TClip

from . import controls_logic as cl
from .clip_colors import label_color
from .controller import Controller
from .export_widgets import CollapsibleSection
from .props_logic import SectionMemory, describe_media, props_sections
from .props_rows import FIELD_W, GAP, LABEL_W, PropRow
from .scrub_field import ScrubField
from .sync_logic import qt_color_name
from .timeline_logic import fmt_tc

POSITIONS = [("Centro", "center"), ("Arriba", "top"), ("Abajo", "bottom"),
             ("Arriba a la izquierda", "top-left"), ("Arriba a la derecha", "top-right"),
             ("Abajo a la izquierda", "bottom-left"), ("Abajo a la derecha", "bottom-right")]
KIND_NAMES = {"video": "Video", "audio": "Audio", "image": "Imagen", "text": "Texto"}
LABELS = {
    "name": "Nombre", "text": "Texto", "font": "Fuente", "style": "Estilo", "size": "Tamaño", "color": "Color", "position": "Posición",
    "box": "Fondo", "speed": "Velocidad",
    "fade_in": "Fundido de entrada", "fade_out": "Fundido de salida", "duration": "Duración",
}
# La opacidad y el volumen viven en las filas con keyframes de «Transformar» y «Audio».
ORDER = ["name", "text", "font", "style", "size", "color", "position", "box", "speed", "fade_in", "fade_out", "duration"]
# se ven al instante mientras arrastras el número (la velocidad y la duración cambian el largo del clip: al soltar)
LIVE_FIELDS = ("size", "fade_in", "fade_out")
FIELD_SECTION = {"name": "clip", "speed": "clip", "duration": "clip", "fade_in": "clip", "fade_out": "clip",
                 "text": "text", "font": "text", "style": "text", "size": "text", "color": "text", "position": "text", "box": "text"}
SECTION_TITLES = {"clip": "Clip", "text": "Texto", "transform": "Transformar", "audio": "Audio"}


class InspectorPanel(QWidget):
    COMMIT_MS = 450
    collapsed_changed = Signal(list)                      # las secciones plegadas cambiaron (para guardarlas en los ajustes)

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self._loading = False
        self._clip_id: Optional[str] = None
        self._targets: Dict[str, str] = {}                  # campo -> clip al que se aplica (si no es el inspeccionado)
        self._pending: Dict[Tuple[str, str], object] = {}   # (clip_id, campo) -> valor nuevo
        self._color = "#ffffff"
        self.memory = SectionMemory()
        self._row_widgets: list = []                        # todo lo que hay dentro de Transformar y Audio (para vaciarlo)
        self._rows: list = []                               # filas animables visibles (Transformar y Audio)
        self._pending_rows: Dict[str, Dict[str, float]] = {}
        self._pending_row: Dict[str, PropRow] = {}
        self._signature = None
        self._order: list = []

        self._drag_token: Optional[str] = None             # arrastrando un número: el video cambia en vivo
        self._drag_row = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.COMMIT_MS)
        self._timer.timeout.connect(self.flush)

        self.title = QLabel("Inspector")
        self.title.setObjectName("MonitorTitle")
        self.swatch = QLabel()                              # el color de la etiqueta del clip, junto a su nombre
        self.swatch.setFixedSize(12, 12)
        self.header = QWidget()
        head = QHBoxLayout(self.header)
        head.setContentsMargins(0, 0, 8, 0)
        head.setSpacing(4)
        head.addWidget(self.title, 1)
        head.addWidget(self.swatch)
        self.empty = QLabel("Selecciona un clip en la línea de tiempo\npara ver y cambiar sus propiedades.")
        self.empty.setObjectName("Hint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.info = QLabel("")
        self.info.setObjectName("Hint")
        self.info.setWordWrap(True)

        self.host = QWidget()
        host_lay = QVBoxLayout(self.host)
        host_lay.setContentsMargins(0, 0, 0, 0)
        host_lay.setSpacing(0)
        self._forms: Dict[str, QFormLayout] = {}
        self._bodies: Dict[str, QWidget] = {}
        self.sections: Dict[str, CollapsibleSection] = {}
        for key in ("clip", "text", "transform", "audio"):
            body = QWidget()
            if key in ("clip", "text"):
                lay = QFormLayout(body)
                lay.setHorizontalSpacing(GAP)            # los valores empiezan donde los de Transformar
                self._forms[key] = lay
            else:
                lay = QVBoxLayout(body)
                lay.setSpacing(0)
            lay.setContentsMargins(10, 4, 8, 6)
            self._bodies[key] = body
            sec = CollapsibleSection(SECTION_TITLES[key], body, open_=True)
            sec.toggled.connect(lambda on, k=key: self._section_toggled(k, on))
            self.sections[key] = sec
            host_lay.addWidget(sec)
        self._row_lay = {"transform": self._bodies["transform"].layout(), "audio": self._bodies["audio"].layout()}
        self._labels: Dict[str, QLabel] = {}
        self._widgets: Dict[str, QWidget] = {}
        self._build_fields()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.header)
        root.addWidget(self.empty, 1)
        root.addWidget(self.info)
        root.addWidget(self.host)
        root.addStretch(1)

        controller.subscribe(self._on_event)
        self.refresh()

    # ---- construcción ------------------------------------------------------------

    def _add(self, field: str, widget: QWidget, signal=None) -> None:
        label = QLabel(LABELS[field])
        label.setFixedWidth(LABEL_W)                     # misma columna que las filas de Transformar y Audio
        if isinstance(widget, ScrubField):
            widget.setMaximumWidth(FIELD_W)              # el mismo largo que en Transformar
        elif isinstance(widget, (QComboBox, QPushButton)):
            widget.setMaximumWidth(FIELD_W + 70)
        self._forms[FIELD_SECTION[field]].addRow(label, widget)
        self._labels[field] = label
        self._widgets[field] = widget
        if signal is not None:
            signal.connect(lambda *_a, f=field: self._changed(f))
        if isinstance(widget, ScrubField) and field in LIVE_FIELDS:
            widget.pressed.connect(lambda: self.drag_begin(None))
            widget.live.connect(lambda _v, f=field: self._field_live(f))
            widget.released.connect(self.drag_end)

    @staticmethod
    def _dspin(lo: float, hi: float, step: float, suffix: str, decimals: int = 2) -> ScrubField:
        s = ScrubField(decimals=decimals)
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setDecimals(decimals)
        s.setSuffix(suffix)
        return s

    @staticmethod
    def _ispin(lo: int, hi: int, suffix: str) -> ScrubField:
        s = ScrubField(decimals=0)
        s.setRange(lo, hi)
        s.setSuffix(suffix)
        return s

    def _build_fields(self) -> None:
        name = QLineEdit()
        self._add("name", name, name.textEdited)

        text = QPlainTextEdit()
        text.setFixedHeight(70)
        self._add("text", text, text.textChanged)

        font = QComboBox()                               # se llena la primera vez que se ve un texto
        font.setEditable(True)                           # escribir para buscar entre cientos de fuentes
        font.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        font.setMaxVisibleItems(16)
        font.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        font.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        font.setToolTip("Fuente de letra (las instaladas en este equipo). Escribe para buscarla.")
        self._add("font", font, font.activated)
        self._fonts_loaded = False

        style = QWidget()
        sl = QHBoxLayout(style)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(14)
        self.chk_bold, self.chk_italic = QCheckBox("Negrita"), QCheckBox("Cursiva")
        for chk in (self.chk_bold, self.chk_italic):
            sl.addWidget(chk)
            chk.toggled.connect(lambda _on: self._changed("style"))
        sl.addStretch(1)
        self._add("style", style)

        size = self._ispin(8, 400, " px")
        self._add("size", size, size.valueChanged)

        self.btn_color = QPushButton("#ffffff")
        self._add("color", self.btn_color)
        self.btn_color.clicked.connect(lambda checked=False: self._pick_color())

        pos = QComboBox()
        for label, key in POSITIONS:
            pos.addItem(label, key)
        self._add("position", pos, pos.currentIndexChanged)

        box = QCheckBox("Fondo oscuro semitransparente")
        self._add("box", box, box.toggled)

        speed = self._dspin(0.1, 16.0, 0.1, "x")
        self._add("speed", speed, speed.valueChanged)

        fin = self._dspin(0.0, 3600.0, 0.1, " s")
        self._add("fade_in", fin, fin.valueChanged)

        fout = self._dspin(0.0, 3600.0, 0.1, " s")
        self._add("fade_out", fout, fout.valueChanged)

        dur = self._dspin(0.1, 3600.0, 0.5, " s")
        self._add("duration", dur, dur.valueChanged)

    # ---- eventos del controlador ----------------------------------------------------

    def _on_event(self, event: str) -> None:
        if event == "selection":
            self.refresh()
        elif event == "project":
            if self._pending or self._pending_rows:      # hay algo a medio escribir: no pisarlo; al aplicarse se refresca solo
                return
            self.refresh()
        elif event in ("playhead", "drag"):               # las filas con keyframes muestran el valor bajo el cabezal
            self._show_rows()

    # ---- secciones ---------------------------------------------------------------------

    def set_collapsed(self, keys) -> None:
        """Pliega las secciones guardadas (al arrancar)."""
        self.memory = SectionMemory(keys)
        for key, sec in self.sections.items():
            sec.set_open(self.memory.is_open(key))

    def _section_toggled(self, key: str, on: bool) -> None:
        if self.memory.set_open(key, on):
            self.collapsed_changed.emit(self.memory.to_list())

    def _order_sections(self, order) -> None:
        """Las secciones en el orden del tipo de clip: Transformar siempre arriba en lo que se ve."""
        order = list(order) + [k for k in self.sections if k not in order]
        if order == self._order:
            return
        self._order = order
        lay = self.host.layout()
        for key in order:
            lay.removeWidget(self.sections[key])
            lay.addWidget(self.sections[key])

    def section_order(self):
        """Claves de las secciones visibles, de arriba abajo (para las pruebas)."""
        return [k for k in self._order if self.sections[k].isVisibleTo(self)]

    def _clear_rows(self) -> None:
        for w in self._row_widgets:
            w.setParent(None)
            w.deleteLater()
        self._row_widgets = []
        self._rows = []

    def _build_rows(self, sections, clip: TClip, audio: Optional[TClip]) -> None:
        self._clear_rows()
        for sec in sections:
            if not sec.rows:
                continue
            lay = self._row_lay[sec.key]
            for key in sec.rows:
                row = cl.ROW_DEFS[key]
                owner = audio if (key == "volume" and clip.kind == "video" and audio is not None) else clip
                rw = PropRow(self, row, owner.id)
                self._rows.append(rw)
                self._row_widgets.append(rw)
                lay.addWidget(rw)
                if key == "scale" and clip.kind != "text":     # un texto solo tiene escala uniforme
                    chk = QCheckBox("Escala uniforme")
                    chk.setChecked(motion.effective_uniform(clip))
                    chk.toggled.connect(self._on_uniform)
                    holder = QWidget()                     # bajo el valor de la escala, no bajo su nombre
                    hl = QHBoxLayout(holder)
                    hl.setContentsMargins(LABEL_W + GAP, 0, 0, 2)
                    hl.addWidget(chk)
                    hl.addStretch(1)
                    self._row_widgets.append(holder)
                    lay.addWidget(holder)

    def _show_rows(self) -> None:
        proj = self.c.project
        self._loading = True
        try:
            for rw in self._rows:
                owner = proj.clip(rw.owner_id)
                if owner is None or rw is self._drag_row:      # la que arrastras ya enseña su número
                    continue
                rw.show_state(cl.row_state(rw.row, owner, self.c.local_time(owner)), proj.width, proj.height)
        finally:
            self._loading = False

    def refresh(self) -> None:
        clip = self.c.inspected_clip()
        self._clip_id = clip.id if clip else None
        self.empty.setVisible(clip is None)
        self.host.setVisible(clip is not None)
        self.info.setVisible(clip is not None)
        self.swatch.setVisible(False)
        self.header.setVisible(clip is not None)           # sin clip basta el aviso: sin título repetido
        if clip is None:
            self.title.setText("Inspector")
            self._signature = None
            return

        project = self.c.project
        audio: Optional[TClip] = cl.linked_audio_of(project, clip)
        self._targets = {}
        sections = props_sections(clip.kind, motion.effective_uniform(clip), audio is not None)

        extra = len(self.c.selection) - (2 if audio is not None else 1)
        self.title.setText(f"{clip.name or os.path.basename(clip.path) or KIND_NAMES.get(clip.kind, clip.kind)}"
                           + (f"  (+{extra} más)" if extra > 0 else ""))
        self.swatch.setVisible(bool(clip.label))
        self.swatch.setStyleSheet(f"background-color: {label_color(clip.label)}; border-radius: 2px;")
        info = None
        if clip.path:
            try:
                info = self.c.info(clip.path)                    # ya se leyó al importar: no vuelve a abrir el archivo
            except (EditorError, OSError, ValueError):
                info = None
        self.info.setText(f"  {describe_media(clip.kind, clip.path, info)}\n"
                          f"  Inicio {fmt_tc(clip.start, project.fps)} · Duración {clip.duration:.2f} s · "
                          f"Pista {project.tracks[clip.track].name}")

        shown_fields = {f for sec in sections for f in sec.fields}
        by_key = {sec.key: sec for sec in sections}
        for key, widget in self.sections.items():
            widget.setVisible(key in by_key)
        self._order_sections([sec.key for sec in sections])
        signature = (clip.id, clip.kind, motion.effective_uniform(clip), audio.id if audio else "")
        if signature != self._signature:
            self._signature = signature
            self._build_rows(sections, clip, audio)

        self._loading = True
        try:
            for field in ORDER:
                shown = field in shown_fields
                self._labels[field].setVisible(shown)
                self._widgets[field].setVisible(shown)
            for field in shown_fields:
                self._load(field, clip)
        finally:
            self._loading = False
        self._show_rows()

    def _load(self, field: str, clip: TClip) -> None:
        w = self._widgets[field]
        w.blockSignals(True)
        try:
            if field == "name":
                w.setText(clip.name or os.path.basename(clip.path))
            elif field == "text":
                w.setPlainText(clip.text)
            elif field == "font":
                self._fill_fonts()
                family = clip.font or fonts.DEFAULT_FAMILY
                idx = w.findText(family)
                if idx < 0:                                    # fuente que no está en este equipo: se muestra igual
                    w.addItem(family)
                    idx = w.count() - 1
                w.setCurrentIndex(idx)
            elif field == "style":
                for chk, on in ((self.chk_bold, clip.bold), (self.chk_italic, clip.italic)):
                    chk.blockSignals(True)
                    chk.setChecked(bool(on))
                    chk.blockSignals(False)
            elif field == "size":
                w.setValue(int(clip.size))
            elif field == "color":
                self._color = qt_color_name(clip.color)
                self._paint_color()
            elif field == "position":
                idx = w.findData(clip.position)
                w.setCurrentIndex(idx if idx >= 0 else 0)
            elif field == "box":
                w.setChecked(bool(clip.box))
            elif field == "speed":
                w.setValue(float(clip.speed))
            elif field == "fade_in":
                w.setValue(float(clip.fade_in))
            elif field == "fade_out":
                w.setValue(float(clip.fade_out))
            elif field == "duration":
                w.setValue(float(clip.duration))
        finally:
            w.blockSignals(False)

    def _paint_color(self) -> None:
        col = QColor(self._color)
        luminance = 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()
        self.btn_color.setText(self._color)
        self.btn_color.setStyleSheet(f"background-color: {self._color}; "
                                     f"color: {'#000000' if luminance > 140 else '#ffffff'};")

    # ---- cambios del usuario ---------------------------------------------------------------

    def _value(self, field: str):
        w = self._widgets[field]
        if field == "name":
            return w.text()
        if field == "text":
            return w.toPlainText()
        if field == "color":
            return self._color
        if field == "position":
            return w.currentData()
        if field == "box":
            return w.isChecked()
        if field == "font":
            text = w.currentText().strip()
            return "" if text == fonts.DEFAULT_FAMILY else text
        return w.value()

    def _fill_fonts(self) -> None:
        """Lista de fuentes (una vez): cada nombre escrito con su propia letra."""
        if self._fonts_loaded:
            return
        self._fonts_loaded = True
        combo = self._widgets["font"]
        combo.blockSignals(True)
        try:
            for family in fonts.family_names():
                combo.addItem(family)
                combo.setItemData(combo.count() - 1, QFont(family, 10), Qt.ItemDataRole.FontRole)
        finally:
            combo.blockSignals(False)

    def _pick_color(self) -> None:
        if self._clip_id is None:
            return
        chosen = QColorDialog.getColor(QColor(self._color), self, "Color del texto")
        if chosen.isValid():
            self._color = chosen.name()
            self._paint_color()
            self._changed("color")

    def _changed(self, field: str) -> None:
        if self._loading or self._clip_id is None or self._drag_token is not None:
            return                                         # arrastrando: ya se aplicó en vivo
        target = self._targets.get(field, self._clip_id)
        if field == "style":                               # dos casillas, dos propiedades del clip
            self._pending[(target, "bold")] = self.chk_bold.isChecked()
            self._pending[(target, "italic")] = self.chk_italic.isChecked()
        else:
            self._pending[(target, field)] = self._value(field)
        if field in ("font", "style"):                     # una elección, no un tecleo: se aplica ya
            self.flush()
            return
        self._timer.start()

    def flush(self) -> None:
        """Aplica ya los cambios pendientes (un paso de deshacer por clip)."""
        self._timer.stop()
        if self._pending_rows:
            pending, rows = self._pending_rows, self._pending_row
            self._pending_rows, self._pending_row = {}, {}
            for key, values in pending.items():
                rw = rows[key]
                owner = self.c.project.clip(rw.owner_id)
                if owner is None:
                    continue
                try:
                    self.c.edit_motion(cl.op_set_values(rw.owner_id, rw.row, values, self.c.local_time(owner)))
                except (KeyError, ValueError, EditorError):
                    logging.exception("No pude aplicar %s", values)
            if not self._pending:
                self.refresh()
        if not self._pending:
            return
        by_clip: Dict[str, Dict[str, object]] = {}
        for (clip_id, field), value in self._pending.items():
            by_clip.setdefault(clip_id, {})[field] = value
        self._pending = {}
        for clip_id, props in by_clip.items():
            try:
                self.c.set_props(clip_id, **props)
            except (KeyError, ValueError, EditorError):
                logging.exception("No pude aplicar %s al clip %s", props, clip_id)
        self.refresh()

    # ---- filas con keyframes (Transformar y Audio) --------------------------------------------------

    def _apply_rows(self, *ops) -> None:
        self.flush()
        try:
            self.c.edit_motion(*ops)
        except (KeyError, ValueError, EditorError):
            logging.exception("No pude aplicar el cambio de Propiedades")
        self.refresh()

    def _owner(self, rw: PropRow):
        return self.c.project.clip(rw.owner_id)

    # ---- arrastrar un número: el video cambia mientras arrastras ----------------------------------------------------

    def drag_begin(self, rw) -> None:
        self.flush()
        self._drag_token, self._drag_row = self.c.begin_drag(), rw

    def drag_end(self) -> None:
        token, self._drag_token, self._drag_row = self._drag_token, None, None
        if token is not None:
            self.c.end_drag(token, "Cambiar propiedad")
        self.refresh()

    def _field_live(self, field: str) -> None:
        if self._loading or self._clip_id is None or self._drag_token is None:
            return
        target, value = self._targets.get(field, self._clip_id), self._value(field)
        try:
            self.c.apply_drag(self._drag_token, lambda p: p.set_props(target, **{field: value}))
        except (KeyError, ValueError, EditorError):
            logging.exception("No pude aplicar %s en vivo", field)

    def row_scrub_live(self, rw: PropRow, prop: str, shown: float) -> None:
        if self._loading or self._drag_token is None or rw is not self._drag_row:
            return
        proj = self.c.project
        owner = proj.clip(rw.owner_id)
        if owner is None:
            return
        value = cl.from_display(prop, shown, proj.width, proj.height)
        try:
            self.c.apply_drag(self._drag_token, cl.op_set_values(rw.owner_id, rw.row, {prop: value},
                                                                 self.c.local_time(owner)))
        except (KeyError, ValueError, EditorError):
            logging.exception("No pude aplicar %s en vivo", prop)

    def row_value_changed(self, rw: PropRow, prop: str) -> None:
        if self._loading or self._drag_token is not None:
            return
        proj = self.c.project
        key = f"{rw.owner_id}:{rw.row.key}"
        self._pending_rows.setdefault(key, {})[prop] = cl.from_display(prop, rw.spins[prop].value(), proj.width, proj.height)
        self._pending_row[key] = rw
        self._timer.start()

    def row_toggle_key(self, rw: PropRow) -> None:
        owner = self._owner(rw)
        if owner is not None:
            self._apply_rows(cl.op_toggle_key(rw.owner_id, rw.row, self.c.local_time(owner)))

    def row_reset(self, rw: PropRow) -> None:
        self._apply_rows(cl.op_reset(rw.owner_id, rw.row))

    def row_navigate(self, rw: PropRow, direction: int) -> None:
        owner = self._owner(rw)
        if owner is None:
            return
        st = cl.row_state(rw.row, owner, self.c.local_time(owner))
        target = st.prev_t if direction < 0 else st.next_t
        if target is not None:
            self.c.set_playhead(owner.start + target)

    def _on_uniform(self, on: bool) -> None:
        if self._loading or self._clip_id is None:
            return
        self.flush()
        try:
            self.c.edit_motion(cl.op_uniform(self._clip_id, bool(on)))
        except (KeyError, ValueError, EditorError):
            logging.exception("No pude cambiar la escala uniforme")
        self.refresh()
