"""Mejora de video del editor (reescalado con IA o clásico, limpieza, estabilizador, nitidez, grano). SIN Qt.

Todo es opcional y las dependencias pesadas (numpy, OpenCV, torch, realesrgan) se importan solo al usarlas.
"""
from .config import (ENGINES, POWER_MODES, PRESET_NAMES, PRESETS, PROFILES, TARGETS, EnhancePlan, EnhanceSettings,
                     compute_output_size, plan_for)

__all__ = ["ENGINES", "POWER_MODES", "PRESET_NAMES", "PRESETS", "PROFILES", "TARGETS", "EnhancePlan",
           "EnhanceSettings", "compute_output_size", "plan_for"]
