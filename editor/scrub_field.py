"""
ScrubField: campo numérico arrastrable (Qt). Reemplaza al par
deslizador + caja con flechas.

- Arrastrar a izquierda/derecha cambia el valor en vivo (Mayús ×10, Ctrl ×0.1).
- Doble clic (o Enter con el foco) para escribirlo; acepta «75 %», «640,5» y cambios relativos «+=10», «*2».
- Flechas arriba/abajo: un paso. Rueda del ratón con el foco puesto: un paso.
- La cápsula se llena (morado → rojo) según dónde está el valor dentro del rango cómodo.

Señales (las mismas ideas que QDoubleSpinBox, más las del arrastre):
  valueChanged(float)  cambio puntual terminado (escrito, flechas, rueda, o el final de un arrastre)
  pressed()            empieza un arrastre
  live(float)          el valor cambia mientras se arrastra
  released()           termina el arrastre
"""
from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLineEdit, QSizePolicy, QWidget

from . import scrub_logic as sl

_COLORS: Dict[str, str] = dict(accent="#9b6bff", accent2="#e8233f", text="#e7e4ef", muted="#8f89a0", field="#0e0d14",
                               border="#24212e", border2="#332f40", btn_hover="#262233")


def set_colors(palette: Dict[str, str]) -> None:
    """Colores del tema activo (los toma `theme.palette`)."""
    for key in _COLORS:
        if key in palette:
            _COLORS[key] = palette[key]


