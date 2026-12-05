"""Íconos de Qt a partir de los SVG de `icon_data` (planos, del mismo color que el tema). Si QtSvg faltara, los botones
siguen funcionando con su texto de respaldo."""
from __future__ import annotations

import weakref
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap

from .icon_data import ICONS, svg_for
from .studio_state import THEMES

try:                                                    # QtSvg viene con PySide6, pero no se asume
    from PySide6.QtSvg import QSvgRenderer
except Exception:                                       # noqa: BLE001
    QSvgRenderer = None                                 # type: ignore[assignment,misc]

NORMAL = "#c4c4ca"
HOVER = "#f5c400"          # amarillo del tema al pasar el ratón
CHECKED = "#0b0b0c"        # sobre fondo amarillo
DISABLED = "#5a5a60"

_renderers: Dict[Tuple[str, str], "QSvgRenderer"] = {}
_icons: Dict[Tuple[str, int], QIcon] = {}
_users: List[tuple] = []                      # (referencia débil al botón, nombre, texto de respaldo, tamaño)


def set_theme_colors(hover: str, checked: str) -> None:
    """El color al pasar el ratón y el del botón marcado siguen el acento del tema. Refresca los botones ya creados."""
    global HOVER, CHECKED
    HOVER, CHECKED = hover, checked
    _icons.clear()
    alive = []
    for ref, name, fallback, size in _users:
        button = ref()
        if button is None:
            continue
        try:
            _set(button, name, fallback, size)
            alive.append((ref, name, fallback, size))
        except RuntimeError:                  # el botón ya se destruyó en Qt
            pass
    _users[:] = alive


def available() -> bool:
    return QSvgRenderer is not None


def _renderer(name: str, color: str):
    key = (name, color)
    r = _renderers.get(key)
    if r is None:
        r = QSvgRenderer(QByteArray(svg_for(name, color).encode("utf-8")))
        _renderers[key] = r
    return r


def pixmap(name: str, color: str, size: int, ratio: float = 2.0) -> QPixmap:
    px = QPixmap(int(size * ratio), int(size * ratio))
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(ratio)
    if available() and name in ICONS:
        p = QPainter(px)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        _renderer(name, color).render(p, QRectF(0, 0, size, size))
        p.end()
    return px


def icon(name: str, size: int = 18) -> QIcon:
    """Ícono con los estados del tema: normal, al pasar el ratón (amarillo), marcado (oscuro sobre amarillo), deshabilitado."""
    key = (name, size)
    cached = _icons.get(key)
    if cached is not None:
        return cached
    ic = QIcon()
    if available() and name in ICONS:
        ic.addPixmap(pixmap(name, NORMAL, size), QIcon.Mode.Normal, QIcon.State.Off)
        ic.addPixmap(pixmap(name, HOVER, size), QIcon.Mode.Active, QIcon.State.Off)
        ic.addPixmap(pixmap(name, CHECKED, size), QIcon.Mode.Normal, QIcon.State.On)
        ic.addPixmap(pixmap(name, CHECKED, size), QIcon.Mode.Active, QIcon.State.On)
        ic.addPixmap(pixmap(name, DISABLED, size), QIcon.Mode.Disabled, QIcon.State.Off)
    _icons[key] = ic
    return ic


def apply_icon(button, name: str, fallback_text: str = "", size: int = 18) -> None:
    """Pone el ícono al botón; si no se pudo dibujar, deja el texto de respaldo."""
    _users[:] = [u for u in _users if u[0]() is not button]            # un botón cambia de ícono (play ↔ pausa)
    try:
        _users.append((weakref.ref(button), name, fallback_text, size))
    except TypeError:
        pass
    _set(button, name, fallback_text, size)


def _set(button, name: str, fallback_text: str, size: int) -> None:
    ic = icon(name, size)
    if ic.isNull():
        button.setText(fallback_text)
        return
    button.setText("")
    button.setIcon(ic)
    from PySide6.QtCore import QSize
    button.setIconSize(QSize(size, size))


def paint_icon(painter: QPainter, name: str, rect: QRectF, color: str) -> bool:
    """Dibuja un ícono dentro de `rect` (para el lienzo de la línea de tiempo). False si no hay QtSvg."""
    if not available() or name not in ICONS:
        return False
    _renderer(name, color).render(painter, rect)
    return True
