"""
Controles de parámetros de efectos (Qt): valor arrastrable, lista, casilla, color, rueda de color y curvas.

Todos hablan con quien los usa por las mismas señales:
  pressed()        empezó un arrastre (deslizador, rueda o curva)
  live(valor)      el valor cambia mientras se arrastra (el video cambia en vivo)
  released()       terminó el arrastre (un solo paso de deshacer)
  committed(valor) cambio puntual (campo numérico, lista, casilla, color)
  reset()          el usuario pidió volver al valor por defecto
"""
from __future__ import annotations

from typing import Any, List, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QPainter, QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QHBoxLayout, QLabel, QPushButton, QToolButton,
                               QWidget)

from pyedit import catcolor
from pyedit.effects import Param

from . import fx_logic as fl
from .icons import apply_icon
from .scrub_field import ScrubField

ACCENT = "#9b6bff"


def set_accent(color: str) -> None:
    global ACCENT
    ACCENT = color


class ParamWidget(QWidget):
    pressed = Signal()
    live = Signal(object)
    released = Signal()
    committed = Signal(object)
    reset = Signal()

    def __init__(self, param: Param, parent=None):
        super().__init__(parent)
        self.param = param

    def set_value(self, value: Any) -> None:            # lo implementa cada tipo; no emite señales
        raise NotImplementedError

    def _reset_button(self) -> QToolButton:
        b = QToolButton()
        b.setObjectName("Tool")
        b.setToolTip("Restablecer este valor")
        apply_icon(b, "reset", "↺", 14)
        b.clicked.connect(lambda checked=False: self.reset.emit())
        return b


class SliderParam(ParamWidget):
    """Nombre + valor arrastrable (ScrubField) + restablecer, en una sola fila compacta.

    Arrastrar el número cambia el video en vivo (pressed → live… → released = un paso de deshacer);
    escribirlo, las flechas o la rueda lo cambian de una vez (committed). El botón ↺ solo aparece si el valor
    no es el de fábrica."""

    def __init__(self, param: Param, parent=None):
        super().__init__(param, parent)
        p = param
        self.label = QLabel(p.label)
        self.label.setFixedWidth(124)           # misma columna para todas: las cajas quedan alineadas
        self.label.setWordWrap(True)            # un nombre largo pasa a dos líneas en vez de empujar la caja
        self.label.setToolTip(p.label)
        self.field = ScrubField(decimals=0 if p.kind == "int" else fl.decimals(p))
        self.field.setRange(p.lo, p.hi)
        self.field.setSingleStep(max(1, int(p.step)) if p.kind == "int" else p.step)
        self.field.setSuffix(p.unit)
        self.field.setValue(p.default if isinstance(p.default, (int, float)) else p.lo)
        self.spin = self.field                              # nombre de antes (lo usa Sonido esencial)
        self._dragging = False
        self.field.pressed.connect(self._drag_start)
        self.field.live.connect(self.live.emit)
        self.field.released.connect(self._drag_end)
        self.field.valueChanged.connect(self._typed)
        self.btn_reset = self._reset_button()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        lay.setSpacing(6)
        lay.addWidget(self.label)
        lay.addWidget(self.field, 1)
        lay.addWidget(self.btn_reset)
        self._silent = False
        self._sync_reset()

    def _drag_start(self) -> None:
        self._dragging = True
        self.pressed.emit()

    def _drag_end(self) -> None:
        self._dragging = False
        self._sync_reset()
        self.released.emit()

    def _typed(self, v: float) -> None:
        self._sync_reset()
        if self._silent or self._dragging:                 # el final de un arrastre ya lo cuenta released()
            return
        self.committed.emit(int(v) if self.param.kind == "int" else float(v))

    def _sync_reset(self) -> None:
        d = self.param.default
        at_default = isinstance(d, (int, float)) and abs(self.field.value() - float(d)) < 1e-9
        sp = self.btn_reset.sizePolicy()
        sp.setRetainSizeWhenHidden(True)                   # que la fila no baile al aparecer el botón
        self.btn_reset.setSizePolicy(sp)
        self.btn_reset.setVisible(not at_default)

    def set_value(self, value: Any) -> None:
        if self._dragging:
            return
        self._silent = True
        try:
            self.field.setValue(value)
        finally:
            self._silent = False
        self._sync_reset()


class ChoiceParam(ParamWidget):
    def __init__(self, param: Param, parent=None):
        super().__init__(param, parent)
        self.combo = QComboBox()
        for value, label in param.choices:
            self.combo.addItem(label, value)
        self.combo.currentIndexChanged.connect(lambda _i: self._silent or self.committed.emit(self.combo.currentData()))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        lbl = QLabel(param.label)
        lbl.setMinimumWidth(110)
        lay.addWidget(lbl)
        lay.addWidget(self.combo, 1)
        lay.addWidget(self._reset_button())
        self._silent = False

    def set_value(self, value: Any) -> None:
        self._silent = True
        i = self.combo.findData(value)
        if i >= 0:
            self.combo.setCurrentIndex(i)
        self._silent = False


