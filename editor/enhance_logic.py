"""Lógica (SIN Qt) de la exportación avanzada: presets de usuario, preferencias globales de mejora y rango de exportación."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from pyedit.enhance import EnhanceSettings
from pyedit.enhance import models

from .export_logic import DEFAULT_PRESET, PRESETS as QUALITY_PRESETS
from .studio_state import read_json, write_json_atomic

# --------------------------------------------------------------------------
# Presets de exportación (calidad + mejora). Los de fábrica no se pueden borrar ni sobrescribir.
# --------------------------------------------------------------------------

BUILTIN_PRESETS: Dict[str, Dict[str, Any]] = {
    "Estándar, sin mejora": {"quality": DEFAULT_PRESET, "enhance": {"enabled": False}},
    "Mejora con IA a 4K (Balance)": {"quality": "Alta calidad (H.264)",
                                     "enhance": {"enabled": True, "engine": "ai", "target": "4K", "preset": "Balance",
                                                 "denoise": "Suave", "intensity": 100, "sharp": 15, "stabilize": "Suave",
                                                 "grain": 0}},
    "Mejora con IA a 1080p (Fiel)": {"quality": "Alta calidad (H.264)",
                                     "enhance": {"enabled": True, "engine": "ai", "target": "1080p", "preset": "Fiel",
                                                 "denoise": "Suave", "intensity": 85, "sharp": 0, "stabilize": "Suave",
                                                 "grain": 0}},
    "Reescalado clásico a 1080p (sin GPU)": {"quality": "Alta calidad (H.264)",
                                             "enhance": {"enabled": True, "engine": "classic", "target": "1080p",
                                                         "preset": "Balance", "denoise": "Off", "intensity": 100,
                                                         "sharp": 15, "stabilize": "Off", "grain": 0}},
}


class ExportPresetStore:
    """Presets de exportación guardados por el usuario en un JSON ({nombre: {quality, enhance, container?}})."""

    def __init__(self, path: str):
        self.path = path

    def _user(self) -> Dict[str, Dict[str, Any]]:
        data = read_json(self.path, {})
        if not isinstance(data, dict):
            return {}
        return {str(k): v for k, v in data.items() if isinstance(v, dict) and str(k).strip()}

    def names(self) -> List[str]:
        return list(BUILTIN_PRESETS) + sorted(n for n in self._user() if n not in BUILTIN_PRESETS)

    @staticmethod
    def is_builtin(name: str) -> bool:
        return name in BUILTIN_PRESETS

    def get(self, name: str) -> Optional[Dict[str, Any]]:
        raw = BUILTIN_PRESETS.get(name) or self._user().get(name)
        if raw is None:
            return None
        quality = raw.get("quality") if raw.get("quality") in QUALITY_PRESETS else DEFAULT_PRESET
        enhance = EnhanceSettings.from_dict(raw.get("enhance")).to_dict()
        return {"quality": quality, "enhance": enhance, "container": raw.get("container", "")}

    def save(self, name: str, quality: str, enhance: EnhanceSettings, container: str = "") -> str:
        """Guarda (o reemplaza) un preset de usuario. Devuelve el nombre final; ValueError si no es válido."""
        name = re.sub(r"\s+", " ", (name or "")).strip()
        if not name:
            raise ValueError("Escribe un nombre para el preset.")
        if self.is_builtin(name):
            raise ValueError("Ese nombre es de un preset de fábrica: elige otro.")
        data = self._user()
        data[name] = {"quality": quality, "enhance": enhance.to_dict(), "container": container}
        write_json_atomic(self.path, data)
        return name

    def delete(self, name: str) -> bool:
        if self.is_builtin(name):
            return False
        data = self._user()
        if name not in data:
            return False
        del data[name]
        write_json_atomic(self.path, data)
        return True


# --------------------------------------------------------------------------
# Preferencias globales de la mejora (Ajustes) — lo que tiene sentido recordar entre proyectos
# --------------------------------------------------------------------------

GLOBAL_KEYS = ("engine", "profile", "power", "temp_limit", "keep_awake", "beep")
LOOK_KEYS = ("target", "preset", "denoise", "intensity", "sharp", "stabilize", "grain")   # lo que Exportar recuerda


def global_prefs(settings) -> EnhanceSettings:
    """Mejora con las preferencias guardadas en Ajustes (la mejora arranca desactivada en cada exportación)."""
    es = EnhanceSettings.from_dict(settings.get("enhance_defaults", {}))
    es.enabled = False
    return es


def initial_enhance(settings) -> EnhanceSettings:
    """Mejora con la que abre Exportar: preferencias globales + el «look» de la última exportación; desactivada."""
    es = global_prefs(settings)
    last = settings.get("export_enhance", {})
    if isinstance(last, dict):
        look = EnhanceSettings.from_dict(last)
        for key in LOOK_KEYS:
            if key in last:
                setattr(es, key, getattr(look, key))
    es.enabled = False
    return es.normalized()


def store_last_look(settings, es: EnhanceSettings) -> None:
    settings.set("export_enhance", {k: getattr(es, k) for k in LOOK_KEYS})


def store_global_prefs(settings, es: EnhanceSettings) -> None:
    settings.set("enhance_defaults", {k: getattr(es, k) for k in GLOBAL_KEYS})


def weight_folders(settings, data_dir: str) -> List[str]:
    """Dónde buscar los modelos (.pth): la carpeta elegida en Ajustes, la de datos del usuario y la del programa."""
    chosen = str(settings.get("enhance_weights_dir", "") or "").strip()
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [f for f in (chosen, os.path.join(data_dir, "weights"), os.path.join(here, "weights")) if f]


def apply_weight_folders(settings, data_dir: str) -> List[str]:
    folders = weight_folders(settings, data_dir)
    models.set_weight_folders(folders)
    return folders


def environment_text(es: EnhanceSettings) -> str:
    """Resumen honesto de lo que hay instalado para el motor elegido (para mostrar bajo el selector)."""
    env = models.environment(check_ai=es.engine == "ai")
    if es.engine == "classic":
        return ("✔ Motor clásico listo (no necesita GPU)." if env["classic_ok"]
                else "✖ Falta algo para el motor clásico:\n" + "\n".join(env["messages"]))
    if env["ai_ok"]:
        status = models.model_status(es.profile, 2.0)
        extra = "" if status["present"] else (f"\nEl modelo «{status['file']}» no está en tus carpetas de pesos: "
                                              "se descargará la primera vez (necesita internet).")
        return f"✔ IA lista: {env['gpu_name']} ({env['vram_gb']} GB de VRAM)." + extra
    return "✖ La IA no está disponible todavía:\n" + "\n".join(env["messages"])


# --------------------------------------------------------------------------
# Rango de exportación
# --------------------------------------------------------------------------

RANGE_ALL, RANGE_INOUT, RANGE_CUSTOM = "all", "inout", "custom"
RANGE_LABELS = {RANGE_ALL: "Toda la secuencia", RANGE_INOUT: "Entrada a salida (marcas I/O)",
                RANGE_CUSTOM: "Personalizado"}
_CLOCK = re.compile(r"^\s*(?:(?:(\d+):)?(\d+):)?(\d+(?:[.,]\d+)?)\s*$")


def parse_clock(text: str) -> Optional[float]:
    """«90», «1:30», «1:02:03», «0:00:01.5» → segundos; None si no es un tiempo válido."""
    m = _CLOCK.match(text or "")
    if not m:
        return None
    h, mnt, sec = m.groups()
    value = float(sec.replace(",", "."))
    if mnt is not None:
        if value >= 60 or (h is not None and int(mnt) >= 60):
            return None
        value += int(mnt) * 60 + (int(h) * 3600 if h is not None else 0)
    return value


def format_clock(t: float) -> str:
    """h:mm:ss.mmm exacto (el que se muestra en los campos de inicio y fin)."""
    t = max(0.0, float(t))
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:06.3f}"


def resolve_range(mode: str, duration: float, marked: Optional[Tuple[float, float]] = None,
                  custom: Optional[Tuple[str, str]] = None) -> Optional[Tuple[float, float]]:
    """(inicio, fin) en segundos, o None = toda la secuencia. Lanza ValueError con un mensaje legible si no es válido."""
    if mode == RANGE_INOUT:
        if marked is None:
            raise ValueError("No hay marcas de entrada y salida en la secuencia.")
        return marked
    if mode == RANGE_CUSTOM:
        a = parse_clock(custom[0]) if custom else None
        b = parse_clock(custom[1]) if custom else None
        if a is None or b is None:
            raise ValueError("El inicio y el fin deben ser tiempos como 1:30 o 0:01:30.5.")
        if b > duration + 1e-6:
            b = duration
        if a < 0 or b - a <= 1e-3:
            raise ValueError("El fin debe ser posterior al inicio y estar dentro de la secuencia.")
        return (a, b)
    return None
