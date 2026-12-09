"""
Panel Proyecto (Qt).

  Proyecto   los medios importados organizados en CONTENEDORES (bins). Cada contenedor se abre en su propia pestaña
             (doble clic). Se arrastran medios a la línea de tiempo, y entre contenedores. Búsqueda y vista de lista o iconos.

La lógica (qué se muestra, rutas de contenedores, mover, borrar) vive en pyedit.project y editor.panels_logic.
"""
from __future__ import annotations

import json
import os
from typing import List, Optional

from PySide6.QtCore import QMimeData, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
                               QMenu, QPushButton, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from pyedit.media import MediaCache
from pyedit.project import is_audio_file

from . import panels_logic as pl
from .controller import Controller
from .icons import apply_icon, icon as ui_icon

PATH_ROLE = Qt.ItemDataRole.UserRole
BIN_ROLE = Qt.ItemDataRole.UserRole + 1
MIME_MEDIA = "application/x-cat-media"
MIME_BIN = "application/x-cat-bin"


class MediaList(QListWidget):
    """Lista de medios y contenedores. Arrastrable a la línea de tiempo (URLs) y entre contenedores (tipos propios)."""

    media_to_bin = Signal(list, str)          # rutas, id del contenedor destino ("" = raíz del contenedor actual)
    bin_to_bin = Signal(str, str)             # contenedor movido, destino
    files_dropped = Signal(list, str)         # archivos de fuera del programa, contenedor destino

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bin_id = ""                      # el contenedor que muestra esta lista
        self.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setIconSize(QSize(64, 36))
        self.setUniformItemSizes(True)

    CELL_MIN = 118                            # ancho mínimo de una miniatura en la cuadrícula

    def set_icon_view(self, on: bool) -> None:
        if on:
            self.setViewMode(QListView.ViewMode.IconMode)
            self.setMovement(QListView.Movement.Static)
            self.setResizeMode(QListView.ResizeMode.Adjust)
            self.setWordWrap(True)
            self._fit_grid()
        else:
            self.setViewMode(QListView.ViewMode.ListMode)
            self.setIconSize(QSize(64, 36))
            self.setGridSize(QSize())
            self.setWordWrap(False)

    def _fit_grid(self) -> None:
        """Cuadrícula que llena el ancho del panel: columnas iguales, sin hueco sobrante a la derecha."""
        if self.viewMode() != QListView.ViewMode.IconMode:
            return
        # Del ancho del propio widget (no del visor): así aparecer/desaparecer la barra de desplazamiento no cambia la
        # cuadrícula y no hay un vaivén de redimensiones. El margen evita que la última columna salte de fila.
        bar = self.style().pixelMetric(self.style().PixelMetric.PM_ScrollBarExtent)
        width = max(self.CELL_MIN, self.width() - 2 * self.frameWidth() - bar - 10)
        cols = max(1, width // self.CELL_MIN)
        cell = width // cols
        icon_w = cell - 14
        icon = QSize(icon_w, icon_w * 9 // 16)
        grid = QSize(cell, icon.height() + 2 * self.fontMetrics().height() + 12)
        if icon != self.iconSize():
            self.setIconSize(icon)
        if grid != self.gridSize():
            self.setGridSize(grid)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_grid()

    def mimeTypes(self):
        return ["text/uri-list", MIME_MEDIA, MIME_BIN]

    def mimeData(self, items) -> QMimeData:
        mime = QMimeData()
        paths = [i.data(PATH_ROLE) for i in items if i.data(PATH_ROLE)]
        bins = [i.data(BIN_ROLE) for i in items if i.data(BIN_ROLE)]
        if paths:
            mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
            mime.setData(MIME_MEDIA, json.dumps(paths).encode("utf-8"))
        if bins:
            mime.setData(MIME_BIN, json.dumps(bins).encode("utf-8"))
        return mime

    def selected_paths(self) -> List[str]:
        return [i.data(PATH_ROLE) for i in self.selectedItems() if i.data(PATH_ROLE)]

    def selected_bins(self) -> List[str]:
        return [i.data(BIN_ROLE) for i in self.selectedItems() if i.data(BIN_ROLE)]

    # ---- soltar ---------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        target = self.itemAt(event.position().toPoint())
        target_bin = target.data(BIN_ROLE) if target is not None and target.data(BIN_ROLE) else None
        dest = target_bin if target_bin else self.bin_id
        if mime.hasFormat(MIME_BIN):
            for bid in json.loads(bytes(mime.data(MIME_BIN)).decode("utf-8")):
                if bid != dest:
                    self.bin_to_bin.emit(bid, dest)
        elif mime.hasFormat(MIME_MEDIA):
            self.media_to_bin.emit(json.loads(bytes(mime.data(MIME_MEDIA)).decode("utf-8")), dest)
        elif mime.hasUrls():
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths, dest)
        event.setDropAction(Qt.DropAction.CopyAction)        # nunca «mover»: no se borra nada de la lista de origen
        event.accept()


def _button(text: str, tip: str, slot, icon_name: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("PanelAction")
    if icon_name:
        from .icons import icon as ui_icon
        b.setIcon(ui_icon(icon_name, 16))
    b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: slot())
    return b


class BinView(QWidget):
    """El contenido de UN contenedor: ruta, buscador, vista lista/iconos y la lista."""

    def __init__(self, panel: "ProjectPanel", bin_id: str = ""):
        super().__init__()
        self.panel = panel
        self.bin_id = bin_id
        self.list = MediaList()
        self.list.bin_id = bin_id
        self.list.itemDoubleClicked.connect(lambda item: panel.open_item(item))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(lambda pos: panel.context_menu(self, pos))
        self.list.media_to_bin.connect(panel.on_media_to_bin)
        self.list.bin_to_bin.connect(panel.on_bin_to_bin)
        self.list.files_dropped.connect(panel.files_dropped.emit)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar en el proyecto…")
        self.search.setMinimumWidth(60)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.btn_up = QToolButton()
        self.btn_up.setObjectName("Tool")
        apply_icon(self.btn_up, "up", "↑", 18)
        self.btn_up.setToolTip("Subir al contenedor anterior")
        self.btn_up.clicked.connect(lambda checked=False: panel.go_up(self))
        self.btn_list = self._view_button("list", "☰", "Vista de lista")
        self.btn_icons = self._view_button("grid", "▦", "Vista de iconos")
        self.btn_icons.setChecked(True)                     # miniaturas en cuadrícula: se ve qué es cada medio
        self.btn_list.clicked.connect(lambda checked=False: self._set_icon_view(False))
        self.btn_icons.clicked.connect(lambda checked=False: self._set_icon_view(True))
        self.btn_new_bin = QToolButton()
        self.btn_new_bin.setObjectName("Tool")
        apply_icon(self.btn_new_bin, "folder_plus", "＋", 18)
        self.btn_new_bin.setToolTip("Nuevo contenedor")
        self.btn_new_bin.clicked.connect(lambda checked=False: panel.new_bin(self.bin_id))
        self.crumbs = QLabel("")
        self.crumbs.setObjectName("Hint")
        self.count = QLabel("")
        self.count.setObjectName("Hint")

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.addWidget(self.btn_up)
        head.addWidget(self.search, 1)
        head.addWidget(self.btn_new_bin)
        head.addWidget(self.btn_list)
        head.addWidget(self.btn_icons)
        box = QVBoxLayout(self)
        box.setContentsMargins(4, 4, 4, 4)
        box.addWidget(self.crumbs)
        box.addLayout(head)
        self.list.setMinimumHeight(72)                      # en un panel bajito la lista sigue viéndose
        box.addWidget(self.list, 1)
        box.addWidget(self.count)
        self.actions = QWidget()                            # se esconde si el panel es muy bajo (ver resizeEvent)
        row = QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.action_buttons = [
            _button("Importar", "Importar archivos a este contenedor (Ctrl+I)", lambda: panel.import_requested.emit(self.bin_id), "import"),
            _button("A la secuencia", "Añadir los seleccionados al final de la secuencia", panel.add_selected_to_end, "plus"),
            _button("Quitar", "Quitar del proyecto (no borra el archivo)", panel.remove_selected, "trash")]
        for b in self.action_buttons:
            b.setProperty("label", b.text())
            b.setMinimumWidth(40)                           # en estrecho quedan solo los iconos (ver resizeEvent)
            row.addWidget(b)
        box.addWidget(self.actions)
        self.list.set_icon_view(True)

    def resizeEvent(self, event) -> None:
        """En un panel muy bajo, primero va la lista: los botones (también en el menú Archivo y el clic derecho) y el
        contador se esconden en vez de aplastarse unos sobre otros."""
        super().resizeEvent(event)
        h = event.size().height()
        self.actions.setVisible(h >= 230)
        self.count.setVisible(h >= 190)
        narrow = event.size().width() < self.WIDE_ACTIONS             # en una columna estrecha, solo los iconos
        for b in self.action_buttons:
            b.setText("" if narrow and not b.icon().isNull() else b.property("label"))

    WIDE_ACTIONS = 400                                     # ancho desde el que los botones llevan su nombre

    @staticmethod
    def _view_button(icon_name: str, glyph: str, tip: str) -> QToolButton:
        b = QToolButton()
        b.setObjectName("Tool")
        apply_icon(b, icon_name, glyph, 18)
        b.setToolTip(tip)
        b.setCheckable(True)
        return b

    def _set_icon_view(self, on: bool) -> None:
        self.btn_icons.setChecked(on)
        self.btn_list.setChecked(not on)
        self.list.set_icon_view(on)

    def refresh(self) -> None:
        panel = self.panel
        project = panel.c.project
        if self.bin_id and project.bin_by_id(self.bin_id) is None:
            self.bin_id = ""
            self.list.bin_id = ""
        view = pl.project_view(project, self.bin_id, self.search.text())
        self.crumbs.setText("  ›  ".join(name for _id, name in view.crumbs))
        self.crumbs.setVisible(bool(self.bin_id))           # en la raíz la ruta solo diría «Proyecto» otra vez
        self.btn_up.setEnabled(bool(self.bin_id))
        self.list.clear()
        for b in view.bins:
            item = QListWidgetItem(b["name"])
            folder = ui_icon("folder", 28)
            if folder.isNull():
                item.setText("▣  " + b["name"])
            else:
                item.setIcon(folder)
            item.setData(BIN_ROLE, b["id"])
            item.setToolTip("Contenedor — doble clic para abrirlo")
            self.list.addItem(item)
        for path in view.media:
            item = panel.make_item(path)
            self.list.addItem(item)
            panel.attach_thumb(item, path)
        self.count.setText("  " + pl.count_text(view))


class ProjectPanel(QWidget):
    open_in_source = Signal(str, object)       # ruta, milisegundos a los que saltar (o None)
    add_to_end = Signal(str)                   # ruta: añadir al final de la secuencia
    match_sequence = Signal(str)               # ruta: ajustar la secuencia a la resolución y fps de ese medio
    import_requested = Signal(str)             # id del contenedor donde importar
    files_dropped = Signal(list, str)          # archivos soltados desde fuera, contenedor destino
    selection_changed = Signal(object)         # ruta del medio seleccionado (o None) → panel Información
    status = Signal(str)

    def __init__(self, controller: Controller, cache: MediaCache, parent=None):
        super().__init__(parent)
        self.c = controller
        self.cache = cache
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabBarAutoHide(True)                   # con un solo contenedor abierto no hace falta la pestaña
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(lambda _i: self._emit_selection())
        self._views: List[BinView] = []
        self._add_view("")
        self.tabs.tabBar().setTabButton(0, self.tabs.tabBar().ButtonPosition.RightSide, None)   # «Proyecto» no se cierra
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.tabs)
        controller.subscribe(self._on_event)
        self.refresh()
        self._thumb_timer = QTimer(self)                # las miniaturas llegan desde un hilo de fondo
        self._thumb_timer.setInterval(600)
        self._thumb_timer.timeout.connect(self._poll_thumbs)
        self._thumb_timer.start()

    # ---- pestañas de contenedores ------------------------------------------------

    def _add_view(self, bin_id: str) -> BinView:
        view = BinView(self, bin_id)
        view.list.itemSelectionChanged.connect(self._emit_selection)
        self._views.append(view)
        self.tabs.addTab(view, "Proyecto" if not bin_id else pl.bin_label(self.c.project, bin_id))
        return view

    def current_view(self) -> BinView:
        return self._views[self.tabs.currentIndex()] if 0 <= self.tabs.currentIndex() < len(self._views) else self._views[0]

    def current_bin(self) -> str:
        return self.current_view().bin_id

    @property
    def media_list(self) -> MediaList:
        return self.current_view().list

    def selected_paths(self) -> List[str]:
        return self.current_view().list.selected_paths()

    def open_bin(self, bin_id: str) -> None:
        """Abre el contenedor en su pestaña (o va a ella si ya está abierta)."""
        for i, v in enumerate(self._views):
            if v.bin_id == bin_id and i > 0:
                self.tabs.setCurrentIndex(i)
                return
        if not bin_id:
            self.tabs.setCurrentIndex(0)
            return
        view = self._add_view(bin_id)
        view.refresh()
        self.tabs.setCurrentIndex(len(self._views) - 1)

    def go_up(self, view: BinView) -> None:
        b = self.c.project.bin_by_id(view.bin_id)
        if b is None:
            return
        view.bin_id = b["parent"]
        view.list.bin_id = b["parent"]
        i = self._views.index(view)
        if i > 0:
            self.tabs.setTabText(i, pl.bin_label(self.c.project, view.bin_id) if view.bin_id else "Proyecto")
        view.refresh()

    def _close_tab(self, index: int) -> None:
        if index <= 0 or index >= len(self._views):
            return
        view = self._views.pop(index)
        self.tabs.removeTab(index)
        view.deleteLater()

    # ---- refrescos ---------------------------------------------------------------

    def _on_event(self, event: str) -> None:
        if event in ("media", "project"):
            self.refresh()

    def refresh(self) -> None:
        for i in reversed(range(1, len(self._views))):             # pestañas de contenedores que ya no existen
            if self.c.project.bin_by_id(self._views[i].bin_id) is None:
                self._close_tab(i)
        for i, v in enumerate(self._views):
            self.tabs.setTabText(i, pl.bin_label(self.c.project, v.bin_id) if v.bin_id else "Proyecto")
            v.refresh()

    def make_item(self, path: str) -> QListWidgetItem:
        name = os.path.basename(path)
        exists = os.path.exists(path)
        item = QListWidgetItem(name if exists else f"{name}  (no encontrado)")
        if is_audio_file(path):
            music = ui_icon("music", 28)
            if music.isNull():
                item.setText("♫  " + item.text())
            else:
                item.setIcon(music)
        item.setData(PATH_ROLE, path)
        item.setToolTip(path)
        if not exists:
            item.setForeground(QColor("#f87171"))
        return item

    def attach_thumb(self, item: QListWidgetItem, path: str) -> None:
        if os.path.exists(path) and not is_audio_file(path):
            self.cache.request(path)
            thumb = self.cache.thumb_path(path)
            if thumb:
                item.setIcon(QIcon(QPixmap(thumb)))

    def _poll_thumbs(self) -> None:
        for view in self._views:
            listw = view.list
            for i in range(listw.count()):
                item = listw.item(i)
                path = item.data(PATH_ROLE)
                if not path or not item.icon().isNull() or is_audio_file(path):
                    continue
                thumb = self.cache.thumb_path(path)
                if thumb:
                    item.setIcon(QIcon(QPixmap(thumb)))

    def _emit_selection(self) -> None:
        paths = self.selected_paths()
        self.selection_changed.emit(paths[0] if paths else None)

    # ---- acciones -------------------------------------------------------------------

    def open_item(self, item: QListWidgetItem) -> None:
        bin_id = item.data(BIN_ROLE)
        if bin_id:
            self.open_bin(bin_id)
            return
        path = item.data(PATH_ROLE)
        if not path:
            return
        if not os.path.exists(path):
            self.status.emit(f"El archivo ya no existe: {path}")
            return
        self.open_in_source.emit(path, None)

    def add_selected_to_end(self) -> None:
        for path in self.selected_paths():
            self.add_to_end.emit(path)

    def remove_selected(self) -> None:
        view = self.current_view()
        for path in view.list.selected_paths():
            self.c.remove_media(path)
        for bid in view.list.selected_bins():
            self.c.delete_bin(bid)

    def new_bin(self, parent: str = "") -> Optional[str]:
        name, ok = QInputDialog.getText(self, "Nuevo contenedor", "Nombre del contenedor:", text="Contenedor")
        if not ok:
            return None
        bid = self.c.new_bin(name, parent)
        self.status.emit(f"Contenedor «{pl.bin_label(self.c.project, bid)}» creado.")
        return bid

    def rename_bin(self, bin_id: str) -> None:
        old = pl.bin_label(self.c.project, bin_id)
        name, ok = QInputDialog.getText(self, "Renombrar contenedor", "Nombre:", text=old)
        if ok and name.strip():
            self.c.rename_bin(bin_id, name)

    def on_media_to_bin(self, paths: List[str], bin_id: str) -> None:
        self.c.move_media_to_bin(paths, bin_id)
        self.status.emit(f"{len(paths)} elemento(s) movido(s) a «{pl.bin_label(self.c.project, bin_id)}».")

    def on_bin_to_bin(self, bin_id: str, dest: str) -> None:
        try:
            self.c.move_bin_to(bin_id, dest)
        except Exception as exc:                                    # noqa: BLE001 - p. ej. contenedor dentro de sí mismo
            self.status.emit(str(exc))

    def context_menu(self, view: BinView, pos) -> None:
        listw = view.list
        paths, bins = listw.selected_paths(), listw.selected_bins()
        menu = QMenu(self)
        a_open = menu.addAction("Abrir en el monitor de origen")
        a_end = menu.addAction("Añadir al final de la secuencia")
        a_match = menu.addAction("Nueva secuencia a partir del clip (ajustar resolución y fps)")
        menu.addSeparator()
        a_new = menu.addAction("Nuevo contenedor")
        a_ren = menu.addAction("Renombrar contenedor")
        move_menu = menu.addMenu("Mover a…")
        targets = [("Proyecto (raíz)", "")] + [(" › ".join(a["name"] for a in self.c.project.bin_ancestors(b["id"])), b["id"])
                                              for b in self.c.project.bins]
        move_actions = {move_menu.addAction(label): bid for label, bid in targets}
        menu.addSeparator()
        a_del = menu.addAction("Quitar del proyecto" if paths else "Eliminar contenedor")
        a_open.setEnabled(bool(paths))
        a_end.setEnabled(bool(paths))
        a_match.setEnabled(bool(paths))
        a_ren.setEnabled(len(bins) == 1)
        move_menu.setEnabled(bool(paths))
        a_del.setEnabled(bool(paths or bins))
        chosen = menu.exec(listw.mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is a_open and paths:
            self.open_in_source.emit(paths[0], None)
        elif chosen is a_match and paths:
            self.match_sequence.emit(paths[0])
        elif chosen is a_end:
            for p in paths:
                self.add_to_end.emit(p)
        elif chosen is a_new:
            self.new_bin(view.bin_id)
        elif chosen is a_ren and bins:
            self.rename_bin(bins[0])
        elif chosen in move_actions:
            self.on_media_to_bin(paths, move_actions[chosen])
        elif chosen is a_del:
            self.remove_selected()
