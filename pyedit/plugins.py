"""
pyedit.plugins - community plugins for Cat Cinema Studio Pro (no Qt). Full guide: docs/PLUGINS.md.

A plugin is a FOLDER inside the plugins folder (Herramientas → Plugins… → Abrir la carpeta):

    mi-plugin/
        plugin.json     {"id": "mi-plugin", "name": "Mi plugin", "version": "1.0.0", "author": "Yo",
                         "description": "Qué hace", "entry": "main.py", "api": 1}
        main.py         def register(cat): ...

`register(cat)` receives a `PluginContext`:

    def register(cat):
        cat.add_tool("Marcador cada minuto", poner_marcadores)        # appears in the Herramientas menu
        cat.add_command("hello", "Says hello", {"name": {"type": "string"}}, hello, required=["name"])

    def poner_marcadores(cat):
        info = cat.call("get_project")                                # every editor command (editor.command_api)
        for t in range(60, int(info["duration"]), 60):
            cat.call("add_marker", time=t, name=f"{t // 60} min")
        cat.notify("Listo")

Plugins are programs: they are OFF until the person turns each one on (Herramientas → Plugins…). A broken
plugin NEVER stops the editor from opening: the error is shown in the list and the editor goes on without it.

The old hook (a loose `.py` with `register(api)` that calls `api.add_upscaler`) still works through
`load_plugins`, and a folder plugin can also add upscalers with `cat.add_upscaler`.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

API_VERSION = 1
MANIFEST = "plugin.json"
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")


class Upscaler:
    """Base de un rescalador de video. Sobrescribe `name`, `scales`, `available` y `process`."""

    name: str = "Rescalador"
    scales: Sequence[int] = (2,)

    def available(self) -> bool:
        return True

    def process(self, src: str, dst: str, scale: int,
                on_progress: Optional[Callable[[float], None]] = None,
                should_cancel: Optional[Callable[[], bool]] = None) -> str:
        raise NotImplementedError


@dataclass
class Tool:
    plugin: str
    label: str
    callback: Callable[[], Any]
    description: str = ""


@dataclass
class PluginInfo:
    id: str
    name: str
    folder: str
    version: str = "0.0.0"
    author: str = ""
    description: str = ""
    entry: str = "main.py"
    api: int = API_VERSION
    homepage: str = ""
    error: str = ""                     # why it could not be read or loaded
    loaded: bool = False

    @property
    def ok(self) -> bool:
        return not self.error


class PluginAPI:
    """Everything plugins registered: upscalers, menu tools and commands."""

    def __init__(self, commands=None) -> None:
        self.upscalers: Dict[str, Upscaler] = {}
        self.tools: List[Tool] = []
        self.commands = commands                     # editor.command_api.CommandAPI (None in tests without editor)
        self.ui = None                               # the window sets an object with notify/choose_file/ask_text
        self.plugins: Dict[str, PluginInfo] = {}
        self.on_change: Optional[Callable[[], None]] = None

    def add_upscaler(self, upscaler: Upscaler) -> None:
        if not isinstance(upscaler, Upscaler):
            raise TypeError("add_upscaler necesita una instancia de pyedit.plugins.Upscaler")
        if not upscaler.name:
            raise ValueError("el rescalador necesita un nombre")
        self.upscalers[upscaler.name] = upscaler

    def available_upscalers(self) -> List[Upscaler]:
        out = []
        for u in self.upscalers.values():
            try:
                if u.available():
                    out.append(u)
            except Exception:                                # noqa: BLE001 - un plugin que falla no cuenta como disponible
                logging.exception("El rescalador %s falló al comprobar su disponibilidad", u.name)
        return out

    def tools_of(self, plugin_id: str) -> List[Tool]:
        return [t for t in self.tools if t.plugin == plugin_id]

    def changed(self) -> None:
        if self.on_change:
            self.on_change()


class PluginContext:
    """What a folder plugin sees in `register(cat)`."""

    def __init__(self, api: PluginAPI, info: PluginInfo) -> None:
        self._api = api
        self.info = info
        self.folder = info.folder
        self.log = logging.getLogger(f"plugin.{info.id}")

    # ---- what the plugin offers ----

    def add_tool(self, label: str, callback: Callable[["PluginContext"], Any], description: str = "") -> None:
        """A menu entry under Herramientas → (plugin name). `callback(cat)` runs when clicked."""
        if not label or not callable(callback):
            raise ValueError("add_tool necesita un nombre y una función")
        self._api.tools.append(Tool(self.info.id, str(label), lambda: callback(self), description))

    def add_command(self, name: str, description: str, params: Optional[dict] = None,
                    fn: Optional[Callable[..., Any]] = None, required: Optional[List[str]] = None) -> str:
        """A command for AI agents and other plugins, named «<plugin id>.<name>». `fn(cat, **args)`."""
        if self._api.commands is None:
            raise RuntimeError("No hay editor: los comandos solo existen con el programa abierto")
        if not callable(fn):
            raise ValueError("add_command necesita una función")
        from editor.command_api import Command
        full = f"{self.info.id}.{name}"
        self._api.commands.add(Command(full, description, dict(params or {}), list(required or []),
                                       lambda _api, **kw: fn(self, **kw)))
        return full

    def add_upscaler(self, upscaler: Upscaler) -> None:
        self._api.add_upscaler(upscaler)

    # ---- using the editor ----

    def call(self, command: str, **args) -> Any:
        """Run an editor command (see list_commands / docs/PLUGINS.md). Each one is one undo step."""
        if self._api.commands is None:
            raise RuntimeError("No hay editor abierto")
        return self._api.commands.call(command, args)

    def commands(self) -> List[dict]:
        return self._api.commands.describe() if self._api.commands is not None else []

    def notify(self, text: str) -> None:
        """Message in the status bar."""
        ui = self._api.ui
        if ui is not None:
            ui.notify(str(text))
        else:
            self.log.info("%s", text)

    def choose_file(self, title: str = "Elegir archivo", filters: str = "Todos los archivos (*)",
                    save: bool = False) -> Optional[str]:
        ui = self._api.ui
        return ui.choose_file(title, filters, save) if ui is not None else None

    def ask_text(self, title: str, label: str, default: str = "") -> Optional[str]:
        ui = self._api.ui
        return ui.ask_text(title, label, default) if ui is not None else None

    # ---- the plugin's own settings (a JSON file in its folder) ----

    def settings(self) -> dict:
        try:
            with open(os.path.join(self.folder, "settings.json"), encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_settings(self, data: dict) -> None:
        with open(os.path.join(self.folder, "settings.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)


# --------------------------------------------------------------------------------------------------------
# Folder plugins
# --------------------------------------------------------------------------------------------------------

def read_manifest(folder: str) -> PluginInfo:
    """Reads plugin.json. A bad manifest gives a PluginInfo with `error` set (it is listed, never loaded)."""
    base = os.path.basename(os.path.normpath(folder))
    info = PluginInfo(id=base, name=base, folder=folder)
    try:
        with open(os.path.join(folder, MANIFEST), encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError:
        info.error = "Falta plugin.json"
        return info
    except ValueError as exc:
        info.error = f"plugin.json no es JSON válido: {exc}"
        return info
    if not isinstance(data, dict):
        info.error = "plugin.json debe ser un objeto"
        return info
    pid = str(data.get("id", "")).strip()
    if not _ID.match(pid):
        info.error = "«id» debe ser corto, en minúsculas, con letras, números, - o _"
        return info
    info.id = pid
    info.name = str(data.get("name") or pid)[:60]
    info.version = str(data.get("version", "0.0.0"))[:20]
    info.author = str(data.get("author", ""))[:60]
    info.description = str(data.get("description", ""))[:400]
    info.homepage = str(data.get("homepage", ""))[:200]
    info.entry = str(data.get("entry", "main.py"))
    try:
        info.api = int(data.get("api", API_VERSION))
    except (TypeError, ValueError):
        info.api = -1
    entry = os.path.normpath(os.path.join(folder, info.entry))
    if os.path.dirname(entry) != os.path.normpath(folder) or not entry.endswith(".py"):
        info.error = "«entry» debe ser un archivo .py dentro de la carpeta del plugin"
    elif not os.path.isfile(entry):
        info.error = f"No existe {info.entry}"
    elif info.api != API_VERSION:
        info.error = f"Es para la versión {info.api} de la API de plugins; esta es la {API_VERSION}"
    return info


def discover(folders: Sequence[str]) -> List[PluginInfo]:
    """Folder plugins found (with errors marked). If two share an id, the first folder wins."""
    out: Dict[str, PluginInfo] = {}
    for folder in folders:
        if not folder or not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if name.startswith((".", "_")) or not os.path.isdir(path):
                continue
            info = read_manifest(path)
            if info.id in out:
                continue
            out[info.id] = info
    return list(out.values())


def load_plugin(info: PluginInfo, api: PluginAPI) -> bool:
    """Runs the plugin's register(cat). False (and `info.error`) if it failed; what it registered is undone."""
    if info.loaded:
        return True
    if info.error:
        return False
    tools_before, ups_before = len(api.tools), set(api.upscalers)
    cmds_before = set(api.commands.commands) if api.commands is not None else set()
    entry = os.path.join(info.folder, info.entry)
    mod_name = f"catcinema_plugin_{info.id.replace('-', '_')}"
    try:
        spec = importlib.util.spec_from_file_location(mod_name, entry)
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        spec.loader.exec_module(module)
        register = getattr(module, "register", None)
        if not callable(register):
            raise RuntimeError("main.py no define register(cat)")
        register(PluginContext(api, info))
    except Exception as exc:                                   # noqa: BLE001 - nunca impedir que el editor abra
        logging.exception("No se pudo cargar el plugin %s", info.id)
        del api.tools[tools_before:]
        for k in set(api.upscalers) - ups_before:
            api.upscalers.pop(k, None)
        if api.commands is not None:
            for k in set(api.commands.commands) - cmds_before:
                api.commands.remove(k)
        sys.modules.pop(mod_name, None)
        info.error = f"{type(exc).__name__}: {exc}"
        return False
    info.loaded = True
    api.plugins[info.id] = info
    api.changed()
    return True


