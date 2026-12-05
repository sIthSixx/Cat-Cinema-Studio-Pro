"""Fila animable del panel Propiedades: etiqueta, valor(es), ◀ ◆ ▶ de keyframes y restablecer.

Es la versión compacta de las filas de «Controles de efectos» (sin carril ni deslizador); la lógica (valores en pantalla,
operaciones de deshacer) es la misma, de controls_logic."""
from __future__ import annotations

from typing import Dict

from PySide6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QLabel, QToolButton, QWidget

from . import controls_logic as cl
from .icons import apply_icon


class PropRow(QWidget):
    def __init__(self, panel, row: cl.RowDef, owner_id: str, parent=None):
        super().__init__(parent)
        self.panel, self.row, self.owner_id = panel, row, owner_id
        self.setObjectName("PropRow")
        self.label = QLabel(row.label)
        self.label.setMinimumWidth(84)
        self.spins: Dict[str, QDoubleSpinBox] = {}
        for i, prop in enumerate(row.props):
            sp = QDoubleSpinBox()
            lo, hi = cl.display_range(prop, 1920, 1080)
            sp.setRange(lo, hi)
            sp.setDecimals(1)
            sp.setSingleStep(cl.display_step(prop))
            sp.setSuffix(cl.display_suffix(prop))
            sp.setKeyboardTracking(False)
            sp.setAccelerated(True)
            if row.labels:
                sp.setPrefix(row.labels[i] + " ")
            sp.valueChanged.connect(lambda _v, pr=prop: self.panel.row_value_changed(self, pr))
            self.spins[prop] = sp
        self.btn_prev, self.btn_key, self.btn_next, self.btn_reset = (QToolButton() for _ in range(4))
        for b, icon, fb, tip in ((self.btn_prev, "step_back", "◀", "Keyframe anterior"),
                                 (self.btn_key, "keyframe", "◆", "Agregar o quitar keyframe en el cabezal"),
                                 (self.btn_next, "step_fwd", "▶", "Keyframe siguiente"),
                                 (self.btn_reset, "reset", "↺", "Restablecer (valor por defecto y sin keyframes)")):
            b.setObjectName("Tool")
            b.setToolTip(tip)
            apply_icon(b, icon, fb, 14)
        self.btn_prev.clicked.connect(lambda checked=False: self.panel.row_navigate(self, -1))
        self.btn_next.clicked.connect(lambda checked=False: self.panel.row_navigate(self, +1))
        self.btn_key.clicked.connect(lambda checked=False: self.panel.row_toggle_key(self))
        self.btn_reset.clicked.connect(lambda checked=False: self.panel.row_reset(self))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        lay.setSpacing(3)
        lay.addWidget(self.label)
        for sp in self.spins.values():
            lay.addWidget(sp, 1)
        for b in (self.btn_prev, self.btn_key, self.btn_next, self.btn_reset):
            lay.addWidget(b)

    def show_state(self, st: cl.RowState, w: int, h: int) -> None:
        for prop, sp in self.spins.items():
            sp.blockSignals(True)
            try:
                sp.setValue(cl.to_display(prop, st.values[prop], w, h))
            finally:
                sp.blockSignals(False)
        apply_icon(self.btn_key, "keyframe_on" if st.key_here else "keyframe", "◆", 14)
        self.btn_prev.setEnabled(st.prev_t is not None)
        self.btn_next.setEnabled(st.next_t is not None)
        self.btn_reset.setEnabled(not st.default)
