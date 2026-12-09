"""
Módulo de color «Cat Color» (Qt): el módulo propio de Cat Cinema Studio Pro para corregir y estilizar el color de un clip.

Pestañas: Corrección (secciones plegables: Ruedas y Curvas abiertas; Básico, HSL, Creativo y Viñeta
plegadas) · Looks · Croma. Antes eran 8 pestañas que no cabían en el panel.
* Todo actúa sobre el clip seleccionado (o ese fragmento si se cortó: cada fragmento tiene sus propios efectos).
* Cada deslizador modifica el efecto `cat_color` del clip; el render usa exactamente esos valores. Un arrastre = un paso de deshacer.
* Looks: galería con miniaturas reales del fotograma actual del clip, dibujadas con los mismos filtros de la exportación.
* Croma: gotero. Se pulsa el gotero, se hace clic sobre el color en el monitor y ese color queda eliminado del clip.
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
from typing import Dict, List, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QScrollArea, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from pyedit import budget, catcolor, effects, preview

from . import fx_logic as fl
from .controller import Controller
from .export_widgets import CollapsibleSection
from .fx_controls import FxCard
from .param_widgets import CurveParam, ParamWidget, make_param_widget

log = logging.getLogger(__name__)

CURVE_CHANNELS = (("master", "Maestra", "#e8e8ec"), ("r", "Rojo", "#ff5a5a"), ("g", "Verde", "#5aff7a"), ("b", "Azul", "#5a8cff"))
THUMB_W = 160


SECTION_ORDER = ("Ruedas", "Curvas", "Básico", "HSL", "Creativo", "Viñeta")     # lo más usado primero
OPEN_SECTIONS = ("Ruedas", "Curvas")
WHEEL_SIZE = 100                    # tres ruedas en fila caben en el panel de color (380 px)


class _Page(QWidget):
    """Contenido de una sección plegable, con su botón «Restablecer sección»."""

    def __init__(self, panel: "ColorPanel", section: str):
        super().__init__()
        self.panel, self.section = panel, section
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(4, 2, 4, 8)
        self.box.setSpacing(2)
        self.widgets: Dict[str, ParamWidget] = {}
        self.reset_btn = QPushButton("Restablecer " + section.lower())
        self.reset_btn.setToolTip("Devuelve todos los valores de esta sección a su estado neutro")
        self.reset_btn.clicked.connect(lambda checked=False: panel.reset_section(section))

    def finish(self) -> None:
        self.box.addWidget(self.reset_btn)

    def update_values(self, values: dict) -> None:
        for key, w in self.widgets.items():
            w.set_value(values[key])


class ColorPanel(QWidget):
    open_requested = Signal()
    eyedropper = Signal(str, str)          # id del clip, id de una clave existente ("" = añadir una nueva)
    eyedropper_toggled = Signal(bool, str)  # activar/desactivar el gotero para ese clip
    thumb_ready = Signal(str, str)

    def __init__(self, controller: Controller, cache_dir: Optional[str] = None, parent=None):
        super().__init__(parent)
        self.c = controller
        self.editor = fl.FxEditor(controller)
        self.cache_dir = cache_dir or tempfile.mkdtemp(prefix="catcolor_")
        self._token: Optional[str] = None
        self._sig = None
        self._thumb_key = None
        self._thumb_seq = 0
        self.clip_id: Optional[str] = None

        self.title = QLabel("Cat Color")
        self.title.setStyleSheet("font-weight: bold; font-size: 14px;")
        self.clip_label = QLabel("")
        self.clip_label.setObjectName("Hint")
        self.clip_label.setMinimumWidth(20)                # el nombre del clip se corta antes que empujar el panel
        self.enabled = QCheckBox("Activo")
        self.enabled.setToolTip("Compara antes y después: apaga o enciende todo el color de este clip")
        self.enabled.toggled.connect(self._on_enabled)
        self.btn_remove = QToolButton()
        self.btn_remove.setText("Quitar")
        self.btn_remove.setToolTip("Elimina el efecto de color de este clip por completo")
        self.btn_remove.clicked.connect(lambda checked=False: self.remove_color())
        head = QHBoxLayout()
        head.setContentsMargins(8, 6, 8, 0)
        head.addWidget(self.title)
        head.addWidget(self.clip_label, 1)
        head.addWidget(self.enabled)
        head.addWidget(self.btn_remove)

        self.tabs = QTabWidget()
        self.pages: Dict[str, _Page] = {}
        self.sections: Dict[str, CollapsibleSection] = {}
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(6, 4, 6, 8)
        col.setSpacing(0)
        for section in SECTION_ORDER:
            page = self._build_page(section)
            self.pages[section] = page
            sec = CollapsibleSection(section, page, open_=section in OPEN_SECTIONS)
            self.sections[section] = sec
            col.addWidget(sec)
        col.addStretch(1)
        self.correction = QScrollArea()
        self.correction.setWidgetResizable(True)
        self.correction.setFrameShape(QFrame.Shape.NoFrame)
        self.correction.setWidget(body)
        self.tabs.addTab(self.correction, "Corrección")
        self.looks = QListWidget()
        self.looks.setViewMode(QListWidget.ViewMode.IconMode)
        self.looks.setIconSize(QSize(THUMB_W, int(THUMB_W * 9 / 16)))
        self.looks.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.looks.setMovement(QListWidget.Movement.Static)
        self.looks.setWordWrap(True)
        self.looks.setSpacing(6)
        self.look_items: Dict[str, QListWidgetItem] = {}
        for name in catcolor.LOOK_NAMES:
            it = QListWidgetItem(name)
            it.setToolTip(f"Aplicar el look «{name}» al clip (luego puedes retocarlo en las demás pestañas)")
            self.looks.addItem(it)
            self.look_items[name] = it
        self.looks.itemClicked.connect(self._on_look)
        self.thumb_ready.connect(self._on_thumb)
        self.tabs.addTab(self.looks, "Looks")
        self.croma = self._build_croma()
        self.tabs.addTab(self.croma, "Croma")
        self.tabs.currentChanged.connect(self._on_tab)

        self.mix = make_param_widget(catcolor_param("mix"))
        self._wire(self.mix, "mix")
        foot = QHBoxLayout()
        foot.setContentsMargins(8, 0, 8, 6)
        foot.addWidget(self.mix)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addLayout(head)
        self.hint = QLabel("Selecciona un clip de video o imagen para corregir su color.")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        self.hint.setContentsMargins(8, 4, 8, 4)
        root.addWidget(self.hint)
        root.addWidget(self.tabs, 1)
        root.addLayout(foot)
        controller.subscribe(self._on_event)
        self.refresh(force=True)

    # ---- construcción ----------------------------------------------------------------

    def _build_page(self, section: str) -> _Page:
        page = _Page(self, section)
        if section == "Curvas":
            self.curve_combo = QComboBox()
            for key, label, _ in CURVE_CHANNELS:
                self.curve_combo.addItem(label, key)
            self.curve = CurveParam()
            self.curve.pressed.connect(lambda: setattr(self, "_token", self.editor.begin()))
            self.curve.live.connect(lambda pts: self._token is not None and self.editor.live(
                self._token, self.clip_id, "", self._curve_key(), pts, "cat_color"))
            self.curve.released.connect(self._release)
            self.curve.committed.connect(lambda pts: self.editor.set(self.clip_id, "", self._curve_key(), pts, "cat_color")
                                         if self.clip_id else None)
            self.curve_combo.currentIndexChanged.connect(lambda i: self._show_curve())
            self.curve_combo.setToolTip("Canal de la curva")
            page.box.addWidget(self.curve_combo)
            page.box.addWidget(self.curve, 0, Qt.AlignmentFlag.AlignHCenter)
            hint = QLabel("Clic: punto nuevo · arrastrar: mover · clic derecho o doble clic: quitar punto")
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            page.box.addWidget(hint)
        elif section == "Ruedas":
            row = QHBoxLayout()                         # sombras · medios · luces, una al lado de otra
            row.setSpacing(4)
            for p in catcolor.section_params(section):
                w = make_param_widget(p)
                if w is None:
                    continue
                if p.kind == "wheel":
                    w.SIZE = WHEEL_SIZE
                    w.setFixedSize(WHEEL_SIZE + 8, WHEEL_SIZE + 34)
                    row.addWidget(w, 1, Qt.AlignmentFlag.AlignHCenter)
                else:
                    page.box.addWidget(w)
                page.widgets[p.key] = w
                self._wire(w, p.key)
            page.box.insertLayout(0, row)
        else:
            for p in catcolor.section_params(section):
                w = make_param_widget(p)
                if w is None:
                    continue
                page.widgets[p.key] = w
                self._wire(w, p.key)
                page.box.addWidget(w)
        page.finish()
        return page

    def _build_croma(self) -> QWidget:
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(8, 6, 8, 8)
        self.btn_drop = QPushButton("  Gotero: quitar un color del video")
        self.btn_drop.setCheckable(True)
        self.btn_drop.setToolTip("Actívalo y haz clic sobre el color que quieres eliminar en el monitor de programa. "
                                 "Solo afecta a este clip (o fragmento).")
        try:
            from .icons import apply_icon
            apply_icon(self.btn_drop, "eyedropper", "◉", 18)
        except Exception:                                      # noqa: BLE001
            pass
        self.btn_drop.toggled.connect(self._on_dropper)
        note = QLabel("Cada color que quites se guarda en el clip como una clave de croma que puedes ajustar o borrar. "
                      "Si cortas el clip, cada fragmento conserva (e ignora) sus propias claves.")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        self.key_box = QVBoxLayout()
        self.key_box.setSpacing(4)
        self.key_cards: List[FxCard] = []
        self.key_empty = QLabel("Este clip no tiene colores eliminados.")
        self.key_empty.setObjectName("Hint")
        v.addWidget(self.btn_drop)
        v.addWidget(note)
        v.addWidget(self.key_empty)
        v.addLayout(self.key_box)
        v.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(host)
        return scroll

    def _wire(self, w: ParamWidget, key: str) -> None:
        ed = self.editor
        w.pressed.connect(lambda: setattr(self, "_token", ed.begin()))
        w.live.connect(lambda v, k=key: self._token is not None and self.clip_id is not None
                       and ed.live(self._token, self.clip_id, "", k, v, "cat_color"))
        w.released.connect(self._release)
        w.committed.connect(lambda v, k=key: self.clip_id is not None and ed.set(self.clip_id, "", k, v, "cat_color"))
        w.reset.connect(lambda k=key: self._reset_param(k))

    def _release(self) -> None:
        token, self._token = self._token, None
        if token is not None:
            self.editor.end(token, "Ajustar color")

    # ---- acciones -----------------------------------------------------------------------

    def _reset_param(self, key: str) -> None:
        clip = self.target()
        entry = fl.cat_color_entry(clip)
        if clip is None or entry is None:
            return
        with self.c.transaction("Restablecer ajuste de color"):
            self.c.project.fx_edit(clip.id, "reset", fx_id=entry["id"], key=key)

    def reset_section(self, section: str) -> None:
        clip = self.target()
        if clip is None or fl.cat_color_entry(clip) is None:
            return
        with self.c.transaction("Restablecer sección de color"):
            fl.reset_section(clip.id, section)(self.c.project)

    def remove_color(self) -> None:
        clip = self.target()
        entry = fl.cat_color_entry(clip)
        if clip is not None and entry is not None:
            self.editor.remove(clip.id, entry["id"])

    def _on_enabled(self, on: bool) -> None:
        clip = self.target()
        entry = fl.cat_color_entry(clip)
        if clip is not None and entry is not None:
            self.editor.toggle(clip.id, entry["id"], bool(on))

    def _on_look(self, item: QListWidgetItem) -> None:
        clip = self.target()
        if clip is not None:
            self.editor.look(clip.id, item.text())

    def _on_dropper(self, on: bool) -> None:
        clip = self.target()
        self.eyedropper_toggled.emit(bool(on) and clip is not None, clip.id if clip is not None else "")

    def dropper_finished(self) -> None:
        """El monitor terminó (o canceló) el gotero: suelta el botón sin volver a emitir."""
        self.btn_drop.blockSignals(True)
        self.btn_drop.setChecked(False)
        self.btn_drop.blockSignals(False)

    def _channel(self) -> str:
        i = self.curve_combo.currentIndex()
        return CURVE_CHANNELS[i if 0 <= i < len(CURVE_CHANNELS) else 0][0]

    def _curve_key(self) -> str:
        return "curve_" + self._channel()

    def _show_curve(self) -> None:
        clip = self.target()
        values = effects.resolved(fl.cat_color_entry(clip) or effects.new_entry("cat_color"))
        key = self._channel()
        color = next(c for k, _l, c in CURVE_CHANNELS if k == key)
        self.curve.set_curve(values["curve_" + key], color)

    # ---- estado -------------------------------------------------------------------------

    def target(self):
        """Clip de video/imagen sobre el que se trabaja (el seleccionado)."""
        clip = self.c.inspected_clip()
        return clip if clip is not None and clip.kind in ("video", "image", "nest", "adjust") else None

    def _on_event(self, event: str) -> None:
        if event in ("selection", "project"):
            self.refresh(force=False)

    def refresh(self, force: bool = False) -> None:
        clip = self.target()
        self.clip_id = clip.id if clip is not None else None
        self.hint.setVisible(clip is None)
        self.tabs.setEnabled(clip is not None)
        self.mix.setEnabled(clip is not None)
        self.enabled.setEnabled(clip is not None)
        entry = fl.cat_color_entry(clip)
        self.btn_remove.setEnabled(entry is not None)
        self.clip_label.setText("" if clip is None else os.path.basename(clip.path or "") or clip.kind)
        self.enabled.blockSignals(True)
        self.enabled.setChecked(bool(entry.get("on", True)) if entry is not None else True)
        self.enabled.blockSignals(False)
        values = effects.resolved(entry or effects.new_entry("cat_color"))
        for page in self.pages.values():
            page.update_values(values)
        self.mix.set_value(values["mix"])
        self._show_curve()
        look = (entry or {}).get("look")
        for name, it in self.look_items.items():
            f = it.font()
            f.setBold(name == look)
            it.setFont(f)
        keys = fl.chroma_keys(clip)
        sig = (self.clip_id, fl.effect_signature(clip))
        if force or sig != self._sig:
            self._sig = sig
            self._rebuild_keys(clip, keys)
        else:
            for card in self.key_cards:
                e = fl.find_entry(clip, card.fx_id) if clip is not None else None
                if e is not None:
                    card.update_values(e)
        self._maybe_thumbs()

    def _rebuild_keys(self, clip, keys: List[dict]) -> None:
        for card in self.key_cards:
            self.key_box.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self.key_cards = []
        self.key_empty.setVisible(not keys)
        defn = effects.get("chroma_key")
        for i, e in enumerate(keys):
            card = FxCard(self, clip.id, e, defn, i, len(keys))
            self.key_cards.append(card)
            self.key_box.addWidget(card)

    # ---- miniaturas de los looks ---------------------------------------------------------------

    def _on_tab(self, index: int) -> None:
        self._maybe_thumbs()

    def _maybe_thumbs(self) -> None:
        if self.tabs.currentWidget() is not self.looks:
            return
        clip = self.target()
        if clip is None or not clip.path:          # anidado o capa de ajuste: sin archivo del que sacar miniaturas
            return
        t = max(clip.src_in + (self.c.playhead - clip.start) * max(clip.speed, 0.01), 0.0)
        key = (clip.path, round(t, 1))
        if key == self._thumb_key:
            return
        self._thumb_key = key
        self._thumb_seq += 1
        seq = self._thumb_seq
        path = clip.path
        if clip.kind == "image":
            t = 0.0
        out = os.path.join(self.cache_dir, f"frame_{seq}.png")

        def work() -> None:
            try:
                if not preview.extract_frame(path, t, out, 320):
                    return
                folder = os.path.join(self.cache_dir, f"th_{seq}")
                preview.look_thumbnails(out, catcolor.LOOK_NAMES, folder, width=THUMB_W, workers=budget.current().workers,
                                        on_done=lambda n, f: seq == self._thumb_seq and self.thumb_ready.emit(n, f))
            except Exception:                                  # noqa: BLE001 - las miniaturas son un adorno: nunca rompen la app
                log.exception("miniaturas de looks")
        threading.Thread(target=work, daemon=True).start()

    def _on_thumb(self, name: str, path: str) -> None:
        it = self.look_items.get(name)
        pm = QPixmap(path)
        if it is not None and not pm.isNull():
            it.setIcon(QIcon(pm))


def catcolor_param(key: str):
    return next(p for p in catcolor.PARAMS if p.key == key)