def unload_plugin(info: PluginInfo, api: PluginAPI) -> None:
    """Removes its tools and commands from the editor (its code stays in memory until the editor restarts)."""
    api.tools = [t for t in api.tools if t.plugin != info.id]
    if api.commands is not None:
        for name in [n for n in api.commands.commands if n.startswith(info.id + ".")]:
            api.commands.remove(name)
    info.loaded = False
    api.plugins.pop(info.id, None)
    api.changed()


def load_enabled(folders: Sequence[str], enabled: Sequence[str], api: PluginAPI) -> List[PluginInfo]:
    """Discovers all plugins and loads the ones the person turned on."""
    found = discover(folders)
    on = set(enabled)
    for info in found:
        if info.id in on and info.ok:
            load_plugin(info, api)
    return found


TEMPLATE_MAIN = '''"""{name} - plugin de Cat Cinema Studio Pro. Guía: docs/PLUGINS.md del programa."""


def register(cat):
    # Una herramienta en el menú Herramientas → {name}
    cat.add_tool("Poner un marcador cada minuto", marcadores,
                 "Añade un marcador en cada minuto de la secuencia")
    # Un comando que también pueden usar los agentes de IA: «{id}.contar_clips»
    cat.add_command("contar_clips", "Cuenta los clips de la secuencia", {{}}, contar_clips)


def marcadores(cat):
    info = cat.call("get_project")                 # todo lo que ve el editor, en JSON
    n = 0
    for t in range(60, int(info["duration"]) + 1, 60):
        cat.call("add_marker", time=t, name=f"{{t // 60}} min")
        n += 1
    cat.notify(f"{{n}} marcadores añadidos." if n else "La secuencia dura menos de un minuto.")


def contar_clips(cat):
    return len(cat.call("get_project")["clips"])
'''


