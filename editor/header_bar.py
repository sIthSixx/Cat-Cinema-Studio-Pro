"""Barra superior (Qt): marca a la izquierda, páginas (Importar · Edición · Recorte · Color) arriba al centro y, a la
derecha, el nombre del proyecto, el menú de espacios de trabajo y el botón Exportar."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QWidget)

from . import branding
from . import dock_logic as dl

PAGE_TIPS = {
    "Importar": "Importar medios y organizarlos en contenedores",
    "Edición": "Editar la secuencia: propiedades, sonido y gráficos junto al Programa",
    "Recorte": "Montaje: Origen y Programa lado a lado para elegir y recortar las tomas",
    "Color": "Cat Color con el Programa y los ámbitos de video",
}
HEIGHT = 44
LOGO_PX = 24                     # lado del gato en la barra (px lógicos)


def logo_pixmap(side: int) -> Optional[QPixmap]:
    """El gato del logo recortado a su contorno (el PNG trae mucho margen transparente), a `side` px lógicos."""
    path = branding.asset_path("logo.png")
    if not path:
        return None
    image = QImage(path)
    if image.isNull():
        return None
    if image.hasAlphaChannel():
        w, h = image.width(), image.height()
        xs, ys = [], []
        for y in range(0, h, 4):                         # muestreo cada 4 px: sobra para encontrar el contorno
            for x in range(0, w, 4):
                if image.pixelColor(x, y).alpha() > 24:
                    xs.append(x)
                    ys.append(y)
        if xs:
            x0, y0 = max(0, min(xs) - 4), max(0, min(ys) - 4)
            x1, y1 = min(w, max(xs) + 5), min(h, max(ys) + 5)
            image = image.copy(x0, y0, x1 - x0, y1 - y0)
    dpr = 3.0                                            # nítido también en pantallas con escala alta
    px = int(side * dpr)
    pix = QPixmap.fromImage(image.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))
    pix.setDevicePixelRatio(dpr)
    return pix


def _row(parent: QWidget, spacing: int = 2) -> QHBoxLayout:
    lay = QHBoxLayout(parent)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    return lay


class AppHeader(QWidget):
    page_selected = Signal(str)
    export_clicked = Signal()
    update_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AppHeader")
        self.setFixedHeight(HEIGHT)

        self.left = QWidget(self)
        lay = _row(self.left, 6)
        pix = logo_pixmap(LOGO_PX)
        if pix is not None:
            self.mark = QLabel()
            self.mark.setObjectName("BrandMark")
            self.mark.setPixmap(pix)
            lay.addSpacing(4)
            lay.addWidget(self.mark)
        self.brand = QLabel("Cat Cinema Studio <span style='color:#a884ff'>Pro</span>")
        self.brand.setObjectName("Brand")
        lay.addWidget(self.brand)

        self.center = QWidget(self)
        lay = _row(self.center, 2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for name in dl.PAGES:
            b = QPushButton(name)
            b.setObjectName("Workspace")
            b.setCheckable(True)
            b.setToolTip(PAGE_TIPS[name])
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda checked=False, n=name: self.page_selected.emit(n))
            self.group.addButton(b)
            self.buttons[name] = b
            lay.addWidget(b)

        self.right = QWidget(self)
        lay = _row(self.right, 8)
        self.lbl_project = QLabel("")
        self.lbl_project.setObjectName("Hint")
        lay.addWidget(self.lbl_project)
        self.btn_workspaces = QToolButton()
        self.btn_workspaces.setObjectName("WorkspaceMenu")
        self.btn_workspaces.setText("Espacio de trabajo ▾")
        self.btn_workspaces.setToolTip("Cambiar de espacio de trabajo o guardar el actual")
        self.btn_workspaces.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.btn_workspaces)
        self.btn_workspaces.setMenu(self.menu)
        self.btn_update = QPushButton("")                  # aviso de versión nueva: solo se ve cuando hay una
        self.btn_update.setObjectName("UpdateButton")
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update.clicked.connect(lambda checked=False: self.update_clicked.emit())
        self.btn_update.hide()
        lay.addWidget(self.btn_update)
        lay.addWidget(self.btn_workspaces)
        self.btn_export = QPushButton("Exportar")
        self.btn_export.setObjectName("ExportButton")
        self.btn_export.setToolTip("Exportar la secuencia a un archivo (Ctrl+M)")
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(lambda checked=False: self.export_clicked.emit())
        from .icons import apply_icon
        self.btn_export.setProperty("icon_with_text", True)      # ícono + «Exportar»
        apply_icon(self.btn_export, "export", "Exportar", 15)            # discreto: contorno e ícono, color solo al pasar
        lay.addWidget(self.btn_export)
        self._place()

    # ---- API -----------------------------------------------------------------------------------

    def set_page(self, name: str) -> None:
        """Marca la página activa; con un espacio de trabajo que no es una página, ninguna queda marcada."""
        self.group.setExclusive(False)
        for n, b in self.buttons.items():
            b.setChecked(n == name)
        self.group.setExclusive(True)
        self.btn_workspaces.setText(("Espacio de trabajo ▾" if name in self.buttons else f"{name} ▾"))
        self._place()

    def set_workspace_label(self, name: str) -> None:
        self.btn_workspaces.setText(f"{name} ▾")
        self._place()

    def set_project_name(self, text: str) -> None:
        self.lbl_project.setText(text)
        self._place()

    def set_update(self, text: str, tip: str = "", enabled: bool = True) -> None:
        """Muestra (texto) u oculta ("") el aviso de actualización junto a Exportar."""
        self.btn_update.setText(text)
        self.btn_update.setToolTip(tip)
        self.btn_update.setEnabled(enabled)
        self.btn_update.setVisible(bool(text))
        self._place()

    def set_brand(self, html: str) -> None:
        self.brand.setText(html)
        self._place()

    # ---- posición: izquierda | centro exacto | derecha ------------------------------------------

    def _place(self) -> None:
        w, h = self.width(), HEIGHT
        for box in (self.left, self.center, self.right):
            box.adjustSize()
        lw, lh = self.left.sizeHint().width(), self.left.sizeHint().height()
        cw, ch = self.center.sizeHint().width(), self.center.sizeHint().height()
        rw, rh = self.right.sizeHint().width(), self.right.sizeHint().height()
        self.left.setGeometry(10, (h - lh) // 2, lw, lh)
        right_x = max(0, w - rw - 12)
        self.right.setGeometry(right_x, (h - rh) // 2, rw, rh)
        x = (w - cw) // 2                                   # centrado en la ventana
        x = max(10 + lw + 12, min(x, right_x - cw - 12))   # sin pisar a los lados si la ventana es estrecha
        self.center.setGeometry(max(0, x), (h - ch) // 2, cw, ch)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place()

    def sizeHint(self) -> QSize:
        return QSize(900, HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(300, HEIGHT)
