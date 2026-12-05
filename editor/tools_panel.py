"""Barra vertical de herramientas, a la izquierda de la línea de tiempo (como la de Premiere Pro)."""
from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QButtonGroup, QFrame, QToolButton, QVBoxLayout

from .controller import Controller
from .icons import apply_icon


class ToolsPanel(QFrame):
    """Selección (V) · Selección de pista (A) · Ripple (B) · Rolling (N) · Rate stretch (R) · Cuchilla (C) · Slip (Y) · Slide (U) · Mano (H) · Zoom (Z) · Texto (T) · Imán (S)."""

    def __init__(self, controller: Controller, on_snap: Callable[[bool], None],
                 on_text: Callable[[], None], parent=None):
        super().__init__(parent)
        self.setObjectName("ToolsPanel")
        self.setMinimumWidth(36)
        self.c = controller
        self._on_snap = on_snap

        self.btn_select = self._tool("select", "↖", "Herramienta de selección (V)", checkable=True)
        self.btn_razor = self._tool("razor", "✂", "Cuchilla: clic en un clip para cortarlo (C)", checkable=True)
        self.btn_forward = self._tool("track_forward", "▶▶", "Selección de pista hacia adelante: este clip y todos los siguientes (A)", checkable=True)
        self.btn_ripple = self._tool("ripple_edit", "⇥", "Edición ripple: recorta un borde y cierra o abre el hueco (B)", checkable=True)
        self.btn_rolling = self._tool("rolling", "⇹", "Edición rolling: mueve el corte entre dos clips pegados sin cambiar la duración total (N)", checkable=True)
        self.btn_rate = self._tool("rate_stretch", "⇔", "Rate stretch: arrastra un borde para acelerar o frenar el clip hasta que llene la nueva duración (R)", checkable=True)
        self.btn_slide = self._tool("slide", "▭", "Slide: mueve el clip entre sus vecinos; ellos se ajustan y el largo total no cambia (U)", checkable=True)
        self.btn_slip = self._tool("slip", "↔", "Deslizar: cambia qué parte del archivo se ve sin mover el clip (Y)", checkable=True)
        self.btn_hand = self._tool("hand", "✋", "Mano: arrastra para desplazar la secuencia (H)", checkable=True)
        self.btn_zoom = self._tool("zoom_in", "🔍", "Zoom: clic acerca, Mayús + clic aleja (Z)", checkable=True)
        self.btn_text = self._tool("text", "T", "Texto: añade un título en el cabezal (T)", checkable=False)
        self.btn_snap = self._tool("magnet", "∩", "Imán: pega los bordes a otros clips y al cabezal (S)", checkable=True)

        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.btn_select)
        group.addButton(self.btn_razor)
        self._tool_buttons = {"select": self.btn_select, "razor": self.btn_razor, "track_forward": self.btn_forward,
                              "ripple": self.btn_ripple, "rolling": self.btn_rolling, "rate": self.btn_rate,
                              "slip": self.btn_slip, "slide": self.btn_slide, "hand": self.btn_hand, "zoom": self.btn_zoom}
        for name, b in self._tool_buttons.items():
            group.addButton(b)
            b.clicked.connect(lambda checked=False, n=name: controller.set_tool(n))
        self._tool_buttons.get(controller.tool, self.btn_select).setChecked(True)
        self.btn_snap.setChecked(controller.snap_enabled)

        self.btn_text.clicked.connect(lambda checked=False: on_text())
        self.btn_snap.clicked.connect(lambda checked=False: self._on_snap(self.btn_snap.isChecked()))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 8)
        layout.setSpacing(4)
        for b in (self.btn_select, self.btn_forward, self.btn_ripple, self.btn_rolling, self.btn_rate, self.btn_razor, self.btn_slip, self.btn_slide, self.btn_hand,
                  self.btn_zoom, self.btn_text, self.btn_snap):
            layout.addWidget(b)
        layout.addStretch(1)

        controller.subscribe(self._on_event)

    @staticmethod
    def _tool(icon_name: str, glyph: str, tip: str, checkable: bool) -> QToolButton:
        b = QToolButton()
        b.setObjectName("Tool")
        apply_icon(b, icon_name, glyph, 20)
        b.setToolTip(tip)
        b.setCheckable(checkable)
        return b

    def _on_event(self, event: str) -> None:
        if event == "tool":
            self._tool_buttons.get(self.c.tool, self.btn_select).setChecked(True)

    def sync_snap(self, on: bool) -> None:
        """Refleja el estado del imán cuando cambia por teclado o desde otro lugar."""
        self.btn_snap.setChecked(bool(on))
