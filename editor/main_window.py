"""
Ventana principal de Cat Cinema Studio Pro (Qt).

Disposición de Edición: arriba ORIGEN (con Controles de efectos y Mezclador en pestañas) | PROGRAMA |
PROPIEDADES; abajo PROYECTO | HERRAMIENTAS | SECUENCIA | MEDIDORES. Los paneles son del sistema propio de `dock_host`:
se cierran, se arrastran a otro grupo o a un borde y se redimensionan por cualquier divisor.
Barra superior (páginas al centro, Exportar a la derecha), menús, atajos, guardado y exportación.
La lógica de edición vive en Controller / pyedit.project (sin Qt); aquí solo se cablea.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import List, Optional, Sequence, Union

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QStackedWidget, QFileDialog, QFrame, QInputDialog, QMainWindow, QMessageBox,
                               QScrollArea, QVBoxLayout, QWidget)

from pyedit import EditorError, catai, hardware
from pyedit.media import MediaCache
from pyedit.kinds import FILE_BASED, PICTURE
from pyedit.project import EPS, is_image
from pyedit.proxy import PROXY_HEIGHTS, ProxyManager, proxyable

from . import autosave, branding
from .controller import Controller
from . import enhance_logic
from .dialogs import (APP_TITLE, ExportDialog, SequenceDialog, SettingsDialog, SpeedDialog, show_about,
                      show_media_info, show_shortcuts)
from .export_logic import safe_filename, unique_path
from .effect_controls import EffectControls
from .inspector import InspectorPanel
from .monitors import PlaybackEngine, ProgramMonitor, SourceMonitor
from .panels import ProjectPanel
from .native_panels import (EffectsPanel, GraphicsPanel, HistoryPanel, InfoPanel, MarkersPanel, MediaBrowserPanel)
from .color_panel import ColorPanel
from .fx_controls import FxControls
from . import dock_logic as dl
from .dock_host import DockHost
from .header_bar import AppHeader
from .import_page import ImportPage
from .text_panel import TextPanel
from .mixer_panel import MetersPanel, MixerPanel
from .essential_panel import EssentialSoundPanel
from .presets import PresetStore
from . import fx_logic, preview_logic, shortcuts_logic
from .studio_state import (MEDIA_EXTS, PROJECT_EXT, Settings, UserLists, app_data_dir, find_replacements,
                           missing_media, target_track)
from . import icons
from . import theme as theme_mod
from .theme import accent_colors, build_stylesheet
from .timeline_widget import TimelinePanel
from .tools_panel import ToolsPanel

Keys = Union[str, Sequence[str]]


class MainWindow(QMainWindow):
    _preview_progress = Signal(float)
    _preview_done = Signal(object, str)
    _proxy_hint = Signal(list)                 # videos pesados para este equipo (se miran en segundo plano al importar)

    def __init__(self, data_dir: Optional[str] = None, icon_path: Optional[str] = None):
        super().__init__()
        self.data_dir = data_dir or app_data_dir()
        self.settings = Settings(os.path.join(self.data_dir, "settings.json"))
        theme_mod.set_active(str(self.settings.get("theme")))     # antes de crear los paneles: toman de aquí su acento
        self.lists = UserLists(self.data_dir)
        self.cache = MediaCache(os.path.join(self.data_dir, "cache"))
        self.proxies = ProxyManager(os.path.join(self.data_dir, "proxies"), int(self.settings.get("proxy_height", 540)),
                                    mode=lambda: str(self.settings.get("encoder_mode", "auto")))
        self.use_proxies = bool(self.settings.get("use_proxies", False))
        self.controller = Controller()
        self.controller.auto_sequence = True            # el primer video fija la resolución y los fps
        self.controller.snap_enabled = bool(self.settings.get("snap", True))
        self.host = None
        self.workspace = dl.DEFAULT_WORKSPACE
        self.page = dl.DEFAULT_WORKSPACE            # lo que se ve: un espacio de trabajo o la página Importar

        hardware.start_detection()                      # busca GPU NVIDIA / NVENC en segundo plano
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        from .tools_host import ToolsHost
        self.tools_host = ToolsHost(self, root)          # plugins + conexión para agentes de IA (menú Herramientas)
        self.plugins = self.tools_host.plugins
        self.setAcceptDrops(True)
        if icon_path and os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.resize(1500, 900)

        self.engine = PlaybackEngine(self.controller, self)
        self.source = SourceMonitor(self.settings, self.lists, cache=self.cache, theme=str(self.settings.get("theme")))
        self.program = ProgramMonitor(self.controller, self.engine, self.settings)
        from .scratch_overlay import ScratchOverlay
        catai.add_search_dir(os.path.join(self.data_dir, "catai"))     # modelos de Cat AI (si no van junto al programa)
        self.scratch = ScratchOverlay(self.controller, self.program.stage,          # herramienta Scratching Cat
                                      os.path.join(self.data_dir, "cache", "scratch"), self.program.transform)
        from .track_overlay import TrackOverlay
        self.tracker = TrackOverlay(self.controller, self.program.stage, self.program.transform)   # seguimiento
        from .text_tool import TextToolOverlay
        self.text_tool = TextToolOverlay(self.controller, self.program.stage, self.program.transform)   # Texto (T)
        self.program.transform.on_double_click = self._text_double_click
        self.program.transform.text_mover = self.text_tool               # agarrar un texto y moverlo con el ratón
        self.timeline = TimelinePanel(self.controller, self.cache, str(self.settings.get("theme")))
        self.timeline.canvas.follow_playhead = bool(self.settings.get("follow_playhead", True))
        self.timeline.set_snap(self.controller.snap_enabled)
        theme = str(self.settings.get("theme"))
        self.presets = PresetStore(self.data_dir)
        self.project_panel = ProjectPanel(self.controller, self.cache)
        self.browser = MediaBrowserPanel(self.controller, self.cache)
        from pyedit import transitions as _tr
        self.fx_panel = EffectsPanel(self.presets, list(_tr.TRANSITIONS))
        self.markers_panel = MarkersPanel(self.controller, theme)
        self.history_panel = HistoryPanel(self.controller)
        self.info_panel = InfoPanel(self.controller)
        from . import inspector_logic as _il
        from .info_panels import EventsPanel, MetadataPanel, NotesPanel, ProgressPanel, TimecodePanel
        self.event_log = _il.EventLog()                        # avisos y errores del programa (panel Eventos)
        self.jobs = _il.JobBoard()                             # trabajos en segundo plano (panel Progreso)
        logging.getLogger().addHandler(_il.LogHandler(self.event_log))
        self.timecode_panel = TimecodePanel(self.controller, self._source_timecode_info,
                                           lambda: self.host is not None and self.host.focused_key() == "source")
        self.metadata_panel = MetadataPanel(self.controller)
        self.notes_panel = NotesPanel(self.controller)
        self.events_panel = EventsPanel(self.event_log)
        self.progress_panel = ProgressPanel(self.jobs)
        from .scopes_panel import ScopesPanel
        self.scopes_panel = ScopesPanel(lambda: self.program.scope_frame(), lambda: self.settings.get("scopes_state", {}),
                                        lambda d: self.settings.set("scopes_state", d))
        self.graphics_panel = GraphicsPanel(self.controller)
        self.inspector = InspectorPanel(self.controller)
        self.inspector.set_collapsed(self.settings.get("props_collapsed", []))
        self.inspector.collapsed_changed.connect(lambda keys: self.settings.set("props_collapsed", keys))
        self.effects = EffectControls(self.controller)
        self.fx_controls = FxControls(self.controller)
        self.color_panel = ColorPanel(self.controller, os.path.join(self.data_dir, "cache", "looks"))
        self.controls_panel = self._scrolling(self.effects, self.fx_controls)      # Controles de efectos
        self.props_panel = self._scrolling(self.inspector)                         # Propiedades
        self.essential = EssentialSoundPanel(self.controller)
        self.essential_panel = self._scrolling(self.essential)                     # Sonido esencial (baja: desplaza)
        self.mixer_panel = MixerPanel(self.controller, self.cache)
        self.meters_panel = MetersPanel(self.controller, self.cache)
        self.text_panel = TextPanel(self.controller)
        self.cliptools_panel = self._scrolling(self._build_clip_tools())          # Herramientas del clip
        self._preview_busy = False
        self.tools = ToolsPanel(self.controller, self._tools_snap, self.add_text)
        self.program.proxy_resolver = lambda path: self.proxies.resolve(path, self.use_proxies)
        self.program.btn_proxy.setChecked(self.use_proxies)
        self._proxy_timer = QTimer(self)
        self._proxy_timer.setInterval(1500)
        self._proxy_timer.timeout.connect(self._poll_proxies)
        self._proxy_timer.start()

        self._build_layout()
        self._build_menus()
        self.apply_shortcut_overrides()
        self._wire()
        self._apply_theme()
        enhance_logic.apply_weight_folders(self.settings, self.data_dir)
        self._restore_window()
        self.source.set_queue(self.controller.project.media)
        self._on_event("title")
        self._update_actions()
        self.statusBar().showMessage("Cat Cinema Studio Pro listo. Importa medios con Ctrl+I o arrástralos a la ventana.")
        self.tools_host.start_agents_if_wanted()        # solo si la persona la dejó encendida
        # copias automáticas: la marca de sesión dice si la vez anterior el programa se cerró mal
        self._crashed_sessions = autosave.begin_session(self.data_dir)
        self._autosave_blob = ""
        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self.autosave_now)
        self.apply_autosave_interval()
        logging.info("Cat Cinema Studio Pro iniciado.")

    # ======================================================================
    # Construcción
    # ======================================================================

    def _build_clip_tools(self) -> QWidget:
        """La pestaña «Herramientas del clip»: las acciones del menú Clip que más se usan, a un clic."""
        from .clip_tools_panel import ClipToolsPanel, track_ai_box
        self.track_ai_box = track_ai_box(True, lambda on: self.act_track_ai.setChecked(on))
        actions = {"scratch": lambda: self.controller.set_tool("scratch"),
                   "follow": lambda: self.tracker.start("follow"), "stabilize": self.stabilize,
                   "track": self.track_object, "link": self.link_to_tracking,
                   "reframe": lambda: self.auto_reframe(), "fill": self.fill_frame,
                   "eyedropper": self.start_eyedropper, "color": lambda: self.host.open_panel("color"),
                   "speed": self.speed_dialog, "freeze": self.freeze_frame, "subtitles": self.auto_subtitles,
                   "easycap": self.easycap, "clear_fx": self.clear_clip_effects,
                   "clear_trans": self.clear_transitions, "toggle": self.toggle_enable}
        self.clip_tools = ClipToolsPanel(self.controller, self.fx_controls, actions, self.settings, self.track_ai_box)
        return self.clip_tools

    def track_object(self) -> None:
        """Video seleccionado: se analiza el objeto y se guarda el seguimiento. Texto o clip: se pega al video de
        debajo (y el seguimiento también queda guardado)."""
        clip = self.controller.inspected_clip()
        self.tracker.start("track" if clip is not None and clip.kind == "video" else "follow")

    def link_to_tracking(self, ids, clip_id: str, track_id: str) -> None:
        linked, skipped = self.tracker.link(ids, clip_id, track_id)
        if linked:
            extra = f" ({skipped} no coinciden en el tiempo con ese video)" if skipped else ""
            self._say(f"{linked} clip(s) vinculado(s) al seguimiento: se mueven con el objeto{extra}.")
        elif skipped:
            self._say("Los clips seleccionados no coinciden en el tiempo con el video del seguimiento.")
        else:
            self._say("Selecciona uno o varios textos o clips para vincularlos al seguimiento.")

    def stabilize(self) -> None:
        """Estabilizar con los ajustes de la pestaña Herramientas (modo Fijo/Suave y recorte de bordes)."""
        smooth = float(self.settings.get("stab_smooth", 0.0) or 0.0)
        self.tracker.stab_smooth, self.tracker.stab_crop = smooth, bool(self.settings.get("stab_crop", True))
        self.tracker.start("stabilize")

    @staticmethod
    def _scrolling(*widgets: QWidget) -> QScrollArea:
        """Varios paneles uno debajo del otro dentro de un área con desplazamiento (Controles del clip)."""
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        for w in widgets:
            lay.addWidget(w)
        lay.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(host)
        return area

    def _build_layout(self) -> None:
        """Barra superior + el área de paneles (DockHost). La disposición concreta la pone `set_workspace`."""
        self.header = AppHeader()
        panels = {"project": self.project_panel, "browser": self.browser, "info": self.info_panel, "effects": self.fx_panel,
                  "markers": self.markers_panel, "history": self.history_panel, "source": self.source,
                  "controls": self.controls_panel, "mixer": self.mixer_panel, "program": self.program,
                  "timeline": self.timeline, "tools": self.tools, "meters": self.meters_panel, "props": self.props_panel,
                  "graphics": self.graphics_panel, "essential": self.essential_panel, "color": self.color_panel,
                  "text": self.text_panel, "timecode": self.timecode_panel, "metadata": self.metadata_panel,
                  "notes": self.notes_panel, "events": self.events_panel, "progress": self.progress_panel,
                  "scopes": self.scopes_panel, "cliptools": self.cliptools_panel}
        self.host = DockHost(panels)
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        # La página «Importar» ocupa toda la ventana; las demás son el área de paneles.
        self.import_page = ImportPage()
        self.import_page.card_clicked.connect(self._import_card)
        self.import_page.recent_clicked.connect(self._import_recent)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.host)
        self.stack.addWidget(self.import_page)
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.header.page_selected.connect(self.set_workspace)
        self.header.export_clicked.connect(self.export_dialog)
        self.host.layout_changed.connect(self._layout_changed)
        self._setup_updater()

    # ---- espacios de trabajo ---------------------------------------------------------------------------

    def _saved_workspaces(self) -> dict:
        data = self.settings.get("workspaces_saved", {})
        return data if isinstance(data, dict) else {}

    def _auto_layouts(self) -> dict:
        if self.settings.get("dock_version", 1) != dl.LAYOUT_VERSION:   # disposiciones de fábrica nuevas: estrenarlas
            self.settings.set("dock_auto", {})
            self.settings.set("dock_version", dl.LAYOUT_VERSION)
        data = self.settings.get("dock_auto", {})
        return data if isinstance(data, dict) else {}

    def _remember_layout(self) -> None:
        """Guarda la disposición de ahora como la del espacio de trabajo actual (se recupera al volver y al reabrir)."""
        tree = self.host.tree() if self.host is not None else None
        if tree is not None:
            auto = dict(self._auto_layouts())
            auto[self.workspace] = tree
            self.settings.set("dock_auto", auto)

    def _layout_changed(self) -> None:
        self._remember_layout()

    def set_workspace(self, name: str, fresh: bool = False) -> None:
        """Cambia de espacio de trabajo. Cada uno recuerda la disposición que le diste; `fresh` vuelve a la guardada/de fábrica."""
        if name == "Exportar":
            self.export_dialog()
            return
        if name == "Importar":                    # página completa de importación: los paneles quedan como estaban
            self.import_page.set_recent([p for p in self.lists.recent_projects if os.path.exists(p)])
            self.stack.setCurrentWidget(self.import_page)
            self.page = name
            self.header.set_page(name)
            self.settings.set("workspace", name)
            return
        self.stack.setCurrentWidget(self.host)
        self.page = name
        saved = self._saved_workspaces()
        if name not in dl.workspace_names(saved):
            name = dl.DEFAULT_WORKSPACE
        if self.host.tree() is not None and name != self.workspace:
            self._remember_layout()
        tree = None if fresh else self._auto_layouts().get(name)
        if tree is None or dl.repair(tree) is None:
            tree = dl.layout_of(name, saved)
        self.workspace = name
        self.host.set_tree(tree)
        self.header.set_page(name)
        self.settings.set("workspace", name)
        p = self.controller.project
        if name == "Vertical" and p.width > p.height:
            self._say("Espacio de trabajo: Vertical. La secuencia es horizontal: «Secuencia → Convertir en vertical "
                      "9:16» la pasa a 1080×1920 y reencuadra los clips.")
        else:
            self._say(f"Espacio de trabajo: {name}")

    def set_page(self, name: str) -> None:
        """Compatibilidad: las páginas son espacios de trabajo."""
        self.set_workspace(name)

    def reset_layout(self) -> None:
        """Devuelve el espacio de trabajo actual a su disposición guardada (o de fábrica)."""
        self.set_workspace(self.workspace, fresh=True)

    def save_workspace_changes(self) -> None:
        tree = self.host.tree()
        if tree is None:
            return
        saved = dict(self._saved_workspaces())
        saved[self.workspace] = tree
        self.settings.set("workspaces_saved", saved)
        self.settings.save()
        self._say(f"Cambios guardados en el espacio de trabajo «{self.workspace}».")

    def save_workspace_as(self) -> None:
        text, ok = QInputDialog.getText(self, "Guardar como nuevo espacio de trabajo", "Nombre:", text="Mi espacio de trabajo")
        if not ok:
            return
        saved = dict(self._saved_workspaces())
        try:
            name = dl.check_new_name(text, saved)
        except ValueError as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return
        tree = self.host.tree()
        if tree is None:
            return
        saved[name] = tree
        self.settings.set("workspaces_saved", saved)
        self.settings.save()
        self._remember_layout()
        self.workspace = name
        self._remember_layout()
        self.header.set_page(name)
        self.settings.set("workspace", name)
        self._say(f"Espacio de trabajo «{name}» guardado.")

    def edit_workspaces(self) -> None:
        """Renombrar o borrar los espacios de trabajo del usuario (en uno de fábrica, descarta tus cambios)."""
        saved = dict(self._saved_workspaces())
        names = [n for n in dl.workspace_names(saved) if n in saved]
        if not names:
            QMessageBox.information(self, APP_TITLE, "Todavía no guardaste ningún espacio de trabajo.\n"
                                    "Usa «Guardar como nuevo espacio de trabajo…» o «Guardar cambios».")
            return
        name, ok = QInputDialog.getItem(self, "Editar espacios de trabajo", "Espacio de trabajo:", names, 0, False)
        if not ok:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Editar espacios de trabajo")
        box.setText(f"«{name}»")
        rename_b = None
        if not dl.is_builtin(name):
            rename_b = box.addButton("Renombrar…", QMessageBox.ButtonRole.ActionRole)
        delete_b = box.addButton("Descartar mis cambios" if dl.is_builtin(name) else "Eliminar", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        try:
            if clicked is rename_b and rename_b is not None:
                new, ok2 = QInputDialog.getText(self, "Renombrar", "Nuevo nombre:", text=name)
                if not ok2:
                    return
                saved = dl.rename(saved, name, new)
                if self.workspace == name:
                    self.workspace = " ".join(new.split())
            elif clicked is delete_b:
                saved = dl.delete(saved, name)
                if self.workspace == name and not dl.is_builtin(name):
                    self.settings.set("workspaces_saved", saved)
                    self.set_workspace(dl.DEFAULT_WORKSPACE)
            else:
                return
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return
        self.settings.set("workspaces_saved", saved)
        self.settings.save()
        self._say("Espacios de trabajo actualizados.")

    # ---- paneles -------------------------------------------------------------------------------------

    def show_dock(self, key: str) -> None:
        """Abre el panel (si estaba cerrado) y lo trae al frente."""
        self.host.open_panel(key)

    def toggle_panel(self, key: str) -> None:
        self.host.toggle_panel(key)

    def maximize_panel(self) -> None:
        """`: maximiza el panel bajo el cursor o vuelve a la disposición anterior."""
        if self.host.is_maximized():
            self.host.toggle_maximize("")
            return
        key = self.host.key_at(QCursor.pos()) or self.host.focused_key()
        if key:
            self.host.toggle_maximize(key)

    def _tools_snap(self, on: bool) -> None:
        self.timeline.set_snap(on)
        self._say("Imán " + ("activado" if on else "desactivado"))

    def _act(self, menu, text: str, slot, shortcut: Optional[Keys] = None) -> QAction:
        act = QAction(text, self)
        keys = [] if not shortcut else ([shortcut] if isinstance(shortcut, str) else list(shortcut))
        if keys:
            act.setShortcuts([QKeySequence(k) for k in keys])
        act.triggered.connect(lambda checked=False, f=slot: f())
        menu.addAction(act)
        ident = f"{menu.title().replace('&', '')}/{text}"
        self._shortcut_actions[ident] = act
        self._shortcut_defaults[ident] = list(keys)
        return act

    def _build_menus(self) -> None:
        """Menús y atajos (los de siempre en los editores de video)."""
        self._shortcut_actions = {}
        self._shortcut_defaults = {}
        bar = self.menuBar()
        c = self.controller

        m = bar.addMenu("&Archivo")
        self._act(m, "Nuevo proyecto…", self.new_project, "Ctrl+Alt+N")
        self._act(m, "Abrir proyecto…", self.open_project_dialog, "Ctrl+O")
        self._act(m, "Abrir una copia automática…", self.open_autosave_dialog)
        self.menu_recent_projects = m.addMenu("Abrir proyecto reciente")
        self.menu_recent_projects.aboutToShow.connect(self._fill_recent_projects)
        self.act_save = self._act(m, "Guardar", self.save_project, "Ctrl+S")
        self._act(m, "Guardar como…", self.save_project_as, "Ctrl+Shift+S")
        self._act(m, "Guardar una copia…", self.save_copy, "Ctrl+Alt+S")
        self.act_revert = self._act(m, "Revertir al último guardado", self.revert_project)
        m.addSeparator()
        self._act(m, "Importar…", self.import_media_dialog, "Ctrl+I")
        self.menu_recent_media = m.addMenu("Importar medio reciente")
        self.menu_recent_media.aboutToShow.connect(self._fill_recent_media)
        self._act(m, "Volver a enlazar medios que faltan…", self.relink_missing)
        m.addSeparator()
        sub = m.addMenu("Exportar")
        self._act(sub, "Medios (video)…", self.export_dialog, "Ctrl+M")
        self._act(sub, "Fotograma actual como imagen…", self.export_frame, "Ctrl+Shift+E")
        sub.addSeparator()
        self._act(sub, "Lista de edición EDL (CMX 3600)…", lambda: self.export_interchange("edl"))
        self._act(sub, "OpenTimelineIO (.otio)…", lambda: self.export_interchange("otio"))
        self._act(sub, "XML de línea de tiempo (.xml)…", lambda: self.export_interchange("xml"))
        sub.addSeparator()
        self._act(sub, "Subtítulos (.srt / .vtt)…", lambda: self.show_dock("text") or self.text_panel.export_srt())
        self._act(sub, "Marcadores (.csv)…", self.export_markers_csv)
        sub = m.addMenu("Importar desde otro editor")
        self._act(sub, "EDL u OpenTimelineIO como secuencia…", self.import_interchange)
        m.addSeparator()
        self._act(m, "Salir", self.close, "Ctrl+Q")

        m = bar.addMenu("&Edición")
        self.act_undo = self._act(m, "Deshacer", c.undo, "Ctrl+Z")
        self.act_redo = self._act(m, "Rehacer", c.redo, "Ctrl+Shift+Z")
        m.addSeparator()
        self.act_cut = self._act(m, "Cortar", c.cut_selection, "Ctrl+X")
        self.act_copy = self._act(m, "Copiar", c.copy_selection, "Ctrl+C")
        self.act_paste = self._act(m, "Pegar", c.paste, "Ctrl+V")
        self.act_paste_insert = self._act(m, "Pegar insertando", c.paste_insert, "Ctrl+Shift+V")
        m.addSeparator()
        self.act_delete = self._act(m, "Borrar", c.delete_selection, ["Delete", "Backspace"])
        self.act_ripple = self._act(m, "Borrar y cerrar el hueco (ripple)",
                                    lambda: c.delete_selection(ripple=True), "Shift+Delete")
        m.addSeparator()
        self._act(m, "Seleccionar todo", self.select_all, "Ctrl+A")
        self._act(m, "Deseleccionar todo", lambda: c.select([]), "Ctrl+Shift+A")
        m.addSeparator()
        self._act(m, "Atajos de teclado…", self.customize_shortcuts, "Ctrl+Alt+K")
        self._act(m, "Preferencias…", self.open_settings, "Ctrl+,")

        m = bar.addMenu("&Clip")
        self._act(m, "Insertar", lambda: self.source.request_insert(True), ",")
        self._act(m, "Sobrescribir", lambda: self.source.request_insert(False), ".")
        m.addSeparator()
        self._act(m, "Enlazar / desenlazar video y audio", self.toggle_link, "Ctrl+L")
        self._act(m, "Activar / desactivar clip", self.toggle_enable, "Shift+E")
        a_fill = self._act(m, "Rellenar el cuadro (sin bandas negras)", self.fill_frame)
        self._act(m, "Reencuadre automático: seguir a las personas", lambda: self.auto_reframe())
        sub = m.addMenu("Empujar")
        self._act(sub, "Un fotograma a la izquierda", lambda: self.controller.nudge(-1), "Alt+Left")
        self._act(sub, "Un fotograma a la derecha", lambda: self.controller.nudge(1), "Alt+Right")
        self._act(sub, "Cinco fotogramas a la izquierda", lambda: self.controller.nudge(-5), "Alt+Shift+Left")
        self._act(sub, "Cinco fotogramas a la derecha", lambda: self.controller.nudge(5), "Alt+Shift+Right")
        m.addSeparator()
        self._act(m, "Añadir texto en el cabezal", self.add_text)
        m.addSeparator()
        self._act(m, "Anidar…", self.timeline.canvas.nest_selection)
        self._act(m, "Abrir la secuencia anidada", self.open_selected_nest)
        self._act(m, "Desanidar (devolver a las pistas)", self.unnest_selected)
        m.addSeparator()
        a_color = self._act(m, "Cat Color: corregir el color del clip…", lambda: self.set_page("Color"))
        self._act(m, "Croma: quitar un color con el gotero", self.start_eyedropper)
        a_scratch = self._act(m, "Scratching Cat: recortar un sujeto con seguimiento", lambda: self.controller.set_tool("scratch"))
        a_follow = self._act(m, "Seguir un objeto con este clip…", lambda: self.tracker.start("follow"), "Ctrl+Alt+T")
        a_stab = self._act(m, "Estabilizar este clip…", self.stabilize)
        self.act_track_ai = m.addAction("Seguimiento con Cat AI (más robusto, más lento)")
        self.act_track_ai.setCheckable(True)
        self.act_track_ai.setChecked(True)
        self.act_track_ai.setToolTip("Cat AI vigila que el seguimiento no se salga del objeto (cambios de forma, "
                                     "acercamientos, giros). Sin él, el seguimiento clásico es mucho más rápido.")
        self.act_track_ai.toggled.connect(lambda on: setattr(self.tracker, "use_ai", on))
        self.act_track_ai.toggled.connect(self.track_ai_box.setChecked)          # la misma casilla en las dos partes
        a_clear = self._act(m, "Quitar todos los efectos del clip", self.clear_clip_effects)
        self._act(m, "Quitar las transiciones del clip", self.clear_transitions)
        m.addSeparator()
        a_rename = self._act(m, "Renombrar el clip…", self.rename_clip, "F2")
        a_speed = self._act(m, "Velocidad / duración…", self.speed_dialog, "Ctrl+R")
        a_freeze = self._act(m, "Añadir fotograma congelado en el cabezal", self.freeze_frame, "Ctrl+Shift+F")
        m.addSeparator()
        a_info = self._act(m, "Información del medio…", self.show_media_info, "Ctrl+Shift+I")
        # las mismas acciones en el clic derecho sobre un clip (con sus atajos), como en cualquier editor; cada una
        # solo aparece en los clips a los que se aplica (un texto no se estabiliza, un audio no tiene fotogramas…)
        for act, kinds in ((a_speed, ("video", "audio")), (a_freeze, ("video",)), (a_fill, ("video", "image")),
                           (a_color, PICTURE), (a_scratch, ("video",)), (a_follow, ("video", "image", "text")),
                           (a_stab, ("video",))):
            act.setProperty("clip_kinds", ",".join(kinds))
        a_clip_info = QAction("Información del medio…", self)  # la del clip pulsado (no la del Origen)
        a_clip_info.triggered.connect(lambda checked=False: self.show_media_info(prefer_clip=True))
        a_clip_info.setProperty("clip_kinds", ",".join(FILE_BASED))
        self.timeline.canvas.clip_actions = [a_rename, a_speed, a_freeze, None, a_fill, a_color, a_scratch, a_follow,
                                             a_stab, a_clear, None, a_clip_info]
        m.addSeparator()
        self._act(m, "Crear proxies de los medios del proyecto", self.make_proxies)
        self.act_proxy = QAction("Usar proxies en el programa", self)
        self.act_proxy.setCheckable(True)
        self.act_proxy.setChecked(self.use_proxies)
        self.act_proxy.triggered.connect(lambda checked=False: self.set_use_proxies(self.act_proxy.isChecked()))
        m.addAction(self.act_proxy)

        m = bar.addMenu("&Secuencia")
        self._act(m, "Configuración de la secuencia…", self.sequence_settings)
        self._act(m, "Ajustar la secuencia al medio seleccionado", self.match_sequence_to_media)
        self._act(m, "Montaje automático con EasyCut…", self.easycut)
        self._act(m, "Convertir en vertical 9:16 (Shorts, Reels, TikTok)", self.make_vertical)
        m.addSeparator()
        self._act(m, "Renderizar vista previa (Ctrl+Intro)", self.render_preview, ["Ctrl+Return", "Ctrl+Enter"])
        self.act_use_preview = QAction("Usar la vista previa renderizada", self)
        self.act_use_preview.setCheckable(True)
        self.act_use_preview.setChecked(True)
        self.act_use_preview.triggered.connect(lambda checked=False: self.set_use_preview(self.act_use_preview.isChecked()))
        m.addAction(self.act_use_preview)
        m.addSeparator()
        self._act(m, "Añadir capa de ajuste", self.timeline.canvas.add_adjustment_layer)
        self._act(m, "Volver a la secuencia de fuera", self.timeline.close_nest)
        m.addSeparator()
        self._act(m, "Añadir pista de video", lambda: self.timeline.canvas.add_track("video"))
        self._act(m, "Añadir pista de audio", lambda: self.timeline.canvas.add_track("audio"))
        self._act(m, "Eliminar pistas vacías de más", self.remove_spare_tracks)
        m.addSeparator()
        self._act(m, "Añadir edición (cortar)", c.split_at_playhead, "Ctrl+K")
        self._act(m, "Añadir edición a todas las pistas", c.add_edit_all_tracks, "Ctrl+Shift+K")
        self._act(m, "Recorte ripple: anterior hasta el cabezal", self.ripple_trim_previous, "Q")
        self._act(m, "Recorte ripple: siguiente desde el cabezal", self.ripple_trim_next, "W")
        self._act(m, "Extender la edición seleccionada hasta el cabezal", self.extend_edit, "E")
        m.addSeparator()
        self._act(m, "Cerrar el hueco bajo el cabezal", self.close_gap, "Ctrl+Alt+Backspace")
        self._act(m, "Cerrar todos los huecos de la pista", lambda: self.close_gap(True))
        m.addSeparator()
        self._act(m, "Levantar (deja hueco)", self.lift_range, ";")
        self._act(m, "Extraer (cierra el hueco)", self.extract_range, "'")
        m.addSeparator()
        self._act(m, "Acercar", lambda: self.timeline.canvas.zoom(1.25), ["=", "Ctrl+="])
        self._act(m, "Alejar", lambda: self.timeline.canvas.zoom(0.8), ["-", "Ctrl+-"])
        self._act(m, "Ajustar la secuencia al ancho", self.timeline.canvas.fit, "\\")
        m.addSeparator()
        sub = m.addMenu("Herramientas")
        self._act(sub, "Selección", lambda: c.set_tool("select"), "V")
        self._act(sub, "Selección de pista hacia adelante", lambda: c.set_tool("track_forward"), "A")
        self._act(sub, "Edición ripple", lambda: c.set_tool("ripple"), "B")
        self._act(sub, "Edición rolling", lambda: c.set_tool("rolling"), "N")
        self._act(sub, "Rate stretch", lambda: c.set_tool("rate"), "R")
        self._act(sub, "Cuchilla", lambda: c.set_tool("razor"), "C")
        self._act(sub, "Slip (cambia qué parte del archivo se ve)", lambda: c.set_tool("slip"), "Y")
        self._act(sub, "Slide (mueve el clip entre sus vecinos)", lambda: c.set_tool("slide"), "U")
        self._act(sub, "Mano", lambda: c.set_tool("hand"), "H")
        self._act(sub, "Zoom", lambda: c.set_tool("zoom"), "Z")
        self._act(sub, "Scratching Cat (rotoscopia con seguimiento)", lambda: c.set_tool("scratch"), "G")
        self._act(sub, "Texto (dibuja el recuadro en el monitor de Programa)", lambda: c.set_tool("text"), "T")
        self._act(sub, "Imán (activar / desactivar)", self.toggle_snap, "S")

        m = bar.addMenu("&Marcadores")
        self._act(m, "Marcar entrada", self.mark_in, "I")
        self._act(m, "Marcar salida", self.mark_out, "O")
        self._act(m, "Marcar clip", self.mark_clip, "X")
        self._act(m, "Marcar selección", c.mark_selection, "/")
        m.addSeparator()
        self._act(m, "Ir a la entrada", self.go_to_in, "Shift+I")
        self._act(m, "Ir a la salida", self.go_to_out, "Shift+O")
        self._act(m, "Borrar la entrada", self.clear_in, "Ctrl+Shift+I")
        self._act(m, "Borrar la salida", self.clear_out, "Ctrl+Shift+O")
        self._act(m, "Borrar entrada y salida", self.clear_in_out, "Ctrl+Shift+X")
        m.addSeparator()
        self._act(m, "Añadir marcador", self.add_marker, "M")
        self._act(m, "Añadir marcador de rango (1 s)", self.add_range_marker)
        self._act(m, "Añadir marcador de capítulo", lambda: self.add_marker_kind("chapter"))
        self._act(m, "Ir al marcador siguiente", self.go_to_next_marker, "Shift+M")
        self._act(m, "Ir al marcador anterior", self.go_to_prev_marker, "Ctrl+Shift+M")
        self._act(m, "Borrar marcador en el cabezal", self.delete_marker, "Ctrl+Alt+M")
        self._act(m, "Borrar todos los marcadores", c.clear_markers, "Ctrl+Alt+Shift+M")
        m.addSeparator()
        self.act_ripple_markers = QAction("Mover los marcadores con las ediciones ripple", self)
        self.act_ripple_markers.setCheckable(True)
        self.act_ripple_markers.setChecked(c.project.ripple_markers)
        self.act_ripple_markers.triggered.connect(
            lambda checked=False: c.set_ripple_markers(self.act_ripple_markers.isChecked()))
        m.addAction(self.act_ripple_markers)

        m = bar.addMenu("&Gráficos y títulos")
        self._act(m, "Nuevo texto en el cabezal", self.add_text, "Ctrl+T")
        sub = m.addMenu("Añadir plantilla")
        from . import graphics_logic as gl
        for t in gl.TEMPLATES:
            self._act(sub, t["name"], lambda k=t["key"]: self.graphics_panel.add(k))
        m.addSeparator()
        self._act(m, "Importar subtítulos (.srt) como texto…", self.import_srt_dialog)
        self._act(m, "Subtítulos automáticos con Cat AI…", self.auto_subtitles, "Ctrl+Shift+T")
        self._act(m, "Animar con EasyCap (pop)…", self.easycap)
        self._act(m, "Mostrar el panel Plantillas de gráficos", lambda: self.show_dock("graphics"))

        m = bar.addMenu("&Herramientas")
        self.menu_tools = m
        self._act(m, "Cat Clipper: los mejores momentos de un directo…", self.clipper)
        self.tools_host.build_menu(m)

        m = bar.addMenu("&Ver")
        self._act(m, "Reproducir / pausar", self.toggle_play, "Space")
        self._act(m, "Reproducir hacia atrás (J, repetir = más rápido)", lambda: self.shuttle(-1), "J")
        self._act(m, "Detener", self.stop_shuttle, "K")
        self._act(m, "Reproducir hacia adelante (L, repetir = más rápido)", lambda: self.shuttle(1), "L")
        m.addSeparator()
        self._act(m, "Un fotograma atrás", lambda: self.step(-1), "Left")
        self._act(m, "Un fotograma adelante", lambda: self.step(1), "Right")
        self._act(m, "Cinco fotogramas atrás", lambda: self.step(-1, big=True), "Shift+Left")
        self._act(m, "Cinco fotogramas adelante", lambda: self.step(1, big=True), "Shift+Right")
        self._act(m, "Ir a la edición anterior", self.program.prev_edit, "Up")
        self._act(m, "Ir a la edición siguiente", self.program.next_edit, "Down")
        self._act(m, "Ir al inicio de la secuencia", lambda: self._go(0.0), "Home")
        self._act(m, "Ir al final de la secuencia", lambda: self._go(c.project.duration), "End")
        m.addSeparator()
        self._act(m, "Fotograma de coincidencia (abre el clip en Origen)", self.match_frame, "F")
        self._act(m, "Silenciar", self.toggle_mute)
        self._act(m, "Pantalla completa del monitor activo", self.toggle_fullscreen, "Ctrl+`")

        m = bar.addMenu("&Ventana")
        ws = m.addMenu("Espacios de trabajo")
        self.menu_workspaces = ws
        self._ws_actions = {}
        for i, name in enumerate(dl.WORKSPACES, 1):
            act = self._act(ws, name, lambda n=name: self.set_workspace(n), f"Alt+Shift+{i}" if i <= 9 else None)
            act.setCheckable(True)
            self._ws_actions[name] = act
        self._ws_sep = ws.addSeparator()
        self._ws_user_actions = []
        self._act(ws, "Restablecer al espacio de trabajo guardado", self.reset_layout, "Alt+Shift+0")
        self._act(ws, "Guardar cambios en este espacio de trabajo", self.save_workspace_changes)
        self._act(ws, "Guardar como nuevo espacio de trabajo…", self.save_workspace_as)
        self._act(ws, "Editar espacios de trabajo…", self.edit_workspaces)
        ws.aboutToShow.connect(self._refresh_workspaces_menu)
        self.header.menu.aboutToShow.connect(self._fill_header_menu)
        self._act(m, "Maximizar el panel bajo el cursor", self.maximize_panel, "`")
        m.addSeparator()
        self._panel_actions = {}
        for key in dl.PANEL_KEYS:
            act = QAction(dl.title(key), self)
            act.setCheckable(True)
            act.triggered.connect(lambda checked=False, k=key: self.toggle_panel(k))
            m.addAction(act)
            self._panel_actions[key] = act
        m.aboutToShow.connect(self._refresh_panels_menu)
        m.addSeparator()
        self._act(m, "Ir al panel Proyecto", lambda: self.focus_panel("project"), "Shift+1")
        self._act(m, "Ir al monitor de Origen", lambda: self.focus_panel("source"), "Shift+2")
        self._act(m, "Ir a la Secuencia", lambda: self.focus_panel("timeline"), "Shift+3")
        self._act(m, "Ir al monitor de Programa", lambda: self.focus_panel("program"), "Shift+4")
        self._act(m, "Ir a Controles de efectos", lambda: self.focus_panel("controls"), "Shift+5")
        self._act(m, "Ir al Mezclador de pistas de audio", lambda: self.focus_panel("mixer"), "Shift+6")
        self._act(m, "Ir a Efectos", lambda: self.focus_panel("effects"), "Shift+7")
        self._act(m, "Ir al Navegador de medios", lambda: self.focus_panel("browser"), "Shift+8")

        m = bar.addMenu("A&yuda")
        self._act(m, "Atajos de teclado", lambda: show_shortcuts(self), "F1")
        self._act(m, "Personalizar atajos…", self.customize_shortcuts)
        self._act(m, "Buscar actualizaciones", lambda: self.check_updates(quiet=False))
        self._act(m, "Acerca de Cat Cinema Studio Pro", lambda: show_about(self))

    def _refresh_workspaces_menu(self) -> None:
        """Marca el espacio de trabajo actual y lista los que guardó el usuario."""
        for name, act in self._ws_actions.items():
            act.setChecked(name == self.workspace)
        for act in self._ws_user_actions:
            self.menu_workspaces.removeAction(act)
            act.deleteLater()
        self._ws_user_actions = []
        for name in dl.workspace_names(self._saved_workspaces()):
            if dl.is_builtin(name):
                continue
            act = QAction(name, self)
            act.setCheckable(True)
            act.setChecked(name == self.workspace)
            act.triggered.connect(lambda checked=False, n=name: self.set_workspace(n))
            self.menu_workspaces.insertAction(self._ws_sep, act)
            self._ws_user_actions.append(act)

    def _fill_header_menu(self) -> None:
        """El menú «Espacio de trabajo ▾» de la barra superior: los mismos espacios y comandos."""
        menu = self.header.menu
        menu.clear()
        for name in dl.workspace_names(self._saved_workspaces()):
            act = menu.addAction(name)
            act.setCheckable(True)
            act.setChecked(name == self.workspace)
            act.triggered.connect(lambda checked=False, n=name: self.set_workspace(n))
        menu.addSeparator()
        menu.addAction("Restablecer al espacio de trabajo guardado").triggered.connect(lambda checked=False: self.reset_layout())
        menu.addAction("Guardar cambios en este espacio de trabajo").triggered.connect(lambda checked=False: self.save_workspace_changes())
        menu.addAction("Guardar como nuevo espacio de trabajo…").triggered.connect(lambda checked=False: self.save_workspace_as())
        menu.addAction("Editar espacios de trabajo…").triggered.connect(lambda checked=False: self.edit_workspaces())
        menu.addSeparator()
        menu.addAction("Devolver los paneles desacoplados").triggered.connect(lambda checked=False: self.host.dock_all())

    def _refresh_panels_menu(self) -> None:
        for key, act in self._panel_actions.items():
            act.setChecked(self.host.is_open(key))

    def _wire(self) -> None:
        self.controller.subscribe(self._on_event)
        self.source.insert_requested.connect(self._insert_from_source)
        self.source.loaded.connect(self.lists.add_recent)
        self.source.loaded.connect(lambda path: self.host.set_title("source", f"Origen: {os.path.basename(path)}"))
        for signal in (self.source.status, self.program.status, self.scratch.status, self.tracker.status, self.timeline.status, self.project_panel.status,
                       self.browser.status, self.fx_panel.status, self.graphics_panel.status, self.text_panel.status):
            signal.connect(self._say)
        # Proyecto
        self.project_panel.open_in_source.connect(lambda path, ms: self._open_in_source(path, ms, show=True))
        self.project_panel.match_sequence.connect(self.match_sequence_to_media)
        self.project_panel.add_to_end.connect(self._add_to_end)
        self.project_panel.import_requested.connect(lambda bin_id: self.import_media_dialog(bin_id))
        self.project_panel.files_dropped.connect(lambda paths, bin_id: self.import_paths(paths, bin_id))
        self.project_panel.selection_changed.connect(self.info_panel.show_media)
        self.project_panel.selection_changed.connect(self.metadata_panel.show_media)
        # Navegador de medios
        self.browser.open_in_source.connect(lambda path: self._open_in_source(path, show=True))
        self.timeline.canvas.installEventFilter(self)            # clic en la secuencia: vuelve el Programa
        self.browser.import_paths.connect(lambda paths: self.import_paths(paths, self.project_panel.current_bin()))
        # Efectos
        self.fx_panel.apply_requested.connect(self.apply_from_panel)
        self.fx_panel.save_preset_requested.connect(self.save_clip_preset)
        self.timeline.effect_dropped.connect(lambda kind, key, clip_id, side: self.apply_from_panel(kind, key, [clip_id], side))
        # Croma con gotero
        self.color_panel.eyedropper_toggled.connect(self._eyedropper_toggled)
        self.color_panel.eyedropper.connect(self._eyedropper_for)
        self.fx_controls.eyedropper.connect(self._eyedropper_for)
        self.fx_controls.open_color.connect(lambda: self.set_page("Color"))
        self.program.color_picked.connect(self._color_picked)
        self.program.eyedropper_finished.connect(self.color_panel.dropper_finished)
        self.program.proxy_toggled.connect(self.set_use_proxies)
        self._preview_progress.connect(self._on_preview_progress)
        self._preview_done.connect(self._on_preview_done)
        self._proxy_hint.connect(self._offer_proxies)

    # ---- atajos personalizables ---------------------------------------------------------

    def apply_shortcut_overrides(self) -> None:
        saved = self.settings.get("shortcuts", {})
        current = shortcuts_logic.effective(self._shortcut_defaults, saved if isinstance(saved, dict) else {})
        for ident, act in self._shortcut_actions.items():
            act.setShortcuts([QKeySequence(k) for k in current[ident]])

    def customize_shortcuts(self) -> None:
        from .dialogs import ShortcutsDialog
        saved = self.settings.get("shortcuts", {})
        current = shortcuts_logic.effective(self._shortcut_defaults, saved if isinstance(saved, dict) else {})
        entries = [(i, i, current[i]) for i in sorted(self._shortcut_actions)]
        dialog = ShortcutsDialog(self, entries, self._shortcut_defaults)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        changes = shortcuts_logic.diff(self._shortcut_defaults, dialog.current())
        self.settings.set("shortcuts", changes)
        self.settings.save()
        self.apply_shortcut_overrides()
        self._say(f"Atajos guardados ({len(changes)} cambio(s) respecto a los de fábrica).")

    # ---- vista previa renderizada -------------------------------------------------------

    def render_preview(self) -> None:
        """Renderiza (en segundo plano) el rango I/O o toda la secuencia para ver efectos y transiciones en movimiento."""
        import threading
        proj = self.controller.project.clone()
        if proj.duration <= EPS:
            self._say("La secuencia está vacía.")
            return
        if self._preview_busy:
            self._say("Ya se está renderizando una vista previa.")
            return
        p = self.controller.project
        in_out = (p.seq_in, p.seq_out) if p.seq_in is not None and p.seq_out is not None and p.seq_out - p.seq_in > EPS else None
        self.engine.pause()
        self._preview_busy = True
        self._say("Renderizando vista previa…")
        folder = os.path.join(self.data_dir, "cache", "preview")

        def work() -> None:
            try:
                got = preview_logic.render_preview(proj, folder, in_out,
                                                   on_progress=lambda f: self._preview_progress.emit(f))
                self._preview_done.emit(got, "")
            except Exception as exc:                                    # noqa: BLE001 - se informa en la barra de estado
                self._preview_done.emit(None, str(exc).splitlines()[0] if str(exc) else "error")
        threading.Thread(target=work, daemon=True).start()

    def _on_preview_progress(self, fraction: float) -> None:
        self._say(f"Renderizando vista previa… {int(fraction * 100)} %")

    def _on_preview_done(self, preview, error: str) -> None:
        self._preview_busy = False
        if preview is None:
            self._say(f"No se pudo renderizar la vista previa: {error}")
            return
        self.program.set_preview(preview)
        self._say("Vista previa lista: ahora se ven los efectos y las transiciones al reproducir. Si editas, vuelve a renderizarla (Ctrl+Intro).")

    def set_use_preview(self, on: bool) -> None:
        self.program.use_preview = bool(on)
        self.program.refresh_sources()

    # ---- efectos y croma ---------------------------------------------------------------

    def apply_from_panel(self, kind: str, key: str, clip_ids: Optional[List[str]] = None, side: str = "in") -> None:
        ids = list(clip_ids) if clip_ids else list(self.controller.selection)
        self._say(fx_logic.apply_from_panel(self.controller, self.presets, kind, key, ids, side))

    def save_clip_preset(self) -> None:
        clip = self.controller.inspected_clip()
        if clip is None or not clip.effects:
            self._say("Selecciona un clip que tenga efectos para guardar su ajuste.")
            return
        name, ok = QInputDialog.getText(self, APP_TITLE, "Nombre del ajuste preestablecido:")
        if not ok or not name.strip():
            return
        try:
            self.presets.add_from_clip(name, clip)
        except ValueError as exc:
            self._say(str(exc))
            return
        self.fx_panel.rebuild()
        self._say(f"Ajuste «{name.strip()}» guardado en Efectos › Ajustes preestablecidos › Mis ajustes.")

    def clear_clip_effects(self) -> None:
        clips = [self.controller.project.clip(i) for i in self.controller.selection]
        clips = [c for c in clips if c is not None and c.effects]
        if not clips:
            self._say("Los clips seleccionados no tienen efectos.")
            return
        with self.controller.transaction("Quitar todos los efectos"):
            for c in clips:
                self.controller.project.fx_edit(c.id, "replace", value=[])
        self._say(f"Efectos quitados de {len(clips)} clip(s).")

    def clear_transitions(self) -> None:
        ids = list(self.controller.selection)
        n = self.controller.set_transition(ids, "in", "") + self.controller.set_transition(ids, "out", "")
        self._say("Transiciones quitadas." if n else "Selecciona un clip de video o imagen.")

    def start_eyedropper(self) -> None:
        clip = self.controller.inspected_clip()
        if clip is None or clip.kind not in ("video", "image", "nest"):
            self._say("Selecciona un clip de video o imagen para quitarle un color.")
            return
        entry = fx_logic.find_entry(clip, type_="chroma_key")     # si ya tiene croma, el gotero cambia su color
        self._eyedropper_for(clip.id, entry["id"] if entry is not None else "")

    def _eyedropper_toggled(self, on: bool, clip_id: str) -> None:
        if on and clip_id:
            self._eyedropper_for(clip_id, "")
        else:
            self.program.end_eyedropper()

    def _eyedropper_for(self, clip_id: str, fx_id: str) -> None:
        self.engine.pause()
        self.host.open_panel("program")
        self.controller.set_playhead(self._playhead_in(clip_id))
        self.program.begin_eyedropper(clip_id, fx_id)
        self._say("Gotero: haz clic en el color que quieres quitar (Esc cancela).")

    def _playhead_in(self, clip_id: str) -> float:
        """El gotero necesita el cabezal dentro del clip: si está fuera, se coloca en su primer fotograma."""
        clip = self.controller.project.clip(clip_id)
        t = self.controller.playhead
        if clip is not None and not (clip.start <= t < clip.end):
            return clip.start
        return t

    def _color_picked(self, clip_id: str, fx_id: str, color: str) -> None:
        try:
            if fx_id:
                self.fx_controls.set_chroma_color(clip_id, fx_id, color)
            else:
                self.fx_controls.editor.add_chroma_key(clip_id, color)
        except ValueError as exc:
            self._say(str(exc))
            return
        self.color_panel.dropper_finished()
        self._say(f"Color {color} eliminado del clip (Croma). Ajusta la tolerancia en Cat Color › Croma o en Controles de efectos.")

    # ======================================================================
    # Estado de la ventana
    # ======================================================================

    def _say(self, message: str) -> None:
        self.statusBar().showMessage(message, 8000)
        self.event_log.add("info", message)

    def _source_timecode_info(self):
        """(ruta, posición, duración, entrada, salida) del monitor de Origen para el panel Código de tiempo, o None."""
        src = self.source
        if not src.path:
            return None
        try:
            pos = src.player.position() / 1000.0
            dur = max(0.0, src.player.duration() / 1000.0)
            m = src.marks
            a = m.in_ms / 1000.0 if getattr(m, "in_ms", None) is not None else None
            b = m.out_ms / 1000.0 if getattr(m, "out_ms", None) is not None else None
            return src.path, pos, dur, a, b
        except Exception:                                    # noqa: BLE001 - el panel nunca debe romper la ventana
            return None

    def _on_event(self, event: str) -> None:
        if event in ("title", "project", "sequence"):
            self.setWindowTitle(f"{self.controller.title()} — {APP_TITLE}")
            name = self.controller.sequence_path()[0]                # el proyecto, aunque estés dentro de una anidada
            self.host.set_title("project", f"Proyecto: {name}")
            self.host.set_title("timeline", "Secuencia: " + " › ".join(self.controller.sequence_path()))
            self.header.set_project_name(name)
            if self.act_ripple_markers.isChecked() != self.controller.project.ripple_markers:
                self.act_ripple_markers.setChecked(self.controller.project.ripple_markers)
        if event in ("project", "selection", "title"):
            self._update_actions()
        if event == "media":
            self.source.set_queue(self.controller.project.media)
            if self.use_proxies:
                self.proxies.request_many(list(self.controller.project.media))

    def _update_actions(self) -> None:
        c = self.controller
        has_sel = bool(c.selection)
        self.act_undo.setEnabled(c.can_undo)
        self.act_redo.setEnabled(c.can_redo)
        for act in (self.act_cut, self.act_copy, self.act_delete, self.act_ripple):
            act.setEnabled(has_sel)
        self.act_paste.setEnabled(bool(c._clipboard))

    def _apply_theme(self) -> None:
        theme = str(self.settings.get("theme"))
        theme_mod.set_active(theme)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_stylesheet(theme, self._check_mark()))
        self.timeline.canvas.set_theme(theme)
        if getattr(self.source, "strip", None) is not None:
            self.source.strip.set_theme(theme)
        colors = accent_colors(theme)
        icons.set_theme_colors(colors["accent"], colors["on_accent"])
        from . import scrub_field
        from .theme import palette
        scrub_field.set_colors(palette(theme))
        self.header.set_brand(f"Cat Cinema Studio <span style='color:{colors['accent_hi']}'>Pro</span>")
        self.host.accent_color(colors["accent"])
        from . import param_widgets
        param_widgets.set_accent(colors["accent"])

    def _check_mark(self) -> str:
        """La marca ✓ de las casillas, como archivo (las hojas de estilo de Qt solo leen imágenes de archivo)."""
        path = os.path.join(self.data_dir, "cache", "ui", "check.svg")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            for name, svg in theme_mod.ui_svgs().items():
                target = os.path.join(os.path.dirname(path), name)
                if not os.path.exists(target):
                    with open(target, "w", encoding="utf-8") as fh:
                        fh.write(svg)
        except OSError:
            return ""
        return path

    def _apply_settings(self) -> None:
        self._apply_theme()
        enhance_logic.apply_weight_folders(self.settings, self.data_dir)
        self.timeline.canvas.follow_playhead = bool(self.settings.get("follow_playhead", True))
        if hasattr(self, "_autosave_timer"):
            self.apply_autosave_interval()
        self.source.set_volume(self.settings.volume())
        self.program.set_master_volume(self.settings.volume())
        height = int(self.settings.get("proxy_height", 540))
        if height != self.proxies.height and height in PROXY_HEIGHTS:
            self.proxies.set_height(height)
            if self.use_proxies:
                self.proxies.request_many([p for p in self.controller.project.media if proxyable(p)])
                self.program.refresh_sources()

    def _restore_window(self) -> None:
        geometry = self.settings.get("window_geometry")
        try:
            if geometry:
                self.restoreGeometry(bytes.fromhex(geometry))
        except (ValueError, TypeError):
            logging.warning("No pude restaurar la geometría guardada de la ventana.")
        name = self.settings.get("workspace", "") or self.settings.get("page", "") or dl.DEFAULT_WORKSPACE
        self.set_workspace(str(name))

    def _save_window(self) -> None:
        self.settings.set("window_geometry", self.saveGeometry().toHex().data().decode())
        self._remember_layout()
        self.settings.set("workspace", self.workspace)
        self.settings.set("snap", bool(self.controller.snap_enabled))

    # ======================================================================
    # Actualizaciones: aviso en la barra superior (junto a Exportar), nunca una ventana emergente
    # ======================================================================

    def _setup_updater(self) -> None:
        from . import updater
        self._upd_info: Optional[dict] = None
        self._upd_file: Optional[str] = None
        self._upd_quiet = True
        self._upd = updater.UpdateChecker(branding.VERSION, self)
        self._upd.available.connect(self._update_found)
        self._upd.up_to_date.connect(self._update_none)
        self._upd.failed.connect(self._update_failed)
        self._upd_dl = updater.UpdateDownloader(self)
        self._upd_dl.progress.connect(self._update_progress)
        self._upd_dl.finished.connect(self._update_downloaded)
        self._upd_dl.failed.connect(self._update_download_failed)
        self.header.update_clicked.connect(self._update_clicked)
        updater.clean_downloads(os.path.join(self.data_dir, "updates"), branding.VERSION)   # los ya instalados
        if updater.can_auto_check() and bool(self.settings.get("check_updates", True)):
            QTimer.singleShot(6000, lambda: self.check_updates(quiet=True))     # sin estorbar el arranque
        QTimer.singleShot(2500, self._requirements_notice)

    def _requirements_notice(self) -> None:
        """Si el equipo está por debajo de lo recomendado (menos de 8 GB o sin gráfica dedicada) se avisa UNA vez, sin
        bloquear nada: el programa funciona igual."""
        from pyedit import budget
        notes = budget.requirement_notes(budget.installed_ram_mb(), hardware.has_dedicated_gpu())
        for note in notes:
            logging.warning("Requisitos: %s", note)
        if not notes or bool(self.settings.get("requirements_notice_off", False)):
            return
        box = QMessageBox(QMessageBox.Icon.Information, APP_TITLE,
                          "Tu equipo está por debajo de lo recomendado para editar con fluidez.", parent=self)
        box.setInformativeText("\n\n".join(notes))
        box.setCheckBox(QCheckBox("No volver a avisar"))
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.finished.connect(lambda _r, b=box: b.checkBox().isChecked()
                             and self.settings.set("requirements_notice_off", True))
        box.open()                                       # sin esperar: no detiene el arranque

    def check_updates(self, quiet: bool = False) -> None:
        if self._upd_info is not None:
            self._say(f"Ya hay una versión nueva lista: {self._upd_info['version']} (botón junto a Exportar).")
            return
        self._upd_quiet = quiet
        if not quiet:
            self._say("Buscando actualizaciones…")
        self._upd.check()

    def _update_none(self, _tag: str) -> None:
        if not self._upd_quiet:
            self._say(f"Ya tienes la última versión ({branding.VERSION}).")

    def _update_failed(self, message: str) -> None:
        logging.info("No pude buscar actualizaciones: %s", message)
        if not self._upd_quiet:
            self._say("No pude buscar actualizaciones (¿sin conexión?). Vuelve a intentarlo más tarde.")

    def _update_found(self, info: dict) -> None:
        from . import updater
        self._upd_info = info
        auto = info.get("installer") is not None and updater.install_dir() is not None
        tip = ("Hay una versión nueva. Pulsa para descargarla; luego se instala sola y el programa se vuelve a abrir."
               if auto else "Hay una versión nueva. Pulsa para abrir la página de descarga.")
        self.header.set_update(f"Actualizar a {info['version']}", tip)
        self._say(f"Hay una versión nueva de Cat Cinema Studio Pro: {info['version']}.")

    def _update_clicked(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from . import updater
        info = self._upd_info
        if info is None or self._upd_dl.running:
            return
        if self._upd_file:
            self._install_update()
            return
        if info.get("installer") is None or updater.install_dir() is None:
            QDesktopServices.openUrl(QUrl(info.get("page") or updater.RELEASES_PAGE))     # portable: la página de descarga
            return
        self.header.set_update("Descargando…", "Descargando la versión nueva", enabled=False)
        self._upd_dl.start(info["installer"], os.path.join(self.data_dir, "updates"))

    def _update_progress(self, received: int, total: int) -> None:
        if total > 0:
            self.header.set_update(f"Descargando… {int(100 * received / total)} %", "Descargando la versión nueva", enabled=False)

    def _update_downloaded(self, path: str) -> None:
        self._upd_file = path
        self.header.set_update("Reiniciar y actualizar", "La versión nueva está descargada y verificada. "
                               "Pulsa para instalarla: el programa se cierra y se vuelve a abrir solo.")
        self._say("Actualización descargada. Pulsa «Reiniciar y actualizar» cuando quieras.")

    def _update_download_failed(self, message: str) -> None:
        logging.warning("Falló la descarga de la actualización: %s", message)
        version = self._upd_info["version"] if self._upd_info else ""
        self.header.set_update(f"Actualizar a {version}", f"Falló la descarga ({message}). Pulsa para intentarlo otra vez.")
        self._say("No se pudo descargar la actualización. Pulsa el botón para intentarlo otra vez.")

    def _install_update(self) -> None:
        from . import updater
        if not self._maybe_save():
            return
        try:
            updater.launch_installer(self._upd_file, updater.install_dir())
        except OSError as exc:
            self._say(f"No se abrió el instalador ({exc}).")
            return
        self.controller.dirty = False                 # ya se preguntó si guardar
        self.close()

    def closeEvent(self, event) -> None:
        if not self._maybe_save():
            event.ignore()
            return
        self.engine.pause()
        self.host.dock_all()                                  # los desacoplados vuelven y se guardan en su sitio
        self._remember_layout()
        self._save_window()
        self.settings.save()
        self.lists.save()
        self.tools_host.shutdown()
        self.proxies.shutdown()
        self.program.shutdown()
        self.source.shutdown()
        self._autosave_timer.stop()
        autosave.end_session(self.data_dir)                   # cierre normal: no hay nada que recuperar
        logging.info("Cat Cinema Studio Pro cerrado.")
        event.accept()

    # ======================================================================
    # Teclado: el mismo atajo actúa sobre el monitor donde está el foco
    # ======================================================================

    @staticmethod
    def _focus_in(widget: QWidget) -> bool:
        w = QApplication.focusWidget()
        while w is not None:
            if w is widget:
                return True
            w = w.parentWidget()
        return False

    # ---- atajos que dependen del panel enfocado (I/O marcan en Origen o en la Secuencia) ----

    def _src(self) -> bool:
        return self._focus_in(self.source)

    def mark_in(self) -> None:
        self.source.mark_in() if self._src() else self.controller.set_seq_in()

    def mark_out(self) -> None:
        self.source.mark_out() if self._src() else self.controller.set_seq_out()

    def mark_clip(self) -> None:
        if self._src():
            self.source.mark_whole_clip()
        elif not self.controller.mark_clip():
            self._say("Selecciona un clip o coloca el cabezal sobre uno.")

    def go_to_in(self) -> None:
        self.source.go_to_in() if self._src() else self.controller.go_to_seq_in()

    def go_to_out(self) -> None:
        self.source.go_to_out() if self._src() else self.controller.go_to_seq_out()

    def clear_in(self) -> None:
        self.source.clear_in() if self._src() else self.controller.clear_seq_in()

    def clear_out(self) -> None:
        self.source.clear_out() if self._src() else self.controller.clear_seq_out()

    def clear_in_out(self) -> None:
        self.source.clear_marks() if self._src() else self.controller.clear_seq_range()

    def shuttle(self, direction: int) -> None:
        if self._src():                                   # en Origen: L reproduce, J retrocede 5 s
            if direction > 0:
                if not self.source.is_playing():
                    self.source.toggle_play()
            else:
                self.source.seek_relative(-5000)
        else:
            self.engine.shuttle(direction)

    def stop_shuttle(self) -> None:
        if self._src():
            self.source.pause()
        else:
            self.engine.pause()

    def match_frame(self) -> None:
        """F: abre en Origen el archivo del clip bajo el cabezal, justo en ese fotograma."""
        c = self.controller
        clip = c.inspected_clip() if (c.inspected_clip() and c.inspected_clip().start <= c.playhead < c.inspected_clip().end) \
            else c.project.top_visual_at(c.playhead)
        if clip is None or not clip.path or clip.kind == "text":
            self._say("No hay un clip con archivo bajo el cabezal.")
            return
        position = clip.src_in + (c.playhead - clip.start) * clip.speed
        self._open_in_source(clip.path, int(round(position * 1000)))
        self.focus_panel("source")

    def export_frame(self) -> None:
        self.program.take_screenshot()

    def focus_panel(self, name: str) -> None:
        """Abre el panel si estaba cerrado, lo trae al frente y le da el foco."""
        widgets = {"source": self.source, "program": self.program, "project": self.project_panel,
                   "timeline": self.timeline, "controls": self.controls_panel, "effects": self.fx_panel,
                   "mixer": self.mixer_panel, "browser": self.browser}
        self.host.open_panel(name)
        widget = widgets.get(name)
        if widget is not None:
            widget.setFocus()

    def toggle_link(self) -> None:
        result = self.controller.toggle_link()
        self._say({"link": "Clips enlazados.", "unlink": "Clips desenlazados.",
                   "": "Selecciona dos o más clips para enlazarlos."}[result])

    def toggle_enable(self) -> None:
        if not self.controller.selection:
            self._say("Selecciona un clip primero.")
            return
        self._say("Clip activado." if self.controller.toggle_enable() else "Clip desactivado (no se ve, no suena y no se exporta).")

    def remove_spare_tracks(self) -> None:
        """Quita las pistas vacías de más: siempre se conservan las tres de video y las tres de audio de partida."""
        removed = 0
        proj = self.controller.project
        with self.controller.transaction():
            for i in reversed(range(len(proj.tracks))):
                if not proj.clips_on(i) and len(proj.track_indices(proj.tracks[i].kind)) > 3:
                    proj.remove_track(i)
                    removed += 1
        self._say(f"{removed} pista(s) vacía(s) eliminada(s)." if removed else "No hay pistas vacías que sobren.")

    def ripple_trim_previous(self) -> None:
        if not self.controller.ripple_trim_previous():
            self._say("Coloca el cabezal dentro de un clip (no sobre un corte).")

    def ripple_trim_next(self) -> None:
        if not self.controller.ripple_trim_next():
            self._say("Coloca el cabezal dentro de un clip (no sobre un corte).")

    def extend_edit(self) -> None:
        if not self.controller.extend_edit():
            self._say("Selecciona un clip y coloca el cabezal más allá de su borde (si hay archivo disponible).")

    def lift_range(self) -> None:
        if not self.controller.lift_range():
            self._say("Marca una entrada y una salida primero (I y O).")

    def extract_range(self) -> None:
        if not self.controller.extract_range():
            self._say("Marca una entrada y una salida primero (I y O).")

    def add_marker(self) -> None:
        self.controller.add_marker()
        self._say("Marcador añadido.")

    def add_range_marker(self) -> None:
        self.controller.add_marker(dur=1.0)
        self._say("Marcador de rango añadido (1 s). Cambia su duración en el panel Marcadores.")

    def add_marker_kind(self, kind: str) -> None:
        self.controller.add_marker(kind=kind)
        self._say("Marcador añadido.")

    def delete_marker(self) -> None:
        if not self.controller.delete_marker():
            self._say("No hay un marcador cerca del cabezal.")

    def go_to_next_marker(self) -> None:
        if not self.controller.go_to_next_marker():
            self._say("No hay más marcadores adelante.")

    def go_to_prev_marker(self) -> None:
        if not self.controller.go_to_prev_marker():
            self._say("No hay más marcadores atrás.")

    def toggle_play(self) -> None:
        if self._focus_in(self.source):
            self.source.toggle_play()
        else:
            self.engine.toggle()

    def step(self, direction: int, big: bool = False) -> None:
        if self._focus_in(self.source):
            self.source.seek_relative(direction * (1000 if big else 5000))
        else:
            self.program.step_frames(direction * (5 if big else 1))

    def toggle_mute(self) -> None:
        (self.source if self._focus_in(self.source) else self.program).toggle_mute()

    def toggle_fullscreen(self) -> None:
        (self.source if self._focus_in(self.source) else self.program).toggle_fullscreen()

    def toggle_snap(self) -> None:
        self.timeline.set_snap(not self.controller.snap_enabled)
        self.tools.sync_snap(self.controller.snap_enabled)
        self._say("Imán " + ("activado" if self.controller.snap_enabled else "desactivado"))

    # ---- proxies -------------------------------------------------------------------

    def make_proxies(self) -> None:
        videos = [p for p in self.controller.project.media if proxyable(p)]
        if not videos:
            self._say("No hay videos en el proyecto para crear proxies.")
            return
        queued = self.proxies.request_many(videos)
        self._say(f"Creando proxies de {queued} videos en segundo plano…" if queued
                  else "Todos los videos ya tienen proxy.")

    def _check_heavy_videos(self, paths) -> None:
        """Al importar: si un video es pesado para ESTE equipo (4K, 60 fps, H.265… según el presupuesto) y los proxies
        están apagados, se ofrece crearlos una vez por sesión. Se mira en segundo plano: importar no se frena."""
        if self.use_proxies or getattr(self, "_proxy_hint_done", False):
            return
        videos = [p for p in paths if proxyable(p)]
        if not videos:
            return
        from pyedit import budget
        from pyedit.core import probe
        b = budget.current()
        if b.tier == budget.STRONG:
            return

        def work() -> None:
            heavy = []
            for path in videos[:20]:
                try:
                    info = probe(path)
                except Exception:                          # noqa: BLE001 - un archivo raro no impide importar
                    continue
                if info.has_video and budget.wants_proxies(b, info.width, info.height, info.fps, info.vcodec):
                    heavy.append((os.path.basename(path), info.width, info.height, info.fps, info.vcodec))
            if heavy:
                self._proxy_hint.emit(heavy)

        threading.Thread(target=work, daemon=True, name="videos-pesados").start()

    def _offer_proxies(self, heavy: list) -> None:
        if self.use_proxies or getattr(self, "_proxy_hint_done", False):
            return
        self._proxy_hint_done = True
        from pyedit import budget
        from .props_logic import _codec
        name, w, h, fps, codec = heavy[0]
        what = f"«{name}» ({w}×{h}, {fps:.3g} fps{', ' + _codec(codec) if codec else ''})"
        more = f" y {len(heavy) - 1} video(s) más" if len(heavy) > 1 else ""
        box = QMessageBox(QMessageBox.Icon.Question, APP_TITLE,
                          f"{what}{more} es pesado para este equipo ({budget.current().summary()}).\n\n"
                          "¿Crear proxies? Son copias ligeras solo para la vista previa: editar va fluido y la "
                          "exportación sigue usando los originales.", parent=self)
        yes = box.addButton("Crear proxies", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Ahora no", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(yes)
        box.finished.connect(lambda _r: self.set_use_proxies(True) if box.clickedButton() is yes else None)
        box.open()                                         # no bloquea: se puede seguir trabajando
        self._proxy_box = box

    def set_use_proxies(self, on: bool) -> None:
        on = bool(on)
        self.use_proxies = on
        self.settings.set("use_proxies", on)
        self.act_proxy.setChecked(on)
        self.program.btn_proxy.setChecked(on)
        if on:
            queued = self.proxies.request_many([p for p in self.controller.project.media if proxyable(p)])
            self._say("Proxies activados" + (f": creando {queued} que faltan…" if queued else "."))
        else:
            self._say("Proxies desactivados: se muestran los originales.")
        self.program.refresh_sources()

    def _track_proxy_job(self) -> None:
        """El panel Progreso muestra la cola de proxies como un solo trabajo."""
        pending = self.proxies.pending()
        job = getattr(self, "_proxy_job", None)
        if pending and job is None:
            self._proxy_total = pending
            self._proxy_job = self.jobs.start("Crear proxies")
        elif job is not None:
            total = max(getattr(self, "_proxy_total", 1), pending, 1)
            self._proxy_total = total
            if pending:
                self.jobs.update(job, int(100 * (total - pending) / total))
            else:
                self.jobs.finish(job, "done")
                self._proxy_job = None

    def _poll_proxies(self) -> None:
        self._track_proxy_job()
        done = self.proxies.drain_updates()
        if done:
            names = ", ".join(os.path.basename(p) for p in done[:3])
            self._say(f"Proxy listo: {names}" + (f" y {len(done) - 3} más" if len(done) > 3 else ""))
            if self.use_proxies:
                self.program.refresh_sources()
        elif self.proxies.pending():
            self._say(f"Creando proxies… quedan {self.proxies.pending()}")

    def _go(self, t: float) -> None:
        self.engine.pause()
        self.controller.set_playhead(t)

    def select_all(self) -> None:
        self.controller.select([c.id for c in self.controller.project.clips])

    def _text_double_click(self, pos) -> bool:
        """Doble clic en un texto del monitor de Programa: se escribe ahí mismo."""
        hit = self.text_tool.text_at(pos)
        if hit is None:
            return False
        self.text_tool.edit(hit.id)
        return True

    def add_text(self) -> None:
        self.controller.add_text()
        self._say("Texto añadido en V2. Edítalo en el Inspector.")

    # ======================================================================
    # Proyecto: nuevo / abrir / guardar
    # ======================================================================

    def _project_dir(self) -> str:
        if self.controller.path:
            return os.path.dirname(self.controller.path)
        return os.path.join(os.path.expanduser("~"), "Videos")

    def _maybe_save(self) -> bool:
        """True si se puede continuar (guardó, descartó o no había cambios)."""
        if not self.controller.dirty:
            return True
        answer = QMessageBox.question(
            self, APP_TITLE, "El proyecto tiene cambios sin guardar. ¿Quieres guardarlos?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save)
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            return self.save_project()
        return True

    def new_project(self) -> None:
        if not self._maybe_save():
            return
        dialog = SequenceDialog(self, 1920, 1080, 30.0, title="Nuevo proyecto", adapt_option=True)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        width, height, fps = dialog.values()
        self.engine.pause()
        self.controller.new_project(width, height, fps)
        self.controller.size_locked = not dialog.adapt_to_first_clip()
        self._say("Proyecto nuevo.")

    def open_project_dialog(self) -> None:
        if not self._maybe_save():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Abrir proyecto", self._project_dir(),
                                              f"Proyecto de Cat Cinema Studio Pro (*{PROJECT_EXT});;Todos los archivos (*)")
        if path:
            self.open_project(path)

    def open_project(self, path: str) -> bool:
        self.engine.pause()
        try:
            self.controller.open_project(path)
        except EditorError as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return False
        self.lists.add_recent_project(path)
        self._say(f"Proyecto abierto: {path}")
        self.check_missing_media()
        return True

    # ---- medios que faltan: volver a enlazarlos ---------------------------

    def check_missing_media(self) -> None:
        """Al abrir: si faltan archivos, lo dice y ofrece buscarlos en otra carpeta."""
        missing = missing_media(self.controller.project)
        if not missing:
            return
        shown = "\n".join(os.path.basename(p) for p in missing[:8])
        more = f"\n… y {len(missing) - 8} más" if len(missing) > 8 else ""
        box = QMessageBox(QMessageBox.Icon.Warning, APP_TITLE,
                          f"Faltan {len(missing)} archivos de medios (movidos, renombrados o borrados):\n\n{shown}{more}",
                          parent=self)
        box.setInformativeText("Si los moviste, búscalos en su carpeta nueva y el proyecto los vuelve a usar.")
        find = box.addButton("Buscar en una carpeta…", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Más tarde", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is find:
            self.relink_missing(ask_first=False)

    def relink_missing(self, ask_first: bool = True) -> int:
        """Archivo → Volver a enlazar medios que faltan…: busca en una carpeta (y sus subcarpetas) los archivos
        con el mismo nombre. Devuelve cuántos volvió a enlazar."""
        missing = missing_media(self.controller.project)
        if not missing:
            if ask_first:
                QMessageBox.information(self, APP_TITLE, "No falta ningún archivo: todos los medios están en su sitio.")
            return 0
        folder = QFileDialog.getExistingDirectory(self, "¿Dónde están ahora los medios?", self._project_dir())
        if not folder:
            return 0
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            mapping = find_replacements(missing, folder)
        finally:
            QApplication.restoreOverrideCursor()
        done = self.controller.relink_media(mapping)
        left = missing_media(self.controller.project)
        if done:
            self.source.set_queue(self.controller.project.media)
        text = f"Se volvieron a enlazar {done} de {len(missing)} archivos."
        if left:
            text += "\n\nSiguen faltando:\n" + "\n".join(os.path.basename(p) for p in left[:8]) + \
                    (f"\n… y {len(left) - 8} más" if len(left) > 8 else "")
        QMessageBox.information(self, APP_TITLE, text)
        self._say(text.split("\n")[0])
        return done

    # ---- copias automáticas y recuperación -----------------------------

    def apply_autosave_interval(self) -> None:
        try:
            minutes = float(self.settings.get("autosave_minutes", autosave.DEFAULT_MINUTES))
        except (TypeError, ValueError):
            minutes = autosave.DEFAULT_MINUTES
        if minutes > 0:
            self._autosave_timer.start(int(minutes * 60_000))
        else:
            self._autosave_timer.stop()

    def autosave_now(self) -> Optional[str]:
        """Guarda una copia automática si hay cambios desde la última (un JSON pequeño: no carga el equipo)."""
        c = self.controller
        if not c.dirty:
            return None
        blob = c.snapshot()
        if blob == self._autosave_blob:
            return None
        try:
            path = autosave.snapshot(self.data_dir, c.root_project(), c.path)
        except (OSError, ValueError, TypeError) as exc:
            logging.error("No pude guardar la copia automática: %s", exc)
            return None
        self._autosave_blob = blob
        logging.info("Copia automática: %s", path)
        self.statusBar().showMessage(f"Copia automática guardada ({time.strftime('%H:%M')}).", 4000)
        return path

    def offer_recovery(self) -> bool:
        """Al arrancar: si la sesión anterior terminó mal y dejó una copia, ofrece recuperarla."""
        sessions, self._crashed_sessions = self._crashed_sessions, []
        if not sessions:
            return False
        info = sessions[0]
        box = QMessageBox(QMessageBox.Icon.Question, APP_TITLE,
                          f"Cat Cinema Studio Pro no se cerró bien la última vez.\n\nHay una copia automática de "
                          f"«{info.get('nombre', 'tu proyecto')}» ({autosave.clock(info.get('hora', time.time()))}). "
                          "¿Quieres recuperarla?", parent=self)
        box.setInformativeText("Las copias automáticas también están en Archivo → Abrir una copia automática…")
        rec = box.addButton("Recuperar", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Ahora no", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is rec and self.open_autosave(info["copia"])

    def open_autosave_dialog(self) -> None:
        if not self._maybe_save():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Abrir una copia automática", autosave.folder(self.data_dir),
                                              f"Copias automáticas (*{PROJECT_EXT})")
        if path:
            self.open_autosave(path)

    def open_autosave(self, path: str) -> bool:
        """Abre una copia automática como el proyecto del que salió: Guardar escribe en el original."""
        info = autosave.info_for(path)
        self.engine.pause()
        try:
            self.controller.open_project(path)
        except EditorError as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return False
        c = self.controller
        original = info.get("original") or None
        c.path = original if original and os.path.isdir(os.path.dirname(original)) else None
        c.dirty = True                                        # hasta que se guarde, sigue siendo una recuperación
        c.notify("title")
        when = autosave.clock(info.get("hora", os.path.getmtime(path)))
        self._say(f"Proyecto recuperado de la copia automática ({when}). Guárdalo con Ctrl+S.")
        self.check_missing_media()
        return True

    def save_project(self) -> bool:
        if not self.controller.path:
            return self.save_project_as()
        return self._save_to(self.controller.path)

    def save_project_as(self) -> bool:
        start = self.controller.path or os.path.join(
            self._project_dir(), safe_filename(self.controller.project.name) + PROJECT_EXT)
        path, _ = QFileDialog.getSaveFileName(self, "Guardar proyecto como", start,
                                              f"Proyecto de Cat Cinema Studio Pro (*{PROJECT_EXT})")
        if not path:
            return False
        if not path.lower().endswith(PROJECT_EXT):
            path += PROJECT_EXT
        return self._save_to(path)

    def _save_to(self, path: str) -> bool:
        try:
            saved = self.controller.save_project(path)
        except (EditorError, OSError) as exc:
            QMessageBox.critical(self, APP_TITLE, f"No se pudo guardar el proyecto:\n{exc}")
            return False
        self.lists.add_recent_project(saved)
        self._say(f"Proyecto guardado: {saved}")
        return True

    def save_copy(self) -> None:
        """Guarda el proyecto en otro archivo sin cambiar el que tienes abierto."""
        base = safe_filename(self.controller.project.name) + " (copia)" + PROJECT_EXT
        path, _ = QFileDialog.getSaveFileName(self, "Guardar una copia", os.path.join(self._project_dir(), base),
                                              f"Proyecto de Cat Cinema Studio Pro (*{PROJECT_EXT})")
        if not path:
            return
        if not path.lower().endswith(PROJECT_EXT):
            path += PROJECT_EXT
        try:
            self.controller.project.save(path)
        except (EditorError, OSError) as exc:
            QMessageBox.critical(self, APP_TITLE, f"No se pudo guardar la copia:\n{exc}")
            return
        self._say(f"Copia guardada: {path}")

    def revert_project(self) -> None:
        path = self.controller.path
        if not path or not os.path.exists(path):
            QMessageBox.information(self, APP_TITLE, "Este proyecto aún no está guardado: no hay nada a lo que volver.")
            return
        if self.controller.dirty and QMessageBox.question(
                self, APP_TITLE, "Se perderán los cambios hechos desde el último guardado. ¿Continuar?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self.open_project(path)

    def sequence_settings(self) -> None:
        p = self.controller.project
        dialog = SequenceDialog(self, p.width, p.height, p.fps)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        width, height, fps = dialog.values()
        self.engine.pause()
        with self.controller.transaction():
            proj = self.controller.project
            proj.width, proj.height, proj.fps = width, height, fps
        self.controller.size_locked = True
        self._say(f"Secuencia: {width}×{height} a {fps:g} fps.")

    def match_sequence_to_media(self, path: str = "") -> None:
        """«Nueva secuencia a partir del clip»: copia resolución y fps del medio elegido."""
        if not path:
            selected = self.project_panel.selected_paths()
            path = selected[0] if selected else (self.source.path or "")
        if not path:
            self._say("Elige un medio en el panel Proyecto (o ábrelo en Origen) para copiar su resolución y fps.")
            return
        self.engine.pause()
        try:
            w, h, fps = self.controller.match_sequence_to(path)
        except EditorError as exc:
            self._say(str(exc))
            return
        self._say(f"Secuencia ajustada a «{os.path.basename(path)}»: {w}×{h} a {fps:g} fps.")

    def _fill_recent_projects(self) -> None:
        self.menu_recent_projects.clear()
        if not self.lists.recent_projects:
            self.menu_recent_projects.addAction("Sin proyectos recientes").setEnabled(False)
            return
        for path in self.lists.recent_projects:
            act = self.menu_recent_projects.addAction(os.path.basename(path))
            act.triggered.connect(lambda checked=False, p=path: self._open_recent_project(p))

    def _open_recent_project(self, path: str) -> None:
        if self._maybe_save():
            self.open_project(path)

    def _fill_recent_media(self) -> None:
        self.menu_recent_media.clear()
        if not self.lists.recents:
            self.menu_recent_media.addAction("Sin archivos recientes").setEnabled(False)
            return
        for path in self.lists.recents:
            act = self.menu_recent_media.addAction(os.path.basename(path))
            act.triggered.connect(lambda checked=False, p=path: self._open_recent_media(p))

    def _open_recent_media(self, path: str) -> None:
        if not os.path.exists(path):
            QMessageBox.warning(self, "Archivo no encontrado", f"El archivo ya no existe:\n{path}")
            return
        self.controller.add_media([path])
        self._open_in_source(path, show=True)

    # ======================================================================
    # Medios
    # ======================================================================

    def _import_card(self, key: str) -> None:
        """Tarjetas de la página Importar. Al terminar con éxito se pasa a la página de Edición."""
        before = len(self.controller.project.media)
        old_project = self.controller.project
        if key == "browse":
            self.import_media_dialog()
        elif key == "bars":
            self.import_bars_and_tone()
        elif key in ("new", "open"):
            (self.new_project if key == "new" else self.open_project_dialog)()
            if self.controller.project is not old_project:       # si cancelaste el diálogo, te quedas en Importar
                self.set_workspace("Edición")
            return
        if len(self.controller.project.media) > before:
            self.set_workspace("Edición")

    def _import_recent(self, path: str) -> None:
        if self._maybe_save() and self.open_project(path):
            self.set_workspace("Edición")

    def import_bars_and_tone(self) -> None:
        from pyedit.testmedia import make_bars_and_tone
        p = self.controller.project
        folder = os.path.join(self.data_dir, "Medios generados")
        out = os.path.join(folder, f"Barras y tono {p.width}x{p.height}.mp4")
        try:
            make_bars_and_tone(out, 10.0, p.width, p.height, p.fps)
        except EditorError as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return
        self.import_paths([out])

    def import_media_dialog(self, bin_id: str = "") -> None:
        patterns = " ".join(f"*{ext}" for ext in MEDIA_EXTS)
        files, _ = QFileDialog.getOpenFileNames(self, "Importar medios", self._project_dir(),
                                                f"Medios ({patterns});;Todos los archivos (*)")
        if files:
            self.import_paths(files, bin_id)

    def import_paths(self, paths: List[str], bin_id: str = "") -> int:
        media = [p for p in paths if p.lower().endswith(MEDIA_EXTS)]
        added = self.controller.add_media(media, bin_id or self.project_panel.current_bin())
        for path in media:
            self.lists.add_recent(path)
        if media and self.source.path is None:
            self._open_in_source(media[0])
        if added:
            self._check_heavy_videos(added)
        if media:
            self._say(f"Se importaron {len(added)} archivos." if added else "Esos archivos ya estaban en el proyecto.")
            if added and self.page == "Importar":                 # soltar archivos en la página Importar te lleva a editar
                self.set_workspace("Edición")
        elif paths:
            self._say("Ningún archivo era un video, audio o imagen compatible.")
        return len(added)

    def open_arguments(self, args: List[str]) -> None:
        """Archivos pasados por la línea de comandos (doble clic en un .ccsp o en un video)."""
        projects = [a for a in args if a.lower().endswith(PROJECT_EXT) and os.path.exists(a)]
        media = [a for a in args if os.path.exists(a) and a.lower().endswith(MEDIA_EXTS)]
        if projects:
            self.open_project(projects[0])
        if media:
            self.import_paths([os.path.abspath(a) for a in media])

    def _open_in_source(self, path: str, seek_ms=None, show: bool = False) -> None:
        """Carga el medio en Origen. `show` (doble clic en un medio): si Origen no se ve, se abre junto al Programa."""
        self.source.set_queue(self.controller.project.media)
        self.source.load(path, seek_ms)
        if show and self.host is not None and not dl.visible_panel(self.host.tree(), "source"):
            self.host.open_panel("source")

    def eventFilter(self, obj, event) -> bool:
        """Al pulsar en la secuencia con el Programa tapado por otra pestaña (Origen), el Programa vuelve al frente."""
        if (event.type() == QEvent.Type.MouseButtonPress and self.host is not None
                and obj is self.timeline.canvas and not dl.visible_panel(self.host.tree(), "program")
                and dl.contains(self.host.tree(), "program")):
            self.host.open_panel("program")
        return super().eventFilter(obj, event)

    def _place(self, path: str, start: float, src_in: float = 0.0, src_out: Optional[float] = None,
               ripple: bool = False) -> List[str]:
        try:
            info = None if is_image(path) else self.controller.info(path)
            has_video = True if info is None else info.has_video
            track = target_track(self.controller.project, path, has_video)
            ids = self.controller.insert_media(path, track, start, src_in, src_out, ripple)
        except EditorError as exc:
            self._say(str(exc))
            return []
        self.cache.request(path)
        return ids

    def _insert_from_source(self, path: str, src_in: float, src_out, ripple: bool) -> None:
        ids = self._place(path, self.controller.playhead, src_in, src_out, ripple)
        ends = [c.end for c in (self.controller.project.clip(i) for i in ids) if c is not None]
        if ends:                                          # el cabezal queda al final de lo insertado
            self.controller.set_playhead(max(ends))

    def _add_to_end(self, path: str) -> None:
        self._place(path, self.controller.project.duration)

    def auto_subtitles(self) -> None:
        from . import subtitles_dialog
        msg = subtitles_dialog.run(self.controller, self)
        if msg:
            self._say(msg)

    def fill_frame(self) -> None:
        n = self.controller.fill_frame()
        self._say(f"{n} clip(s) llenan ahora el cuadro. Encuádralos moviéndolos en el Programa." if n else
                  "Selecciona clips de video o imagen (sin escala animada) para rellenar el cuadro.")

    def make_vertical(self) -> None:
        p = self.controller.project
        if p.height > p.width:
            self._say("La secuencia ya es vertical.")
            return
        n = self.controller.make_vertical()
        self.program.act_zones.setChecked(True)
        from pyedit import reframe
        if reframe.available() and self.controller.reframe_jobs([c.id for c in p.clips]):
            self.auto_reframe([c.id for c in p.clips], "Secuencia vertical 1080×1920. ")
            return
        self._say(f"Secuencia vertical 1080×1920: {n} clip(s) reencuadrados al centro. Las zonas rojas del "
                  "Programa son lo que tapan las apps; muévelos para encuadrar.")

    def auto_reframe(self, ids=None, prefix: str = "") -> None:
        """Los clips de video que sobresalen del cuadro siguen a las personas (caras con Cat AI). En segundo plano;
        se aplica en un solo deshacer."""
        import threading
        from PySide6.QtWidgets import QProgressDialog
        from pyedit import reframe
        from .command_api import run_reframe
        if not reframe.available():
            QMessageBox.information(self, "Reencuadre automático",
                                    "Falta el detector de caras de Cat AI (carpeta catai/face).")
            return
        ids = list(ids) if ids is not None else sorted(self.controller.selection)
        if not ids or not self.controller.reframe_jobs(ids):
            self._say("Nada que reencuadrar: elige clips de video más anchos que el cuadro (por ejemplo, un "
                      "horizontal en una secuencia vertical).")
            return
        dlg = QProgressDialog("Buscando a las personas…", "", 0, 1000, self)
        dlg.setWindowTitle("Reencuadre automático")
        dlg.setCancelButton(None)
        dlg.setMinimumDuration(400)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        api = self.tools_host.commands
        post = self.tools_host.runner.post

        def progress(f, text):
            post(lambda: (dlg.setValue(int(f * 1000)), dlg.setLabelText(text)))
            return True

        def done(result):
            dlg.close()
            if isinstance(result, Exception):
                QMessageBox.warning(self, "Reencuadre automático", str(result))
                return
            self._say(f"{prefix}{result['reframed']} clip(s) siguen a las personas ({result['shots']} encuadres). "
                      "Ctrl+Z los deja centrados.")

        def work():
            try:
                result = run_reframe(api, ids, progress, str(self.settings.get("reframe_pace", "normal")))
            except Exception as exc:                     # noqa: BLE001 - se muestra a la persona
                result = exc
            post(lambda: done(result))

        threading.Thread(target=work, daemon=True, name="reencuadre").start()

    def easycap(self) -> None:
        from . import easy_dialogs
        msg = easy_dialogs.run_easycap(self.controller, self)
        if msg:
            self._say(msg)

    def clipper(self) -> None:
        from .clipper_dialog import run_clipper
        from pyedit.project import is_image
        paths = [p for p in self.project_panel.selected_paths() if not is_image(p)]
        msg = run_clipper(self, paths[0] if paths else "")
        if msg:
            self._say(msg)

    def easycut(self) -> None:
        from . import easy_dialogs
        msg = easy_dialogs.run_easycut(self.controller, self.project_panel.selected_paths(), self)
        if msg:
            self._say(msg)

    def import_srt_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar subtítulos", "", "Subtítulos (*.srt *.vtt)")
        if not path:
            return
        try:
            count = self.controller.import_srt(path)
        except EditorError as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return
        self._say(f"Se añadieron {count} subtítulos como clips de texto en la pista V3.")

    def show_media_info(self, prefer_clip: bool = False) -> None:
        """Información del archivo: el del Origen, el seleccionado en Proyecto o el del clip. Desde el clic derecho
        sobre un clip (`prefer_clip`), la del clip pulsado."""
        clip = self.controller.inspected_clip() if prefer_clip else None
        path = clip.path if clip is not None and clip.path else self.source.path
        if not path:
            selected = self.project_panel.selected_paths()
            path = selected[0] if selected else None
        if not path:
            clip = self.controller.inspected_clip()
            path = clip.path if clip is not None and clip.path else None
        if not path:
            QMessageBox.information(self, APP_TITLE, "No hay un archivo activo ni seleccionado.")
            return
        show_media_info(self, self.controller, path)

    # ======================================================================
    # Exportar / ajustes
    # ======================================================================

    def export_dialog(self) -> None:
        if self.controller.project.duration <= EPS:
            QMessageBox.information(self, APP_TITLE, "La secuencia está vacía. Agrega clips a la línea de tiempo primero.")
            return
        self.engine.pause()
        self.inspector.flush()
        self.effects.flush()
        ExportDialog(self.controller, self.settings, self).exec()
        self.settings.save()

    # ----- intercambio con otros editores -----

    _INTERCHANGE = {"edl": ("Exportar lista EDL", "Lista EDL (*.edl)", ".edl"),
                    "otio": ("Exportar OpenTimelineIO", "OpenTimelineIO (*.otio)", ".otio"),
                    "xml": ("Exportar XML de línea de tiempo", "XML de línea de tiempo (*.xml)", ".xml")}

    def export_interchange(self, fmt: str) -> None:
        from pyedit import interchange as ix
        project = self.controller.project
        if project.duration <= EPS:
            QMessageBox.information(self, APP_TITLE, "La secuencia está vacía. Agrega clips a la línea de tiempo primero.")
            return
        title, pattern, ext = self._INTERCHANGE[fmt]
        base = os.path.splitext(os.path.basename(self.controller.path or "secuencia"))[0] or "secuencia"
        path, _ = QFileDialog.getSaveFileName(self, title, os.path.join(self._project_dir(), base + ext), pattern)
        if not path:
            return
        if not path.lower().endswith(ext):
            path += ext
        try:
            if fmt == "edl":
                text = ix.to_edl(project, title=base)
            elif fmt == "otio":
                text = json.dumps(ix.to_otio(project), indent=2, ensure_ascii=False)
            else:
                text = ix.to_fcp7_xml(project)
            ix.write_text(path, text)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, APP_TITLE, f"No se pudo guardar:\n{exc}")
            return
        self._say(f"Guardado {os.path.basename(path)}.")

    def import_interchange(self) -> None:
        from pyedit import interchange as ix
        path, _ = QFileDialog.getOpenFileName(self, "Importar secuencia de otro editor", self._project_dir(),
                                              "EDL u OpenTimelineIO (*.edl *.otio);;Todos los archivos (*)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
                text = fh.read()
            if path.lower().endswith(".otio"):
                items = ix.from_otio(json.loads(text))
            else:
                items = ix.parse_edl(text, self.controller.project.fps)
            placed, missing = self.controller.import_timeline_items(items, [os.path.dirname(path)])
        except (OSError, ValueError, EditorError) as exc:
            QMessageBox.warning(self, APP_TITLE, f"No se pudo importar:\n{exc}")
            return
        if missing:
            shown = "\n".join(missing[:12]) + ("\n…" if len(missing) > 12 else "")
            QMessageBox.information(self, APP_TITLE, f"Se colocaron {placed} clips. No se encontraron estos archivos "
                                                     f"(impórtalos al proyecto y vuelve a intentarlo):\n{shown}")
        self._say(f"Se colocaron {placed} clips de {os.path.basename(path)}." if placed else "No se colocó ningún clip.")

    def export_markers_csv(self) -> None:
        import csv
        from pyedit import interchange as ix
        project = self.controller.project
        if not project.markers:
            QMessageBox.information(self, APP_TITLE, "La secuencia no tiene marcadores.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Exportar marcadores", os.path.join(self._project_dir(), "marcadores.csv"),
                                              "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["Nombre", "Descripción", "Entrada", "Duración", "Color"])
                for mk in project.markers:
                    f = ix.to_frames(mk["t"], project.fps)
                    d = ix.to_frames(mk.get("dur", 0.0), project.fps)
                    w.writerow([mk.get("name", ""), mk.get("comment", ""), ix.timecode(f, project.fps),
                                ix.timecode(d, project.fps), mk.get("color", "")])
        except OSError as exc:
            QMessageBox.warning(self, APP_TITLE, f"No se pudo guardar:\n{exc}")
            return
        self._say(f"Se guardaron {len(project.markers)} marcadores.")

    def _selected_nest(self):
        clip = self.controller.inspected_clip()
        if clip is None or clip.kind not in ("nest", "nest_audio"):
            QMessageBox.information(self, APP_TITLE, "Selecciona un clip anidado.")
            return None
        return clip

    def open_selected_nest(self) -> None:
        clip = self._selected_nest()
        if clip is not None:
            self.timeline.canvas.open_nest(clip.id)

    def unnest_selected(self) -> None:
        clip = self._selected_nest()
        if clip is not None:
            self.timeline.canvas.unnest(clip.id)

    def rename_clip(self) -> None:
        clip = self.controller.inspected_clip()
        if clip is None:
            QMessageBox.information(self, APP_TITLE, "Selecciona un clip.")
            return
        name, ok = QInputDialog.getText(self, "Renombrar el clip", "Nombre:", text=clip.name or "")
        if ok and name.strip():
            self.controller.set_props(clip.id, name=name.strip())

    def close_gap(self, all_gaps: bool = False) -> None:
        moved = self.controller.close_gap(all_gaps=all_gaps)
        self._say(f"Se cerraron {moved:.2f} s de huecos." if moved > 1e-3
                  else "No hay un hueco que cerrar ahí (o otra pista lo impide).")

    def freeze_frame(self) -> None:
        try:
            self.controller.freeze_frame()
        except EditorError as exc:
            QMessageBox.information(self, APP_TITLE, str(exc))
            return
        self._say("Fotograma congelado añadido (2 s). Cambia su duración en Propiedades.")

    def speed_dialog(self) -> None:
        clips = [c for c in self.controller.selected_clips() if c.kind in ("video", "audio")]
        if not clips:
            QMessageBox.information(self, APP_TITLE, "Selecciona un clip de video o audio.")
            return
        clip = clips[0]
        groups = {frozenset(self.controller.project.expand_linked([c.id])) for c in clips}
        dialog = SpeedDialog(self, clip.src_out - clip.src_in, clip.speed, self.controller.project.fps, len(groups))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        speed = dialog.speed()
        self.controller.set_speeds([c.id for c in clips], speed, dialog.ripple.isChecked())
        self._say(f"Velocidad {speed * 100:.0f} % (duración {self.controller.project.clip(clip.id).duration:.2f} s).")

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.settings.save()
            self._apply_settings()
            self._say("Configuración guardada.")

    # ======================================================================
    # Arrastrar y soltar archivos sobre la ventana
    # ======================================================================

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        projects = [p for p in paths if p.lower().endswith(PROJECT_EXT)]
        if projects:
            if self._maybe_save():
                self.open_project(projects[0])
        else:
            self.import_paths(paths)
        event.acceptProposedAction()
