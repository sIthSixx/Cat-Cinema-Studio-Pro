"""
Punto de enganche para herramientas propias (SIN Qt): rescaladores, efectos de video, exportadores…

Cómo se usa
-----------
1. Crea un archivo `.py` en la carpeta `plugins/` (junto a `cat_cinema_studio_pro.py`, o en la carpeta de datos del usuario).
2. Define una función `register(api)` y registra lo que ofrece:

       from pyedit.plugins import Upscaler

       class MiRescalador(Upscaler):
           name = "Mi rescalador RTX"
           scales = (2, 4)
           def available(self):           # ¿puede correr en este equipo? (GPU RTX, modelo instalado…)
               return True
           def process(self, src, dst, scale, on_progress=None, should_cancel=None):
               ...                          # escribe el video rescalado en `dst`

       def register(api):
           api.add_upscaler(MiRescalador())

El programa descubre los plugins al arrancar (`load_plugins`). Un plugin roto NUNCA impide que el editor abra:
el error queda anotado y se sigue sin él. Por ahora solo existe la categoría «rescaladores»; las demás se irán
añadiendo cuando se integren las herramientas.
"""
from __future__ import annotations

import importlib.util
import logging
import os
from typing import Callable, Dict, List, Optional, Sequence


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


class PluginAPI:
    """Lo que ve un plugin dentro de `register(api)`."""

    def __init__(self) -> None:
        self.upscalers: Dict[str, Upscaler] = {}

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


def load_plugins(folders: Sequence[str], api: Optional[PluginAPI] = None) -> PluginAPI:
    """Carga todos los `*.py` de las carpetas (ignora los que empiezan por «_»). Devuelve la API con lo registrado."""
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
