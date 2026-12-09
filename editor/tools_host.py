"""
editor.tools_host - the Herramientas menu: community plugins and the optional connection for AI agents (MCP).

`ToolsHost` owns the command API (editor.command_api), the plugins (pyedit.plugins) and the agent server
(editor.agent_server). The window only builds the menu through it and stops it when it closes.

`MainThreadRunner` runs a function on the GUI thread and waits for its result: agent commands arrive on a server
thread, but the project and the widgets may only be touched from the GUI thread.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable, List, Optional

from PySide6.QtCore import QObject, QThread, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMenu, QMessageBox

from pyedit import plugins as pl

from .agent_server import AgentServer
from .command_api import CommandAPI

GUIDE_URL = "https://github.com/sIthSixx/Cat-Cinema-Studio-Pro/blob/main/docs/PLUGINS.md"
AGENTS_URL = "https://github.com/sIthSixx/Cat-Cinema-Studio-Pro/blob/main/docs/AGENTES_IA.md"


class MainThreadRunner(QObject):
    """runner(fn) -> fn() run on the GUI thread (waits). runner.post(fn): runs it there later, without waiting."""

    _job = Signal(object)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._job.connect(self._run, Qt.ConnectionType.QueuedConnection)

    @staticmethod
    def _run(job: Callable[[], Any]) -> None:
        job()

    def __call__(self, fn: Callable[[], Any]) -> Any:
        if QThread.currentThread() is self.thread():
            return fn()
        box: dict = {}
        done = threading.Event()

        def job() -> None:
            try:
                box["value"] = fn()
            except BaseException as exc:                   # noqa: BLE001 - se vuelve a lanzar en el otro hilo
                box["error"] = exc
            finally:
                done.set()

        self._job.emit(job)
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def post(self, fn: Callable[[], Any]) -> None:
        self._job.emit(fn)


class PluginUI:
    """What `cat.notify / choose_file / ask_text` do inside the editor."""

    def __init__(self, window, runner: MainThreadRunner) -> None:
        self.window = window
        self.runner = runner

    def notify(self, text: str) -> None:
        self.runner.post(lambda: self.window._say(text))

    def choose_file(self, title: str, filters: str, save: bool) -> Optional[str]:
        def ask():
            fn = QFileDialog.getSaveFileName if save else QFileDialog.getOpenFileName
            return fn(self.window, title, "", filters)[0] or None
        return self.runner(ask)

    def ask_text(self, title: str, label: str, default: str) -> Optional[str]:
        def ask():
            text, ok = QInputDialog.getText(self.window, title, label, text=default)
            return text if ok else None
        return self.runner(ask)


class ToolsHost:
    def __init__(self, window, app_root: str) -> None:
        self.window = window
        self.settings = window.settings
        self.runner = MainThreadRunner(window)
        self.commands = CommandAPI(window.controller, main=self.runner)
        self.plugins = pl.PluginAPI(self.commands)
        self.plugins.ui = PluginUI(window, self.runner)
        self.user_folder = os.path.join(window.data_dir, "plugins")
        self.folders = [self.user_folder, os.path.join(app_root, "plugins")]
        pl.load_plugins(self.folders, self.plugins)                         # el gancho antiguo (rescaladores)
        self.found: List[pl.PluginInfo] = pl.load_enabled(self.folders, self.enabled(), self.plugins)
        self.agents = AgentServer(self.commands, window.data_dir,
                                  on_event=lambda text: self.runner.post(lambda: window._say(text)))
        self.menu: Optional[QMenu] = None
        self._dynamic: List[QAction] = []
        self._anchor: Optional[QAction] = None

    # ---- plugins ----

    def enabled(self) -> List[str]:
        value = self.settings.get("plugins_enabled", [])
        return [str(v) for v in value] if isinstance(value, list) else []

    def set_enabled(self, plugin_id: str, on: bool) -> bool:
        """Turns a plugin on (loads it) or off. False if it failed to load (its error is in the list)."""
        info = next((p for p in self.found if p.id == plugin_id), None)
        if info is None:
            return False
        ids = [i for i in self.enabled() if i != plugin_id]
        ok = True
        if on:
            ok = pl.load_plugin(info, self.plugins)
            if ok:
                ids.append(plugin_id)
        elif info.loaded:
            pl.unload_plugin(info, self.plugins)
        self.settings.set("plugins_enabled", ids)
        self.settings.save()
        return ok

    def rescan(self) -> List[pl.PluginInfo]:
        loaded = {p.id: p for p in self.found if p.loaded}
        fresh = pl.discover(self.folders)
        self.found = [loaded.get(p.id, p) for p in fresh]
        for info in self.found:
            if info.id in self.enabled() and not info.loaded and info.ok:
                pl.load_plugin(info, self.plugins)
        return self.found

    def open_folder(self) -> None:
        os.makedirs(self.user_folder, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.user_folder))

    def open_guide(self, agents: bool = False) -> None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        local = os.path.join(root, "docs", "AGENTES_IA.md" if agents else "PLUGINS.md")
        QDesktopServices.openUrl(QUrl.fromLocalFile(local) if os.path.isfile(local)
                                 else QUrl(AGENTS_URL if agents else GUIDE_URL))

    def run_tool(self, tool: pl.Tool) -> None:
        try:
            tool.callback()
        except Exception as exc:                                    # noqa: BLE001 - un plugin no tumba el editor
            logging.exception("La herramienta «%s» del plugin %s falló", tool.label, tool.plugin)
            QMessageBox.warning(self.window, "Plugin", f"«{tool.label}» falló:\n{type(exc).__name__}: {exc}")

    # ---- agents ----

    def start_agents_if_wanted(self) -> None:
        if self.settings.get("agent_enabled", False):
            try:
                self.agents.start()
            except OSError as exc:
                logging.error("No pude activar la conexión para agentes: %s", exc)

    def set_agents(self, on: bool) -> str:
        if on:
            self.agents.start()
        else:
            self.agents.stop()
        self.settings.set("agent_enabled", bool(on))
        self.settings.save()
        return self.agents.url

    def shutdown(self) -> None:
        self.agents.stop()

    # ---- menu ----

    def build_menu(self, menu: QMenu) -> None:
        """Herramientas: the fixed entries are added by the window; this adds the plugins' part and keeps it fresh."""
        self.menu = menu
        self._anchor = menu.addSeparator()
        act = QAction("Plugins…", self.window)
        act.triggered.connect(lambda checked=False: self.plugins_dialog())
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("Conexión para agentes de IA (MCP)…", self.window)
        act.triggered.connect(lambda checked=False: self.agents_dialog())
        menu.addAction(act)
        menu.aboutToShow.connect(self._refresh_menu)

    def _refresh_menu(self) -> None:
        for act in self._dynamic:
            self.menu.removeAction(act)
        self._dynamic = []
        for info in self.found:
            tools = self.plugins.tools_of(info.id)
            if not info.loaded or not tools:
                continue
            sub = QMenu(info.name, self.menu)
            for tool in tools:
                a = sub.addAction(tool.label)
                if tool.description:
                    a.setToolTip(tool.description)
                a.triggered.connect(lambda checked=False, t=tool: self.run_tool(t))
            sub.setToolTipsVisible(True)
            self._dynamic.append(self.menu.insertMenu(self._anchor, sub))

    def plugins_dialog(self) -> None:
        from .tools_dialogs import PluginsDialog
        PluginsDialog(self, self.window).exec()

    def agents_dialog(self) -> None:
        from .tools_dialogs import AgentDialog
        AgentDialog(self, self.window).exec()