class ScrubField(QWidget):
    valueChanged = Signal(float)
    pressed = Signal()
    live = Signal(float)
    released = Signal()

    def __init__(self, parent=None, decimals: int = 1, minimum: float = 0.0, maximum: float = 100.0, step: float = 1.0):
        super().__init__(parent)
        self._value = 0.0
        self._lo, self._hi = minimum, maximum
        self._soft: Optional[tuple] = None
        self._decimals = decimals
        self._step = step
        self._prefix = ""
        self._suffix = ""
        self._default: Optional[float] = None
        self._press: Optional[QPointF] = None
        self._start = 0.0
        self._dragging = False
        self._editor: Optional[QLineEdit] = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor))
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip("Arrastra para cambiar (Mayús: rápido · Ctrl: fino). Doble clic para escribir.")

    # ---- la misma interfaz que QDoubleSpinBox (lo que usan los paneles) -------------------------------------

    def value(self):
        """El valor (entero si el campo no tiene decimales, como QSpinBox)."""
        return int(round(self._value)) if self._decimals <= 0 else self._value

    def setValue(self, value: float) -> None:
        """Cambia el valor mostrado. Emite valueChanged si cambió (salvo con blockSignals, como en Qt)."""
        v = sl.quantize(sl.clamp(float(value), self._lo, self._hi), self._decimals)
        if v == self._value:
            return
        self._value = v
        self.update()
        self.valueChanged.emit(v)

    def setRange(self, lo: float, hi: float) -> None:
        self._lo, self._hi = float(lo), float(hi)
        self._value = sl.clamp(self._value, self._lo, self._hi)
        self.update()

    def minimum(self) -> float:
        return self._lo

    def maximum(self) -> float:
        return self._hi

    def setSoftRange(self, lo: float, hi: float) -> None:
        """Rango cómodo para la barrita (el campo admite más)."""
        self._soft = (float(lo), float(hi))
        self.update()

    def setDecimals(self, decimals: int) -> None:
        self._decimals = int(decimals)
        self.update()

    def decimals(self) -> int:
        return self._decimals

    def setSingleStep(self, step: float) -> None:
        self._step = float(step) if step else 1.0

    def setSuffix(self, suffix: str) -> None:
        self._suffix = suffix or ""
        self.update()

    def setPrefix(self, prefix: str) -> None:
        self._prefix = prefix or ""
        self.update()

    def setDefault(self, value: Optional[float]) -> None:
        self._default = value

    # compatibilidad con el código que configuraba QDoubleSpinBox
    def setKeyboardTracking(self, _on: bool) -> None:
        pass

    def setAccelerated(self, _on: bool) -> None:
        pass

    def text(self) -> str:
        return sl.format_value(self._value, self._decimals, self._prefix, self._suffix)

    # ---- dibujo ----------------------------------------------------------------------------------------

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        sample = sl.format_value(max(abs(self._lo), abs(self._hi)), self._decimals, self._prefix, self._suffix)
        return QSize(fm.horizontalAdvance(sample) + 40, fm.height() + 12)

    def minimumSizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        return QSize(56, fm.height() + 12)

    def paintEvent(self, event) -> None:
        """Cápsula redondeada que se llena (morado → rojo) según el valor dentro del rango cómodo;
        el nombre (X, Y…) a la izquierda en suave, el número centrado y flechas ‹ › al pasar el ratón."""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(7.0, r.height() / 2)
        hover = (self.underMouse() or self._dragging) and self.isEnabled()
        focus = self.hasFocus()
        path = QPainterPath()
        path.addRoundedRect(r, radius, radius)
        p.fillPath(path, QColor(_COLORS["btn_hover"] if hover else _COLORS["field"]))

        lo, hi = self._soft if self._soft else (self._lo, self._hi)
        frac = sl.fill_fraction(self._value, lo, hi)
        bip, zero = sl.bipolar(lo, hi)
        a, b = (min(zero, frac), max(zero, frac)) if bip else (0.0, frac)
        if b - a > 0.001 and self.isEnabled():
            fill = QRectF(r.left() + a * r.width(), r.top(), (b - a) * r.width(), r.height())
            grad = QLinearGradient(r.topLeft(), r.topRight())
            c1, c2 = QColor(_COLORS["accent"]), QColor(_COLORS["accent2"])
            alpha = 95 if (hover or focus) else 62
            c1.setAlpha(alpha)
            c2.setAlpha(alpha)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(1.0, c2)
            p.save()
            p.setClipPath(path)
            p.fillRect(fill, grad)
            if bip:                                        # la marca del cero en los rangos con signo
                x0 = r.left() + zero * r.width()
                p.fillRect(QRectF(x0 - 0.5, r.top() + 4, 1, r.height() - 8), QColor(255, 255, 255, 60))
            p.restore()

        border = QColor(_COLORS["accent"] if (focus or self._dragging) else _COLORS["border2"] if hover else _COLORS["border"])
        p.setPen(QPen(border, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        text_rect = r.adjusted(14 if hover else 9, 0, -(14 if hover else 9), 0)
        muted = QColor(_COLORS["muted"])
        if not self.isEnabled():
            muted.setAlpha(120)
        number = sl.format_value(self._value, self._decimals)
        fm = QFontMetrics(self.font())
        suffix = self._suffix
        if suffix and fm.horizontalAdvance(number + suffix) > text_rect.width():
            suffix = ""                                    # estrecho: primero se quita la unidad…
        total = fm.horizontalAdvance(number) + (fm.horizontalAdvance(suffix) if suffix else 0)
        prefix = self._prefix.strip()
        if prefix and fm.horizontalAdvance(prefix) + 8 + total > text_rect.width():
            prefix = ""                                    # …y luego el nombre (sigue en la descripción emergente)
        x = text_rect.center().x() - total / 2
        if prefix:                                         # con nombre a la izquierda, el número va a la derecha
            p.setPen(muted)
            p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, prefix)
            x = text_rect.right() - total
        value_color = QColor("#ffffff" if (hover or focus) else _COLORS["text"])
        if not self.isEnabled():
            value_color = muted
        p.setPen(value_color)
        p.drawText(QRectF(x, r.top(), total + 2, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, number)
        if suffix:
            p.setPen(muted)
            p.drawText(QRectF(x + fm.horizontalAdvance(number), r.top(), fm.horizontalAdvance(suffix) + 2, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, suffix)
        if hover and not self._dragging:                   # flechas: se puede arrastrar a los dos lados
            p.setPen(muted)
            p.drawText(r.adjusted(4, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "‹")
            p.drawText(r.adjusted(0, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "›")
        p.end()

    def enterEvent(self, event) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.update()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self.update()
        super().focusOutEvent(event)

    # ---- arrastre --------------------------------------------------------------------------------------

    @staticmethod
    def _mods(event):
        m = event.modifiers()
        return bool(m & Qt.KeyboardModifier.ShiftModifier), bool(m & Qt.KeyboardModifier.ControlModifier)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._press = e.position()
            self._start = self._value
            self._dragging = False
            self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._press is None or not (e.buttons() & Qt.MouseButton.LeftButton):
            return
        dx = e.position().x() - self._press.x()
        if not self._dragging:
            if abs(dx) < sl.DRAG_THRESHOLD:
                return
            self._dragging = True
            self.pressed.emit()
        shift, ctrl = self._mods(e)
        v = sl.drag_value(self._start, dx, self._step, self._lo, self._hi, self._decimals, shift, ctrl)
        if v != self._value:
            self._value = v
            self.update()
            self.live.emit(v)

    def mouseReleaseEvent(self, e) -> None:
        was = self._dragging
        self._press = None
        self._dragging = False
        self.update()
        if was:                                        # primero el valor final y luego el fin del arrastre
            if self._value != self._start:
                self.valueChanged.emit(self._value)
            self.released.emit()

    def mouseDoubleClickEvent(self, e) -> None:
        self.edit()

    def wheelEvent(self, e) -> None:
        if not self.hasFocus():                       # sin foco, la rueda desplaza el panel
            e.ignore()
            return
        shift, ctrl = self._mods(e)
        direction = 1 if e.angleDelta().y() > 0 else -1
        self.setValue(sl.step_value(self._value, direction, self._step, self._lo, self._hi, self._decimals, shift, ctrl))
        e.accept()

    def keyPressEvent(self, e) -> None:
        shift, ctrl = self._mods(e)
        if e.key() in (Qt.Key.Key_Up, Qt.Key.Key_Right):
            self.setValue(sl.step_value(self._value, 1, self._step, self._lo, self._hi, self._decimals, shift, ctrl))
        elif e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Left):
            self.setValue(sl.step_value(self._value, -1, self._step, self._lo, self._hi, self._decimals, shift, ctrl))
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2):
            self.edit()
        elif e.text() and (e.text()[0].isdigit() or e.text() in "-+.,*/"):
            self.edit(e.text())
        else:
            super().keyPressEvent(e)

    # ---- escribir el valor -------------------------------------------------------------------------------

    def edit(self, initial: Optional[str] = None) -> None:
        if self._editor is not None or not self.isEnabled():
            return
        ed = QLineEdit(self)
        ed.setFrame(False)
        ed.setGeometry(self.rect().adjusted(1, 1, -1, -1))
        ed.setText(initial if initial is not None else sl.format_value(self._value, self._decimals))
        ed.setStyleSheet(f"background: {_COLORS['field']}; color: {_COLORS['text']}; border: 1px solid {_COLORS['accent']};"
                         " border-radius: 7px; padding: 0 8px;")
        if initial is None:
            ed.selectAll()
        ed.returnPressed.connect(self._finish_edit)
        ed.editingFinished.connect(self._finish_edit)
        ed.installEventFilter(self)
        self._editor = ed
        ed.show()
        ed.setFocus(Qt.FocusReason.OtherFocusReason)

    def eventFilter(self, obj, event) -> bool:
        from PySide6.QtCore import QEvent
        if obj is self._editor and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self._close_editor()
            return True
        return super().eventFilter(obj, event)

    def _finish_edit(self) -> None:
        ed = self._editor
        if ed is None:
            return
        value = sl.apply_typed(self._value, ed.text(), self._lo, self._hi, self._decimals)
        self._close_editor()
        if value is not None:
            self.setValue(value)

    def _close_editor(self) -> None:
        ed, self._editor = self._editor, None
        if ed is not None:
            ed.removeEventFilter(self)
            ed.hide()
            ed.deleteLater()
            self.setFocus(Qt.FocusReason.OtherFocusReason)
            self.update()
