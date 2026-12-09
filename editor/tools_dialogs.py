"""Ventanas del menú Herramientas: Plugins… y Conexión para agentes de IA (MCP)…"""
from __future__ import annotations

import json
import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
                               QTabWidget, QVBoxLayout)

from pyedit import plugins as pl

MUTED = "color: #a8a8b3;"
WARN = "color: #e8b04a;"


def _label(text: str, style: str = MUTED) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet(style)
    return lab


# --------------------------------------------------------------------------
# Plugins
# --------------------------------------------------------------------------

class PluginsDialog(QDialog):
    def __init__(self, host, parent=None) -> None:
        super().__init__(parent)
        self.host = host
        self.setWindowTitle("Plugins")
        self.setMinimumSize(560, 440)
        lay = QVBoxLayout(self)
        lay.addWidget(_label("Los plugins añaden herramientas al menú Herramientas y comandos para los agentes de IA. "
                             "Cada plugin es una carpeta dentro de la carpeta de plugins; marca los que quieras usar."))
        lay.addWidget(_label("Un plugin es un programa: activa solo los que vengan de alguien de confianza.", WARN))
        self.list = QListWidget()
        self.list.itemChanged.connect(self._toggled)
        self.list.currentItemChanged.connect(lambda *_: self._show_details())
        lay.addWidget(self.list, 1)
        self.details = _label("")
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setMinimumHeight(64)
        self.details.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.details)

        row = QHBoxLayout()
        for text, slot in (("Abrir la carpeta de plugins", host.open_folder),
                           ("Crear un plugin de ejemplo…", self._create),
                           ("Guía para crear plugins", host.open_guide),
                           ("Volver a buscar", self._rescan)):
            b = QPushButton(text)
            b.clicked.connect(lambda checked=False, f=slot: f())
            row.addWidget(b)
        lay.addLayout(row)
        box = QDialogButtonBox()
        box.addButton("Cerrar", QDialogButtonBox.ButtonRole.AcceptRole).clicked.connect(self.accept)
        lay.addWidget(box)
        self._fill()

    def _fill(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        on = set(self.host.enabled())
        for info in self.host.found:
            text = f"{info.name}   {info.version}" + (f"  ·  {info.author}" if info.author else "")
            if info.error:
                text += "   ⚠ no se puede usar"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, info.id)
            flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
            if not info.error or info.id in on:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            item.setFlags(flags)
            item.setCheckState(Qt.CheckState.Checked if info.id in on and info.loaded else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        if not self.host.found:
            item = QListWidgetItem("No hay plugins todavía. Crea uno de ejemplo o copia su carpeta en la carpeta de plugins.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
        self.list.blockSignals(False)
        if self.host.found:
            self.list.setCurrentRow(0)
        self._show_details()

    def _info(self):
        item = self.list.currentItem()
        pid = item.data(Qt.ItemDataRole.UserRole) if item else None
        return next((p for p in self.host.found if p.id == pid), None)

    def _show_details(self) -> None:
        info = self._info()
        if info is None:
            self.details.setText("")
            return
        lines = [info.description or "Sin descripción.", f"Carpeta: {info.folder}"]
        if info.loaded:
            tools = [t.label for t in self.host.plugins.tools_of(info.id)]
            cmds = [n for n in self.host.commands.commands if n.startswith(info.id + ".")]
            if tools:
                lines.append("En Herramientas: " + ", ".join(tools))
            if cmds:
                lines.append("Comandos: " + ", ".join(cmds))
        if info.error:
            lines.append("⚠ " + info.error)
        self.details.setText("\n".join(lines))

    def _toggled(self, item: QListWidgetItem) -> None:
        pid = item.data(Qt.ItemDataRole.UserRole)
        on = item.checkState() == Qt.CheckState.Checked
        ok = self.host.set_enabled(pid, on)
        if on and not ok:
            info = next((p for p in self.host.found if p.id == pid), None)
            QMessageBox.warning(self, "Plugins", f"No se pudo activar «{info.name if info else pid}»:\n"
                                                 f"{info.error if info else ''}")
        self._fill()
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == pid:
                self.list.setCurrentRow(i)

    def _rescan(self) -> None:
        self.host.rescan()
        self._fill()

    def _create(self) -> None:
        name, ok = QInputDialog.getText(self, "Plugin de ejemplo", "Nombre del plugin:", text="Mi plugin")
        if not ok or not name.strip():
            return
        pid = "".join(ch if ch.isalnum() else "-" for ch in name.strip().lower()).strip("-")[:41] or "mi-plugin"
        try:
            os.makedirs(self.host.user_folder, exist_ok=True)
            folder = pl.create_template(self.host.user_folder, pid, name.strip())
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Plugin de ejemplo", str(exc))
            return
        self._rescan()
        QMessageBox.information(self, "Plugin de ejemplo",
                                f"Listo: {folder}\n\nAbre main.py con cualquier editor de texto para cambiarlo. "
                                f"Márcalo en la lista para activarlo; aparecerá en el menú Herramientas.")


# --------------------------------------------------------------------------
# Conexión para agentes de IA (MCP)
# --------------------------------------------------------------------------

def bridge_command() -> list:
    """How an AI app that starts a program (MCP over stdio) launches the bridge."""
    if getattr(sys, "frozen", False):
        return [os.path.join(os.path.dirname(sys.executable), "catcinema-mcp.exe")]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [sys.executable, os.path.join(root, "catcinema_mcp.py")]


class AgentDialog(QDialog):
    def __init__(self, host, parent=None) -> None:
        super().__init__(parent)
        self.host = host
        self.server = host.agents
        self.setWindowTitle("Conexión para agentes de IA (MCP)")
        self.setMinimumSize(620, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(_label(
            "Opcional. Si usas una app de IA compatible con MCP (Model Context Protocol), puedes conectarla aquí para "
            "que edite contigo: importar, cortar, poner textos y subtítulos, efectos, exportar… Tú ves cada cambio en "
            "la línea de tiempo y puedes deshacerlo con Ctrl+Z."))
        self.enable = QCheckBox("Activar la conexión")
        self.enable.setChecked(self.server.running)
        self.enable.toggled.connect(self._toggle)
        lay.addWidget(self.enable)

        form = QFormLayout()
        self.address = QLineEdit()
        self.address.setReadOnly(True)
        form.addRow("Dirección:", self.address)
        key_row = QHBoxLayout()
        self.key = QLineEdit()
        self.key.setReadOnly(True)
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        key_row.addWidget(self.key, 1)
        self.show_key = QPushButton("Mostrar")
        self.show_key.setCheckable(True)
        self.show_key.toggled.connect(lambda on: (self.key.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password), self._refresh()))
        copy = QPushButton("Copiar")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.server.token))
        renew = QPushButton("Clave nueva")
        renew.setToolTip("Las apps conectadas con la clave anterior dejan de tener acceso")
        renew.clicked.connect(self._renew)
        for b in (self.show_key, copy, renew):
            key_row.addWidget(b)
        form.addRow("Clave:", key_row)
        lay.addLayout(form)

        lay.addWidget(_label("Cómo conectarla (elige la de tu app):"))
        self.tabs = QTabWidget()
        self.http_text = self._snippet()
        self.stdio_text = self._snippet()
        self.tabs.addTab(self.http_text, "Apps con dirección (HTTP)")
        self.tabs.addTab(self.stdio_text, "Apps que abren un programa (stdio)")
        lay.addWidget(self.tabs, 1)
        copy_snip = QPushButton("Copiar estas instrucciones")
        copy_snip.clicked.connect(lambda: QGuiApplication.clipboard().setText(
            self._http_text(self.server.token) if self.tabs.currentIndex() == 0 else self.stdio_text.toPlainText()))
        lay.addWidget(copy_snip, 0, Qt.AlignmentFlag.AlignLeft)

        lay.addWidget(_label("Solo funciona en este equipo (nunca desde internet ni desde páginas web) y solo con la "
                             "clave. Un agente puede cambiar tu proyecto: guarda antes y apaga la conexión cuando no "
                             "la uses. No compartas la clave.", WARN))
        box = QDialogButtonBox()
        guide = box.addButton("Guía", QDialogButtonBox.ButtonRole.HelpRole)
        guide.clicked.connect(lambda: host.open_guide(agents=True))
        box.addButton("Cerrar", QDialogButtonBox.ButtonRole.AcceptRole).clicked.connect(self.accept)
        lay.addWidget(box)
        self._refresh()

    @staticmethod
    def _snippet() -> QPlainTextEdit:
        t = QPlainTextEdit()
        t.setReadOnly(True)
        t.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        return t

    def _toggle(self, on: bool) -> None:
        try:
            self.host.set_agents(on)
        except OSError as exc:
            QMessageBox.warning(self, "Conexión para agentes", f"No se pudo activar: {exc}")
            self.enable.blockSignals(True)
            self.enable.setChecked(False)
            self.enable.blockSignals(False)
        self._refresh()

    def _http_text(self, key: str) -> str:
        url = self.server.url or f"http://127.0.0.1:{self.server.port}/mcp"
        return ("Para apps que piden una dirección (servidor MCP «HTTP» o «Streamable HTTP»):\n\n"
                f"  Dirección:  {url}\n"
                f"  Cabecera:   Authorization: Bearer {key}\n\n"
                "Ejemplo con una app de terminal que admite «mcp add»:\n\n"
                f"  claude mcp add --transport http cat-cinema {url} --header \"Authorization: Bearer {key}\"\n")

    def _renew(self) -> None:
        self.server.new_token()
        self._refresh()

    def _refresh(self) -> None:
        on = self.server.running
        if not self.server.token:
            from .agent_server import ensure_config
            self.server.cfg = ensure_config(self.server.data_dir)
        url = self.server.url or f"http://127.0.0.1:{self.server.port}/mcp"
        self.address.setText(url if on else f"{url}   (apagada)")
        self.key.setText(self.server.token)
        shown = self.show_key.isChecked()
        self.http_text.setPlainText(self._http_text(self.server.token if shown else "<clave: pulsa Mostrar>"))
        cmd = bridge_command()
        entry = {"command": cmd[0]}
        if len(cmd) > 1:
            entry["args"] = cmd[1:]
        self.stdio_text.setPlainText(
            "Para apps que se configuran con un archivo JSON «mcpServers» (abren un programa):\n\n"
            + json.dumps({"mcpServers": {"cat-cinema": entry}}, indent=2, ensure_ascii=False)
            + "\n\nEse programa lee la dirección y la clave solo; Cat Cinema debe estar abierto y con la conexión "
              "activada.\n")
