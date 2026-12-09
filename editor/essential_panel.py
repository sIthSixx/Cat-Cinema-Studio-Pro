"""Panel Sonido esencial (Qt): etiqueta el clip de audio y ajusta ruido, zumbido, claridad, compresión y volumen automático."""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget)

from pyedit.effects import Param

from . import essential_logic as es
from .controller import Controller
from .controls_logic import linked_audio_of
from .param_widgets import SliderParam
from .scrub_field import ScrubField


def _card(root: QVBoxLayout, title: str) -> QVBoxLayout:
    """Tarjeta redondeada con título (mismo estilo que los grupos de Controles de efectos)."""
    card = QFrame()
    card.setObjectName("FxGroup")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(10, 8, 10, 10)
    lay.setSpacing(4)
    head = QLabel(title)
    head.setObjectName("CardHead")
    lay.addWidget(head)
    root.addWidget(card)
    return lay


class EssentialSoundPanel(QWidget):
    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.clip_id: Optional[str] = None
        self._busy = False
        self.title = QLabel("Sonido esencial")
        self.title.setObjectName("CardHead")
        self.title.hide()                                  # la pestaña del panel ya lo nombra
        self.hint = QLabel("Selecciona un clip de audio (o un video con su audio enlazado).")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        self.tags = QComboBox()
        self.tags.addItem("Sin etiqueta", "")
        for key, label in es.TAGS:
            self.tags.addItem(label, key)
        self.tags.currentIndexChanged.connect(self._tag_changed)
        self.sliders: Dict[str, SliderParam] = {}
        for key, label, hi in (("noise", "Reducir ruido", 100.0), ("clarity", "Claridad", 100.0), ("dynamics", "Compresión", 100.0)):
            w = SliderParam(Param(key, label, 0.0, 0.0, hi, 1.0, "float", " %", (), ""))
            w.committed.connect(lambda v, k=key: self._set(k, v))
            w.released.connect(lambda k=key: self._set(k, self.sliders[k].spin.value()))
            w.reset.connect(lambda k=key: self._set(k, 0.0))
            self.sliders[key] = w
        self.hum = QCheckBox("Quitar zumbido")
        self.hum.setToolTip("Quitar el zumbido eléctrico de la red (50 o 60 Hz)")
        self.hum_freq = QComboBox()
        self.hum_freq.addItems(["50", "60"])
        self.hum.toggled.connect(lambda on: self._set("hum", bool(on)))
        self.hum_freq.currentTextChanged.connect(lambda t: self._set("hum_freq", t))
        self.loud = QCheckBox("Volumen automático")
        self.loud.setToolTip("Iguala el volumen percibido al objetivo en LUFS")
        self.target = ScrubField(decimals=1)
        self.target.setRange(-30, -5)
        self.target.setValue(-16)
        self.target.setSuffix(" LUFS")
        self.target.setMinimumWidth(96)
        self.loud.toggled.connect(lambda on: self._set("loudness", bool(on)))
        self.target.valueChanged.connect(lambda v: self._set("target", float(v)))
        self.btn_clear = QPushButton("Quitar Sonido esencial")
        self.btn_clear.setObjectName("PanelAction")
        self.btn_clear.clicked.connect(lambda checked=False: self._clear())
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 8)
        root.setSpacing(8)
        root.addWidget(self.title)
        root.addWidget(self.hint)
        kind = _card(root, "Tipo de audio")
        kind.addWidget(self.tags)
        repair = _card(root, "Reparar y mejorar")
        for w in self.sliders.values():
            repair.addWidget(w)
        row = QHBoxLayout()
        row.addWidget(self.hum)
        row.addStretch(1)
        row.addWidget(self.hum_freq)
        row.addWidget(QLabel("Hz"))
        repair.addLayout(row)
        level = _card(root, "Volumen")
        row = QHBoxLayout()
        row.addWidget(self.loud)
        row.addStretch(1)
        row.addWidget(self.target)
        level.addLayout(row)
        root.addWidget(self.btn_clear)
        root.addStretch(1)
        controller.subscribe(self._on_event)
        self.refresh()

    def target_clip(self):
        clip = self.c.inspected_clip()
        if clip is None:
            return None
        if clip.kind in ("audio", "nest_audio"):
            return clip
        return linked_audio_of(self.c.project, clip) if clip.kind in ("video", "nest") else None

    def _on_event(self, event: str) -> None:
        if event in ("selection", "project"):
            self.refresh()

    def refresh(self) -> None:
        clip = self.target_clip()
        self.clip_id = clip.id if clip is not None else None
        on = clip is not None
        for w in (self.tags, self.hum, self.hum_freq, self.loud, self.target, self.btn_clear, *self.sliders.values()):
            w.setEnabled(on)
        self.hint.setVisible(not on)
        tag, settings = es.current(clip)
        self._busy = True
        self.tags.setCurrentIndex(max(0, self.tags.findData(tag)))
        values = {**es.ZERO, **settings}
        for k, w in self.sliders.items():
            w.set_value(values[k])
        self.hum.setChecked(bool(values["hum"]))
        self.hum_freq.setCurrentText(str(values["hum_freq"]))
        self.loud.setChecked(bool(values["loudness"]))
        self.target.setValue(float(values["target"]))
        self._busy = False

    def _tag_changed(self, _i: int) -> None:
        if self._busy or self.clip_id is None:
            return
        tag = str(self.tags.currentData() or "")
        if tag:
            es.apply(self.c, self.clip_id, tag)                 # cada etiqueta trae sus ajustes de partida
        else:
            es.clear(self.c, self.clip_id)

    def _set(self, key: str, value: Any) -> None:
        if self._busy or self.clip_id is None:
            return
        tag, settings = es.current(self.c.project.clip(self.clip_id))
        tag = tag or str(self.tags.currentData() or "") or "dialogue"
        values = {**es.ZERO, **(settings or es.DEFAULTS.get(tag, {})), key: value}
        es.apply(self.c, self.clip_id, tag, values)

    def _clear(self) -> None:
        if self.clip_id is not None:
            es.clear(self.c, self.clip_id)
