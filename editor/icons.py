"""Íconos de Qt a partir de los SVG de `icon_data` (planos, del mismo color que el tema). Si QtSvg faltara, los botones
siguen funcionando con su texto de respaldo."""
from __future__ import annotations

import weakref
from typing import Dict, List, Tuple

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap

from .icon_data import ICONS, svg_for

try:                                                    # QtSvg viene con PySide6, pero no se asume
    from PySide6.QtSvg import QSvgRenderer
except Exception:                                       # noqa: BLE001
    QSvgRenderer = None                                 # type: ignore[assignment,misc]

NORMAL = "#c4c4ca"
HOVER = "#a884ff"          # acento del tema al pasar el ratón
CHECKED = "#ffffff"        # sobre el fondo del acento
DISABLED = "#5a5a60"
LIGHT_BUTTONS: tuple = ()   # botones con fondo de color cuyo ícono va en blanco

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


def icon(name: str, size: int = 18, light: bool = False) -> QIcon:
    """Ícono con los estados del tema: normal, al pasar el ratón (morado claro), marcado (blanco sobre el acento), deshabilitado.
    light=True: siempre blanco (para botones con fondo de color, como Reproducir)."""
    key = (name, size, light)
    cached = _icons.get(key)
    if cached is not None:
        return cached
    ic = QIcon()
    if available() and name in ICONS:
        ic.addPixmap(pixmap(name, "#ffffff" if light else NORMAL, size), QIcon.Mode.Normal, QIcon.State.Off)
        ic.addPixmap(pixmap(name, "#ffffff" if light else HOVER, size), QIcon.Mode.Active, QIcon.State.Off)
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
    ic = icon(name, size, light=button.objectName() in LIGHT_BUTTONS)
    if ic.isNull():
        button.setText(fallback_text)
        return
    if not button.property("icon_with_text"):          # los botones con ícono y nombre conservan el nombre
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


_tool_cursors: dict = {}


def tool_cursor(name: str, hot: tuple, mirror: bool = False, size: int = 28):
    """Cursor con la forma del ícono de la herramienta (cuchilla, lupa…): blanco con un borde oscuro, para verse sobre
    cualquier clip. `hot` es el punto activo en la rejilla de 24 del ícono (ya volteado si `mirror`)."""
    from PySide6.QtGui import QCursor, QTransform
    key = (name, hot, mirror, size)
    cur = _tool_cursors.get(key)
    if cur is not None:
        return cur
    ratio = 2.0
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(ratio)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if mirror:
        p.setTransform(QTransform(-1, 0, 0, 1, size, 0))
    pad = 2.0
    inner = size - 2 * pad
    if available() and name in ICONS:
        dark = _renderer(name, "#141418")
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
            dark.render(p, QRectF(pad + dx * 0.9, pad + dy * 0.9, inner, inner))
        _renderer(name, "#ffffff").render(p, QRectF(pad, pad, inner, inner))
    p.end()
    k = inner / 24.0
    cur = QCursor(pm, int(round(pad + hot[0] * k)), int(round(pad + hot[1] * k)))
    _tool_cursors[key] = cur
    return cur
