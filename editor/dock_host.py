"""
Paneles acoplables propios (Qt): grupos de pestañas dentro de divisores que se arrastran, como en Premiere Pro.

Toda la lógica del árbol está en `dock_logic` (sin Qt, probada). Aquí solo se dibuja:

* `DockHost`    — contiene el árbol completo. Reconstruye los divisores y los grupos cuando cambia la disposición; los
                  paneles (widgets) se conservan y solo cambian de padre.
* `DockGroup`   — un grupo: barra de pestañas con ✕ por pestaña, menú ≡ y el panel visible. Una pestaña se arrastra a otro
                  grupo (queda como pestaña) o a un borde (divide ese grupo); mientras se arrastra aparece una capa que
                  marca dónde caerá.
* Los divisores son `QSplitter` con asas de 5 px que se agarran en cualquier punto de su borde.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QMimeData, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QSplitter, QStackedWidget, QTabBar,
                               QToolButton, QVBoxLayout, QWidget)

from . import dock_logic as dl

MIME = "application/x-cat-panel"


def _mime_key(mime) -> str:
    if mime is None or not mime.hasFormat(MIME):
        return ""
    return bytes(mime.data(MIME)).decode("utf-8", "ignore")


class DropOverlay(QWidget):
    """Capa transparente sobre el cuerpo de un grupo mientras se arrastra una pestaña: muestra y recibe la zona de caída."""

    def __init__(self, group: "DockGroup"):
        super().__init__(group)
        self.group = group
        self.zone: Optional[str] = None
        self.setAcceptDrops(True)
        self.hide()

    @staticmethod
    def zone_at(x: float, y: float, w: float, h: float) -> str:
        if w <= 0 or h <= 0:
            return "center"
        nx, ny = x / w, y / h
        if 0.25 < nx < 0.75 and 0.25 < ny < 0.75:
            return "center"
        edges = {"left": nx, "right": 1.0 - nx, "top": ny, "bottom": 1.0 - ny}
        return min(edges, key=lambda k: edges[k])

    def zone_rect(self, zone: str) -> QRect:
        w, h = self.width(), self.height()
        return {"left": QRect(0, 0, w // 2, h), "right": QRect(w // 2, 0, w - w // 2, h),
                "top": QRect(0, 0, w, h // 2), "bottom": QRect(0, h // 2, w, h - h // 2)}.get(
            zone, QRect(w // 8, h // 8, w - w // 4, h - h // 4))

    def paintEvent(self, event) -> None:
        if not self.zone:
            return
        p = QPainter(self)
        accent = QColor(self.group.host.accent)
        fill = QColor(accent)
        fill.setAlpha(70)
        r = self.zone_rect(self.zone)
        p.fillRect(r, fill)
        p.setPen(QPen(accent, 2))
        p.drawRect(r.adjusted(1, 1, -2, -2))

    def dragEnterEvent(self, event) -> None:
        if _mime_key(event.mimeData()):
            event.acceptProposedAction()
            self._set_zone(event.position().toPoint())

    def dragMoveEvent(self, event) -> None:
        if _mime_key(event.mimeData()):
            event.acceptProposedAction()
            self._set_zone(event.position().toPoint())

    def dragLeaveEvent(self, event) -> None:
        self.zone = None
        self.update()

    def dropEvent(self, event) -> None:
        key = _mime_key(event.mimeData())
        zone = self.zone_at(event.position().x(), event.position().y(), self.width(), self.height())
        self.zone = None
        self.update()
        if key:
            event.acceptProposedAction()
            self.group.host.drop_on_group(key, self.group, zone)

    def _set_zone(self, pos: QPoint) -> None:
        zone = self.zone_at(pos.x(), pos.y(), self.width(), self.height())
        if zone != self.zone:
            self.zone = zone
            self.update()


class GroupTabBar(QTabBar):
    """Pestañas planas. Arrastrar una pestaña la saca; soltar una pestaña aquí la inserta en ese punto."""

    def __init__(self, group: "DockGroup"):
        super().__init__(group)
        self.group = group
        self.setObjectName("DockTabBar")
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setMovable(False)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.TextElideMode.ElideRight)
        self.setAcceptDrops(True)
        self._press: Optional[QPoint] = None
        self._press_index = -1

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
            self._press_index = self.tabAt(self._press)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (event.buttons() & Qt.MouseButton.LeftButton and self._press is not None and self._press_index >= 0
                and (event.position().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance()):
            index, self._press, self._press_index = self._press_index, None, -1
            self.group.start_drag(index)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._press, self._press_index = None, -1
        super().mouseReleaseEvent(event)

    def insert_index(self, pos: QPoint) -> int:
        i = self.tabAt(pos)
        if i < 0:
            return self.count()
        r = self.tabRect(i)
        return i + 1 if pos.x() > r.center().x() else i

    def dragEnterEvent(self, event) -> None:
        if _mime_key(event.mimeData()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if _mime_key(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        key = _mime_key(event.mimeData())
        if key:
            event.acceptProposedAction()
            self.group.host.drop_on_tabs(key, self.group, self.insert_index(event.position().toPoint()))


class DockGroup(QFrame):
    """Un grupo de pestañas con su encabezado y su panel visible."""

    def __init__(self, host: "DockHost", keys: List[str], active: int, compact: bool):
        super().__init__()
        self.host = host
        self.keys = list(keys)
        self.compact = compact
        self.setObjectName("DockGroup")
        self.setProperty("focused", False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.header = QWidget()
        self.header.setObjectName("DockHeader")
        row = QHBoxLayout(self.header)
        row.setContentsMargins(0, 0, 2, 0)
        row.setSpacing(0)
        self.tabbar = GroupTabBar(self)
        row.addWidget(self.tabbar, 1)
        self.btn_menu = QToolButton()
        self.btn_menu.setObjectName("DockMenu")
        self.btn_menu.setText("≡")
        self.btn_menu.setToolTip("Menú del panel")
        self.btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.btn_menu)
        self.menu.aboutToShow.connect(self._fill_menu)
        self.btn_menu.setMenu(self.menu)
        row.addWidget(self.btn_menu)
        lay.addWidget(self.header)
        self.header.setVisible(not compact)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.overlay = DropOverlay(self)

        for key in self.keys:
            widget = host.panel_widget(key)
            self.stack.addWidget(widget)                     # QStackedWidget muestra solo la página actual
            i = self.tabbar.addTab(host.panel_title(key))
            self.tabbar.setTabToolTip(i, host.panel_title(key))
            self._add_close_button(i, key)
        self.tabbar.setCurrentIndex(max(0, min(active, len(self.keys) - 1)))
        self.stack.setCurrentIndex(self.tabbar.currentIndex())
        self.tabbar.currentChanged.connect(self._current_changed)
        self.tabbar.tabBarDoubleClicked.connect(lambda i: self.host.toggle_maximize(self.keys[i]) if 0 <= i < len(self.keys) else None)

    # ---- pestañas -----------------------------------------------------------------------------

    def _add_close_button(self, index: int, key: str) -> None:
        btn = QToolButton()
        btn.setObjectName("DockClose")
        btn.setText("✕")
        btn.setToolTip("Cerrar el panel")
        btn.setCursor(Qt.CursorShape.ArrowCursor)
        btn.clicked.connect(lambda checked=False, k=key: self.host.close_panel(k))
        self.tabbar.setTabButton(index, QTabBar.ButtonPosition.RightSide, btn)

    def current_key(self) -> str:
        i = self.tabbar.currentIndex()
        return self.keys[i] if 0 <= i < len(self.keys) else (self.keys[0] if self.keys else "")

    def set_title(self, key: str, text: str) -> None:
        if key in self.keys:
            i = self.keys.index(key)
            self.tabbar.setTabText(i, text)
            self.tabbar.setTabToolTip(i, text)

    def _current_changed(self, index: int) -> None:
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)
            self.host.group_activated(self)

    # ---- menú ≡ ---------------------------------------------------------------------------------

    def _fill_menu(self) -> None:
        self.menu.clear()
        key = self.current_key()
        if not key:
            return
        title = self.host.panel_title(key)
        self.menu.addAction(f"Cerrar «{title}»").triggered.connect(lambda checked=False: self.host.close_panel(key))
        if len(self.keys) > 1:
            self.menu.addAction("Cerrar el grupo de paneles").triggered.connect(
                lambda checked=False: self.host.close_group(key))
        self.menu.addSeparator()
        label = "Restaurar el tamaño del panel" if self.host.is_maximized() else f"Maximizar «{title}»  (`)"
        self.menu.addAction(label).triggered.connect(lambda checked=False: self.host.toggle_maximize(key))

    # ---- arrastrar ---------------------------------------------------------------------------------

    def start_drag(self, index: int) -> None:
        if not 0 <= index < len(self.keys) or self.host.is_maximized():
            return
        key = self.keys[index]
        mime = QMimeData()
        mime.setData(MIME, key.encode("utf-8"))
        drag = QDrag(self.tabbar)
        drag.setMimeData(mime)
        drag.setPixmap(self.tabbar.grab(self.tabbar.tabRect(index)))
        self.host.begin_drag()
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self.host.end_drag()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_overlay()

    def _place_overlay(self) -> None:
        top = 0 if self.compact else self.header.height()
        self.overlay.setGeometry(0, top, self.width(), max(0, self.height() - top))

    def show_overlay(self) -> None:
        self._place_overlay()
        self.overlay.zone = None
        self.overlay.show()
        self.overlay.raise_()

    def hide_overlay(self) -> None:
        self.overlay.hide()

    def minimumSizeHint(self) -> QSize:
        return QSize(40, 28)

    def sizeHint(self) -> QSize:
        return QSize(200, 120)


class DockHost(QWidget):
    """Contenedor de toda la disposición."""

    layout_changed = Signal()          # cambió la disposición (tamaños, pestañas, paneles abiertos): ya con retardo
    panels_changed = Signal()          # se abrió o cerró algún panel

    def __init__(self, panels: Dict[str, QWidget], titles: Optional[Dict[str, str]] = None, parent=None):
        super().__init__(parent)
        self.accent = "#f5c400"
        self._panels = dict(panels)
        self._titles = dict(titles or {})
        self._tree: Optional[dict] = None
        self._restore: Optional[dict] = None            # el árbol completo mientras hay un panel maximizado
        self._root: Optional[QWidget] = None
        self._splitters: List[Tuple[QSplitter, str]] = []
        self._groups: List[DockGroup] = []
        self._sizes_dirty = False
        self._focused: Optional[DockGroup] = None
        self._empty = QLabel("No hay paneles abiertos.\nUsa Ventana ▸ Espacios de trabajo ▸ Restablecer.")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setObjectName("Hint")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(2, 2, 2, 2)
        self._lay.setSpacing(0)
        self._notify = QTimer(self)
        self._notify.setSingleShot(True)
        self._notify.setInterval(350)
        self._notify.timeout.connect(self.layout_changed.emit)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus_changed)

    # ---- acceso desde fuera -----------------------------------------------------------------------

    def panel_widget(self, key: str) -> QWidget:
        return self._panels[key]

    def panel_title(self, key: str) -> str:
        return self._titles.get(key) or dl.title(key)

    def set_title(self, key: str, text: str) -> None:
        self._titles[key] = text
        for g in self._groups:
            g.set_title(key, text)

    def accent_color(self, color: str) -> None:
        self.accent = color

    def tree(self) -> Optional[dict]:
        """La disposición completa de ahora (si hay un panel maximizado, la de antes de maximizar)."""
        import copy
        t = self._restore if self._restore is not None else self._tree
        return copy.deepcopy(t)

    def is_open(self, key: str) -> bool:
        return dl.contains(self._full(), key)

    def is_visible_panel(self, key: str) -> bool:
        return dl.visible_panel(self._tree, key)

    def is_maximized(self) -> bool:
        return self._restore is not None

    def _full(self) -> Optional[dict]:
        return self._restore if self._restore is not None else self._tree

    # ---- poner una disposición ------------------------------------------------------------------

    def set_tree(self, tree: Optional[dict]) -> None:
        """Reemplaza toda la disposición (la repara si trae algo desconocido)."""
        fixed = dl.repair(tree) if tree is not None else None
        if fixed is not None:
            fixed = self._without_unavailable(fixed)
        self._restore = None
        self._show(fixed)
        self.panels_changed.emit()
        self._changed()

    def _without_unavailable(self, tree: dict) -> Optional[dict]:
        """Quita los paneles que esta ventana no tiene (por ejemplo, de un archivo de otra versión)."""
        result = tree
        for key in dl.panels(tree):
            if key not in self._panels:
                result = dl.close(result, key)
                if result is None:
                    return None
        return result

    def _show(self, tree: Optional[dict]) -> None:
        """Construye los divisores y los grupos de `tree` (los paneles se reutilizan)."""
        self._tree = tree
        for w in self._panels.values():
            w.setParent(None)
        old = self._root
        if old is not None:
            self._lay.removeWidget(old)
            old.setParent(None)
            if old is not self._empty:
                old.deleteLater()
        self._splitters, self._groups, self._focused = [], [], None
        self._root = self._build(tree, "") if tree is not None else self._empty
        self._lay.addWidget(self._root)
        self._root.show()
        self._sizes_dirty = True
        QTimer.singleShot(0, self._apply_sizes_later)

    def _build(self, node: dict, path: str) -> QWidget:
        if dl.is_tabs(node):
            g = DockGroup(self, node["panels"], node["active"], all(k in dl.COMPACT for k in node["panels"]))
            self._groups.append(g)
            return g
        splitter = QSplitter(Qt.Orientation.Vertical if node["v"] else Qt.Orientation.Horizontal)
        splitter.setHandleWidth(5)
        splitter.setChildrenCollapsible(False)
        splitter.setOpaqueResize(True)
        splitter.setProperty("path", path)
        self._splitters.append((splitter, path))
        splitter.addWidget(self._build(node["a"], path + "a"))
        splitter.addWidget(self._build(node["b"], path + "b"))
        mode = node["size"].get("mode", "ratio")
        splitter.setStretchFactor(0, 0 if mode == "fixed_a" else 1)
        splitter.setStretchFactor(1, 0 if mode == "fixed_b" else 1)
        splitter.splitterMoved.connect(lambda pos, index, s=splitter: self._splitter_moved(s))
        return splitter

    # ---- tamaños ----------------------------------------------------------------------------------

    def _apply_sizes(self) -> None:
        if self._tree is None:
            return
        for splitter, path in self._splitters:
            node = dl.get(self._tree, path)
            total = (splitter.height() if splitter.orientation() == Qt.Orientation.Vertical else splitter.width()) \
                - splitter.handleWidth()
            if total <= 0:
                continue
            a, b = dl.sizes_for(node["size"], total)
            splitter.setSizes([a, b])

    def _apply_sizes_later(self) -> None:
        if self._sizes_dirty and self.isVisible():
            self._apply_sizes()
            self._sizes_dirty = False
        elif self._sizes_dirty:
            QTimer.singleShot(50, self._apply_sizes_later)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._sizes_dirty:
            self._apply_sizes()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._sizes_dirty:
            QTimer.singleShot(0, self._apply_sizes_later)

    def _splitter_moved(self, splitter: QSplitter) -> None:
        """El usuario arrastró un asa: se guarda el tamaño respetando si esa división es fija o proporcional."""
        if self._tree is None or self._restore is not None:
            return
        sizes = splitter.sizes()
        total = sum(sizes)
        if len(sizes) == 2 and total > 0:
            self._tree = dl.set_size(self._tree, str(splitter.property("path") or ""), sizes[0], total)
            self._sizes_dirty = False
            self._changed()

    def _changed(self) -> None:
        self._notify.start()

    # ---- paneles: abrir, cerrar, mover -------------------------------------------------------------

    def _apply(self, tree: Optional[dict], emit_panels: bool = True) -> None:
        if self._restore is not None:                    # cualquier cambio de estructura sale primero del modo maximizado
            self._restore = None
        self._show(tree)
        if emit_panels:
            self.panels_changed.emit()
        self._changed()

    def open_panel(self, key: str, near: Optional[str] = None) -> None:
        """Abre el panel (si estaba cerrado) y lo trae al frente."""
        if key not in self._panels:
            return
        full = self._full()
        if self.is_maximized() and dl.contains(full, key):
            self._apply(dl.activate(full, key), emit_panels=False)
            return
        tree = dl.open_panel(full, key, near)
        if dl.contains(full, key):                       # ya estaba abierto: solo cambiar de pestaña, sin reconstruir todo
            self._activate_in_place(key, tree)
            return
        self._apply(tree)

    def _activate_in_place(self, key: str, tree: dict) -> None:
        self._tree = tree
        for g in self._groups:
            if key in g.keys:
                g.tabbar.setCurrentIndex(g.keys.index(key))
        self._changed()

    def close_panel(self, key: str) -> None:
        if not self.is_open(key):
            return
        self._apply(dl.close(self._full(), key))

    def close_group(self, key: str) -> None:
        if self.is_open(key):
            self._apply(dl.close_group(self._full(), key))

    def toggle_panel(self, key: str) -> None:
        if self.is_open(key):
            self.close_panel(key)
        else:
            self.open_panel(key)

    def toggle_maximize(self, key: str) -> None:
        """Maximiza el grupo de ese panel dentro del área (otra vez lo devuelve a su sitio)."""
        if self._restore is not None:
            full, self._restore = self._restore, None
            self._show(full)
            self._changed()
            return
        full = self._tree
        if full is None or not dl.contains(full, key) or dl.is_tabs(full):
            return
        self._restore = full
        self._show(dl.maximized(full, key))

    def group_activated(self, group: DockGroup) -> None:
        """Cambió la pestaña visible de un grupo: se anota en el árbol."""
        if self._tree is None:
            return
        for path, node in dl.groups(self._tree):
            if node["panels"] == group.keys:
                node["active"] = group.tabbar.currentIndex()
        if self._restore is not None:
            for path, node in dl.groups(self._restore):
                if node["panels"] == group.keys:
                    node["active"] = group.tabbar.currentIndex()
        self._changed()

    # ---- arrastrar y soltar pestañas -----------------------------------------------------------------

    def begin_drag(self) -> None:
        for g in self._groups:
            g.show_overlay()

    def end_drag(self) -> None:
        for g in self._groups:
            g.hide_overlay()

    def _move(self, key: str, target: str, zone: str, index: Optional[int] = None) -> None:
        full = self._full()
        if full is None or not dl.contains(full, key) or not dl.contains(full, target):
            return
        new = dl.move(full, key, target, zone, index)
        if new != full:
            self._apply(new, emit_panels=False)

    def drop_on_group(self, key: str, group: DockGroup, zone: str) -> None:
        target = next((k for k in group.keys if k != key), group.keys[0] if group.keys else "")
        if target:
            QTimer.singleShot(0, lambda: self._move(key, target, zone))

    def drop_on_tabs(self, key: str, group: DockGroup, index: int) -> None:
        target = next((k for k in group.keys if k != key), group.keys[0] if group.keys else "")
        if not target:
            return
        if key in group.keys:                            # reordenar: el índice cuenta las pestañas con `key` aún dentro
            old = group.keys.index(key)
            index = index - 1 if index > old else index
        QTimer.singleShot(0, lambda: self._move(key, target, "center", index))

    # ---- foco ------------------------------------------------------------------------------------------

    def _focus_changed(self, old, new) -> None:
        widget = new
        group: Optional[DockGroup] = None
        for _ in range(64):
            if widget is None:
                break
            if isinstance(widget, DockGroup) and widget.host is self:
                group = widget
                break
            widget = widget.parentWidget()
        if group is None or group is self._focused:
            return
        for g in self._groups:
            if g.property("focused"):
                self._set_focused(g, False)
        self._focused = group
        self._set_focused(group, True)

    @staticmethod
    def _set_focused(group: DockGroup, on: bool) -> None:
        try:
            group.setProperty("focused", on)
            style = group.style()
            for w in (group, group.tabbar):
                style.unpolish(w)
                style.polish(w)
            group.update()
        except RuntimeError:                              # el grupo ya se destruyó al reconstruir
            pass

    def key_at(self, global_pos) -> str:
        """El panel visible del grupo que está bajo un punto de la pantalla ("" si no hay)."""
        widget = QApplication.widgetAt(global_pos)
        for _ in range(64):                               # la cadena de padres es corta; el límite evita bucles raros
            if widget is None:
                break
            if isinstance(widget, DockGroup) and widget.host is self:
                return widget.current_key()
            widget = widget.parentWidget()
        return ""

    def focused_key(self) -> str:
        g = self._focused
        try:
            return g.current_key() if g is not None else ""
        except RuntimeError:
            return ""
