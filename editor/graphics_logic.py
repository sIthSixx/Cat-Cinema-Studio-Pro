"""Plantillas de gráficos (SIN Qt): títulos listos para soltar en el cabezal. Cada plantilla crea un clip de texto real."""
from __future__ import annotations

from typing import Dict, List, Optional

from .controller import Controller

TEMPLATES: List[Dict] = [
    {"key": "titulo", "name": "Título centrado", "text": "Título", "size": 110, "color": "white", "position": "center",
     "box": False, "duration": 4.0, "tip": "Texto grande en el centro, sin fondo"},
    {"key": "subtitulo", "name": "Subtítulo", "text": "Subtítulo", "size": 56, "color": "white", "position": "bottom",
     "box": True, "duration": 4.0, "tip": "Texto pequeño abajo, con caja oscura (legible sobre cualquier imagen)"},
    {"key": "tercio", "name": "Tercio inferior", "text": "Nombre y cargo", "size": 52, "color": "white", "position": "bottom-left",
     "box": True, "duration": 5.0, "tip": "Identifica a una persona: abajo a la izquierda con caja"},
    {"key": "esquina", "name": "Marca en la esquina", "text": "MI CANAL", "size": 36, "color": "yellow", "position": "top-right",
     "box": False, "duration": 6.0, "tip": "Nombre o logo de texto arriba a la derecha"},
    {"key": "cabecera", "name": "Cabecera", "text": "Capítulo 1", "size": 72, "color": "white", "position": "top",
     "box": True, "duration": 3.0, "tip": "Título de sección arriba, con caja"},
    {"key": "creditos", "name": "Créditos finales", "text": "Gracias por ver", "size": 90, "color": "white", "position": "center",
     "box": False, "duration": 6.0, "tip": "Cierre del video"},
]


def template(key: str) -> Optional[Dict]:
    return next((t for t in TEMPLATES if t["key"] == key), None)


def add_template(controller: Controller, key: str, start: Optional[float] = None) -> Optional[str]:
    """Añade la plantilla como clip de texto en el cabezal (o en `start`) y lo selecciona. Un solo paso de deshacer."""
    t = template(key)
    if t is None:
        return None
    with controller.transaction("Añadir plantilla de gráficos"):
        at = controller.playhead if start is None else start
        cid = controller.project.add_text(at, t["duration"], t["text"])
        controller.project.set_props(cid, name=t["name"], size=t["size"], color=t["color"], position=t["position"],
                                     box=t["box"])
    controller.select([cid])
    return cid
