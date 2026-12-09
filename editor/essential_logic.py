"""
Sonido esencial (SIN Qt): etiqueta un clip de audio como Diálogo, Música, Efectos o Ambiente y le aplica un paquete de efectos
de audio REALES (reducir ruido, quitar zumbido, claridad, compresión, volumen automático) que se oyen en la exportación.

Los efectos creados llevan la marca "es" para poder reemplazarlos al retocar los ajustes sin tocar los efectos que añadió el usuario.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from pyedit import effects
from pyedit.project import TClip

from .controller import Controller

TAGS: List[Tuple[str, str]] = [("dialogue", "Diálogo"), ("music", "Música"), ("sfx", "Efectos de sonido"),
                               ("ambience", "Ambiente")]

# Ajustes de partida de cada etiqueta
DEFAULTS: Dict[str, Dict[str, Any]] = {
    "dialogue": {"noise": 35.0, "hum": False, "hum_freq": "50", "clarity": 40.0, "dynamics": 50.0, "loudness": True, "target": -16.0},
    "music": {"noise": 0.0, "hum": False, "hum_freq": "50", "clarity": 10.0, "dynamics": 20.0, "loudness": True, "target": -20.0},
    "sfx": {"noise": 0.0, "hum": False, "hum_freq": "50", "clarity": 0.0, "dynamics": 30.0, "loudness": False, "target": -18.0},
    "ambience": {"noise": 0.0, "hum": False, "hum_freq": "50", "clarity": 0.0, "dynamics": 10.0, "loudness": True, "target": -26.0},
}
ZERO = {"noise": 0.0, "hum": False, "hum_freq": "50", "clarity": 0.0, "dynamics": 0.0, "loudness": False, "target": -16.0}


def tag_label(tag: str) -> str:
    return dict(TAGS).get(tag, tag)


def build_entries(settings: Dict[str, Any]) -> List[dict]:
    """Efectos de audio (en orden de aplicación) que equivalen a esos ajustes."""
    s = {**ZERO, **settings}
    out: List[dict] = []
    if s["hum"]:
        out.append(effects.new_entry("audio_hum", {"freq": str(s["hum_freq"])}))
    if s["clarity"] > 0:
        k = float(s["clarity"]) / 100.0
        out.append(effects.new_entry("audio_eq3", {"low_gain": -3.0 * k, "low_freq": 120.0, "mid_gain": 5.0 * k, "mid_freq": 3000.0,
                                                   "mid_q": 1.0, "high_gain": 2.5 * k, "high_freq": 8000.0}))
        out.append(effects.new_entry("audio_highpass", {"freq": 60.0 + 60.0 * k}))
    if s["noise"] > 0:
        out.append(effects.new_entry("audio_denoise", {"reduction": float(s["noise"]) * 0.6}))
    if s["dynamics"] > 0:
        k = float(s["dynamics"]) / 100.0
        out.append(effects.new_entry("audio_compressor", {"threshold": -16.0 - 14.0 * k, "ratio": 1.5 + 4.5 * k, "attack": 15.0,
                                                          "release": 250.0, "makeup": 1.0 + 4.0 * k}))
    if s["loudness"]:
        out.append(effects.new_entry("audio_loudness", {"method": "lufs", "target": float(s["target"])}))
    return out


def managed(clip: Optional[TClip]) -> List[dict]:
    return [] if clip is None else [e for e in clip.effects if "es" in e]


def current(clip: Optional[TClip]) -> Tuple[str, Dict[str, Any]]:
    """(etiqueta, ajustes) guardados en el clip; ("", {}) si no tiene Sonido esencial."""
    for e in managed(clip):
        es = e["es"]
        if isinstance(es, dict) and es.get("tag"):
            return es["tag"], dict(es.get("settings", {}))
    return "", {}


def apply(controller: Controller, clip_id: str, tag: str, settings: Optional[Dict[str, Any]] = None) -> int:
    """Pone la etiqueta y los ajustes (por defecto, los de la etiqueta) en un clip de audio. Devuelve cuántos efectos creó."""
    if tag not in DEFAULTS:
        raise KeyError(f"Etiqueta desconocida: {tag}")
    values = {**DEFAULTS[tag], **(settings or {})}
    clip = controller.project.clip(clip_id)
    if clip is None or clip.kind not in ("audio", "nest_audio"):
        raise ValueError("El Sonido esencial se aplica a clips de audio.")
    with controller.transaction("Sonido esencial"):
        clip = controller.project.clip(clip_id)
        keep = [e for e in clip.effects if "es" not in e]
        new = build_entries(values)
        for i, e in enumerate(new):
            e["es"] = {"tag": tag, "settings": dict(values)} if i == 0 else {"tag": tag}
        clip.effects = new + keep                      # el paquete va primero; los efectos del usuario después
    return len(new)


def clear(controller: Controller, clip_id: str) -> None:
    with controller.transaction("Quitar Sonido esencial"):
        clip = controller.project.clip(clip_id)
        if clip is not None:
            clip.effects = [e for e in clip.effects if "es" not in e]
