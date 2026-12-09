"""Barra vertical de herramientas, a la izquierda de la línea de tiempo."""
from __future__ import annotations

import math
from typing import Callable, Tuple

from PySide6.QtWidgets import QButtonGroup, QFrame, QToolButton

from .controller import Controller
from .icons import apply_icon


TOOLS_MARGIN, TOOLS_GAP = 6, 3
TOOL_MAX, TOOL_MIN, TOOL_FLOOR = 34, 24, 16   # lado del botón: el que cabe, hasta 34; con menos de 24 pasa a dos columnas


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
        self.btn_scratch = self._tool("scratch", "≋", "Scratching Cat: pinta sobre el sujeto en el monitor de Programa y el "
                                      "gato lo recorta y lo sigue fotograma a fotograma (G)", checkable=True)
        self.btn_text = self._tool("text", "T", "Texto: activa la herramienta y dibuja un recuadro en el monitor de "
                                   "Programa; al soltar se crea el texto y escribes ahí mismo (T)", checkable=True)
        self.btn_snap = self._tool("magnet", "∩", "Imán: pega los bordes a otros clips y al cabezal (S)", checkable=True)

        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.btn_select)
        group.addButton(self.btn_razor)
        self._tool_buttons = {"select": self.btn_select, "razor": self.btn_razor, "track_forward": self.btn_forward,
                              "ripple": self.btn_ripple, "rolling": self.btn_rolling, "rate": self.btn_rate,
                              "slip": self.btn_slip, "slide": self.btn_slide, "hand": self.btn_hand, "zoom": self.btn_zoom,
                              "scratch": self.btn_scratch, "text": self.btn_text}
        for name, b in self._tool_buttons.items():
            group.addButton(b)
            b.clicked.connect(lambda checked=False, n=name: controller.set_tool(n))
        self._tool_buttons.get(controller.tool, self.btn_select).setChecked(True)
        self.btn_snap.setChecked(controller.snap_enabled)

        self.btn_snap.clicked.connect(lambda checked=False: self._on_snap(self.btn_snap.isChecked()))

        # Sin QLayout: los botones se colocan a mano (_place) para que quepan siempre. Si la franja es baja pasan a dos
        # columnas y, si hace falta, encogen; nunca se cortan ni se pisan.
        self.order = [self.btn_select, self.btn_forward, self.btn_ripple, self.btn_rolling, self.btn_rate,
                      self.btn_razor, self.btn_slip, self.btn_slide, self.btn_hand, self.btn_zoom, self.btn_scratch,
                      self.btn_text, self.btn_snap]
        for b in self.order:
            b.setParent(self)
        self._icon_px = 0
        self._place()

        controller.subscribe(self._on_event)

    @staticmethod
    def grid(count: int, width: int, height: int) -> Tuple[int, int, int]:
        """(columnas, lado del botón, separación) para que `count` botones quepan en width × height."""
        margin, gap = TOOLS_MARGIN, TOOLS_GAP
        inner_w, inner_h = max(1, width - 2 * margin), max(1, height - 2 * margin)
        for cols in (1, 2):
            rows = math.ceil(count / cols)
            side = min(TOOL_MAX, (inner_w - (cols - 1) * gap) // cols, (inner_h - (rows - 1) * gap) // rows)
            if side >= TOOL_MIN or cols == 2:
                return cols, max(TOOL_FLOOR, side), gap
        return 2, TOOL_FLOOR, gap

    def _place(self) -> None:
        cols, side, gap = self.grid(len(self.order), self.width(), self.height())
        icon = min(20, max(12, round(side * 0.62)))
        total_w = cols * side + (cols - 1) * gap
        x0 = (self.width() - total_w) // 2
        for i, b in enumerate(self.order):
            row, col = divmod(i, cols)
            b.setGeometry(x0 + col * (side + gap), TOOLS_MARGIN + row * (side + gap), side, side)
            if icon != self._icon_px:                    # el tamaño queda registrado: el cambio de tema lo respeta
                apply_icon(b, b.property("icon_name"), b.property("glyph"), icon)
        self._icon_px = icon

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place()

    @staticmethod
    def _tool(icon_name: str, glyph: str, tip: str, checkable: bool) -> QToolButton:
        b = QToolButton()
        b.setObjectName("Tool")
        b.setMinimumSize(0, 0)
        b.setProperty("icon_name", icon_name)
        b.setProperty("glyph", glyph)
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
