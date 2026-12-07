"""Marca de Cat Cinema Studio Pro (sin Qt): versión, créditos y dónde están el logo, el ícono y la pantalla de inicio.

El arte es reemplazable: basta poner tu propio `splash.png`, `logo.png`, `icon.png` o `icon.ico` en la carpeta `assets/`.
"""
from __future__ import annotations

import os
from typing import Optional

VERSION = "1.05"
VERSION_LABEL = f"Versión {VERSION}"
APP_TITLE = "Cat Cinema Studio Pro"
BRAND = "Vibe Code Lab"                     # sello / marca secundaria de César (su empresa ficticia); NO es el desarrollador
LICENSE = "GPL-3.0-or-later"              # software libre, como Blender: gratis para usar, estudiar, cambiar y compartir
COPYRIGHT = "© 2026 César Neftalí Ureña. Software libre bajo la licencia GNU GPL v3 o posterior."
CREDITS = "© César Ureña · Libre y gratuito (GPL-3.0)"

# Mensajes de la pantalla de inicio, en el orden en que se muestran al arrancar.
SPLASH_STEPS = ("Iniciando…", "Cargando el espacio de trabajo…", "Buscando tu tarjeta gráfica…", "Cargando plugins…", "Listo")


def assets_dir() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")


def asset_path(name: str) -> Optional[str]:
    """Ruta absoluta de un archivo de `assets/`, o None si no existe."""
    path = os.path.join(assets_dir(), name)
    return path if os.path.isfile(path) else None


def window_icon_path() -> Optional[str]:
    return asset_path("icon.ico") or asset_path("icon.png")