class BoolParam(ParamWidget):
    def __init__(self, param: Param, parent=None):
        super().__init__(param, parent)
        self.check = QCheckBox(param.label)
        self.check.toggled.connect(lambda on: self._silent or self.committed.emit(bool(on)))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        lay.addWidget(self.check, 1)
        self._silent = False

    def set_value(self, value: Any) -> None:
        self._silent = True
        self.check.setChecked(bool(value))
        self._silent = False


class ColorParam(ParamWidget):
    """Color con muestra, selector de color y (opcional) gotero para tomarlo del monitor."""
    eyedropper = Signal()

    def __init__(self, param: Param, with_eyedropper: bool = False, parent=None):
        super().__init__(param, parent)
        self.value = param.default
        self.swatch = QPushButton("")
        self.swatch.setFixedSize(54, 22)
        self.swatch.setToolTip("Elegir color")
        self.swatch.clicked.connect(self._pick)
        self.hex = QLabel(self.value)
        self.hex.setObjectName("Hint")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        lbl = QLabel(param.label)
        lbl.setMinimumWidth(110)
        lay.addWidget(lbl)
        lay.addWidget(self.swatch)
        lay.addWidget(self.hex, 1)
        if with_eyedropper:
            drop = QToolButton()
            drop.setObjectName("Tool")
            drop.setToolTip("Gotero: toma el color del monitor de programa")
            apply_icon(drop, "eyedropper", "✎", 16)
            drop.clicked.connect(lambda checked=False: self.eyedropper.emit())
            lay.addWidget(drop)
        lay.addWidget(self._reset_button())
        self.set_value(self.value)

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.value), self, self.param.label)
        if c.isValid():
            self.set_value(c.name())
            self.committed.emit(c.name())

    def set_value(self, value: Any) -> None:
        self.value = str(value)
        self.swatch.setStyleSheet(f"background-color: {self.value}; border: 1px solid #555; border-radius: 3px;")
        self.hex.setText(f"{self.value}  ·  {fl.hue_name(self.value)}")


