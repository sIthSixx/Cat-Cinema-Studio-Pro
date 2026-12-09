"""Íconos planos y minimalistas de Cat Cinema Studio Pro como SVG (sin Qt, solo texto).

Todos están dibujados en una cuadrícula de 24×24, con trazo redondeado (estilo lineal) y algún relleno sólido donde
ayuda a leerse (reproducir, pausa…). `{c}` es el color y `{w}` el grosor del trazo; se sustituyen en `svg_for`.
"""
from __future__ import annotations

from typing import Dict

_DOT = '<circle cx="{x}" cy="12" r="1.6" fill="{{c}}" stroke="none"/>'

# Cada valor es el contenido interno del <svg>. Los trazos usan los atributos del grupo; los rellenos lo piden aparte.
ICONS: Dict[str, str] = {
    # --- transporte ---
    "play": '<path d="M7.5 4.8v14.4L19.2 12z" fill="{c}"/>',
    "pause": '<rect x="6" y="5" width="4" height="14" rx="1" fill="{c}" stroke="none"/>'
             '<rect x="14" y="5" width="4" height="14" rx="1" fill="{c}" stroke="none"/>',
    "step_back": '<path d="M15 5l-7 7 7 7"/>',
    "step_fwd": '<path d="M9 5l7 7-7 7"/>',
    "prev_edit": '<path d="M6.5 5v14"/><path d="M18.5 5.5v13L9.5 12z" fill="{c}"/>',
    "next_edit": '<path d="M17.5 5v14"/><path d="M5.5 5.5v13L14.5 12z" fill="{c}"/>',
    "mark_in": '<path d="M15.5 4.5H9v15h6.5"/><path d="M12 12h7"/>',
    "mark_out": '<path d="M8.5 4.5H15v15H8.5"/><path d="M5 12h7"/>',
    "clear_marks": '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    "camera": '<path d="M3.5 8.5h3.2l1.6-2.5h7.4l1.6 2.5h3.2v10.5h-17z"/><circle cx="12" cy="13.5" r="3.3"/>',
    "fullscreen": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "volume": '<path d="M4 10v4h3.5l5 4V6l-5 4z" fill="{c}"/><path d="M16 9.2a4 4 0 010 5.6M18.6 6.8a7.5 7.5 0 010 10.4"/>',
    "mute": '<path d="M4 10v4h3.5l5 4V6l-5 4z" fill="{c}"/><path d="M16.5 9.5l4.5 5M21 9.5l-4.5 5"/>',
    "more": _DOT.format(x=5) + _DOT.format(x=12) + _DOT.format(x=19),
    # --- vistas / herramientas ---
    "list": '<path d="M4.5 7h15M4.5 12h15M4.5 17h15"/>',
    "grid": '<rect x="4.5" y="4.5" width="6" height="6" rx="1"/><rect x="13.5" y="4.5" width="6" height="6" rx="1"/>'
            '<rect x="4.5" y="13.5" width="6" height="6" rx="1"/><rect x="13.5" y="13.5" width="6" height="6" rx="1"/>',
    "select": '<path d="M6 4l12 7.5-5.4 1.4L10 18.5z" fill="{c}"/>',
    "razor": '<path d="M2.8 17.6l6.4-6.4 3.6 3.6-6.4 6.4z"/>'      # cuchilla: mango
             '<path d="M10.8 10.4l6.4-6.6 4-.9-7.3 10.7z" fill="{c}"/>',      # y hoja de cúter con punta en ángulo
    "text": '<path d="M5.5 7V5.5h13V7M12 5.5v13M9 18.5h6"/>',
    "magnet": '<path d="M6 4.5v6.5a6 6 0 0012 0V4.5h-3.6V11a2.4 2.4 0 01-4.8 0V4.5z"/><path d="M6 8h3.6M14.4 8H18"/>',
    # --- pistas ---
    "eye": '<path d="M2.5 12S6 5.8 12 5.8 21.5 12 21.5 12 18 18.2 12 18.2 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    "eye_off": '<path d="M2.5 12S6 5.8 12 5.8 21.5 12 21.5 12 18 18.2 12 18.2 2.5 12 2.5 12z" opacity=".55"/>'
               '<path d="M4.5 4.5l15 15"/>',
    "lock": '<rect x="5.5" y="10.5" width="13" height="9.5" rx="1.6" fill="{c}"/><path d="M8.5 10.5V8a3.5 3.5 0 017 0v2.5"/>',
    "unlock": '<rect x="5.5" y="10.5" width="13" height="9.5" rx="1.6"/><path d="M8.5 10.5V8a3.5 3.5 0 016.6-1.6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "track_taller": '<path d="M12 3.5v17M8 7.5l4-4 4 4M8 16.5l4 4 4-4"/>',
    "track_shorter": '<path d="M12 3.5v6M12 20.5v-6M8 6l4 4 4-4M8 18l4-4 4 4"/>',
    "fit_tracks": '<path d="M4 4.5h16M4 19.5h16M7 9h10M7 12h10M7 15h10"/>',
    "hand": '<path d="M8 12V6.5a1.5 1.5 0 013 0V11m0-5a1.5 1.5 0 013 0v5m0-4a1.5 1.5 0 013 0v7a6 6 0 01-6 6h-1a6 6 0 01-5-3l-2.5-4a1.5 1.5 0 012.5-1.6L8 14"/>',
    "track_forward": '<path d="M4 5v14M7 12h6M10.5 9.2L13.3 12l-2.8 2.8"/>'
                     '<rect x="15.5" y="5.5" width="5" height="5" rx="1"/><rect x="15.5" y="13.5" width="5" height="5" rx="1"/>',
    "ripple_edit": '<path d="M4 5.5h4.5v13H4"/>'                           # borde del clip que se recorta
                   '<path d="M12 12h8.5M17.5 9l3 3-3 3"/><path d="M12 7.5h4M12 16.5h4" opacity=".55"/>',
    "slip": '<rect x="3" y="7" width="18" height="10" rx="1.5"/><path d="M8 12h8M10 9.5L7.5 12 10 14.5M14 9.5l2.5 2.5-2.5 2.5"/>',
    "rolling": '<path d="M8 6h3v12H8M16 6h-3v12h3"/>'                   # el corte entre dos clips
               '<path d="M2.5 12h3.5M4 10l-1.8 2 1.8 2M21.5 12H18M20 10l1.8 2-1.8 2"/>',
    "slide": '<rect x="8.5" y="6.5" width="7" height="11" rx="1.2"/><path d="M3 12h3.5M4.8 10l-1.8 2 1.8 2M17.5 12H21M19.2 10l1.8 2-1.8 2"/>',
    "rate_stretch": '<path d="M4 6v12M20 6v12M4 12h16M7 9l-3 3 3 3M17 9l3 3-3 3"/><path d="M10 8.5l2 3.5-2 3.5" opacity=".6"/>',
    "zoom_in": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5M10.5 8v5M8 10.5h5"/>',
    "zoom_out": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5M8 10.5h5"/>',
    "fit": '<path d="M3.5 12h17M8 7.5L3.5 12 8 16.5M16 7.5l4.5 4.5-4.5 4.5"/>',
    # --- proyecto ---
    "import": '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19.5h14"/>',
    "export": '<path d="M12 15V4.5M7.5 9L12 4.5 16.5 9M5 13.5v6h14v-6"/>',
    "music": '<path d="M9.5 17.5V6l9-2v11.5"/><circle cx="7" cy="17.5" r="2.5" fill="{c}"/><circle cx="16.5" cy="15.5" r="2.5" fill="{c}"/>',
    "film": '<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M8 5v14M16 5v14M4 9.5h4M16 9.5h4M4 14.5h4M16 14.5h4"/>',
    "transform": '<rect x="7" y="7" width="10" height="10"/><path d="M3.5 3.5h4v4h-4zM16.5 3.5h4v4h-4zM3.5 16.5h4v4h-4zM16.5 16.5h4v4h-4z"/>',
    "stopwatch": '<circle cx="12" cy="13.5" r="6.5"/><path d="M12 13.5V10M9.5 3.5h5M12 3.5V7"/>',
    "keyframe": '<path d="M12 5l6.5 7-6.5 7-6.5-7z"/>',
    "keyframe_on": '<path d="M12 5l6.5 7-6.5 7-6.5-7z" fill="{c}"/>',
    "key_add": '<path d="M9 6.5l5 5.5-5 5.5-5-5.5z" fill="{c}"/><path d="M18 4.5v6M15 7.5h6"/>',
    "key_remove": '<path d="M9 6.5l5 5.5-5 5.5-5-5.5z" fill="{c}"/><path d="M15 7.5h6"/>',
    "reset": '<path d="M5.5 12a6.5 6.5 0 106.5-6.5M5.5 5v4.5H10"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "close": '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    "folder": '<path d="M3.5 7.5a2 2 0 012-2h4l2 2.5h7a2 2 0 012 2v7.5a2 2 0 01-2 2h-13a2 2 0 01-2-2z"/>',
    "folder_plus": '<path d="M3.5 7.5a2 2 0 012-2h4l2 2.5h7a2 2 0 012 2v7.5a2 2 0 01-2 2h-13a2 2 0 01-2-2z"/><path d="M12 11v5M9.5 13.5h5"/>',
    "drive": '<rect x="3.5" y="8" width="17" height="8" rx="2"/><path d="M7 12h.01M10 12h.01"/>',
    "trash": '<path d="M5 7h14M10 7V4.5h4V7M7 7l.8 12.5h8.4L17 7M10.5 10.5v6M13.5 10.5v6"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/>',
    "fx": '<path d="M4.5 18.5l5-13 5 13M6.5 13.5h6"/><path d="M16.5 10l4 7M20.5 10l-4 7"/>',
    "marker": '<path d="M6 4.5h12v10l-6 5-6-5z" fill="{c}"/>',
    "history": '<path d="M4 12a8 8 0 108-8 8 8 0 00-6 2.7M4 4v4.5h4.5M12 8v4.5l3 2"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8v.01"/>',
    "eyedropper": '<path d="M14.5 5.5l4 4M16 4a2.1 2.1 0 013 3l-2 2-3-3zM13.5 8L5 16.5V19h2.5L16 10.5"/>',
    "wand": '<path d="M5 19l9-9M13 6.5l4.5 4.5M17.5 3.5v3M16 5h3M7 5.5v2M6 6.5h2"/>',
    "color": '<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5v17M12 12L4.7 16M12 12l7.3 4"/>',
    "wheel": '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="3" fill="{c}"/>',
    "curve": '<path d="M4 20h16M4 20V4M5 19c6-1 9-6 14-14"/>',
    "scopes": '<path d="M3.5 18.5l4-6 3 3 4-8 3 4 3-2"/><path d="M3.5 20.5h17"/>',
    "up": '<path d="M12 18.5v-13M7 10.5l5-5 5 5"/>',
    "mixer": '<path d="M7 4v16M12 4v16M17 4v16"/><rect x="5" y="12" width="4" height="3" fill="{c}"/><rect x="10" y="7" width="4" height="3" fill="{c}"/><rect x="15" y="14" width="4" height="3" fill="{c}"/>',
    "sound": '<path d="M4 12h2M8 8v8M12 5v14M16 8v8M20 12h-2"/>',
    "graphics": '<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M8 15l2.5-3 2 2 2.5-4 2 5"/>',
    "tracks": '<path d="M4 7h16M4 12h16M4 17h16"/><circle cx="8" cy="7" r="1.5" fill="{c}"/><circle cx="14" cy="12" r="1.5" fill="{c}"/><circle cx="10" cy="17" r="1.5" fill="{c}"/>',
    "scratch": '<path d="M6 19c1.5-4.5 3-9 6.5-14M10 20c1.2-3.6 2.6-7 5.5-11.5M14.5 20.5c.9-2.6 2-5 4-8"/>',
    "insert": '<path d="M3.5 14h6v5h-6zM14.5 14h6v5h-6zM12 4v9M9.5 10.5L12 13l2.5-2.5"/>',
    "overwrite": '<path d="M3.5 14h17v5h-17zM12 4v7M9.5 8.5L12 11l2.5-2.5"/>',
    "lift": '<path d="M4 7.5h5v9H4M20 7.5h-5v9h5M12 5v6M9.5 8.5L12 5l2.5 3.5"/>',
    "extract": '<path d="M4 7.5h5v9H4M20 7.5h-5v9h5M9.5 12h5M12.5 9.5L15 12l-2.5 2.5"/>',
    "camera_frame": '<path d="M3.5 8.5h3.2l1.6-2.5h7.4l1.6 2.5h3.2v10h-17z"/><circle cx="12" cy="13.5" r="3.2"/>',
    "wrench": '<path d="M14.5 5.5a4 4 0 00-4.8 5.3L4.5 16a1.8 1.8 0 002.5 2.5l5.2-5.2a4 4 0 005.3-4.8l-2.5 2.5-2.2-.5-.5-2.2z"/>',
    "link": '<path d="M10 14a3.5 3.5 0 005 0l3-3a3.5 3.5 0 00-5-5l-1 1M14 10a3.5 3.5 0 00-5 0l-3 3a3.5 3.5 0 005 5l1-1"/>',
    "captions": '<rect x="3.5" y="6" width="17" height="12" rx="2"/><path d="M7.5 11.5h3M13.5 11.5h3M7.5 14.5h5M14.5 14.5h2"/>',
}


def icon_names() -> list:
    return sorted(ICONS)


def svg_for(name: str, color: str = "#d6d6da", stroke: float = 1.8) -> str:
    """SVG completo del ícono `name` en el color indicado ('#rrggbb')."""
    body = ICONS[name].replace("{c}", color).replace("{w}", f"{stroke:g}")
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">'
            f'<g fill="none" stroke="{color}" stroke-width="{stroke:g}" stroke-linecap="round" stroke-linejoin="round">'
            f'{body}</g></svg>')
