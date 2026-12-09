"""
Paneles nativos (Qt): Navegador de medios, Efectos, Marcadores, Historial e Información.
La lógica de cada uno está en editor/panels_logic.py (sin Qt) y las operaciones en el Controller.
"""
from __future__ import annotations

import html
import os
from typing import List, Optional, Tuple

from PySide6.QtCore import QMimeData, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QTextBrowser, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from pyedit.media import MediaCache
from pyedit.project import CLIP_LABELS, MARKER_KINDS, is_audio_file

from . import panels_logic as pl
from .clip_colors import label_color
from .controller import Controller
from .drag_logic import MIME_EFFECT
from .icons import apply_icon, icon as ui_icon
from .panels import PATH_ROLE, MediaList
from .presets import PresetStore
from .studio_state import browser_roots, list_dir



def _tool(icon_name: str, glyph: str, tip: str, slot) -> QToolButton:
    b = QToolButton()
    b.setObjectName("Tool")
    apply_icon(b, icon_name, glyph, 18)
    b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: slot())
    return b


# --------------------------------------------------------------------------
# Navegador de medios
# --------------------------------------------------------------------------

class MediaBrowserPanel(QWidget):
    """Árbol de carpetas del equipo + lista de medios de la carpeta elegida. Se importa o se arrastra a la secuencia."""

    open_in_source = Signal(str)
    import_paths = Signal(list)
    status = Signal(str)

    def __init__(self, controller: Controller, cache: MediaCache, parent=None):
        super().__init__(parent)
        self.c = controller
        self.cache = cache
        self.folder = ""
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.itemClicked.connect(lambda item, _c: self._select(item))
        self.tree.currentItemChanged.connect(lambda cur, _prev: cur is not None and self._select(cur))
        self.files = MediaList()
        self.files.setAcceptDrops(False)
        self.files.setDragDropMode(QListWidget.DragDropMode.DragOnly)
        self.files.itemDoubleClicked.connect(self._open)
        self.path_label = QLabel("Elige una carpeta")
        self.path_label.setObjectName("Hint")
        self.path_label.setWordWrap(True)
        self.count = QLabel("")
        self.count.setObjectName("Hint")

        split = self.split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self.tree)
        right = QWidget()
        rbox = QVBoxLayout(right)
        rbox.setContentsMargins(0, 0, 0, 0)
        rbox.addWidget(self.path_label)
        rbox.addWidget(self.files, 1)
        rbox.addWidget(self.count)
        row = QHBoxLayout()
        b1 = QPushButton("Importar")
        b1.setObjectName("PanelPrimary")
        b1.setIcon(ui_icon("import", 16))
        b1.setToolTip("Añadir al proyecto los archivos seleccionados")
        b1.clicked.connect(lambda checked=False: self._import(selected=True))
        b2 = QPushButton("Importar todo")
        b2.setObjectName("PanelAction")
        b2.setIcon(ui_icon("folder_plus", 16))
        b2.setToolTip("Añadir al proyecto todos los medios de esta carpeta")
        b2.clicked.connect(lambda checked=False: self._import(selected=False))
        for b in (b1, b2):
            b.setMinimumWidth(40)
            row.addWidget(b)
        rbox.addLayout(row)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addWidget(split)

        for name, path in browser_roots():
            top = QTreeWidgetItem([name])
            top.setData(0, PATH_ROLE, path)
            top.setIcon(0, ui_icon("drive" if name.startswith(("Unidad", "Sistema")) else "folder", 18))
            top.addChild(QTreeWidgetItem(["…"]))                   # marcador para que muestre la flechita de expandir
            self.tree.addTopLevelItem(top)
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setInterval(700)
        self._thumb_timer.timeout.connect(self._poll_thumbs)
        self._thumb_timer.start()

    def resizeEvent(self, event) -> None:
        """Estrecho: carpetas arriba y archivos abajo, en vez de dos columnas apretadas."""
        super().resizeEvent(event)
        vertical = event.size().width() < 520
        want = Qt.Orientation.Vertical if vertical else Qt.Orientation.Horizontal
        if self.split.orientation() != want:
            self.split.setOrientation(want)

    def _expand(self, item: QTreeWidgetItem) -> None:
        if item.childCount() == 1 and item.child(0).data(0, PATH_ROLE) is None:
            item.takeChild(0)
            dirs, _files = list_dir(item.data(0, PATH_ROLE))
            for d in dirs:
                kid = QTreeWidgetItem([os.path.basename(d) or d])
                kid.setData(0, PATH_ROLE, d)
                kid.setIcon(0, ui_icon("folder", 18))
                sub, _f = list_dir(d)
                if sub:
                    kid.addChild(QTreeWidgetItem(["…"]))
                item.addChild(kid)

    def _select(self, item: QTreeWidgetItem) -> None:
        path = item.data(0, PATH_ROLE)
        if path:
            self.show_folder(path)

    def show_folder(self, folder: str) -> int:
        self.folder = folder
        _dirs, files = list_dir(folder)
        self.path_label.setText(folder)
        self.files.clear()
        for path in files:
            item = QListWidgetItem(os.path.basename(path))
            item.setData(PATH_ROLE, path)
            item.setToolTip(path)
            if is_audio_file(path):
                music = ui_icon("music", 28)
                if not music.isNull():
                    item.setIcon(music)
            else:
                self.cache.request(path)
                thumb = self.cache.thumb_path(path)
                if thumb:
                    item.setIcon(QIcon(QPixmap(thumb)))
            self.files.addItem(item)
        self.count.setText(f"  {len(files)} archivo(s) de medios")
        return len(files)

    def _poll_thumbs(self) -> None:
        for i in range(self.files.count()):
            item = self.files.item(i)
            path = item.data(PATH_ROLE)
            if path and item.icon().isNull() and not is_audio_file(path):
                thumb = self.cache.thumb_path(path)
                if thumb:
                    item.setIcon(QIcon(QPixmap(thumb)))

    def _open(self, item: QListWidgetItem) -> None:
        path = item.data(PATH_ROLE)
        if path:
            self.open_in_source.emit(path)

    def _import(self, selected: bool) -> None:
        if selected:
            paths = self.files.selected_paths()
        else:
            paths = [self.files.item(i).data(PATH_ROLE) for i in range(self.files.count())]
        if not paths:
            self.status.emit("No hay archivos para importar en esta carpeta." if not selected else
                             "Selecciona archivos de la lista primero.")
            return
        self.import_paths.emit(paths)