class WheelParam(ParamWidget):
    """Rueda de color: arrastra el punto para elegir tono (ángulo) y cantidad (distancia al centro)."""

    SIZE = 124

    def __init__(self, param: Param, parent=None):
        super().__init__(param, parent)
        self.value = [0.0, 0.0]
        self.setFixedSize(self.SIZE + 8, self.SIZE + 34)
        self._drag = False
        self.setToolTip("Arrastra para elegir el color. Doble clic: restablecer.")

    def set_value(self, value: Any) -> None:
        self.value = [float(value[0]), float(value[1])]
        self.update()

    def _rect(self) -> QRectF:
        return QRectF(4, 20, self.SIZE, self.SIZE)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor("#d0d0d6"))
        p.drawText(QRectF(0, 0, self.width(), 18), Qt.AlignmentFlag.AlignCenter, self.param.label.replace("Color de ", "").capitalize())
        r = self._rect()
        grad = QConicalGradient(r.center(), 0)
        for i in range(0, 361, 30):
            grad.setColorAt(i / 360.0, QColor.fromHsv(i % 360, 255, 235))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawEllipse(r)
        fade = QRadialGradient(r.center(), r.width() / 2)
        fade.setColorAt(0.0, QColor(128, 128, 128, 255))
        fade.setColorAt(1.0, QColor(128, 128, 128, 0))
        p.setBrush(QBrush(fade))
        p.drawEllipse(r)
        p.setPen(QPen(QColor(255, 255, 255, 70), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(r)
        x, y = catcolor.wheel_to_xy(self.value)
        c = r.center()
        pt = QPointF(c.x() + x * r.width() / 2, c.y() + y * r.height() / 2)
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawEllipse(pt, 5, 5)
        p.end()

    def _update_from(self, pos) -> None:
        r = self._rect()
        c = r.center()
        x = (pos.x() - c.x()) / (r.width() / 2)
        y = (pos.y() - c.y()) / (r.height() / 2)
        self.value = catcolor.wheel_from_xy(x, y)
        self.update()
        self.live.emit(list(self.value))

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = True
            self.pressed.emit()
            self._update_from(e.position())

    def mouseMoveEvent(self, e) -> None:
        if self._drag:
            self._update_from(e.position())

    def mouseReleaseEvent(self, e) -> None:
        if self._drag:
            self._drag = False
            self.released.emit()

    def mouseDoubleClickEvent(self, e) -> None:
        self.reset.emit()


class CurveParam(ParamWidget):
    """Editor de curvas: clic = punto nuevo, arrastrar = mover, doble clic o botón derecho en un punto = quitarlo."""

    SIZE = 200

    def __init__(self, param: Optional[Param] = None, parent=None):
        super().__init__(param or Param("curve", "Curva", [[0, 0], [1, 1]]), parent)
        self.points: List[List[float]] = [[0.0, 0.0], [1.0, 1.0]]
        self.color = QColor("#e8e8ec")
        self.setFixedSize(self.SIZE + 12, self.SIZE + 12)
        self._drag: Optional[int] = None

    def set_curve(self, points: List[List[float]], color: str = "#e8e8ec") -> None:
        self.points = [list(p) for p in points]
        self.color = QColor(color)
        self.update()

    set_value = None                                         # se usa set_curve

    def _r(self) -> QRectF:
        return QRectF(6, 6, self.SIZE, self.SIZE)

    def _to_px(self, x: float, y: float) -> QPointF:
        r = self._r()
        return QPointF(r.left() + x * r.width(), r.bottom() - y * r.height())

    def _from_px(self, pos) -> tuple:
        r = self._r()
        return (pos.x() - r.left()) / r.width(), (r.bottom() - pos.y()) / r.height()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._r()
        p.fillRect(r, QColor("#141416"))
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        for i in range(1, 4):
            p.drawLine(QPointF(r.left() + i * r.width() / 4, r.top()), QPointF(r.left() + i * r.width() / 4, r.bottom()))
            p.drawLine(QPointF(r.left(), r.top() + i * r.height() / 4), QPointF(r.right(), r.top() + i * r.height() / 4))
        p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.PenStyle.DashLine))
        p.drawLine(self._to_px(0, 0), self._to_px(1, 1))
        path = QPainterPath(self._to_px(*self.points[0]))
        n = len(self.points)
        for i in range(n - 1):                                  # Catmull-Rom → Bézier: se parece al suavizado de FFmpeg
            p0 = self.points[max(i - 1, 0)]
            p1, p2 = self.points[i], self.points[i + 1]
            p3 = self.points[min(i + 2, n - 1)]
            c1 = self._to_px(p1[0] + (p2[0] - p0[0]) / 6, min(max(p1[1] + (p2[1] - p0[1]) / 6, 0), 1))
            c2 = self._to_px(p2[0] - (p3[0] - p1[0]) / 6, min(max(p2[1] - (p3[1] - p1[1]) / 6, 0), 1))
            path.cubicTo(c1, c2, self._to_px(*p2))
        p.setPen(QPen(self.color, 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.setBrush(self.color)
        p.setPen(QPen(QColor("#000000"), 1))
        for x, y in self.points:
            p.drawEllipse(self._to_px(x, y), 4.5, 4.5)
        p.setPen(QPen(QColor(255, 255, 255, 80), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r)
        p.end()

    def _emit_live(self) -> None:
        self.update()
        self.live.emit([list(pt) for pt in self.points])

    def mousePressEvent(self, e) -> None:
        x, y = self._from_px(e.position())
        i = fl.curve_hit(self.points, x, y)
        if e.button() == Qt.MouseButton.RightButton:
            if i is not None and 0 < i < len(self.points) - 1:
                self.points = fl.curve_remove(self.points, i)
                self.update()
                self.committed.emit([list(pt) for pt in self.points])
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self.pressed.emit()
        if i is None:
            self.points, i = fl.curve_add(self.points, x, y)
        self._drag = i
        if i is not None:
            self._emit_live()

    def mouseMoveEvent(self, e) -> None:
        if self._drag is None:
            return
        x, y = self._from_px(e.position())
        self.points = fl.curve_move(self.points, self._drag, x, y)
        self._emit_live()

    def mouseReleaseEvent(self, e) -> None:
        if self._drag is not None or e.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.released.emit()

    def mouseDoubleClickEvent(self, e) -> None:
        x, y = self._from_px(e.position())
        i = fl.curve_hit(self.points, x, y)
        if i is not None and 0 < i < len(self.points) - 1:
            self.points = fl.curve_remove(self.points, i)
            self.update()
            self.committed.emit([list(pt) for pt in self.points])


def make_param_widget(param: Param, with_eyedropper: bool = False) -> Optional[ParamWidget]:
    if param.kind in ("float", "int"):
        return SliderParam(param)
    if param.kind == "choice":
        return ChoiceParam(param)
    if param.kind == "bool":
        return BoolParam(param)
    if param.kind == "color":
        return ColorParam(param, with_eyedropper)
    if param.kind == "wheel":
        return WheelParam(param)
    return None                                              # las curvas las gestiona el módulo de color
