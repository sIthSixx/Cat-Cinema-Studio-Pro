"""
pyedit.fonts - Fuentes de letra instaladas en el equipo, con su archivo (SIN Qt).

El render dibuja los textos con FFmpeg, que necesita el ARCHIVO de la fuente (.ttf/.otf/.ttc). Aquí se arma la
lista «familia → estilos → archivo»:
  * Windows: el registro de fuentes del sistema y el del usuario (las instaladas solo para él).
  * Otros sistemas: las carpetas de fuentes habituales (la familia sale del nombre del archivo).
Cada familia tiene hasta cuatro estilos: normal, negrita, cursiva y negrita cursiva. Si la que se pide no existe se
usa la más parecida, y si la familia falta (proyecto abierto en otro equipo) se vuelve a la fuente de siempre.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Dict, List, Optional, Tuple

REGULAR, BOLD, ITALIC, BOLD_ITALIC = "regular", "bold", "italic", "bold_italic"
DEFAULT_FAMILY = "Arial"
FONT_EXTS = (".ttf", ".otf", ".ttc")

_STYLE_WORDS = (("bold italic", BOLD_ITALIC), ("bold oblique", BOLD_ITALIC), ("bold", BOLD),
                ("italic", ITALIC), ("oblique", ITALIC), ("regular", REGULAR))
_cache: Optional[Dict[str, Dict[str, str]]] = None


def style_of(bold: bool, italic: bool) -> str:
    return BOLD_ITALIC if bold and italic else BOLD if bold else ITALIC if italic else REGULAR


def parse_entry(name: str) -> List[Tuple[str, str]]:
    """«Segoe UI Bold Italic (TrueType)» → [("Segoe UI", "bold_italic")]. Las colecciones («Cambria & Cambria Math»)
    dan una entrada por familia."""
    name = re.sub(r"\s*\((TrueType|OpenType|All res)\)\s*$", "", name.strip(), flags=re.IGNORECASE)
    out = []
    for part in (p.strip() for p in name.split("&")):
        if not part:
            continue
        low = part.lower()
        style = REGULAR
        for words, st in _STYLE_WORDS:
            if low.endswith(" " + words):
                part = part[: -len(words) - 1].strip()
                style = st
                break
        out.append((part, style))
    return out


def _add(table: Dict[str, Dict[str, str]], family: str, style: str, path: str) -> None:
    if family and path.lower().endswith(FONT_EXTS) and os.path.isfile(path):
        table.setdefault(family, {}).setdefault(style, path)


def _windows_fonts() -> Dict[str, Dict[str, str]]:
    import winreg
    table: Dict[str, Dict[str, str]] = {}
    windir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    keys = ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"))
    for root, sub in keys:
        try:
            key = winreg.OpenKey(root, sub)
        except OSError:
            continue
        with key:
            i = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                i += 1
                path = str(value)
                if not os.path.isabs(path):
                    path = os.path.join(windir, path)
                for family, style in parse_entry(str(name)):
                    _add(table, family, style, path)
    return table


def _folder_fonts() -> Dict[str, Dict[str, str]]:
    table: Dict[str, Dict[str, str]] = {}
    dirs = ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"),
            os.path.expanduser("~/.local/share/fonts"), "/Library/Fonts", "/System/Library/Fonts",
            os.path.expanduser("~/Library/Fonts")]
    for d in dirs:
        for base, _sub, files in os.walk(d):
            for f in files:
                stem = os.path.splitext(f)[0].replace("_", " ").replace("-", " ")
                for family, style in parse_entry(stem):
                    _add(table, family, style, os.path.join(base, f))
    return table


def families(refresh: bool = False) -> Dict[str, Dict[str, str]]:
    """{familia: {estilo: archivo}} de las fuentes instaladas (se lee una vez)."""
    global _cache
    if _cache is None or refresh:
        try:
            _cache = _windows_fonts() if sys.platform == "win32" else _folder_fonts()
        except Exception:                                  # noqa: BLE001 - sin lista: queda la fuente de siempre
            _cache = {}
    return _cache


def family_names() -> List[str]:
    return sorted(families(), key=str.lower)


def font_file(family: str, bold: bool = True, italic: bool = False) -> Optional[str]:
    """El archivo para dibujar esa familia y estilo (o el estilo más parecido). None si la familia no está."""
    styles = families().get(family or DEFAULT_FAMILY)
    if not styles:
        return None
    want = style_of(bold, italic)
    for st in (want, BOLD if bold else REGULAR, REGULAR, BOLD, ITALIC, BOLD_ITALIC):
        if st in styles:
            return styles[st]
    return next(iter(styles.values()), None)