# --------------------------------------------------------------------------
# Efectos
# --------------------------------------------------------------------------

class FxTree(QTreeWidget):
    def mimeData(self, items) -> QMimeData:
        mime = QMimeData()
        for it in items:
            kind, key = it.data(0, Qt.ItemDataRole.UserRole), it.data(0, Qt.ItemDataRole.UserRole + 1)
            if kind in ("effect", "look", "preset", "transition") and key:
                mime.setData(MIME_EFFECT, f"{kind}:{key}".encode("utf-8"))
                break
        return mime

    def mimeTypes(self):
        return [MIME_EFFECT]


class EffectsPanel(QWidget):
    """Efectos de video y de audio, transiciones y ajustes preestablecidos. Doble clic o arrastrar = aplicar al clip."""

    apply_requested = Signal(str, str)          # tipo ("effect"|"look"|"preset"|"transition"), clave
    save_preset_requested = Signal()
    status = Signal(str)

    def __init__(self, presets: PresetStore, transitions: List[Tuple[str, str, str]], parent=None):
        super().__init__(parent)
        self.presets = presets
        self.transitions = transitions
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar efectos…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.rebuild())
        self.tree = FxTree()
        self.tree.setHeaderHidden(True)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.tree.itemDoubleClicked.connect(self._activate)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.hint = QLabel("Doble clic o arrastra un efecto sobre un clip.")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        row = QHBoxLayout()
        b = QPushButton("Guardar ajuste…")
        b.setObjectName("PanelAction")
        b.setIcon(ui_icon("fx", 16))
        b.setToolTip("Guarda los efectos del clip seleccionado como un ajuste preestablecido propio")
        b.clicked.connect(lambda checked=False: self.save_preset_requested.emit())
        row.addWidget(b)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addWidget(self.search)
        root.addWidget(self.tree, 1)
        root.addWidget(self.hint)
        root.addLayout(row)
        self.rebuild()

    def rebuild(self) -> None:
        self.tree.clear()
        nodes = pl.effects_tree(self.search.text(), self.transitions, self.presets.items)
        searching = bool(self.search.text().strip())

        def add(parent, node: pl.FxNode) -> None:
            it = QTreeWidgetItem([node.label])
            it.setData(0, Qt.ItemDataRole.UserRole, node.kind)
            it.setData(0, Qt.ItemDataRole.UserRole + 1, node.key)
            it.setData(0, Qt.ItemDataRole.UserRole + 2, node.media)
            if node.tip:
                it.setToolTip(0, node.tip)
            if node.kind == "group":
                it.setIcon(0, ui_icon("folder", 16))
            else:
                it.setIcon(0, ui_icon("music" if node.media == "audio" else "fx", 16))
            if parent is None:
                self.tree.addTopLevelItem(it)
            else:
                parent.addChild(it)
            for kid in node.children or []:
                add(it, kid)
            if node.kind == "group":
                it.setExpanded(searching or node.label in ("Ajustes preestablecidos",))

        for n in nodes:
            add(None, n)

    def _activate(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        kind, key = item.data(0, Qt.ItemDataRole.UserRole), item.data(0, Qt.ItemDataRole.UserRole + 1)
        if kind != "group" and key:
            self.apply_requested.emit(kind, key)

    def _menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None or item.data(0, Qt.ItemDataRole.UserRole) != "preset":
            return
        menu = QMenu(self)
        a_apply = menu.addAction("Aplicar al clip seleccionado")
        a_del = menu.addAction("Borrar este ajuste")
        chosen = menu.exec(self.tree.mapToGlobal(pos))
        key = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if chosen is a_apply:
            self.apply_requested.emit("preset", key)
        elif chosen is a_del:
            self.presets.remove(key)
            self.rebuild()


# --------------------------------------------------------------------------
# Marcadores
# --------------------------------------------------------------------------

class MarkersPanel(QWidget):
    """Marcadores de la secuencia: nombre, color, inicio, duración y comentario. Doble clic salta al marcador."""

    def __init__(self, controller: Controller, theme: str = "", parent=None):
        super().__init__(parent)
        self.c = controller
        self.theme = theme
        self._busy = False
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Color", "Nombre", "Tipo", "Inicio", "Duración", "Comentario"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.cellDoubleClicked.connect(self._go)
        self.table.itemChanged.connect(self._edited)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.lbl = QLabel("")
        self.lbl.setObjectName("Hint")
        row = QHBoxLayout()
        for icon_name, glyph, tip, slot in (("plus", "＋", "Añadir marcador en el cabezal (M)", self._add),
                                             ("trash", "✕", "Borrar los marcadores seleccionados", self._delete)):
            row.addWidget(_tool(icon_name, glyph, tip, slot))
        row.addStretch(1)
        row.addWidget(self.lbl)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addWidget(self.table, 1)
        root.addLayout(row)
        controller.subscribe(self._on_event)
        self.refresh()

    def _on_event(self, event: str) -> None:
        if event in ("project", "title"):
            self.refresh()

    def refresh(self) -> None:
        self._busy = True
        rows = pl.marker_rows(self.c.project)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            color = QTableWidgetItem(CLIP_LABELS.get(r.color, "Verde"))
            color.setForeground(QBrush(QColor(label_color(r.color, self.theme))))
            color.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            color.setData(Qt.ItemDataRole.UserRole, r.t)
            name = QTableWidgetItem(r.name)
            kind = QTableWidgetItem(MARKER_KINDS.get(r.kind, "Comentario"))
            kind.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            start = QTableWidgetItem(r.time_text)
            start.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            dur = QTableWidgetItem(r.dur_text)
            dur.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            for col, it in enumerate((color, name, kind, start, dur, QTableWidgetItem(r.comment))):
                self.table.setItem(i, col, it)
        self.lbl.setText(f"{len(rows)} marcador(es)")
        self._busy = False

    def _time_of_row(self, row: int) -> Optional[float]:
        it = self.table.item(row, 0)
        return None if it is None else it.data(Qt.ItemDataRole.UserRole)

    def _go(self, row: int, _col: int) -> None:
        t = self._time_of_row(row)
        if t is not None:
            self.c.set_playhead(t)

    def _edited(self, item: QTableWidgetItem) -> None:
        if self._busy:
            return
        t = self._time_of_row(item.row())
        if t is None:
            return
        if item.column() == 1:
            self.c.edit_marker(t, name=item.text())
        elif item.column() == 5:
            self.c.edit_marker(t, comment=item.text())

    def _add(self) -> None:
        self.c.add_marker()

    def _delete(self) -> None:
        times = sorted({self._time_of_row(i.row()) for i in self.table.selectedItems()} - {None})
        if not times:
            return
        with self.c.transaction("Borrar marcador"):
            for t in times:
                self.c.project.remove_marker(t)

    def _menu(self, pos) -> None:
        row = self.table.rowAt(pos.y())
        t = self._time_of_row(row) if row >= 0 else None
        if t is None:
            return
        menu = QMenu(self)
        colors = {menu.addAction(name): key for key, name in CLIP_LABELS.items()}
        menu.addSeparator()
        kinds = {menu.addAction("Tipo: " + name): key for key, name in MARKER_KINDS.items()}
        menu.addSeparator()
        a_dur = menu.addAction("Duración hasta el cabezal")
        a_del = menu.addAction("Borrar")
        chosen = menu.exec(self.table.mapToGlobal(pos))
        if chosen in colors:
            self.c.edit_marker(t, color=colors[chosen])
        elif chosen in kinds:
            self.c.edit_marker(t, kind=kinds[chosen])
        elif chosen is a_dur:
            self.c.edit_marker(t, dur=max(0.0, self.c.playhead - t))
        elif chosen is a_del:
            self._delete()


# --------------------------------------------------------------------------
# Historial
# --------------------------------------------------------------------------

class HistoryPanel(QWidget):
    """Lista de pasos de la sesión. Un clic lleva el proyecto a ese paso (los posteriores quedan para rehacer)."""

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self._busy = False
        self.list = QListWidget()
        self.list.itemClicked.connect(self._jump)
        hint = QLabel("Haz clic en un paso para volver a él. Si editas desde un paso anterior, los siguientes se descartan.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addWidget(self.list, 1)
        root.addWidget(hint)
        controller.subscribe(self._on_event)
        self.refresh()

    def _on_event(self, event: str) -> None:
        if event == "project":
            self.refresh()

    def refresh(self) -> None:
        done, current, undone = self.c.history()
        rows = pl.history_rows(done, current, undone)
        self._busy = True
        self.list.clear()
        italic = QFont()
        italic.setItalic(True)
        bold = QFont()
        bold.setBold(True)
        for text, state in rows:
            it = QListWidgetItem(text)
            if state == "deshecho":
                it.setForeground(QBrush(QColor("#7c7c85")))
                it.setFont(italic)
            elif state == "actual":
                it.setFont(bold)
            self.list.addItem(it)
        current_row = len(done)
        self.list.setCurrentRow(current_row)
        self.list.scrollToItem(self.list.item(current_row))
        self._busy = False

    def _jump(self, item: QListWidgetItem) -> None:
        if self._busy:
            return
        self.c.history_jump(self.list.row(item))


# --------------------------------------------------------------------------
# Información
# --------------------------------------------------------------------------

class InfoPanel(QWidget):
    """Datos del clip seleccionado, del medio elegido en el Proyecto o, si no hay nada, de la secuencia."""

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.media_path: Optional[str] = None
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addWidget(self.view)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self.refresh)
        controller.subscribe(self._on_event)
        self.refresh()

    def _on_event(self, event: str) -> None:
        if event in ("selection", "project", "playhead", "media"):
            self._timer.start()

    def show_media(self, path: Optional[str]) -> None:
        self.media_path = path
        self._timer.start()

    def rows(self) -> Tuple[str, List[Tuple[str, str]]]:
        c = self.c
        clip = c.inspected_clip()
        if clip is not None:
            return "Clip seleccionado", pl.clip_info(c.project, clip)
        if self.media_path:
            try:
                info = c.info(self.media_path) if os.path.exists(self.media_path) else None
            except Exception:                                         # noqa: BLE001 - un archivo ilegible no debe romper el panel
                info = None
            return "Medio del proyecto", pl.media_info(c.project, self.media_path, info)
        return "Secuencia", pl.sequence_info(c.project, c.playhead)

    def refresh(self) -> None:
        title, rows = self.rows()
        body = "".join(f"<tr><td style='color:#9a9aa3;padding-right:14px'>{html.escape(k)}</td><td>{html.escape(v)}</td></tr>"
                       for k, v in rows)
        self.view.setHtml(f"<h4 style='margin:2px 0 8px 0'>{html.escape(title)}</h4><table>{body}</table>")


# --------------------------------------------------------------------------
# Plantillas de gráficos
# --------------------------------------------------------------------------

class GraphicsPanel(QWidget):
    """Títulos listos: doble clic (o el botón) añade un clip de texto real en el cabezal, que se edita en Propiedades."""

    status = Signal(str)

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        from . import graphics_logic as gl
        self.c = controller
        self.gl = gl
        self.list = QListWidget()
        for t in gl.TEMPLATES:
            it = QListWidgetItem(ui_icon("text", 16), t["name"])
            it.setData(Qt.ItemDataRole.UserRole, t["key"])
            it.setToolTip(t["tip"])
            self.list.addItem(it)
        self.list.itemDoubleClicked.connect(lambda item: self.add(item.data(Qt.ItemDataRole.UserRole)))
        btn = QPushButton("Añadir en el cabezal")
        btn.setObjectName("PanelPrimary")
        btn.setIcon(ui_icon("plus", 16))
        btn.clicked.connect(lambda checked=False: self._add_current())
        hint = QLabel("Cada plantilla crea un clip de texto de verdad en la pista V2. Cambia el texto, el tamaño, el color y "
                      "la posición en el panel Propiedades.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addWidget(self.list, 1)
        root.addWidget(hint)
        root.addWidget(btn)

    def _add_current(self) -> None:
        item = self.list.currentItem()
        if item is None:
            self.status.emit("Elige una plantilla de la lista.")
            return
        self.add(item.data(Qt.ItemDataRole.UserRole))

    def add(self, key: str) -> None:
        if self.gl.add_template(self.c, key):
            self.status.emit("Plantilla añadida en el cabezal (pista V2). Edítala en Propiedades.")