def create_template(parent: str, plugin_id: str, name: str, author: str = "") -> str:
    """Creates a ready-to-edit example plugin folder. Returns its path."""
    if not _ID.match(plugin_id):
        raise ValueError("El identificador debe ir en minúsculas, con letras, números, - o _ (2 a 41 caracteres)")
    folder = os.path.join(parent, plugin_id)
    if os.path.exists(folder):
        raise FileExistsError(f"Ya existe {folder}")
    os.makedirs(folder)
    manifest = {"id": plugin_id, "name": name or plugin_id, "version": "1.0.0", "author": author,
                "description": "Describe aquí lo que hace tu plugin.", "entry": "main.py", "api": API_VERSION}
    with open(os.path.join(folder, MANIFEST), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    with open(os.path.join(folder, "main.py"), "w", encoding="utf-8") as fh:
        fh.write(TEMPLATE_MAIN.format(name=name or plugin_id, id=plugin_id))
    return folder


# --------------------------------------------------------------------------------------------------------
# Old hook: loose .py files with register(api) (upscalers)
# --------------------------------------------------------------------------------------------------------

def load_plugins(folders: Sequence[str], api: Optional[PluginAPI] = None) -> PluginAPI:
    """Carga todos los `*.py` sueltos de las carpetas (ignora los que empiezan por «_»)."""
    api = api or PluginAPI()
    for folder in folders:
        if not folder or not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".py") or name.startswith("_"):
                continue
            path = os.path.join(folder, name)
            try:
                spec = importlib.util.spec_from_file_location(f"ccsp_plugin_{name[:-3]}", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                register = getattr(module, "register", None)
                if not callable(register):
                    logging.warning("Plugin %s ignorado: no define register(api).", name)
                    continue
                register(api)
                logging.info("Plugin cargado: %s", name)
            except Exception:                                # noqa: BLE001 - nunca impedir que el editor abra
                logging.exception("No se pudo cargar el plugin %s", name)
    return api
